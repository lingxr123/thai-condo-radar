#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
数据增补：不重新抓页面，只用已经落盘的 raw2 列表页数据，把 listings 里缺的字段补上。

解决的问题（2026-11-19 诊断）：
  1. 面积覆盖率仅 15.8%（81/514）——但 DotProperty 的 name/description 里写着 "28.13 Sqm"，
     LivingInsider 的 label 里写着 "95 ตร.ม."，可大量提取
  2. 图片覆盖率 0%——DotProperty JSON-LD 的 image 字段 100% 有值，之前没解析
  3. 楼层 0%、朝向 0%——description 里有 "on the 18th floor" / "faces north"，能提多少提多少
  4. 3 条租金混入售价（39,000 / 45,000 / 75,000 THB 明显是月租）——打标，不进售价池
  5. 41 条 2020–2023 的挂牌（最老 6 年半前）——打过期标签

产出：覆盖写回 data/listings.json（先备份为 listings.pre_enrich.json）
"""
import json
import os
import re
import statistics as st
import glob

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, 'data')

# 曼谷公寓售价的合理下限：低于此值几乎一定是月租金或录入错误
MIN_SALE_PRICE = 500_000
# 超过这个月数的挂牌按"疑似过期"处理
STALE_MONTHS = 12
CURRENT_YM = '2026-11'

RE_SQM = [
    re.compile(r'(\d+(?:\.\d+)?)\s*(?:sqm|sq\.?\s*m\b|square\s*met)', re.I),
    re.compile(r'(\d+(?:\.\d+)?)\s*ตร\.?\s*ม'),
]
RE_FLOOR = [
    re.compile(r'(\d{1,2})(?:st|nd|rd|th)[\-\s]*floor', re.I),
    re.compile(r'floor\s*(?:no\.?|:)?\s*(\d{1,2})\b', re.I),
    re.compile(r'ชั้น\s*(\d{1,2})\b'),
]
RE_FACE = re.compile(r'\b(?:faces?|facing)\s+(north|south|east|west)', re.I)
RE_FACE2 = re.compile(r'\b(north|south|east|west)[\-\s]facing', re.I)
RE_FLOOR_CN = re.compile(r'(\d{1,2})\s*[楼層层]')
# 产权类型：直接影响价格与外国人能否购买，必须单独成字段
RE_LEASE = re.compile(r'leasehold|lease\s*hold', re.I)
RE_FREE = re.compile(r'freehold|free\s*hold', re.I)
RE_QUOTA = re.compile(r'foreign\s*(?:freehold\s*)?quota', re.I)


def extract_tenure(text):
    """返回 'leasehold' / 'freehold' / 'foreign-quota' / None"""
    if not text:
        return None
    if RE_QUOTA.search(text):
        return 'foreign-quota'
    if RE_LEASE.search(text):
        return 'leasehold'
    if RE_FREE.search(text):
        return 'freehold'
    return None


def extract_sqm(text):
    if not text:
        return None
    for rx in RE_SQM:
        m = rx.search(text)
        if m:
            v = float(m.group(1))
            # 曼谷公寓 8–500 平方米是合理区间，排除 "5 sqm balcony" 之类
            if 8 <= v <= 500:
                return round(v, 2)
    return None


def extract_floor(text):
    if not text:
        return None
    for rx in RE_FLOOR:
        m = rx.search(text)
        if m:
            v = int(m.group(1))
            if 1 <= v <= 80:
                return v
    return None


def extract_face(text):
    if not text:
        return None
    m = RE_FACE.search(text) or RE_FACE2.search(text)
    return m.group(1).capitalize() if m else None


def months_old(ym):
    """'2022-08' -> 距 2026-11 的月数"""
    try:
        y, m = ym[:4], ym[5:7]
        return (int(CURRENT_YM[:4]) - int(y)) * 12 + (int(CURRENT_YM[5:7]) - int(m))
    except Exception:
        return None


def load_raw_index():
    """url -> {image, description, name, datePosted}"""
    idx = {}
    for f in glob.glob(os.path.join(DATA, 'raw2', 'dp-*.html')):
        h = open(f, 'rb').read().decode('utf-8', 'ignore')
        for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', h, re.S):
            try:
                d = json.loads(m.group(1))
            except Exception:
                continue
            if d.get('@type') != 'ItemList':
                continue
            for e in d.get('itemListElement', []):
                it = e.get('item') or {}
                u = it.get('url')
                if not u:
                    continue
                idx[u] = {
                    'image': it.get('image') or '',
                    'name': it.get('name') or '',
                    'desc': it.get('description') or '',
                    'posted': (it.get('datePosted') or '')[:10],
                }
    return idx


def main():
    p = os.path.join(DATA, 'listings.json')
    d = json.load(open(p, encoding='utf-8'))
    rows = d['listings']

    bak = os.path.join(DATA, 'listings.pre_enrich.json')
    if not os.path.exists(bak):
        json.dump(d, open(bak, 'w', encoding='utf-8'), ensure_ascii=False)

    raw = load_raw_index()
    print(f'raw2 索引 {len(raw)} 条')

    # 1) 逐条补字段
    stat = {'img': 0, 'sqm': 0, 'floor': 0, 'face': 0}
    for r in rows:
        hit = raw.get(r.get('url') or '')
        blob = ' '.join(filter(None, [
            r.get('label'), r.get('title'),
            hit['name'] if hit else '', hit['desc'] if hit else '',
        ]))

        if not r.get('image'):
            img = (hit or {}).get('image')
            if img:
                r['image'] = img
                stat['img'] += 1

        if not r.get('sqm'):
            v = extract_sqm(blob)
            if v:
                r['sqm'] = v
                r['sqm_src'] = 'text'
                stat['sqm'] += 1

        if not r.get('floor'):
            v = extract_floor(blob)
            if v:
                r['floor'] = v
                stat['floor'] += 1

        if not r.get('direction'):
            v = extract_face(blob)
            if v:
                r['direction'] = v
                stat['face'] += 1

        if not r.get('tenure'):
            v = extract_tenure(blob)
            if v:
                r['tenure'] = v
                stat['tenure'] = stat.get('tenure', 0) + 1

    print(f'本轮补齐：图片 +{stat["img"]}，面积 +{stat["sqm"]}，楼层 +{stat["floor"]}，'
          f'朝向 +{stat["face"]}，产权 +{stat.get("tenure", 0)}')

    # 2) 面积二次兜底：同项目 + 同卧室数的中位数，标注为估算
    groups = {}
    for r in rows:
        if r.get('sqm') and r.get('in_radius'):
            groups.setdefault((r['project_slug'], r['beds']), []).append(r['sqm'])
    by_proj = {}
    for r in rows:
        if r.get('sqm') and r.get('in_radius'):
            by_proj.setdefault(r['project_slug'], []).append(r['sqm'])

    filled = 0
    for r in rows:
        if r.get('sqm') or not r.get('in_radius'):
            continue
        cand = groups.get((r['project_slug'], r['beds'])) or by_proj.get(r['project_slug'])
        if cand and len(cand) >= 2:
            r['sqm'] = round(st.median(cand), 1)
            r['sqm_src'] = 'estimated'
            filled += 1
        else:
            r['sqm_src'] = 'missing'
    print(f'面积估算兜底 +{filled}')

    # 3) 价格与时效标记
    n_rent = n_stale = n_noprice = 0
    for r in rows:
        flags = []
        price = r.get('price_thb')
        if not price:
            n_noprice += 1
            flags.append('no_price')
        elif price < MIN_SALE_PRICE:
            flags.append('likely_rent')
            n_rent += 1
        posted = r.get('posted') or ''
        mo = months_old(posted) if posted else None
        r['age_months'] = mo
        if mo is not None and mo >= STALE_MONTHS:
            flags.append('stale')
            n_stale += 1
        # 单价（万泰铢/平米），用于横比
        if r.get('price_thb') and r.get('sqm') and r['sqm'] > 0:
            r['ppsqm'] = round(r['price_thb'] / r['sqm'])
        r['flags'] = flags

    print(f'标记：疑似租金 {n_rent}，过期(≥{STALE_MONTHS}个月) {n_stale}，无价格 {n_noprice}')

    # 4) 汇总
    inside = [r for r in rows if r.get('in_radius')]
    ok = [r for r in inside if 'likely_rent' not in r['flags']]
    print(f'\n2km 内 {len(inside)} 条；剔除疑似租金后 {len(ok)} 条')
    print(f'  有面积 {sum(1 for r in ok if r.get("sqm"))}/{len(ok)}'
          f'（其中实测 {sum(1 for r in ok if r.get("sqm_src") == "text")}，估算 {sum(1 for r in ok if r.get("sqm_src") == "estimated")}）')
    print(f'  有图片 {sum(1 for r in ok if r.get("image"))}/{len(ok)}')
    print(f'  有楼层 {sum(1 for r in ok if r.get("floor"))}，有朝向 {sum(1 for r in ok if r.get("direction"))}')

    json.dump(d, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'\n已写回 {p}')


if __name__ == '__main__':
    main()
