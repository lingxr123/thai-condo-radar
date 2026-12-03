"""把 dotproperty 抓到的房源并入主表，并算到真实出入口的步行距离。
按坐标去重（同一栋楼只算一次路线），复用 exits_walk_cache.json。
并入后还会用 DP 坐标池救助 LivingInsider 里 geocode 失败的房源
（同楼盘按归一化名字匹配，救回因定位缺失被丢掉的核心盘房源）。
"""
import json, os, math, re, urllib.request, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) research/1.0'}
MAX_EXITS = 2
ANCHOR = (13.74660, 100.53470)
RADIUS = 2000


def pkey(s):
    k = re.sub(r'[^a-z0-9]', '', (s or '').lower())
    return k or (s or '')


def hav(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def route(a, b, cache, key):
    if key in cache:
        return cache[key]
    url = (f'https://routing.openstreetmap.de/routed-foot/route/v1/foot/'
           f'{a[1]},{a[0]};{b[1]},{b[0]}?overview=full&geometries=geojson')
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45) as r:
                d = json.loads(r.read().decode())
            rt = d['routes'][0]
            cache[key] = {'walk_m': round(rt['distance']), 'walk_s': round(rt['duration']),
                          'coords': [[round(c[1], 6), round(c[0], 6)] for c in rt['geometry']['coordinates']]}
            time.sleep(0.3)
            return cache[key]
        except Exception as e:
            if attempt == 2:
                cache[key] = {'walk_m': None, 'err': str(e)[:60]}
            time.sleep(2)
    return cache[key]


def nearest_exit(lat, lng, dests, cache):
    p = (lat, lng)
    cands = []
    for slug, ds in dests.items():
        dmin = min(hav(p, (x['lat'], x['lng'])) for x in ds)
        cands.append((dmin, slug))
    cands.sort()
    pool = []
    for _, slug in cands[:2]:
        for x in dests[slug]:
            pool.append((hav(p, (x['lat'], x['lng'])), slug, x))
    pool.sort(key=lambda t: t[0])
    best = None
    for straight, slug, x in pool[:MAX_EXITS]:
        key = f'{lat:.5f},{lng:.5f}|{slug}|{x["ref"]}|{x["lat"]:.5f},{x["lng"]:.5f}'
        w = route(p, (x['lat'], x['lng']), cache, key)
        if w.get('walk_m') is None:
            continue
        it = {'station': x['name'], 'station_slug': slug, 'exit': x['ref'],
              'exit_kind': x['kind'], 'exit_lat': x['lat'], 'exit_lng': x['lng'],
              'walk_m': w['walk_m'], 'walk_min': round(w['walk_s'] / 60, 1),
              'straight_m': round(straight), 'coords': w['coords'],
              'provider': 'OSRM foot (openstreetmap.de)'}
        it['detour'] = round(it['walk_m'] / max(it['straight_m'], 1), 2)
        if best is None or it['walk_m'] < best['walk_m']:
            best = it
    return best


def main():
    base = json.load(open(os.path.join(DATA, 'listings.json'), encoding='utf-8'))
    dp = json.load(open(os.path.join(DATA, 'dotproperty_listings.json'), encoding='utf-8'))
    se = json.load(open(os.path.join(DATA, 'stations_exits.json'), encoding='utf-8'))

    dests = {}
    for slug, v in se.items():
        if v['exits']:
            dests[slug] = [{'ref': e['ref'] or '', 'lat': e['lat'], 'lng': e['lng'],
                            'kind': 'exit', 'name': v['en']} for e in v['exits']]
        else:
            dests[slug] = [{'ref': '站心', 'lat': v['center'][0], 'lng': v['center'][1],
                            'kind': 'center', 'name': v['en']}]

    for r in base['listings']:
        r.setdefault('source', 'livinginsider')

    # 已有坐标点 -> 直接复用
    known = {}
    for r in base['listings']:
        if r.get('nearest_exit') and r.get('lat'):
            known[(round(r['lat'], 5), round(r['lng'], 5))] = r['nearest_exit']

    cache_p = os.path.join(DATA, 'exits_walk_cache.json')
    cache = json.load(open(cache_p, encoding='utf-8')) if os.path.exists(cache_p) else {}

    # 已存在的 livinginsider 记录指纹，避免重复
    fp = {(r['project'], r.get('price_thb'), r.get('sqm')) for r in base['listings']}

    added, dup, nroute = 0, 0, 0
    newrows = []
    for it in dp['inside']:
        beds = it.get('beds')
        beds_s = 'studio' if beds in (0, None) and not it.get('beds') else (
            'studio' if beds == 0 else f'{beds}bedroom')
        row = {
            'id': 'dp-' + it['id'], 'source': 'dotproperty', 'url': it['url'],
            'project_slug': '', 'project': it['project'],
            'beds': beds_s, 'sqm': it.get('sqm'), 'price_thb': it.get('price_thb'),
            'source_station': it.get('district', ''), 'label': it.get('title', '')[:180],
            'lat': it['lat'], 'lng': it['lng'], 'coord_status': 'ok',
            'osm_type': 'dotproperty_jsonld',
            'dist_anchor_m': it.get('dist_anchor_m'),
            'in_radius': True, 'posted': it.get('posted'),
        }
        k = (row['project'], row['price_thb'], row['sqm'])
        if k in fp:
            dup += 1
            continue
        fp.add(k)
        ck = (round(row['lat'], 5), round(row['lng'], 5))
        if ck in known:
            row['nearest_exit'] = known[ck]
        else:
            row['nearest_exit'] = nearest_exit(row['lat'], row['lng'], dests, cache)
            nroute += 1
            known[ck] = row['nearest_exit']
            if nroute % 20 == 0:
                print(f'  路线 {nroute} 个坐标点 …')
        newrows.append(row)
        added += 1

    base['listings'].extend(newrows)

    # --- 坐标救助：LI 里 geocode 失败的房源，按楼盘名在 DP 坐标池反查 ---
    dp_pool = {}
    for it in dp['inside']:
        dp_pool.setdefault(pkey(it['project']), (it['lat'], it['lng']))
    rescued, rescued_in = 0, 0
    for r in base['listings']:
        if r.get('source') == 'livinginsider' and not r.get('lat'):
            hit = dp_pool.get(pkey(r['project']))
            if not hit:
                continue
            la, lo = hit
            r['lat'], r['lng'] = la, lo
            r['coord_status'] = 'ok'
            r['osm_type'] = 'dp_pool_rescue'
            r['dist_anchor_m'] = round(hav((la, lo), ANCHOR))
            r['in_radius'] = r['dist_anchor_m'] <= RADIUS
            ck = (round(la, 5), round(lo, 5))
            if ck in known:
                r['nearest_exit'] = known[ck]
            else:
                r['nearest_exit'] = nearest_exit(la, lo, dests, cache)
                known[ck] = r['nearest_exit']
            rescued += 1
            if r['in_radius']:
                rescued_in += 1
    if rescued:
        print(f'坐标救助：{rescued} 条 LI 房源从 DP 坐标池补回定位（2km 内 {rescued_in} 条）')
        rescued_projects = {r['project'] for r in base['listings']
                            if r.get('osm_type') == 'dp_pool_rescue'}
        print('  救回楼盘:', ', '.join(sorted(rescued_projects)[:10]))

    json.dump(cache, open(cache_p, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump(base, open(os.path.join(DATA, 'listings.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)

    tot = base['listings']
    print(f'\n新增 {added} 条（跳过重复 {dup}），路线计算 {nroute} 个坐标点')
    print(f'总计 {len(tot)} 条，2km 内 {sum(1 for r in tot if r.get("in_radius"))} 条，'
          f'项目 {len({r["project"] for r in tot})} 个')
    for src in ('livinginsider', 'dotproperty'):
        s = [r for r in tot if r.get('source') == src and r.get('in_radius')]
        print(f'  {src:14s} {len(s):4d} 条 / {len({r["project"] for r in s})} 项目')


if __name__ == '__main__':
    main()
