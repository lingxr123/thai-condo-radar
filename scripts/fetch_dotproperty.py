"""抓取 dotproperty.co.th（LIFULL 系，服务端渲染 + JSON-LD，字段含经纬度）。
按 5 个环绕百丽宫的行政区翻页，抓完按 2km 半径筛。
只抓公开页面，1.2s/请求，遵守站点条款。
"""
import json, os, re, subprocess, time, math, hashlib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
RAW = os.path.join(DATA, 'raw2')
PROXY = os.environ.get('GOOGLE_PROXY', 'http://127.0.0.1:7897')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
ANCHOR = (13.74660, 100.53470)
RADIUS = 2000

DISTRICTS = ['pathum-wan', 'ratchathewi', 'watthana', 'khlong-toei', 'bang-rak']
PAGES = 10


def hav(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def fetch(url, out):
    if os.path.exists(out) and os.path.getsize(out) > 200000:
        return open(out, 'rb').read().decode('utf-8', 'ignore')
    # 先写 .tmp，HTTP 200 且体积像有效列表页才落盘：被限频时不覆盖上一轮好数据
    tmp = out + '.tmp'
    p = subprocess.run(['curl', '-s', '-m', '45', '--proxy', PROXY, '-A', UA, '-L', url, '-o', tmp,
                        '-w', '%{http_code}'], capture_output=True)
    code = p.stdout.decode().strip()
    good = (code == '200' and os.path.exists(tmp) and os.path.getsize(tmp) > 200000)
    if good:
        os.replace(tmp, out)
    elif os.path.exists(tmp):
        os.remove(tmp)
    if not good:
        print(f'   ! {code} {url}')
        return ''
    time.sleep(1.2)
    return open(out, 'rb').read().decode('utf-8', 'ignore')


def clean_project(name):
    """从 DP 的 title/containedInPlace 名里提取干净楼盘名。

    DP 房源标题五花八门：'[ SALE I WP-16135 ]  THE LINE RATCHATHEWI'、
    'Beautiful 2 Bedrooms @ WISH SIGNATURE ... For Sale With Tenant!'、
    'For Sale -2 Beds @SINDHORN RESIDENCE'——不清洗会污染楼盘聚合。
    """
    import re
    n = (name or '').strip()
    n = re.sub(r'\[[^\]]*\]\s*', '', n).strip()                     # 剥 [ ... ]
    m = re.search(r'@\s*(.+?)(?:\s+For\s+(?:Sale|Rent)\b|\s+With\s+.*|[!。]|$)', n, re.I)
    if m and len(m.group(1).strip()) >= 4:                          # 取 @ 之后的楼盘段
        n = m.group(1).strip()
    n = re.sub(r'\s+For\s+(?:Sale|Rent)\b.*$', '', n, flags=re.I).strip()
    n = re.sub(r'\s*[-–]\s*\d+\s*(?:Beds?|BR|Bedrooms?|Sleeps?).*$', '', n, flags=re.I).strip()
    n = re.sub(r'^(?:ขาย|ปล่อยเช่า|ให้เช่า|เช่า)\s*(?:คอนโด|อพาร์ทเมนต์)?\s*', '', n).strip()
    n = re.sub(r'\s{2,}', ' ', n)
    return n or (name or '').strip()


def parse_items(html):
    out = []
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            d = json.loads(m.group(1))
        except Exception:
            continue
        if not isinstance(d, dict) or d.get('@type') != 'ItemList':
            continue
        for el in d.get('itemListElement', []):
            it = el.get('item') or {}
            about = it.get('about') or {}
            geo = about.get('geo') or {}
            cx = about.get('containedInPlace') or {}
            offers = it.get('offers') or {}
            if not geo.get('latitude'):
                continue
            name = it.get('name') or ''
            sqm = None
            mm = re.search(r'(\d+(?:\.\d+)?)\s*(?:sqm|sq\.?\s?m|ตร\.?\s?ม)', name, re.I)
            if mm:
                sqm = float(mm.group(1))
            out.append({
                'id': hashlib.md5((it.get('url') or name).encode()).hexdigest()[:12],
                'url': it.get('url'),
                'title': name[:200],
                'project': clean_project(cx.get('name') or name.split(' - ')[0])[:80],
                'price_thb': int(float(offers['price'])) if offers.get('price') else None,
                'beds': about.get('numberOfBedrooms'),
                'sqm': sqm,
                'lat': round(float(geo['latitude']), 6),
                'lng': round(float(geo['longitude']), 6),
                'posted': (it.get('datePosted') or '')[:10],
                'district': (about.get('address') or {}).get('addressLocality', ''),
                'source': 'dotproperty',
            })
    return out


def main():
    os.makedirs(RAW, exist_ok=True)
    rows, seen = [], set()
    for d in DISTRICTS:
        for pg in range(1, PAGES + 1):
            url = f'https://www.dotproperty.co.th/en/condos-for-sale/bangkok/{d}' + (f'?page={pg}' if pg > 1 else '')
            out = os.path.join(RAW, f'dp-{d}-p{pg}.html')
            html = fetch(url, out)
            items = parse_items(html) if html else []
            new = 0
            for it in items:
                if it['url'] in seen:
                    continue
                seen.add(it['url'])
                new += 1
                rows.append(it)
            print(f'{d:14s} p{pg:<2d} 抓到 {len(items):2d} 新增 {new:2d} 累计 {len(rows)}')
            if not items:
                break

    inside = [r for r in rows if hav((r['lat'], r['lng']), ANCHOR) <= RADIUS]
    for r in inside:
        r['dist_anchor_m'] = round(hav((r['lat'], r['lng']), ANCHOR))

    json.dump({'anchor': {'name': 'Siam Paragon', 'lat': ANCHOR[0], 'lng': ANCHOR[1]},
               'radius_m': RADIUS, 'fetched_at': time.strftime('%Y-%m-%d %H:%M:%S'),
               'all_count': len(rows), 'inside': inside},
              open(os.path.join(DATA, 'dotproperty_listings.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)

    projs = {r['project'] for r in inside}
    print(f'\n总抓 {len(rows)} 条 -> 2km 内 {len(inside)} 条 / {len(projs)} 个项目')
    print('来源分布:', {r['district']: sum(1 for x in inside if x['district'] == r['district'])
                      for r in inside}.most_common() if False else '')
    from collections import Counter
    print('区域:', Counter(r['district'] for r in inside).most_common())
    print('有价格:', sum(1 for r in inside if r['price_thb']), '/', len(inside))


if __name__ == '__main__':
    main()
