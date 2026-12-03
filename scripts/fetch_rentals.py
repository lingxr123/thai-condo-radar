"""抓取租房数据源（两个，都只抓公开列表页）：
  1. LivingInsider 租房频道：bts-{station}-condo-rent，8 站 × 2 页
  2. DotProperty rentals：condos-for-rent/bangkok/{district}，5 区翻页

只下载原始 HTML 存 data/raw/、data/raw2/，解析在 build_rentals.py。
"""
import json, os, subprocess, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
RAW = os.path.join(DATA, 'raw')
RAW2 = os.path.join(DATA, 'raw2')
PROXY = os.environ.get('GOOGLE_PROXY', 'http://127.0.0.1:7897')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

STATIONS = ['siam', 'chidlom', 'phloen-chit', 'nana', 'asoke', 'phrom-phong',
            'ratchathewi', 'phaya-thai']
URL_SLUG = {'phloen-chit': 'ploen-chit'}   # LivingInsider 用 ploen 拼写，phloen 会被重定向到落地页
DISTRICTS = ['pathum-wan', 'ratchathewi', 'watthana', 'khlong-toei', 'bang-rak']
DP_PAGES = 10
MIN_CARDS = 10


def fetch(url, out):
    """下载到 .tmp，确认 HTTP 200 且体积像有效列表页后才替换目标文件。

    被 403/断连惩罚时不覆盖旧文件——上一轮的好数据保得住，解析端
    永远拿最后一次成功的内容（build_rentals.py 依赖这一点）。
    有效列表页 DP 约 1.1MB、LI 约 2.3MB，50KB 以下的响应必是错误页。
    """
    tmp = out + '.tmp'
    p = subprocess.run(['curl', '-s', '-m', '60', '--proxy', PROXY, '-A', UA, '-L',
                        url, '-o', tmp, '-w', '%{http_code} %{size_download}'],
                       capture_output=True)
    parts = p.stdout.decode().strip().split() or ['000', '0']
    code = parts[0]
    size = int(parts[1]) if parts[-1].isdigit() else 0
    good = (code == '200' and os.path.exists(tmp) and os.path.getsize(tmp) > 50000)
    if good:
        os.replace(tmp, out)
    elif os.path.exists(tmp):
        os.remove(tmp)
    time.sleep(1.5)
    return code, size


def fetch_livinginsider():
    print('=== LivingInsider 租房（8 站 × 2 页）')
    os.makedirs(RAW, exist_ok=True)
    ok = True
    for s in STATIONS:
        base = f'https://www.livinginsider.com/transit/bts-{URL_SLUG.get(s, s)}-condo-rent'
        cards_total = 0
        station_ok = False
        for pg in range(1, 3):
            suffix = '' if pg == 1 else '-p2'
            url = base if pg == 1 else f'{base}?page=2'
            out = os.path.join(RAW, f'rent-bts-{s}{suffix}.html')
            code, size = fetch(url, out)
            cards = 0
            try:
                h = open(out, encoding='utf-8', errors='ignore').read()
                cards = h.count('listing-card-contain')
            except Exception:
                pass
            if pg == 1:
                station_ok = (code == '200' and cards >= MIN_CARDS)
                if not station_ok:
                    ok = False
                    print(f'  rent-{s:14s} {code} 卡片{cards:>3}  !! 异常')
                    break
            cards_total += cards
        if station_ok:
            print(f'  rent-{s:14s} 200 卡片{cards_total:>3}  OK')
    return ok


def fetch_dotproperty():
    print('=== DotProperty rentals（5 区翻页）')
    os.makedirs(RAW2, exist_ok=True)
    total = 0
    for d in DISTRICTS:
        district_cards = 0
        for pg in range(1, DP_PAGES + 1):
            url = f'https://www.dotproperty.co.th/en/condos-for-rent/bangkok/{d}' + (f'?page={pg}' if pg > 1 else '')
            out = os.path.join(RAW2, f'rent-dp-{d}-p{pg}.html')
            code, size = fetch(url, out)
            if code != '200':
                if pg == 1:
                    print(f'  {d:12s} p1 {code}（可能被限频，保留上一轮文件）')
                break
            h = open(out, encoding='utf-8', errors='ignore').read()
            import re
            n = 0
            for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', h, re.S):
                if '"ItemList"' in m.group(1) or "'ItemList'" in m.group(1):
                    n += m.group(1).count('"url"')
            if n == 0:
                if pg == 1:
                    print(f'  {d:12s} p1 {code} 0 条')
                break
            district_cards += n
        print(f'  {d:12s} 共 {district_cards:3d} 条')
        total += district_cards
    return total


def main():
    li_ok = fetch_livinginsider()
    dp_total = fetch_dotproperty()
    print(f'\nDotProperty rentals 合计 {dp_total} 条（粗计，解析后为准）')
    if not li_ok:
        print('!! LivingInsider 租房有站点异常，解析阶段会只用健康的站')
        return 1
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(main())
