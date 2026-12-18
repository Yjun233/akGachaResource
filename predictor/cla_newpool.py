# -*- coding: utf-8 -*-
"""中坚必new池的时间估算（三服分别标定）—— 2026-12-09，方案 §2.3 / §9.3。

**为什么需要**：中坚必new池没有 UP 机制、不进数据库，在 `classic` 时间轴上表现为
14 天断档。预测下一期时若不知道这一格，期号与冷却会整体前移两周 ——
12-09 出繁中 59 期时就是这样错的（把国服的「12 月底」套到了繁中）。

**估算口径**（用户 2026-12-09：外服也要像单六复刻、点名池那样按趋势估时间）：

  ① **年度规律**：相邻间隔都在 364±7 天 ⇒ 点估 = 上次 + 364，窗口退化为单点。
     国服 12 月底（2023-12-28 / 2024-12-26 / 2025-12-25，364 / 364）；
     国际服 6 月底~7 月初（2024-07-02 / 2025-07-01 / 2026-06-30，364 / 364）。
  ② **间隔趋势**（繁中）：没有年度规律（12 / 9 / 5 月各一次，间隔 253 / 267），
     窗口 = 上次 + [min, max]，点估 = 上次 + 中位。
  ③ 历史 < 2 处 ⇒ 不估（`mode='none'`），只报「样本不足」，不猜。

⭐ **只给候选格，不直接顺延**。点估跨格时（繁中窗口 02-05~02-19 同时压住
   02-04 与 02-18 两格）说不清是哪一格，静默顺延有一半概率把整期错标两周。
   所以约定：候选唯一（`unique_slot()`）才允许自动顺延，候选 ≥2 只提示。
"""
import datetime
import functools
import json
import statistics
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srv

ANNUAL = 364        # 52 周；三服年度规律的实测间隔
TOL = 7             # 年度规律的容差（天）
GRID = 14           # 中坚一格 = 14 天


def _dd(x):
    if isinstance(x, datetime.date):
        return x
    return datetime.date.fromisoformat(str(x)[:10])


@functools.lru_cache(maxsize=None)
def _banners():
    """与 forecast.load_banners 同构的最小加载器（避免循环 import）。"""
    def L(f):
        with open(srv.D + f, encoding='utf-8') as fh:
            d = json.load(fh)
        d = d['banners'] if isinstance(d.get('banners'), dict) else d
        return srv.norm_banners(d)
    return srv.load_all(L)


def known_clanew(b=None):
    """数据库里已登记的「跨年欢庆·中坚」（=中坚必new池）起始日（banners_oth_{CODE}.json）。

    2026-12-18 接入：以往只能从 classic 14 天断档反推，现在有直接日期（含未来已预载的）；
    优先用登记日，断档反推继续作兜底/校验。
    """
    b = _banners() if b is None else b
    return sorted({_dd(v['startDate']) for v in b.values()
                   if isinstance(v, dict) and v.get('type') == 'clanew' and v.get('startDate')})


@functools.lru_cache(maxsize=None)
def vacancies():
    """该服历史上的中坚必new格起始日：banners_oth·clanew 登记日 ∪ classic 14 天断档（排除 clafes 格）。

    🔴 数据里高概率有 overlay 的 `自定义_` 前缀，但这里只读日期，不受影响。
    """
    b = _banners()
    ser = sorted([v for v in b.values()
                  if isinstance(v, dict) and v.get('type') == 'classic' and v.get('startDate')],
                 key=lambda v: str(v['startDate']))
    cl = {_dd(v['startDate']) for v in b.values()
          if isinstance(v, dict) and v.get('type') == 'clafes' and v.get('startDate')}
    out = []
    for i in range(1, len(ser)):
        a = _dd(ser[i - 1]['startDate'])
        c = _dd(ser[i]['startDate'])
        if (c - a).days != GRID:
            miss = a + datetime.timedelta(days=GRID)
            if miss not in cl:
                out.append(miss)
    return sorted(set(out) | set(known_clanew(b)))


NON_STAND = {'single', 'joint', 'stdfes', 'clafes',
             'limspr', 'limcel', 'limsum', 'mainfes', 'five',
             # ★ 2026-12-18：banners_oth 三类（联动 / 跨年欢庆·标准 / 跨年欢庆·中坚）也算活动池
             'collab', 'stdnew', 'clanew'}


def _load_code(code):
    """按服代码直接读盘（**不受当前 ARK_SERVER 限制**，要跨服算滞后）。"""
    out = []
    for f in ('banners_%s.json' % code, 'banners_cla_%s.json' % code,
              'banners_oth_%s.json' % code):
        fp = srv.D + f
        if not os.path.exists(fp):
            continue
        with open(fp, encoding='utf-8') as fh:
            d = json.load(fh)
        bs = d.get('banners', d) if isinstance(d, dict) else d
        out += list(bs.values()) if isinstance(bs, dict) else bs
    # ★ 2026-12-18：自定义卡池（优先级：正式库 > custom；同 type+startDate 跳过 custom）
    cf = srv.D + 'banners_custom_%s.json' % code
    if os.path.exists(cf):
        try:
            with open(cf, encoding='utf-8') as fh:
                cd = json.load(fh)
            cbs = cd.get('banners', cd) if isinstance(cd, dict) else cd
            cbs = list(cbs.values()) if isinstance(cbs, dict) else (cbs or [])
            seen = {(v.get('type'), str(v.get('startDate') or '')[:10]) for v in out
                    if isinstance(v, dict)}
            for v in cbs:
                if not isinstance(v, dict):
                    continue
                if (v.get('type'), str(v.get('startDate') or '')[:10]) in seen:
                    continue
                out.append(v)
        except Exception:
            pass
    return out


def _vac_of(code):
    b = _load_code(code)
    ser = sorted([_dd(x['startDate']) for x in b
                  if x.get('type') == 'classic' and x.get('startDate')])
    clafes = {_dd(x['startDate']) for x in b
              if x.get('type') == 'clafes' and x.get('startDate')}
    known = {_dd(x['startDate']) for x in b
             if x.get('type') == 'clanew' and x.get('startDate')}
    out = []
    for i in range(1, len(ser)):
        if (ser[i] - ser[i - 1]).days != GRID:
            miss = ser[i - 1] + datetime.timedelta(days=GRID)
            if miss not in clafes:
                out.append(miss)
    return sorted(set(out) | known)


def sc_newpool_dates():
    """国服必new池日期（外服的定位基准；国服年度规律最稳）。"""
    return _vac_of('sc')


def lag_stats(n=12):
    """本服相对国服的开池滞后（按活动名对齐，口径同 `cross_server_lag.py`）。

    为什么不用必new自己的间隔：必new 每服只有 3 次，间隔 252/266 只反映
    「该服追赶进度的短期速度」，外推会把 8.6 个月当成长期节奏（严重偏早）。
    其他卡池有上百个样本，滞后是稳定量，用它定位才靠得住。

    返回 dict(median, lo, hi, n, by)：滞后 = 本服 startDate − 国服同活动 startDate。
    """
    if srv.CODE == 'sc':
        return None
    other = 'en' if srv.CODE == 'tc' else 'tc'
    g = {}
    for code in ('sc', srv.CODE):
        for x in _load_code(code):
            if x.get('type') not in NON_STAND or not x.get('startDate'):
                continue
            nm = (x.get('scName') or '').replace('自定义_', '')
            if not nm:
                continue
            d = _dd(x['startDate'])
            g.setdefault(nm, {})
            if code not in g[nm] or d < g[nm][code]:
                g[nm][code] = d
    rows = sorted([(v['sc'], (v[srv.CODE] - v['sc']).days)
                   for v in g.values() if 'sc' in v and srv.CODE in v])
    if len(rows) < 4:
        return None
    tail = [x for _, x in rows[-n:]]
    return dict(n=len(tail), median=int(round(statistics.median(tail))),
                lo=min(tail), hi=max(tail),
                recent=[(d.isoformat(), x) for d, x in rows[-5:]])


def _sc_next(start0):
    """国服下一个必new（>= start0）——外服定位的基准。"""
    ds = sc_newpool_dates()
    if not ds:
        return None
    cur = ds[-1]
    while cur < _dd(start0):
        cur = cur + datetime.timedelta(days=ANNUAL)
    return cur


@functools.lru_cache(maxsize=None)
def _grid_anchor():
    """中坚 14 天网格的锚点 = 最后一期 classic 的 endDate（下一期应从这天开始）。

    🔴 不能用 today 或 start0 当锚点：12-09 与 12-24 错 15 天，不是 14 的整数倍，
       会把候选格整体挪成 02-03 / 02-17（真实网格是 02-04 / 02-18）。
    """
    b = _banners()
    ser = sorted([v for v in b.values()
                  if isinstance(v, dict) and v.get('type') == 'classic' and v.get('endDate')],
                 key=lambda v: str(v['endDate']))
    return _dd(ser[-1]['endDate']) if ser else None


def estimate(start0=None, horizon_days=100):
    """返回该服下一个（及窗口内后续）必new池的估算。

    dict 字段：
      mode    'annual' | 'lag' | 'known' | 'interval' | 'none'
      history 历史格起始日（升序）
      gaps    相邻间隔天数
      point   点估日期
      lo, hi  窗口（annual 时 lo == hi == point）
      slots   落在 [start0, start0+horizon] 的**候选格起始日**（按 14 天网格对齐）
      basis   口径说明（一行，给人看）
    """
    start0 = _dd(start0) if start0 else datetime.date.today()
    lim = start0 + datetime.timedelta(days=horizon_days)
    vs = vacancies()
    gs = [(vs[i] - vs[i - 1]).days for i in range(1, len(vs))]
    # ★ 2026-12-18：数据库已登记未来必new格（banners_oth·clanew）→ 直接照登记日，不再外推。
    #   （若把登记的未来格当「上一次」再 +364，会跳过眼前这格；故优先于下面所有分支。）
    known_fut = [d for d in known_clanew() if start0 <= d <= lim]
    if known_fut:
        return dict(mode='known', history=vs, gaps=gs, point=known_fut[0],
                    lo=known_fut[0], hi=known_fut[-1], slots=known_fut,
                    basis='banners_oth·clanew 已登记：%s'
                          % '、'.join(d.strftime('%Y-%m-%d') for d in known_fut),
                    lag=None)
    if len(vs) < 2:
        return dict(mode='none', history=vs, gaps=gs, point=None, lo=None, hi=None,
                    slots=[], basis='历史仅 %d 处，样本不足，不作估算' % len(vs))

    last = vs[-1]
    annual = all(abs(g - ANNUAL) <= TOL for g in gs[-2:])
    slots = []
    lag = None if srv.CODE == 'sc' else lag_stats()

    if annual:
        point = last + datetime.timedelta(days=ANNUAL)
        while point < start0:
            point += datetime.timedelta(days=ANNUAL)
        lo = hi = point
        cur = point
        while cur <= lim:
            slots.append(cur)
            cur += datetime.timedelta(days=ANNUAL)
        basis = '年度规律：间隔 %s 天（≈364）' % ' / '.join(str(g) for g in gs[-2:])
    elif lag and _sc_next(start0):
        # ⭐ 主判据（2026-12-09 用户定）：外服 = **国服必new + 该服相对国服的开池滞后**。
        #   不能用必new自己的间隔（252/266 天只有 2 个样本，它反映的是「该服追赶
        #   进度的短期速度」，外推会把 8.6 个月当成长期节奏 → 严重偏早，
        #   实测会把繁中下一次从 2027-06 错成 2027-02）。
        #   其他卡池有上百个样本、滞后是稳定量（EN ~159 / TC ~186），用它定位才靠得住。
        base = _sc_next(start0)
        point = base + datetime.timedelta(days=lag['median'])
        lo = base + datetime.timedelta(days=lag['lo'])
        hi = base + datetime.timedelta(days=lag['hi'])
        anchor = _grid_anchor() or start0
        g = anchor
        while g < start0:
            g += datetime.timedelta(days=GRID)
        while g <= lim:
            if g <= hi and g + datetime.timedelta(days=GRID) > lo:
                slots.append(g)
            g += datetime.timedelta(days=GRID)
        basis = ('国服基准 %s ＋ 本服开池滞后 %d 天（近 %d 个活动池，%d~%d）'
                 % (base.isoformat(), lag['median'], lag['n'], lag['lo'], lag['hi']))
    else:
        med = int(round(statistics.median(gs)))   # 2 个样本时取均值，不用 upper 偏右
        lo = last + datetime.timedelta(days=min(gs))
        hi = last + datetime.timedelta(days=max(gs))
        point = last + datetime.timedelta(days=med)
        anchor = _grid_anchor() or start0
        g = anchor
        while g < start0:
            g += datetime.timedelta(days=GRID)
        while g <= lim:
            if g <= hi and g + datetime.timedelta(days=GRID) > lo:
                slots.append(g)
            g += datetime.timedelta(days=GRID)
        basis = '间隔趋势：%s 天（中位 %d）' % (' / '.join(str(x) for x in gs), med)

    mode = 'annual' if annual else ('lag' if (lag and _sc_next(start0)) else 'interval')
    return dict(mode=mode, history=vs, gaps=gs, point=point, lo=lo, hi=hi,
                slots=slots, basis=basis, lag=lag)


def _point_slot(e):
    """点估落在哪一个网格格（取不晚于 point 的最近网格起点）。"""
    p = e['point']
    hit = [g for g in e['slots'] if g <= p < g + datetime.timedelta(days=GRID)]
    if hit:
        return hit[0]
    return e['slots'][0] if e['slots'] else None


def candidates(start0=None, horizon_days=100):
    """**要占位**的必new格 —— [(start, end, '中坚必new池')]。

    🔴 只返回一格，绝不返回多格（12-09 踩过）：繁中点估窗口 02-04~02-18 同时压住
       两格，若两格都留空就等于删掉两期。跨格时取**点估所在格**，另一格走
       `alternates()` 只作提示。
       annual（年度规律）本身就是唯一，返回窗口内的所有 364 周期点。
    """
    e = estimate(start0, horizon_days)
    if e['mode'] in ('annual', 'known'):
        gs = e['slots']
    elif e['mode'] == 'interval':
        g = _point_slot(e)
        gs = [g] if g else []
    else:
        gs = []
    return [(g, g + datetime.timedelta(days=GRID), '中坚必new池') for g in gs]


def alternates(start0=None, horizon_days=100):
    """点估之外的另一候选格（只提示、不占位）。跨格时才非空。"""
    e = estimate(start0, horizon_days)
    if e['mode'] != 'interval':
        return []
    keep = _point_slot(e)
    return [(g, g + datetime.timedelta(days=GRID), '中坚必new池（备选）')
            for g in e['slots'] if g != keep]


def unique_slot(start0):
    """该服下一个必new是否**唯一确定**到 start0 这一格 ⇒ 返回 start0，否则 None。

    只有年度规律（窗口退化成单点）才算唯一；间隔趋势一律 None。
    """
    t = _dd(start0)
    if t in set(known_clanew()):      # ★ 2026-12-18：数据库已登记（banners_oth·clanew）⇒ 确定
        return t
    e = estimate(t, horizon_days=GRID * 2)
    if e['mode'] != 'annual':
        return None
    if e['lo'] == e['hi'] == t and t in e['slots']:
        return t
    return None


def describe(start0=None, horizon_days=100):
    """一行中文说明，给 predict / forecast 的终端与文档用。"""
    start0 = _dd(start0) if start0 else datetime.date.today()
    e = estimate(start0, horizon_days)
    if e['mode'] == 'none':
        return '中坚必new池：%s' % e['basis']
    fmt = lambda d: d.strftime('%Y-%m-%d')
    if e['mode'] == 'known':
        return ('中坚必new池：%s ⇒ 下一个 %s（数据库已登记，不再外推）'
                % (e['basis'], fmt(e['point'])))
    if e['mode'] == 'annual':
        return ('中坚必new池：上次 %s，%s ⇒ 下一个 %s（唯一确定）'
                % (fmt(e['history'][-1]), e['basis'], fmt(e['point'])))
    if e['mode'] == 'lag':
        fmt = lambda d: d.strftime('%Y-%m-%d')
        # 同一组数据按「自身间隔」会算成什么，写出来做对照（用户 12-09 指出那会失真）
        gs = e['gaps']
        med = int(round(statistics.median(gs))) if gs else None
        alt = fmt(e['history'][-1] + datetime.timedelta(days=med)) if med else '—'
        return ('中坚必new池：国服基准 %s ＋ 本服开池滞后 %d 天（近 %d 个活动池，%d~%d 天）'
                '⇒ 点估 %s，窗口 %s ~ %s（约 ±1.5 个月，太远不占位）。'
                '对照：按本服必new自身间隔（%s 天）会算成 %s'
                % (fmt(_sc_next(start0)), e['lag']['median'], e['lag']['n'],
                   e['lag']['lo'], e['lag']['hi'],
                   fmt(e['point']), fmt(e['lo']), fmt(e['hi']),
                   ' / '.join(str(x) for x in gs), alt))
    keep = _point_slot(e)
    alts = [g for g in e['slots'] if g != keep]
    word = []
    for g in alts:
        word.append(('提前到 ' if keep and g < keep else '晚到 ') + g.strftime('%m-%d'))
    tail = ('，也可能%s（跨格，把握对半）' % ' / '.join(word)) if word else ''
    return ('中坚必new池：上次 %s，%s ⇒ 点估 %s，窗口 %s ~ %s；按点估占 %s 那格%s'
            % (fmt(e['history'][-1]), e['basis'], fmt(e['point']),
               fmt(e['lo']), fmt(e['hi']),
               keep.strftime('%m-%d') if keep else '—', tail))


if __name__ == '__main__':
    print(describe())
    print()
    for s, e, nm in candidates():
        print('  %s ~ %s  %s' % (s, e, nm))
