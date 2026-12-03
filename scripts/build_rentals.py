"""解析合并租房数据（fetch_rentals.py 的后续步骤）：
  LivingInsider 租房卡片 + DotProperty rentals JSON-LD
  -> 去重 -> 楼盘 geocode（复用 sale 管线的 projects_geo.json 缓存）
  -> 2km 筛选 -> 楼盘级租金聚合 -> data/rentals.json + out/rentals-2km.csv

准确性原则：价格只采带明确标记的格式（฿ xx,xxx /ด. 或 xx,xxx บาท/เดือน），
解析不出就留空，绝不从裸数字猜测；月租超出 3,000–300,000 泰铢的按异常剔除。
"""
import json, os, re, csv, time, math, hashlib, statistics, urllib.request, urllib.parse
from collections import defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
OUT = os.path.join(HERE, 'out')
RAW = os.path.join(DATA, 'raw')
RAW2 = os.path.join(DATA, 'raw2')
ANCHOR = (13.74660, 100.53470)
RADIUS = 2000
RENT_MIN, RENT_MAX = 3000, 500000


def haversine(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def pkey(name):
    k = re.sub(r'[^a-z0-9]', '', (name or '').lower())
    return k or (name or '')


def pretty(slug):
    s = urllib.parse.unquote(slug.replace('-', ' '))
    s = re.sub(r'^(?:(?:rent|sale|for|condo)\s+)+', '', s.strip(), flags=re.I)
    s = re.sub(r'\s+', ' ', s).strip()
    small = {'and', 'at', 'by', 'the', 'of', 'on', 'in'}
    return ' '.join(w.capitalize() if (i == 0 or w not in small) else w for i, w in enumerate(s.split()))


def parse_price_labeled(text):
    """从一段文本提取月租：只认带标记的格式，找不到返回 None。

    认得：'฿ 75,000 /ด.'、'28,000 บาท/เดือน'、'฿15,000/เดือน'
    不认：'฿1,087/ตร.ม.'（每平米单价）、裸数字（可能是广告编号）
    """
    for m in re.finditer(r'฿\s*([\d,]+)\s*/\s*ด', text):
        return int(m.group(1).replace(',', ''))
    for m in re.finditer(r'([\d,]{5,})\s*บาท\s*/\s*(?:เดือน|ด)', text):
        return int(m.group(1).replace(',', ''))
    return None


def parse_livinginsider():
    """按卡片容器切片解析。返回 listings 列表（楼盘名从 detail slug 提取）。"""
    rows, seen = [], set()
    files = sorted(glob_rent_li())
    for f in files:
        raw = open(f, 'rb').read().decode('utf-8', 'ignore')
        if len(raw) < 200000:
            continue
        # 每张卡在页面里渲染多次（响应式 DOM 复制），按容器切块后逐块取首个链接
        chunks = raw.split('listing-card-contain')[1:]
        for ch in chunks:
            m = re.search(
                r'href="(/detail/condo-for-rent-condo-([a-z0-9\-]+?)-(studio|\d+bedroom)-(\d+))"',
                ch)
            if not m:
                continue
            url, slug, beds, lid = m.group(1), m.group(2), m.group(3), m.group(4)
            if lid in seen:
                continue
            seen.add(lid)
            sqm = None
            ms = re.search(r'([\d.]+)\s*(?:ตร\.ม|SQM|sqm|ตรม)', ch[:4000])
            if ms:
                sqm = float(ms.group(1))
            price = parse_price_labeled(ch[:4000])
            rows.append({
                'id': 'LI' + lid, 'url': 'https://www.livinginsider.com' + url,
                'project': pretty(slug), 'beds': beds, 'sqm': sqm, 'price_thb': price,
                'lat': None, 'lng': None,
                'source': 'livinginsider-rent',
            })
    return rows


def glob_rent_li():
    import glob as g
    return sorted(g.glob(os.path.join(RAW, 'rent-bts-*.html')))


def parse_dotproperty():
    """JSON-LD ItemList：带经纬度和楼盘名，字段最干净。"""
    import glob as g
    rows, seen = [], set()
    for f in sorted(g.glob(os.path.join(RAW2, 'rent-dp-*.html'))):
        raw = open(f, 'rb').read().decode('utf-8', 'ignore')
        for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', raw, re.S):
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
                url = it.get('url')
                if not url or url in seen:
                    continue
                seen.add(url)
                name = it.get('name') or ''
                sqm = None
                mm = re.search(r'(\d+(?:\.\d+)?)\s*(?:sqm|sq\.?\s?m|ตร\.?\s?ม)', name, re.I)
                if mm:
                    sqm = float(mm.group(1))
                price = None
                if offers.get('price'):
                    try:
                        price = int(float(offers['price']))
                    except Exception:
                        price = None
                beds = about.get('numberOfBedrooms')
                rows.append({
                    'id': 'DP' + hashlib.md5(url.encode()).hexdigest()[:10],
                    'url': url, 'title': name[:200],
                    'project': (cx.get('name') or name.split(' - ')[0])[:80],
                    'price_thb': price, 'beds': beds, 'sqm': sqm,
                    'lat': round(float(geo['latitude']), 6) if geo.get('latitude') else None,
                    'lng': round(float(geo['longitude']), 6) if geo.get('longitude') else None,
                    'source': 'dotproperty-rent',
                })
    return rows


def geocode_projects(names, cache):
    """photon 补查缓存里没有的楼盘（与 sale 管线同方法）。"""
    UA = {'User-Agent': 'Mozilla/5.0 research/1.0'}

    def http_json(url):
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode('utf-8', 'ignore'))

    def tok(s):
        stop = {'condo', 'the', 'at', 'by', 'and', 'of', 'in', 'on', 'for', 'sale', 'rent'}
        return {w for w in re.findall(r'[a-z0-9]+', (s or '').lower()) if w not in stop and len(w) > 1}

    todo = [n for n in names if n not in cache]
    if todo:
        print(f'geocode 新楼盘 {len(todo)} 个（缓存命中其余）')
    for i, project in enumerate(todo, 1):
        q = urllib.parse.urlencode({'q': project, 'limit': '10',
                                    'lat': str(ANCHOR[0]), 'lon': str(ANCHOR[1])})
        try:
            d = http_json('https://photon.komoot.io/api/?' + q)
        except Exception as e:
            cache[project] = {'status': 'error', 'err': str(e)[:60]}
            continue
        best = None
        for f in d.get('features', []):
            p = f['properties']
            if p.get('osm_key') in ('railway', 'highway', 'public_transport', 'route', 'place'):
                continue
            lon, lat = f['geometry']['coordinates']
            if not (13.60 < lat < 13.90 and 100.40 < lon < 100.70):
                continue
            name = p.get('name') or ''
            overlap = len(tok(name) & tok(project))
            if overlap == 0:
                continue
            dist = haversine((lat, lon), ANCHOR)
            key = (-overlap, dist)
            if best is None or key < best[0]:
                best = (key, {'status': 'ok', 'lat': lat, 'lng': lon,
                              'osm_name': name, 'dist_to_anchor_m': round(dist)})
        cache[project] = best[1] if best else {'status': 'missing'}
        time.sleep(1.1)
        if i % 10 == 0:
            print(f'  geocode {i}/{len(todo)}')
    return cache


def main():
    os.makedirs(OUT, exist_ok=True)
    li = parse_livinginsider()
    dp = parse_dotproperty()
    print(f'LivingInsider 租房解析 {len(li)} 条（有价 {sum(1 for r in li if r["price_thb"])}）')
    print(f'DotProperty rentals 解析 {len(dp)} 条（有坐标 {sum(1 for r in dp if r["lat"])}）')

    rows = li + dp
    # 价格合理性过滤：太低大概率是录入错误，太高是异常
    bad = [r for r in rows if r['price_thb'] and not (RENT_MIN <= r['price_thb'] <= RENT_MAX)]
    if bad:
        print(f'剔除异常租金 {len(bad)} 条: ' + ', '.join(f'{r["project"][:24]} ฿{r["price_thb"]:,}' for r in bad[:8]))
    rows = [r for r in rows if not (r['price_thb'] and not (RENT_MIN <= r['price_thb'] <= RENT_MAX))]

    # geocode：LI 楼盘没有坐标，复用 sale 管线的缓存（同 slug 楼盘名一致）
    cache_p = json.load(open(os.path.join(DATA, 'projects_geo.json'), encoding='utf-8')) \
        if os.path.exists(os.path.join(DATA, 'projects_geo.json')) else {}
    li_names = sorted({r['project'] for r in rows if r['lat'] is None})
    geocode_projects(li_names, cache_p)
    json.dump(cache_p, open(os.path.join(DATA, 'projects_geo.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)

    for r in rows:
        if r['lat'] is None:
            g = cache_p.get(r['project'], {})
            r['lat'], r['lng'] = g.get('lat'), g.get('lng')
        r['dist_anchor_m'] = round(haversine((r['lat'], r['lng']), ANCHOR)) if r['lat'] else None
        r['in_radius'] = bool(r['dist_anchor_m'] is not None and r['dist_anchor_m'] <= RADIUS)

    # 在售楼盘的步行距离直接继承（同楼盘同坐标，不重复请求 OSRM）
    sale_walk = {}
    try:
        sl = json.load(open(os.path.join(DATA, 'listings.json'), encoding='utf-8'))
        for lr in sl['listings']:
            ne = lr.get('nearest_exit') or lr.get('nearest') or {}
            if lr.get('in_radius') and ne.get('walk_m') and lr['project'] not in sale_walk:
                sale_walk[pkey(lr['project'])] = ne
    except Exception:
        pass

    inside = [r for r in rows if r['in_radius']]
    # 楼盘级聚合
    grp = defaultdict(list)
    for r in inside:
        grp[pkey(r['project'])].append(r)
    projects = {}
    for k, rs in grp.items():
        prices = [r['price_thb'] for r in rs if r['price_thb']]
        sqms = [r['sqm'] for r in rs if r['sqm']]
        ne = sale_walk.get(k) or {}
        projects[k] = {
            'name': rs[0]['project'],
            'n': len(rs),
            'rent_min': min(prices) if prices else None,
            'rent_med': round(statistics.median(prices)) if prices else None,
            'rent_max': max(prices) if prices else None,
            'sqm_med': round(statistics.median(sqms), 1) if sqms else None,
            'lat': next((r['lat'] for r in rs if r['lat']), None),
            'lng': next((r['lng'] for r in rs if r['lng']), None),
            'sources': sorted({r['source'] for r in rs}),
            'walk_m': ne.get('walk_m'), 'walk_min': ne.get('walk_min'),
            'station': ne.get('station'),
        }
    # 没价格的楼盘没意义（无法算回报率），只保留有租金的
    priced = {k: v for k, v in projects.items() if v['rent_med']}
    no_price = len(projects) - len(priced)

    json.dump({'fetched_at': time.strftime('%Y-%m-%d %H:%M:%S'),
               'anchor': {'name': 'Siam Paragon', 'lat': ANCHOR[0], 'lng': ANCHOR[1]},
               'radius_m': RADIUS, 'projects': priced},
              open(os.path.join(DATA, 'rentals.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)

    with open(os.path.join(OUT, 'rentals-2km.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['楼盘', '在租套数', '月租最低(THB)', '月租中位(THB)', '月租最高(THB)',
                    '面积中位(sqm)', '步行到站(m)', 'BTS 站', '来源', '纬度', '经度'])
        for v in sorted(priced.values(), key=lambda x: (x['walk_m'] is None, x['walk_m'] or 9e9, x['name'])):
            w.writerow([v['name'], v['n'], v['rent_min'], v['rent_med'], v['rent_max'],
                        v['sqm_med'], v['walk_m'] or '', v['station'] or '',
                        '+'.join(v['sources']), v['lat'], v['lng']])

    print(f'\n2km 内租房 {len(inside)} 条 -> 楼盘 {len(priced)} 个（另有 {no_price} 个无租金信息的楼盘已忽略）')
    print('在售楼盘中有租金数据的:', sum(1 for k in priced if k in sale_walk))
    # 样例供人工核对（准确性检查）
    sample = sorted(priced.values(), key=lambda x: -x['n'])[:8]
    print('\n样例（按在租套数 Top8）：')
    for v in sample:
        print(f"  {v['name'][:36]:38s} ×{v['n']:<3d} 月租 ฿{v['rent_min']:,}–{v['rent_max']:,} 中位 ฿{v['rent_med']:,}"
              f"  {v['walk_m'] or '-'}m {v['station'] or ''}")
    print('\n输出: data/rentals.json, out/rentals-2km.csv')


if __name__ == '__main__':
    main()
