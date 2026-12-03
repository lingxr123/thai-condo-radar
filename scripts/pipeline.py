"""TASK-003 试点：百丽宫 2km + 绿线 + 只公寓 + 真实步行距离
数据源: livinginsider.com 按 BTS 站点筛选页
地理编码: photon.komoot.io (OSM)
步行路由: routing.openstreetmap.de routed-foot (OSRM, 真实路网)
"""
import re, json, os, time, math, glob, urllib.request, urllib.parse

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36'}
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')

ANCHOR = {'name': 'Siam Paragon 百丽宫', 'lat': 13.74660, 'lng': 100.53470}
RADIUS_M = 2000

STATIONS = [
    {'slug': 'siam',         'en': 'Siam',         'th': 'สยาม',      'lat': 13.74556, 'lng': 100.53417},
    {'slug': 'chidlom',      'en': 'Chit Lom',     'th': 'ชิดลม',     'lat': 13.74417, 'lng': 100.54306},
    {'slug': 'phloen-chit',  'en': 'Phloen Chit',  'th': 'เพลินจิต',  'lat': 13.74333, 'lng': 100.54889},
    {'slug': 'nana',         'en': 'Nana',         'th': 'นานา',      'lat': 13.74056, 'lng': 100.55528},
    {'slug': 'asoke',        'en': 'Asok',         'th': 'อโศก',      'lat': 13.73722, 'lng': 100.56000},
    {'slug': 'phrom-phong',  'en': 'Phrom Phong',  'th': 'พร้อมพงษ์', 'lat': 13.73056, 'lng': 100.56944},
    {'slug': 'ratchathewi',  'en': 'Ratchathewi',  'th': 'ราชเทวี',   'lat': 13.75194, 'lng': 100.53194},
    {'slug': 'phaya-thai',   'en': 'Phaya Thai',   'th': 'พญาไท',     'lat': 13.75667, 'lng': 100.53361},
]


def haversine(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def http_json(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'ignore'))


def pretty(slug):
    s = urllib.parse.unquote(slug.replace('-', ' '))
    s = re.sub(r'^(?:(?:rent|sale|for|condo)\s+)+', '', s.strip(), flags=re.I)
    s = re.sub(r'\s+', ' ', s).strip()
    small = {'and', 'at', 'by', 'the', 'of', 'on', 'in'}
    return ' '.join(w.capitalize() if (i == 0 or w not in small) else w for i, w in enumerate(s.split()))


def parse_listings():
    rows = []
    seen_all = set()
    for f in sorted(glob.glob(os.path.join(DATA, 'raw', 'bts-*.html'))):
        # 第 2 页文件名带 -p2 后缀（refresh.py 抓前 2 页），归一回同一个站
        station = re.sub(r'-p\d+$', '', os.path.basename(f)[4:-5])
        raw = open(f, 'rb').read().decode('utf-8', 'ignore')
        if len(raw) < 200000:
            continue
        cards = re.findall(
            r'aria-label="([^"]{10,400})"\s+href="(/detail/(?:condo-for-sale|condo-for-sale-rent)-([a-z0-9\-]+?)-(studio|\d+bedroom)-(\d+))"',
            raw)
        for label, url, slug, beds, lid in cards:
            if lid in seen_all:
                continue
            seen_all.add(lid)
            pl = label.replace('&quot;', '"')
            price = None
            m = re.search(r'([\d,]+(?:\.\d+)?)\s*(?:MB|ล้าน)', pl)
            if m:
                price = int(float(m.group(1).replace(',', '')) * 1_000_000)
            else:
                m = re.search(r'([\d,]{7,})\s*(?:บาท|THB)', pl)
                if m:
                    price = int(m.group(1).replace(',', ''))
            sqm = None
            m = re.search(r'([\d.]+)\s*(?:ตร\.ม|SQM|sqm|ตรม)', pl)
            if m:
                sqm = float(m.group(1))
            rows.append({
                'id': lid, 'url': 'https://www.livinginsider.com' + url,
                'project_slug': slug, 'project': pretty(slug),
                'beds': beds, 'sqm': sqm, 'price_thb': price,
                'source_station': station, 'label': label[:180],
            })
    return rows


STOP = {'condo', 'the', 'at', 'by', 'and', 'of', 'in', 'on', 'for', 'sale', 'residence',
        'residences', 'tower', 'building', 'bangkok'}


def tok(s):
    return {w for w in re.findall(r'[a-z0-9]+', (s or '').lower()) if w not in STOP and len(w) > 1}


def geocode(project, cache):
    if project in cache:
        return cache[project]
    q = urllib.parse.urlencode({'q': project, 'limit': '10',
                                'lat': str(ANCHOR['lat']), 'lon': str(ANCHOR['lng'])})
    try:
        d = http_json('https://photon.komoot.io/api/?' + q)
    except Exception as e:
        cache[project] = {'status': 'error', 'err': str(e)[:60]}
        return cache[project]
    if not d.get('features'):
        q2 = urllib.parse.urlencode({'q': project + ' Condominium', 'limit': '10',
                                     'lat': str(ANCHOR['lat']), 'lon': str(ANCHOR['lng'])})
        try:
            d = http_json('https://photon.komoot.io/api/?' + q2)
        except Exception:
            pass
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
        dist = haversine((lat, lon), (ANCHOR['lat'], ANCHOR['lng']))
        key = (-overlap, dist)
        if best is None or key < best[0]:
            best = (key, {'status': 'ok', 'lat': lat, 'lng': lon, 'osm_name': name,
                          'osm_type': f'{p.get("osm_key")}:{p.get("osm_value")}',
                          'overlap': overlap, 'dist_to_anchor_m': round(dist)})
    cache[project] = best[1] if best else {'status': 'missing'}
    time.sleep(1.1)
    return cache[project]


def walk_route(a, b, cache, key):
    if key in cache:
        return cache[key]
    url = (f'https://routing.openstreetmap.de/routed-foot/route/v1/foot/'
           f'{a[1]},{a[0]};{b[1]},{b[0]}?overview=full&geometries=geojson')
    try:
        d = http_json(url, timeout=40)
        r = d['routes'][0]
        cache[key] = {'walk_m': round(r['distance']), 'walk_s': round(r['duration']),
                      'coords': [[round(c[1], 6), round(c[0], 6)] for c in r['geometry']['coordinates']]}
    except Exception as e:
        cache[key] = {'walk_m': None, 'err': str(e)[:60]}
    time.sleep(0.4)
    return cache[key]


def main():
    cache_p = load(os.path.join(DATA, 'projects_geo.json'))
    cache_w = load(os.path.join(DATA, 'walk_cache.json'))
    rows = parse_listings()
    print('listings parsed:', len(rows))

    projs = sorted({r['project'] for r in rows})
    print('unique projects:', len(projs))

    for i, p in enumerate(projs, 1):
        g = geocode(p, cache_p)
        print(f'  [{i}/{len(projs)}] {p[:38]:40s} {g.get("status"):8s} {g.get("dist_to_anchor_m", "")}')
    save(os.path.join(DATA, 'projects_geo.json'), cache_p)

    for r in rows:
        g = cache_p.get(r['project'], {})
        r['lat'], r['lng'] = g.get('lat'), g.get('lng')
        r['coord_status'] = g.get('status')
        r['osm_type'] = g.get('osm_type')
        if r['lat'] is None:
            r['dist_anchor_m'] = None
            r['in_radius'] = False
            continue
        r['dist_anchor_m'] = round(haversine((r['lat'], r['lng']), (ANCHOR['lat'], ANCHOR['lng'])))
        r['in_radius'] = r['dist_anchor_m'] <= RADIUS_M

    inside = [r for r in rows if r['in_radius']]
    okc = [r for r in rows if r['coord_status'] == 'ok']
    print(f'== 房源 {len(rows)} | 项目 {len(projs)} | 坐标成功 {len(okc)} | 2km 内 {len(inside)}')
    print('inside 2km:', len(inside))

    for i, r in enumerate(inside, 1):
        cands = sorted(STATIONS, key=lambda s: haversine((r['lat'], r['lng']), (s['lat'], s['lng'])))[:2]
        best = None
        for s in cands:
            key = f'{r["project"]}|{s["slug"]}'
            w = walk_route((r['lat'], r['lng']), (s['lat'], s['lng']), cache_w, key)
            if w.get('walk_m') is None:
                continue
            item = {'station': s['en'], 'station_slug': s['slug'], 'line': 'BTS Sukhumvit (绿线)',
                    'walk_m': w['walk_m'], 'walk_min': round(w['walk_s'] / 60, 1),
                    'straight_m': round(haversine((r['lat'], r['lng']), (s['lat'], s['lng']))),
                    'coords': w['coords']}
            item['detour'] = round(item['walk_m'] / max(item['straight_m'], 1), 2)
            if best is None or item['walk_m'] < best['walk_m']:
                best = item
        r['nearest'] = best
        print(f'  [{i}/{len(inside)}] {r["project"][:34]:36s} {r["source_station"]:12s} '
              f'{(str(best["walk_m"]) + "m") if best else "NA":>7s} -> {best["station"] if best else "NA"}')
    save(os.path.join(DATA, 'walk_cache.json'), cache_w)
    save(os.path.join(DATA, 'listings.json'), {'anchor': ANCHOR, 'radius_m': RADIUS_M,
                                               'stations': STATIONS, 'listings': rows})


def load(p):
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}


def save(p, obj):
    json.dump(obj, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
