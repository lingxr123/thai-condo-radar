import json, os, csv, collections, re, statistics
from datetime import datetime

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
OUT = os.path.join(HERE, 'out')
os.makedirs(OUT, exist_ok=True)

d = json.load(open(os.path.join(DATA, 'listings.json'), encoding='utf-8'))
anchor, radius, stations, rows = d['anchor'], d['radius_m'], d['stations'], d['listings']

# 租房数据（build_rentals.py 产出）：按楼盘挂参考租金与毛回报率
rentals = {}
rp = os.path.join(DATA, 'rentals.json')
if os.path.exists(rp):
    try:
        rentals = json.load(open(rp, encoding='utf-8')).get('projects', {})
    except Exception:
        rentals = {}

inside = [r for r in rows if r.get('in_radius') and (r.get('nearest_exit') or r.get('nearest'))]
# 剔除疑似月租金/录入错误（<50 万泰铢的"售价"明显不是售价）
rent_out = [r for r in inside if 'likely_rent' in (r.get('flags') or [])]
inside = [r for r in inside if 'likely_rent' not in (r.get('flags') or [])]
if rent_out:
    print(f'剔除疑似租金 {len(rent_out)} 条：' + ', '.join(f"{r['project'][:20]} ฿{r['price_thb']:,}" for r in rent_out))
for r in inside:
    r['_geo'] = r.get('nearest_exit') or r.get('nearest')

def pkey(name):
    """归一化楼盘名，消除大小写/空格/标点差异导致的重复项目"""
    k = re.sub(r'[^a-z0-9]', '', (name or '').lower())
    return k or (name or '')

# ---------- 楼盘归并：跨源命名不一致导致的同楼盘分裂 ----------
def _th_clean(name):
    """楼盘名清洗：剥 DP 标题污染（@ 结构 / 方括号 / 泰文前缀 / For Sale 尾巴）。"""
    n = (name or '').strip()
    n = re.sub(r'\[[^\]]*\]\s*', '', n).strip()
    m = re.search(r'@\s*(.+?)(?:\s+For\s+(?:Sale|Rent)\b|\s+With\s+.*|[!。]|$)', n, re.I)
    if m and len(m.group(1).strip()) >= 4:
        n = m.group(1).strip()
    n = re.sub(r'\s+For\s+(?:Sale|Rent)\b.*$', '', n, flags=re.I).strip()
    n = re.sub(r'\s*[-–]\s*\d+\s*(?:Beds?|BR|Bedrooms?|Sleeps?).*$', '', n, flags=re.I).strip()
    n = re.sub(r'^(?:ขาย|ปล่อยเช่า|ให้เช่า|เช่า)\s*(?:คอนโด|อพาร์ทเมนต์)?\s*', '', n).strip()
    n = re.sub(r'^(?:FOR\s+(?:SALE|SELL|RENT)|ปล่อยขาย)\s+(?:Condo\s+)?', '', n, flags=re.I).strip()
    n = re.sub(r'\s+CX-?\d+.*$', '', n, flags=re.I).strip()
    # 尾部泰文描述段："... 2 ห้องนอน ใกล้ BTS ..." → 连数字一起剥掉
    n = re.sub(r'\s+\d*\s*[\u0E00-\u0E7F].*$', '', n).strip()
    n = re.sub(r'\s+Available.*$', '', n, flags=re.I).strip()
    n = re.sub(r'\s{2,}', ' ', n)
    return n or (name or '').strip()

def _title_ish(name):
    """长得像房源标题（不是干净楼盘名）的特征数：主名选择时降权。"""
    import re as _re
    score = 0
    if _re.search(r'@|\bFor\s+(?:Sale|Sell|Rent)\b|\[\s*(?:SALE|RENT)|CX-\d+', name, _re.I):
        score += 2
    if _re.search(r'\b\d+\s*(?:Beds?|BR|Bedrooms?)\b', name, _re.I):
        score += 1
    if _re.search(r'[\u0E00-\u0E7F]', name):          # 清洗后仍带泰文 = 标题污染
        score += 2
    return score

def _hav(a, b):
    import math
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))

import difflib
for r in inside:
    r['project'] = _th_clean(r['project'])

reps = {}
for r in inside:
    k = pkey(r['project'])
    e = reps.setdefault(k, [r['project'], r.get('lat'), r.get('lng')])
    if e[1] is None and r.get('lat'):
        e[1], e[2] = r['lat'], r['lng']

_keys = list(reps)
_parent = {k: k for k in _keys}

def _find(k):
    while _parent[k] != k:
        _parent[k] = _parent[_parent[k]]
        k = _parent[k]
    return k

merged_log = []
for i, a in enumerate(_keys):
    for b in _keys[i + 1:]:
        pa, pb = pkey(reps[a][0]), pkey(reps[b][0])
        similar = (pa in pb or pb in pa
                   or difflib.SequenceMatcher(None, pa, pb).ratio() >= 0.9)
        if not similar:
            continue
        la, lb = reps[a][1], reps[b][1]
        if la and lb and _hav((la, reps[a][2]), (lb, reps[b][2])) <= 150:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                # 主名：标题特征少者优先（干净的楼盘名），同等时取更长的
                sa, sb = _title_ish(reps[ra][0]), _title_ish(reps[rb][0])
                if sb < sa or (sb == sa and len(reps[rb][0]) > len(reps[ra][0])):
                    ra, rb = rb, ra
                _parent[rb] = ra
                merged_log.append((reps[rb][0], reps[ra][0]))

if merged_log:
    for r in inside:
        r['project'] = reps[_find(pkey(r['project']))][0]
    print('楼盘归并:', ', '.join(f'"{a}"→"{b}"' for a, b in merged_log[:8])
          + (f' 等 {len(merged_log)} 组' if len(merged_log) > 8 else ''))

groups = collections.OrderedDict()
for r in inside:
    g = groups.setdefault(pkey(r['project']), {
        'project': r['project'], 'lat': r['lat'], 'lng': r['lng'],
        'n': 0, 'prices': [], 'sqm': [], 'beds': set(), 'units': [],
        'nearest': r['_geo'], 'dist_anchor_m': r['dist_anchor_m'],
        'sources': set(), 'posted': '',
        'ppsqm': [], 'img': '', 'fresh': None, 'stale_n': 0, 'est_n': 0, 'rent_n': 0,
    })
    g['n'] += 1
    g['sources'].add(r.get('source', 'livinginsider'))
    if r.get('posted') and r['posted'] > g['posted']:
        g['posted'] = r['posted']
    if r.get('price_thb'):
        g['prices'].append(r['price_thb'])
    if r.get('sqm'):
        g['sqm'].append(r['sqm'])
    if r.get('ppsqm'):
        g['ppsqm'].append(r['ppsqm'])
    if r.get('image') and not g['img']:
        g['img'] = r['image']
    if r.get('sqm_src') == 'estimated':
        g['est_n'] += 1
    if 'stale' in (r.get('flags') or []):
        g['stale_n'] += 1
    age = r.get('age_months')
    if age is not None and (g['fresh'] is None or age < g['fresh']):
        g['fresh'] = age
    if r.get('beds'):
        g['beds'].add('Studio' if r['beds'] == 'studio' else r['beds'].replace('bedroom', ' bed'))
    # 单套详情全部保留，前端可展开逐个看
    g['units'].append({
        'id': r.get('id'), 'price': r.get('price_thb'), 'sqm': r.get('sqm'),
        'sqm_src': r.get('sqm_src', ''), 'beds': r['beds'],
        'floor': r.get('floor'), 'dir': r.get('direction'),
        'tenure': r.get('tenure'),
        'img': r.get('image', ''), 'posted': r.get('posted', ''),
        'age': r.get('age_months'), 'ppsqm': r.get('ppsqm'),
        'flags': r.get('flags') or [], 'url': r['url'],
        'src': 'DP' if r.get('source') == 'dotproperty' else 'LI',
    })
for g in groups.values():
    g['units'].sort(key=lambda u: (u['price'] is None, u['price'] or 0))
    # 租金与回报率：毛回报率 = 月租中位 × 12 ÷ 售价中位
    rent = rentals.get(pkey(g['project'])) or {}
    g['rent_n'] = rent.get('n')
    g['rent_min'] = rent.get('rent_min')
    g['rent_max'] = rent.get('rent_max')
    g['rent_med'] = rent.get('rent_med')
    g['rent_sqm_med'] = rent.get('sqm_med')
    pm_price = round(statistics.median(g['prices'])) if g['prices'] else None
    g['price_med'] = pm_price
    if pm_price and g['rent_med']:
        g['yield_pct'] = round(g['rent_med'] * 12 / pm_price * 100, 1)
    else:
        g['yield_pct'] = None

items = []
for g in groups.values():
    items.append({
        'project': g['project'], 'lat': g['lat'], 'lng': g['lng'], 'n': g['n'],
        'min_price': min(g['prices']) if g['prices'] else None,
        'max_price': max(g['prices']) if g['prices'] else None,
        'beds': sorted(g['beds']),
        'sqm_min': min(g['sqm']) if g['sqm'] else None,
        'sqm_max': max(g['sqm']) if g['sqm'] else None,
        'ppsqm_med': round(__import__('statistics').median(g['ppsqm'])) if g['ppsqm'] else None,        'img': g['img'], 'fresh': g['fresh'], 'stale_n': g['stale_n'], 'est_n': g['est_n'],
        'price_med': g.get('price_med'),
        'rent_n': g.get('rent_n'), 'rent_min': g.get('rent_min'),
        'rent_med': g.get('rent_med'), 'rent_max': g.get('rent_max'),
        'rent_sqm_med': g.get('rent_sqm_med'), 'yield_pct': g.get('yield_pct'),
        'station': g['nearest']['station'],
        'exit': g['nearest'].get('exit', ''),
        'exit_kind': g['nearest'].get('exit_kind', 'center'),
        'exit_lat': g['nearest'].get('exit_lat'),
        'exit_lng': g['nearest'].get('exit_lng'),
        'walk_m': g['nearest']['walk_m'], 'walk_min': g['nearest']['walk_min'],
        'straight_m': g['nearest']['straight_m'], 'detour': g['nearest']['detour'],
        'path': g['nearest']['coords'], 'dist_anchor_m': g['dist_anchor_m'],
        'sources': sorted(g['sources']), 'posted': g['posted'],
        'units': g['units'],
    })
# 曼谷核心区公寓单价下限约 45k THB/sqm。低于此值基本是面积估算错、产权异常或数据录入问题。
# 上限不设：Scope Langsuan / 98 Wireless 这类顶级豪宅单价可达 60 万以上，标成异常反而是错的。
for it in items:
    pm = it['ppsqm_med']
    it['ppsqm_warn'] = bool(pm and pm < 45000)

items.sort(key=lambda x: (x['walk_m'], x['project']))

payload = {'anchor': anchor, 'radius': radius,
           'stations': [{'en': s['en'], 'th': s['th'], 'lat': s['lat'], 'lng': s['lng']} for s in stations],
           'items': items}

with open(os.path.join(OUT, 'map_data.json'), 'w', encoding='utf-8') as f:
    json.dump(payload, f, ensure_ascii=False, indent=1)

# ---------- CSV ----------
with open(os.path.join(OUT, 'thai-condo-2km.csv'), 'w', encoding='utf-8-sig', newline='') as f:
    w = csv.writer(f)
    w.writerow(['项目', '数据来源', '到最近绿线站', '最近出口', '出口精度', '步行距离(m)', '步行分钟', '直线距离(m)', '绕行系数',
                '距百丽宫(m)', '在售套数', '最低价(THB)', '最高价(THB)', '单价(THB/sqm)', '户型', '面积区间(sqm)',
                '在租套数', '月租中位(THB)', '参考毛回报率(%)',
                '最新上架', '最新挂牌距今(月)', '过期条数', '面积估算条数', '首图', '纬度', '经度'])
    for it in items:
        w.writerow([it['project'], '+'.join(it['sources']), it['station'], it['exit'] or '站心',
                    '真实出口' if it['exit_kind'] == 'exit' else '退化(站心)',
                    it['walk_m'], it['walk_min'], it['straight_m'],
                    it['detour'], it['dist_anchor_m'], it['n'],
                    it['min_price'] or '', it['max_price'] or '', it['ppsqm_med'] or '',
                    '/'.join(it['beds']), f"{it['sqm_min'] or ''}-{it['sqm_max'] or ''}",
                    it['rent_n'] or '', it['rent_med'] or '',
                    f"{it['yield_pct']}%" if it['yield_pct'] else '',
                    it['posted'] or '', it['fresh'] if it['fresh'] is not None else '',
                    it['stale_n'], it['est_n'], it['img'] or '',
                    it['lat'], it['lng']])

# ---------- KML (Google My Maps 可导入) ----------
def esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))

def wstyle(m):
    return 's0' if m <= 300 else 's1' if m <= 600 else 's2' if m <= 1000 else 's3'


pm = []
for it in items:
    price = ''
    if it['min_price']:
        price = f"฿{it['min_price']/1e6:.1f}M" + (f"–{it['max_price']/1e6:.1f}M" if it['max_price'] and it['max_price'] != it['min_price'] else '')
    exit_txt = (it['exit'] + ' 号出口') if it['exit_kind'] == 'exit' and it['exit'] else '（站心，精度低）'
    fresh_txt = (f"最新挂牌 {it['fresh']} 个月前" if it['fresh'] is not None else '上架时间未知')
    if it['stale_n']:
        fresh_txt += f"（{it['stale_n']} 条超 1 年）"
    ppsqm_txt = (f"单价 ฿{it['ppsqm_med']:,}/sqm" if it['ppsqm_med'] else '单价缺面积')
    rent_txt = (f"<br/>参考租金 ฿{it['rent_med']:,}/月（{it['rent_n']} 套在租，฿{it['rent_min']:,}–{it['rent_max']:,}）"
                f"　毛回报率 ≈ <b>{it['yield_pct']}%</b>"
                if it['rent_med'] and it['yield_pct'] else '')
    img_html = (f'<img src="{esc(it["img"])}" width="210" style="border-radius:5px;margin-bottom:6px"/><br/>'
                if it['img'] else '')
    # 目的地用楼盘坐标；起点留空让 Google 用当前位置算真实步行导航
    nav = (f'https://www.google.com/maps/dir/?api=1&travelmode=walking&destination={it["lat"]},{it["lng"]}')
    view = f'https://www.google.com/maps/search/?api=1&query={it["lat"]},{it["lng"]}'
    desc = (img_html
            + f"<b>步行 {it['walk_m']} m / {it['walk_min']} 分钟 → BTS {esc(it['station'])} {esc(exit_txt)}</b><br/>"
            f"直线 {it['straight_m']} m（绕行 {it['detour']}×）　距百丽宫 {it['dist_anchor_m']} m<br/>"
            f"在售 {it['n']} 套 {price}　{ppsqm_txt}<br/>"
            + (rent_txt + '<br/>' if rent_txt else '')
            + f"户型 {'/'.join(it['beds'])}　面积 {it['sqm_min'] or '-'}–{it['sqm_max'] or '-'} sqm<br/>"
            f"{fresh_txt}　来源 {'+'.join(it['sources'])}<br/>"
            f'<a href="{nav}">步行导航到这里</a>　|　<a href="{view}">在 Google 地图查看</a><br/>'
            + ''.join(f"<a href=\"{esc(u['url'])}\">฿{(u['price'] or 0)/1e6:.1f}M {u['beds']}"
                      + (f" {u['sqm']}sqm" if u['sqm'] else '')
                      + (f" {u['floor']}楼" if u['floor'] else '') + "</a><br/>"
                      for u in it['units'][:4]))
    # ExtendedData：My Maps 导入后可以「按列样式」直接给点位上色、排序、筛选
    ed_fields = [
        ('步行m', it['walk_m']), ('步行分钟', it['walk_min']), ('站点', it['station']),
        ('出口', it['exit'] or '站心'), ('精度', '真实出口' if it['exit_kind'] == 'exit' else '站心估算'),
        ('最低价万', round(it['min_price'] / 1e4) if it['min_price'] else ''),
        ('最高价万', round(it['max_price'] / 1e4) if it['max_price'] else ''),
        ('单价k', round(it['ppsqm_med'] / 1000) if it['ppsqm_med'] else ''),
        ('套数', it['n']), ('户型', '/'.join(it['beds'])),
        ('月租中位万', round(it['rent_med'] / 1e4) if it['rent_med'] else ''),
        ('回报率pct', it['yield_pct'] or ''),
        ('面积sqm', f"{it['sqm_min'] or ''}-{it['sqm_max'] or ''}"),
        ('上架月', it['fresh'] if it['fresh'] is not None else ''),
        ('来源', '+'.join(it['sources'])), ('列表链接', view),
    ]
    ext = ''.join(f"<Data name=\"{esc(k)}\"><value>{esc(v)}</value></Data>" for k, v in ed_fields)
    pm.append(
        f"<Placemark><name>{esc(it['project'])} · 步行{it['walk_m']}m</name>"
        f"<description><![CDATA[{desc}]]></description>"
        f"<styleUrl>#{wstyle(it['walk_m'])}</styleUrl>"
        f"<ExtendedData>{ext}</ExtendedData>"
        f"<Point><coordinates>{it['lng']},{it['lat']},0</coordinates></Point></Placemark>")

st_pm = ''.join(
    f"<Placemark><name>BTS {esc(s['en'])}</name><description>{esc(s['th'])}</description>"
    f"<styleUrl>#station</styleUrl><Point><coordinates>{s['lng']},{s['lat']},0</coordinates></Point></Placemark>"
    for s in stations)

kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
<name>曼谷百丽宫 2km · 绿线公寓（{len(items)} 项目 / 步行到站真实距离）</name>
<description><![CDATA[以 Siam Paragon 为圆心 2km，只含绿线沿线公寓。<br/>
每个点位标注的是<b>沿路网步行到最近 BTS 出入口</b>的距离，不是直线距离。<br/>
导入后可用「按列样式 → 步行m」自动上色。生成时间 {datetime.now():%Y-%m-%d %H:%M}。]]></description>
<Style id="s0"><IconStyle><color>ff3ba10f</color><scale>1.05</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/grn-circle.png</href></Icon></IconStyle></Style>
<Style id="s1"><IconStyle><color>ffeb8d37</color><scale>1.0</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/blu-circle.png</href></Icon></IconStyle></Style>
<Style id="s2"><IconStyle><color>ffdd7f14</color><scale>0.95</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/ylw-circle.png</href></Icon></IconStyle></Style>
<Style id="s3"><IconStyle><color>ff8f8f8f</color><scale>0.85</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/gry-circle.png</href></Icon></IconStyle></Style>
<Style id="station"><IconStyle><color>ff5ea50f</color><scale>0.85</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/purple-circle.png</href></Icon></IconStyle></Style>
<LookAt><longitude>100.5347</longitude><latitude>13.7466</latitude><altitude>0</altitude><heading>0</heading><tilt>0</tilt><range>4000</range></LookAt>
<Folder><name>绿线站点（{len(stations)}）</name>{st_pm}</Folder>
<Folder><name>公寓 · 按步行距离（{len(items)}）</name>{''.join(pm)}</Folder>
</Document></kml>"""
open(os.path.join(OUT, 'thai-condo-2km.kml'), 'w', encoding='utf-8').write(kml)

# ---------- My Maps 专用表格版（列名用英文，避免导入时识别不出经纬度） ----------
with open(os.path.join(OUT, 'mymaps-import.csv'), 'w', encoding='utf-8-sig', newline='') as f:
    w = csv.writer(f)
    w.writerow(['Name', 'Latitude', 'Longitude', 'Description', 'WalkM', 'WalkMin', 'Station',
                'Exit', 'Precision', 'PriceLowM', 'PriceHighM', 'PPSQMk', 'Units', 'Beds',
                'SqmRange', 'FreshMonths', 'Sources', 'Link', 'Image'])
    for it in items:
        w.writerow([
            f"{it['project']} · 步行{it['walk_m']}m", it['lat'], it['lng'],
            f"步行 {it['walk_m']}m / {it['walk_min']}分 → BTS {it['station']}"
            f" {it['exit'] + '号口' if it['exit_kind'] == 'exit' and it['exit'] else '（站心估算）'}；"
            f"在售 {it['n']} 套；最低 ฿{(it['min_price'] or 0)/1e6:.2f}M；"
            f"{'单价 ฿%dk/sqm' % round(it['ppsqm_med']/1000) if it['ppsqm_med'] else '单价缺面积'}；"
            f"{it['sqm_min'] or '-'}-{it['sqm_max'] or '-'} sqm；{'/'.join(it['beds'])}",
            it['walk_m'], it['walk_min'], it['station'],
            it['exit'] or '', '真实出口' if it['exit_kind'] == 'exit' else '站心估算',
            round(it['min_price'] / 1e6, 2) if it['min_price'] else '',
            round(it['max_price'] / 1e6, 2) if it['max_price'] else '',
            round(it['ppsqm_med'] / 1000) if it['ppsqm_med'] else '',
            it['n'], '/'.join(it['beds']), f"{it['sqm_min'] or ''}-{it['sqm_max'] or ''}",
            it['fresh'] if it['fresh'] is not None else '', '+'.join(it['sources']),
            f"https://www.google.com/maps/search/?api=1&query={it['lat']},{it['lng']}",
            it['img'] or ''])

tpl = open(os.path.join(HERE, 'scripts', 'template.html'), encoding='utf-8').read()

# vendor（Leaflet 本地库）：云端/全新环境中从 assets/vendor 复制到 out/vendor
import shutil
_assets = os.path.join(HERE, 'assets', 'vendor')
_vendor = os.path.join(OUT, 'vendor')
if not os.path.exists(_vendor) and os.path.exists(_assets):
    shutil.copytree(_assets, _vendor)
# 已建好的 Google My Maps（data/mymaps.json 由 tools/gmaps 生成）
mp = os.path.join(HERE, 'data', 'mymaps.json')
mymaps = None
if os.path.exists(mp):
    try:
        mymaps = json.load(open(mp, encoding='utf-8'))
    except Exception:
        mymaps = None

# 云服务 publicConfig（data/cloud.json 来自 workbuddy_cloud_service 的 activate 返回）
# 只含前端可用值：endpoint / oauthRelayBaseUrl / publishableKey
cp = os.path.join(HERE, 'data', 'cloud.json')
cloud_cfg = None
if os.path.exists(cp):
    try:
        cfg = json.load(open(cp, encoding='utf-8'))
        pc = cfg.get('publicConfig', cfg)
        cloud_cfg = {
            'endpoint': pc.get('endpoint'),
            'oauthRelayBaseUrl': pc.get('oauthRelayBaseUrl'),
            'publishableKey': pc.get('publishableKey'),
        }
        if not (cloud_cfg['endpoint'] and cloud_cfg['publishableKey']):
            cloud_cfg = None
    except Exception:
        cloud_cfg = None

html = tpl.replace('__DATA__', json.dumps(payload, ensure_ascii=False)) \
          .replace('__MYMAPS__', json.dumps(mymaps, ensure_ascii=False)) \
          .replace('__CLOUD__', json.dumps(cloud_cfg, ensure_ascii=False))
open(os.path.join(OUT, 'index.html'), 'w', encoding='utf-8').write(html)

print(f'项目 {len(items)} | 房源 {len(inside)} | 中位步行 {sorted(i["walk_m"] for i in items)[len(items)//2]} m')
print('输出: out/index.html, map_data.json, thai-condo-2km.csv, thai-condo-2km.kml, mymaps-import.csv')
