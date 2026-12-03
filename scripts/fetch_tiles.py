#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
下载指定中心点、指定半径范围内的地图瓦片到本地，供地图页离线使用。

为什么要离线：tile.openstreetmap.org 在国内直连超时，Carto 已强制要求 API key
（返回 "API KEY REQUIRED" 灰图）。离线瓦片不依赖 key、不依赖代理、发送给别人也不会白屏。

用法：
  python scripts/fetch_tiles.py                 # 默认中心=百丽宫，半径 2500m，z13-16
  python scripts/fetch_tiles.py --radius 5500 --zmin 12 --zmax 16
"""
import argparse
import math
import os
import subprocess
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, 'out', 'tiles')
PROXY = 'http://127.0.0.1:7897'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')

# 直连可用的瓦片源（不走代理）。OSM 官方瓦片国内直连超时，故用 fr/hot。
SOURCES = [
    'https://a.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png',
    'https://b.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png',
]

CENTER = (13.74660, 100.53470)  # Siam Paragon / 百丽宫


def deg2num(lat, lng, z):
    n = 2.0 ** z
    x = (lng + 180.0) / 360.0 * n
    lat_r = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * n
    return x, y


def tile_bbox(lat, lng, radius_m, z):
    """返回该 zoom 下覆盖半径圆所需的 (xmin, xmax, ymin, ymax) 瓦片编号。"""
    dlat = radius_m / 111320.0
    dlng = radius_m / (111320.0 * math.cos(math.radians(lat)))
    x1, y1 = deg2num(lat + dlat, lng - dlng, z)  # 北西
    x2, y2 = deg2num(lat - dlat, lng + dlng, z)  # 南东
    return (int(math.floor(x1)), int(math.floor(x2)),
            int(math.floor(y1)), int(math.floor(y2)))


def fetch(url, path, use_proxy):
    cmd = ['curl', '-s', '-m', '40', '-A', UA]
    if use_proxy:
        cmd += ['--proxy', PROXY]
    cmd += ['-o', path, '-w', '%{http_code}']
    cmd.append(url)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=60)
        code = p.stdout.decode('utf-8', 'ignore').strip()
        return code
    except Exception:
        return '000'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--lat', type=float, default=CENTER[0])
    ap.add_argument('--lng', type=float, default=CENTER[1])
    ap.add_argument('--radius', type=float, default=2500)
    ap.add_argument('--zmin', type=int, default=13)
    ap.add_argument('--zmax', type=int, default=16)
    ap.add_argument('--proxy', action='store_true', help='走本机代理下载（默认直连）')
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    total = ok = skip = fail = 0
    t0 = time.time()

    for z in range(args.zmin, args.zmax + 1):
        xmin, xmax, ymin, ymax = tile_bbox(args.lat, args.lng, args.radius, z)
        nz = (xmax - xmin + 1) * (ymax - ymin + 1)
        print(f'z{z}: x {xmin}..{xmax}  y {ymin}..{ymax}  -> {nz} 张')
        for x in range(xmin, xmax + 1):
            d = os.path.join(OUT, str(z), str(x))
            os.makedirs(d, exist_ok=True)
            for y in range(ymin, ymax + 1):
                total += 1
                f = os.path.join(d, f'{y}.png')
                if os.path.exists(f) and os.path.getsize(f) > 1200:
                    skip += 1
                    continue
                got = False
                for tpl in SOURCES:
                    url = tpl.format(z=z, x=x, y=y)
                    code = fetch(url, f, args.proxy)
                    if code == '200' and os.path.exists(f) and os.path.getsize(f) > 1200:
                        ok += 1
                        got = True
                        break
                    time.sleep(0.2)
                if not got:
                    fail += 1
                    if os.path.exists(f):
                        os.remove(f)
                time.sleep(0.12)
        print(f'  z{z} 完成，累计 ok={ok} skip={skip} fail={fail}')

    size = sum(os.path.getsize(os.path.join(r, f))
               for r, _, fs in os.walk(OUT) for f in fs)
    print(f'\n总计 {total} 张：新下载 {ok}，已存在 {skip}，失败 {fail}')
    print(f'体积 {size / 1048576:.1f} MB，耗时 {time.time() - t0:.0f}s')
    print(f'目录 {OUT}')


if __name__ == '__main__':
    main()
