"""用真实出入口重算步行距离（OSRM 步行路网）。
对每套房源：取最近 2 个站的全部出入口，按直线挑最近 3 个，逐个算路网步行距离，取最小。
输出 data/exits_walk.json + 更新 data/listings.json 的 nearest_exit 字段。
"""
import json, os, time, math, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) research/1.0'}

MAX_EXITS_PER_LISTING = 3
CAND_STATIONS = 2


def haversine(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def http_json(url, timeout=45):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'ignore'))


def route(a, b, cache, key):
    if key in cache:
        return cache[key]
    url = (f'https://routing.openstreetmap.de/routed-foot/route/v1/foot/'
           f'{a[1]},{a[0]};{b[1]},{b[0]}?overview=full&geometries=geojson')
    for attempt in range(3):
        try:
            d = http_json(url)
            r = d['routes'][0]
            cache[key] = {'walk_m': round(r['distance']), 'walk_s': round(r['duration']),
                          'coords': [[round(c[1], 6), round(c[0], 6)] for c in r['geometry']['coordinates']]}
            time.sleep(0.35)
            return cache[key]
        except Exception as e:
            if attempt == 2:
                cache[key] = {'walk_m': None, 'err': str(e)[:60]}
            time.sleep(2)
    return cache[key]


def main():
    d = json.load(open(os.path.join(DATA, 'listings.json'), encoding='utf-8'))
    rows = d['listings']
    se = json.load(open(os.path.join(DATA, 'stations_exits.json'), encoding='utf-8'))

    # 站点 -> 终点集合（出入口；无出入口的站退化为站心）
    dests = {}
    for slug, v in se.items():
        ex = v['exits']
        if ex:
            dests[slug] = [{'ref': e['ref'] or '', 'lat': e['lat'], 'lng': e['lng'],
                            'kind': 'exit', 'name': v['en']} for e in ex]
        else:
            dests[slug] = [{'ref': '站心', 'lat': v['center'][0], 'lng': v['center'][1],
                            'kind': 'center', 'name': v['en']}]

    cache_path = os.path.join(DATA, 'exits_walk_cache.json')
    cache = json.load(open(cache_path, encoding='utf-8')) if os.path.exists(cache_path) else {}

    inside = [r for r in rows if r.get('in_radius') and r.get('lat')]
    print(f'待算房源 {len(inside)} 套；出口池 ' + ', '.join(f'{k}:{len(v)}' for k, v in dests.items()))

    n_req = 0
    for i, r in enumerate(inside, 1):
        p = (r['lat'], r['lng'])
        cands = []
        for slug, ds in dests.items():
            dmin = min(haversine(p, (x['lat'], x['lng'])) for x in ds)
            cands.append((dmin, slug, ds))
        cands.sort(key=lambda x: x[0])
        pool = []
        for dmin, slug, ds in cands[:CAND_STATIONS]:
            for x in ds:
                pool.append((haversine(p, (x['lat'], x['lng'])), slug, x))
        pool.sort(key=lambda t: t[0])

        best = None
        for straight, slug, x in pool[:MAX_EXITS_PER_LISTING]:
            key = f"{r['project']}|{slug}|{x['kind']}|{x['ref']}|{x['lat']:.5f},{x['lng']:.5f}"
            w = route(p, (x['lat'], x['lng']), cache, key)
            n_req += 1
            if w.get('walk_m') is None:
                continue
            item = {'station': x['name'], 'station_slug': slug,
                    'exit': x['ref'], 'exit_kind': x['kind'],
                    'exit_lat': x['lat'], 'exit_lng': x['lng'],
                    'line': 'BTS Sukhumvit (绿线)',
                    'walk_m': w['walk_m'], 'walk_min': round(w['walk_s'] / 60, 1),
                    'straight_m': round(straight), 'coords': w['coords'],
                    'provider': 'OSRM foot (openstreetmap.de)'}
            item['detour'] = round(item['walk_m'] / max(item['straight_m'], 1), 2)
            if best is None or item['walk_m'] < best['walk_m']:
                best = item
        r['nearest_exit'] = best
        old = (r.get('nearest') or {}).get('walk_m')
        new = best['walk_m'] if best else None
        delta = '' if (old is None or new is None) else f'{new - old:+d}m'
        print(f'  [{i}/{len(inside)}] {r["project"][:34]:36s} 站心 {str(old):>6s} -> 出口 {str(new):>6s} '
              f'{delta:>7s}  {best["station"] if best else "NA"} {best["exit"] if best else ""}')

    json.dump(cache, open(cache_path, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump(d, open(os.path.join(DATA, 'listings.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print(f'\n路网请求 {n_req} 次，缓存 {len(cache)} 条')
    ok = [r for r in inside if r.get('nearest_exit')]
    if ok:
        ds = [r['nearest_exit']['walk_m'] - r['nearest']['walk_m'] for r in ok if r.get('nearest')]
        ds.sort()
        print(f'有结果 {len(ok)} 套；相对站心：中位变化 {ds[len(ds)//2]:+d}m，'
              f'最大变远 {ds[-1]:+d}m，最大变近 {ds[0]:+d}m')


if __name__ == '__main__':
    main()
