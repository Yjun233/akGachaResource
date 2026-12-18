# -*- coding: utf-8 -*-
"""跨服开池滞后趋势工具（按活动名对齐，所有非常驻卡池拉通）。

口径（2026-11-17 用户定）：
  - 一行 = 一个活动（banners 的 scName），不按干员、不分星级、不分池型；
  - 池型范围 = 所有非常驻池（single / joint / stdfes / clafes / limspr / limcel /
    limsum / mainfes / five），排除 double 与 classic；
  - 滞后 = 本服 startDate − 国服 startDate（同活动名）；
  - 日期取每个活动在该服的**最早** startDate（复刻按 scName 自带区分，如「永不落幕·复刻」）。

用法：
  python tools/cross_server_lag.py            # 全表 + 分时期 + 回归
  python tools/cross_server_lag.py --recent=12 # 只看最近 N 个活动
  python tools/cross_server_lag.py --json     # 输出 JSON（供出预测前查窗口）

⚠️ 滞后按时期漂移（EN 186→162、TC 303→202），**不要用单一中位**做历史窗口；
   近期已触底企稳（近 20 斜率 −1.6 / −13.6），外推停在 EN~162 / TC~200，别线性外推。
"""
import sys, os, json, collections, statistics, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srv

NON = {'single', 'joint', 'stdfes', 'clafes',
       'limspr', 'limcel', 'limsum', 'mainfes', 'five'}
EPOCH = datetime.date(2025, 1, 1)


def dd(s):
    return datetime.date(*[int(x) for x in str(s)[:10].split('-')])


def collect():
    """{活动名: {'sc': date, 'en': date, 'tc': date}}，取每服最早 startDate。"""
    g = collections.defaultdict(dict)
    for c in ('sc', 'en', 'tc'):
        d = json.load(open(srv.D + 'banners_%s.json' % c, encoding='utf-8'))
        bs = d.get('banners', d) if isinstance(d, dict) else d
        if isinstance(bs, dict):
            bs = list(bs.values())
        for b in bs:
            if not isinstance(b, dict) or b.get('type') not in NON:
                continue
            nm = b.get('scName') or b.get('name')
            if not nm or not b.get('startDate'):
                continue
            dt = str(b['startDate'])[:10]
            if c not in g[nm] or dt < g[nm][c]:
                g[nm][c] = dt
    return dict(g)


def slope(rows):
    """rows: (x相对EPOCH的天数, y滞后) -> (斜率/天, 截距)"""
    n = len(rows)
    if n < 2:
        return 0.0, (rows[0][1] if rows else 0.0)
    mx = sum(r[0] for r in rows) / n
    my = sum(r[1] for r in rows) / n
    den = sum((r[0] - mx) ** 2 for r in rows)
    b = sum((r[0] - mx) * (r[1] - my) for r in rows) / den if den else 0.0
    return b, my - b * mx


def series(g, c):
    out = []
    for nm, v in g.items():
        if v.get('sc') and v.get(c):
            out.append((dd(v['sc']), (dd(v[c]) - dd(v['sc'])).days, nm))
    out.sort()
    return out


def main():
    args = sys.argv[1:]
    as_json = '--json' in args
    recent = None
    for a in args:
        if a.startswith('--recent='):
            recent = int(a.split('=', 1)[1])
    g = collect()
    if as_json:
        json.dump({nm: v for nm, v in g.items()}, sys.stdout, ensure_ascii=False)
        print()
        return
    for c in ('en', 'tc'):
        rows = series(g, c)
        if recent:
            rows = rows[-recent:]
        vv = [x[1] for x in rows]
        print('======== SC→%s  n=%d  中位%.0f  范围[%d,%d] ========'
              % (c.upper(), len(vv), statistics.median(vv), min(vv), max(vv)))
        for lo, hi, lab in (
            (datetime.date(2019, 1, 1), datetime.date(2023, 1, 1), '19-22'),
            (datetime.date(2023, 1, 1), datetime.date(2025, 1, 1), '23-24'),
            (datetime.date(2025, 1, 1), datetime.date(2028, 1, 1), '25-26'),
        ):
            sub = [x[1] for x in rows if lo <= x[0] < hi]
            if sub:
                print('  %s  n=%3d  中位%.0f  范围[%d,%d]'
                      % (lab, len(sub), statistics.median(sub), min(sub), max(sub)))
        for lab, sub in (('全体', rows), ('最近20', rows[-20:]), ('最近10', rows[-10:])):
            b0, a0 = slope([((a - EPOCH).days, b) for a, b, n in sub])
            print('  回归%-5s n=%3d  斜率%+6.1f 天/年  截距%.0f'
                  % (lab, len(sub), b0 * 365, a0))
        print('  最近8个活动：', [(n, b) for a, b, n in rows[-8:]])


if __name__ == '__main__':
    main()
