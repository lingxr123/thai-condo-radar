"""一键增量刷新：抓取 -> 合并 -> 算距离 -> 建图 -> 生成变化报告。

用法：
  python scripts/refresh.py                   # 完整刷新
  python scripts/refresh.py --snapshot-only   # 只给当前数据存基线快照
  python scripts/refresh.py --report          # 只对比最近两份快照

高频运行（每小时/每半小时）设计要点：
  * 快照按「日_时分」命名，同一天可以存很多份，不会互相覆盖
  * 下架判定要「连续 2 次缺失」才算数，单次缺失只记「疑似」
  * 抓取异常（HTTP 非 200 / 卡片数过少 / 某来源条数骤降）时，本轮不累加缺失计数
"""
import json, os, re, subprocess, sys, time, glob

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, 'data')
OUT = os.path.join(HERE, 'out')
SNAP = os.path.join(DATA, 'snapshots')
STATE = os.path.join(DATA, 'seen_state.json')
STATIONS = ['siam', 'chidlom', 'phloen-chit', 'nana', 'asoke', 'phrom-phong',
            'ratchathewi', 'phaya-thai']
# 站点在站内的网址 slug 与我们的内部 slug 不一定一致：
# Phloen Chit 官方拼写是 Phloen，但 LivingInsider 的路径用 ploen-chit，
# 用 phloen-chit 会被重定向到通用落地页（0 张房源卡片）。
URL_SLUG = {'phloen-chit': 'ploen-chit'}
PROXY = os.environ.get('GOOGLE_PROXY', 'http://127.0.0.1:7897')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

MIN_CARDS = 10       # 第 1 页房源卡片少于这个数，视为抓取失败
SOURCE_DROP = 0.6    # 某来源条数跌破上轮的 60%，视为该来源本轮不可信
KEEP_SNAPS = 400     # 快照保留份数
PAGES = 2            # 每站抓取页数：第 2 页用于接住刚滚出第 1 页的老房源，减少误判下架


def run(desc, args):
    print(f'\n=== {desc}')
    t = time.time()
    p = subprocess.run([sys.executable] + args, cwd=HERE, capture_output=True)
    out = p.stdout.decode('utf-8', 'ignore')
    tail = '\n'.join(out.strip().splitlines()[-6:])
    print(tail)
    if p.returncode != 0:
        print('!! 失败:', p.stderr.decode('utf-8', 'ignore')[-400:])
    print(f'   ({time.time() - t:.0f}s)')
    return p.returncode == 0


def curl_protected(url, out, min_size=50000):
    """下载到 .tmp，HTTP 200 且体积像有效列表页才替换目标文件。

    被 403/断连惩罚时不覆盖旧文件——上一轮的好数据保得住，
    解析端永远拿最后一次成功的内容（口径与 fetch_rentals.py 一致）。
    """
    tmp = out + '.tmp'
    p = subprocess.run(['curl', '-s', '-m', '60', '--proxy', PROXY, '-A', UA, '-L',
                        url, '-o', tmp, '-w', '%{http_code} %{size_download}'],
                       capture_output=True)
    parts = p.stdout.decode().strip().split() or ['000', '0']
    code = parts[0]
    size = int(parts[1]) if parts[-1].isdigit() else 0
    good = (code == '200' and os.path.exists(tmp) and os.path.getsize(tmp) > min_size)
    if good:
        os.replace(tmp, out)
    elif os.path.exists(tmp):
        os.remove(tmp)
    return code, size


def fetch_livinginsider():
    """重抓 8 个站的列表页（每站前 PAGES 页）。

    健康判定只看第 1 页（主信号）；第 2 页失败仅警告、不阻断——
    宁可少覆盖一页，也不让翻页偶发故障影响下架判定。
    卡片计数用 listing-card-contain（每张卡恰好 1 次），比旧口径精确。
    """
    print(f'\n=== 抓取 LivingInsider（8 个站 × {PAGES} 页）')
    raw = os.path.join(DATA, 'raw')
    os.makedirs(raw, exist_ok=True)
    stats = {}
    for s in STATIONS:
        base = f'https://www.livinginsider.com/transit/bts-{URL_SLUG.get(s, s)}-condo-buysell'
        cards_total, code, ok = 0, '000', False
        for pg in range(1, PAGES + 1):
            suffix = '' if pg == 1 else f'-p{pg}'
            url = base if pg == 1 else f'{base}?page={pg}'
            dst = os.path.join(raw, f'bts-{s}{suffix}.html')
            code, size = curl_protected(url, dst)
            cards = 0
            try:
                h = open(dst, encoding='utf-8', errors='ignore').read()
                cards = h.count('listing-card-contain')
            except Exception:
                pass
            if pg == 1:
                ok = (code == '200' and cards >= MIN_CARDS)
                if not ok:
                    break          # 第 1 页就失败，第 2 页没有意义
            else:
                if code != '200':
                    print(f'    第{pg}页 {code}，本轮仅用第 1 页')
            cards_total += cards
            time.sleep(1.5)
        stats[s] = {'code': code, 'cards': cards_total, 'ok': ok}
        print(f'  bts-{s:14s} {code} 卡片{cards_total:>3}  {"OK" if ok else "!! 异常"}')
    return stats


def load_current():
    d = json.load(open(os.path.join(DATA, 'listings.json'), encoding='utf-8'))
    rows = {}
    for r in d['listings']:
        if not r.get('in_radius'):
            continue
        ne = r.get('nearest_exit') or r.get('nearest') or {}
        rows[r['id']] = {'project': r['project'], 'price': r.get('price_thb'),
                         'sqm': r.get('sqm'), 'walk_m': ne.get('walk_m'),
                         'station': ne.get('station'), 'source': r.get('source', 'livinginsider'),
                         'url': r.get('url')}
    return rows


def load_state():
    if os.path.exists(STATE):
        try:
            return json.load(open(STATE, encoding='utf-8'))
        except Exception:
            return {}
    return {}


def save_state(st):
    json.dump(st, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def prev_snapshot_rows():
    files = sorted(glob.glob(os.path.join(SNAP, '*.json')))
    if not files:
        return {}
    try:
        return json.load(open(files[-1], encoding='utf-8')).get('rows', {})
    except Exception:
        return {}


def source_health(prev_rows, cur_rows):
    """按来源判断本轮可信度：某来源条数骤降 = 该来源抓崩了，不能拿来判下架。"""
    out = {}
    srcs = {r.get('source') for r in prev_rows.values()} | {r.get('source') for r in cur_rows.values()}
    for s in srcs:
        p = sum(1 for r in prev_rows.values() if r.get('source') == s)
        c = sum(1 for r in cur_rows.values() if r.get('source') == s)
        out[s] = (p == 0) or (c >= p * SOURCE_DROP)
        if not out[s]:
            print(f'  !! 来源 {s} 条数 {p} -> {c}，本轮跳过该来源的下架判定')
    return out


def update_state(rows, health_ok=True, src_ok=None):
    """维护每套房源的连续缺失次数。只有抓取健康时才累加，避免误判下架。"""
    st = load_state()
    now = time.strftime('%Y-%m-%d %H:%M')
    seen = set(rows)
    for k, r in rows.items():
        e = st.get(k) or {'first_seen': now}
        e.update({'project': r['project'], 'price': r.get('price'), 'sqm': r.get('sqm'),
                  'walk_m': r.get('walk_m'), 'station': r.get('station'),
                  'source': r.get('source'), 'url': r.get('url'),
                  'last_seen': now, 'miss': 0})
        if e.get('gone_at'):
            e['gone_at'] = None          # 重新上架
        st[k] = e

    if health_ok:
        for k, e in st.items():
            if k in seen:
                continue
            if src_ok is not None and not src_ok.get(e.get('source'), True):
                continue                  # 该来源本轮不可信，不累加
            e['miss'] = e.get('miss', 0) + 1
            if e['miss'] >= 2 and not e.get('gone_at'):
                e['gone_at'] = now
    else:
        print('  本轮抓取异常，跳过下架判定（缺失计数不累加）')

    save_state(st)
    return st


def prune_snapshots():
    files = sorted(glob.glob(os.path.join(SNAP, '*.json')))
    for f in files[:-KEEP_SNAPS]:
        try:
            os.remove(f)
        except Exception:
            pass


def snapshot(health_ok=True):
    os.makedirs(SNAP, exist_ok=True)
    rows = load_current()
    prev_rows = prev_snapshot_rows()
    src_ok = source_health(prev_rows, rows)
    ts = time.strftime('%Y-%m-%d_%H%M')
    path = os.path.join(SNAP, f'{ts}.json')
    json.dump({'taken_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'rows': rows},
              open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'\n快照已存 {path}（{len(rows)} 条）')
    update_state(rows, health_ok, src_ok)
    prune_snapshots()
    return path


def _line(r):
    return (f"{str(r.get('project'))[:34]:36s} "
            f"{('฿%.2fM' % (r['price'] / 1e6)) if r.get('price') else '     -  '} "
            f"{str(r.get('walk_m')) + 'm':>7s} {r.get('station') or ''} [{r.get('source')}]")


def pkey(name):
    """楼盘名归一化，与 build_map.py 同口径：消大小写/空格/标点差异。"""
    k = re.sub(r'[^a-z0-9]', '', (name or '').lower())
    return k or (name or '')


def group_by_project(keys, lookup):
    """把一组 listing key 按楼盘聚合。返回 [(楼盘key, 楼盘名, 行列表)]，按条数降序。"""
    grp = {}
    for k in keys:
        r = lookup.get(k) or {}
        g = grp.setdefault(pkey(r.get('project')), {'name': r.get('project') or '?', 'rows': []})
        g['rows'].append(r)
    return sorted(grp.items(), key=lambda kv: (-len(kv[1]['rows']), kv[0]))


def _pline(name, rows):
    """楼盘聚合行：名字 ×条数 + 步行/站 + 价格区间（有价的条目里取最低）。"""
    r0 = rows[0]
    loc = f"{r0.get('walk_m') or '-'}m {r0.get('station') or ''}".strip()
    prices = [r.get('price') for r in rows if r.get('price')]
    pr = f" ฿{min(prices) / 1e6:.2f}M起" if prices else ''
    return f"{str(name)[:34]:36s} ×{len(rows):<3d} {loc:>14s}{pr}"


def _proj_counts(rows):
    """快照 rows → {楼盘key: {'name', 'n', 'station', 'walk_m'}}。"""
    cnt = {}
    for r in rows.values():
        g = cnt.setdefault(pkey(r.get('project')), {'name': r.get('project') or '?', 'n': 0,
                                                    'station': r.get('station'), 'walk_m': r.get('walk_m')})
        g['n'] += 1
    return cnt


def report(health_note=''):
    files = sorted(glob.glob(os.path.join(SNAP, '*.json')))
    if len(files) < 2:
        print('快照不足两份，先跑一次 --snapshot-only 建基线')
        return None
    prev = json.load(open(files[-2], encoding='utf-8'))
    cur = json.load(open(files[-1], encoding='utf-8'))
    a, b = prev['rows'], cur['rows']
    new = [k for k in b if k not in a]

    st = load_state()
    # 用「连续缺失次数」判下架，不再用单次对比。
    # miss==2 恰好表示「本轮刚达到确认线」（上轮 1 + 本轮 1）；
    # miss>2 的是历史存量，多为老房源滚出抓取范围，参考价值低。
    confirmed = [k for k, e in st.items() if e.get('miss', 0) >= 2 and k not in b]
    newly_confirmed = [k for k, e in st.items() if e.get('miss', 0) == 2 and k not in b]
    suspected = [k for k, e in st.items() if e.get('miss', 0) == 1 and k not in b]

    cheaper, pricier = [], []
    for k in a:
        if k in b and a[k].get('price') and b[k].get('price'):
            d = b[k]['price'] - a[k]['price']
            if d < 0:
                cheaper.append((d, b[k]))
            elif d > 0:
                pricier.append((d, b[k]))

    # 楼盘级视角：某楼盘在售量突增 = 多个业主同时挂牌（抛售信号，可压价谈）
    pa, pb = _proj_counts(a), _proj_counts(b)
    gainers = sorted(((pb[k]['n'] - pa[k]['n'], pb[k]) for k in pb
                      if k in pa and pb[k]['n'] > pa[k]['n']),
                     key=lambda x: x[0], reverse=True)
    shrinkers = sorted(((pa[k]['n'] - pb[k]['n'], pa[k]) for k in pa
                        if k in pb and pb[k]['n'] < pa[k]['n']),
                       key=lambda x: x[0], reverse=True)
    new_projects = [k for k in pb if k not in pa]
    gone_projects = [k for k in pa if k not in pb]

    t_cur, t_prev = os.path.basename(files[-1])[:-5], os.path.basename(files[-2])[:-5]
    md = [f'# 房源变化报告 {t_cur}',
          f'\n对比基准：{t_prev}　当前：{t_cur}',
          f'\n- 在售总量：{len(a)} → {len(b)}（{len(b) - len(a):+d}）　楼盘数：{len(pa)} → {len(pb)}',
          f'- 新上架：**{len(new)}** 条 / {len(new_projects)} 个全新楼盘',
          f'- 本轮新确认下架：**{len(newly_confirmed)}** 条（连续 2 轮未出现）',
          f'- 存量疑似下架：{len(confirmed)} 条（含历史滚出抓取范围的，仅供参考）',
          f'- 本轮消失：**{len(suspected)}** 条（本轮未见，下轮复核）',
          f'- 降价：**{len(cheaper)}** 条　涨价：{len(pricier)} 条',
          '',
          '> 口径说明：站点列表按「最新发布」排序，每站抓前 2 页；老房源滚出前 2 页',
          '> 仍会自然消失，**未出现在列表里不等于已下架**。',
          '> 「疑似下架」= 连续两轮都未出现，可理解为「很可能已成交/撤牌」，',
          '> 值得优先打电话核实，但不作为最终结论。']
    if health_note:
        md.append(f'\n> ⚠️ {health_note}')

    md += ['\n## 楼盘在售量变化（放量 = 多业主同时挂牌，可压价谈）']
    md += [f"- {d:+d}　{r['name']} → ×{r['n']}　{r.get('walk_m') or '-'}m {r.get('station') or ''}"
           for d, r in gainers[:15]] or ['- （无）']
    if shrinkers:
        md += ['\n### 缩量 Top']
        md += [f"- {-d:+d}　{r['name']} → ×{r['n']}　{r.get('walk_m') or '-'}m {r.get('station') or ''}"
               for d, r in shrinkers[:10]]

    md += ['\n## 新上架（按楼盘）']
    md += ['- ' + _pline(g['name'], g['rows']) for _, g in
           group_by_project(new, b)[:40]] or ['- （无）']
    md += ['\n## 降价']
    md += [f"- {(d / 1000):+.0f}k  {_line(r)}" for d, r in sorted(cheaper, key=lambda x: x[0])[:20]] or ['- （无）']
    md += ['\n## 本轮新确认下架（按楼盘，连续 2 轮未出现）']
    md += ['- ' + _pline(g['name'], g['rows']) for _, g in
           group_by_project(newly_confirmed, st)[:30]] or ['- （无）']
    md += ['\n## 本轮消失（待复核）']
    md += ['- ' + _pline(g['name'], g['rows']) for _, g in
           group_by_project(suspected, st)[:20]] or ['- （无）']

    text = '\n'.join(md)
    path = os.path.join(OUT, 'changes-latest.md')
    open(path, 'w', encoding='utf-8').write(text)
    print(text[:1800])
    print(f'\n报告：{path}')
    return path


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ''
    if arg == '--report':
        report(); return
    if arg == '--snapshot-only':
        snapshot(); return

    stats = fetch_livinginsider()
    bad = [s for s, v in stats.items() if not v['ok']]
    health_ok = not bad
    health_note = ''
    if bad:
        health_note = (f'本轮抓取异常：{", ".join(bad)} 未取到有效列表页，'
                       f'本轮不判定下架，相关房源的缺失计数已冻结。')

    ok = True
    ok &= run('解析 LivingInsider 房源', ['scripts/pipeline.py'])
    ok &= run('算到真实出入口的步行距离', ['scripts/walk_to_exits.py'])
    ok &= run('抓取 DotProperty', ['scripts/fetch_dotproperty.py'])
    ok &= run('合并多平台房源', ['scripts/merge_dotproperty.py'])
    ok &= run('增补面积/图片/时效字段', ['scripts/enrich.py'])
    # 租房数据（失败不阻断主流程：地图上只是少显示租金/回报率）
    run('抓取租房数据源', ['scripts/fetch_rentals.py'])
    run('解析合并租房数据', ['scripts/build_rentals.py'])
    # 离线瓦片只补缺，已存在的会跳过；失败不阻断主流程（页面会自动回退在线底图）
    run('补齐离线地图瓦片', ['scripts/fetch_tiles.py'])
    ok &= run('生成地图与清单', ['scripts/build_map.py'])
    if ok:
        snapshot(health_ok)
        report(health_note)
    else:
        print('\n有步骤失败，未写快照')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
