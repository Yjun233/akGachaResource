# -*- coding: utf-8 -*-
"""单六寻访复刻窗口估算（2026-11-16 口径例外）。

背景：《未来的信息.md》没有给出单六复刻消息时，允许按历史规律预估窗口，
并把「窗口内的本体不进轮换池」作为模型的一项考虑（本工具只算窗口与拦截名单）。

规则（用户 2026-11-16 定的例外，11-17 估法统一到跨服滞后工具）：
  1. 只看数据库里 canRerun=True 且尚未复刻的单六活动——canRerun=False 是永不复刻，
     不算排队；这是上一轮踩过的坑（曾把 False 的活动当「排在前面」）。
  2. 复刻队列按首发日推进，因此只取队首（最早首发的那一个）作为「可能临近」的活动；
     后面的活动不可能插队。
  3. ⭐ 预估窗口（11-17 改）：**本服复刻日 = SC 队首复刻日 + 跨服滞后**。
     - SC 队首复刻日：SC 库若已有该活动复刻 → 用实际日（如永不落幕 2026-07-20）；
       否则用 SC 本服近 N_GAP 次首发→复刻间隔 [min,max] 估。
     - 跨服滞后：统一用 `cross_server_lag.py`（按活动名拉通所有非常驻池、按时期，
       近 20 活动的中位/min/max），不再用本服自己的首发→复刻间隔。
     - 回测（EN21/TC19 个已复刻单六）：本服间隔法 MAE 28.3/63.7 天，
       SC+跨服滞后法 **13.0/27.4 天**（误差减半）⇒ 换用后者。
     - `--legacy` 可退回旧「本服首发+本服间隔」口径作对照。
  4. 拦截窗口 = 预估窗口前后各 ±PAD 天（默认 28）。
     依据：单六池开池日前后 ±28 天内，本体在 double 池 UP 的记录
     三服六星 0/80、五星 1/160；±14 天则六星 0/80、五星 0/160。
  5. ⚠️ **拦六星 + 活动新五星，不拦无关老五星**（2026-11-16 用户两次纠正）：
     单六复刻时六星 100% 不变；五星两席分工明确——
     「陪六星一起实装的活动新五星」（实装距首发 ≤45 天）复刻时 **70/70 全部留任**
     （SC 24/24、EN 23/23、TC 23/23，零反例），必须拦；
     ⚠️ 研究文档里的「留任 28/30 同活动线」是反向统计（留任者中同线的比例），
     不是活动新五星的留任率，别再用错。
     「跟活动无关的老五星」被删 26/26、换进来的是另一位老五星，不能拦
     （拦了等于凭空缩小轮换池候选）。判据见《单六寻访非首发五星》§0/§2。

用法：
  ARK_SERVER=tc python tools/single_rerun_window.py            # 默认目标=本期 double target
  ARK_SERVER=tc python tools/single_rerun_window.py 2026-12-01 # 指定目标日
"""
import sys, os, collections, datetime, json, statistics
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srv
from ops_base import dd, all_banners

N_GAP = 8
PAD = 28
# ★ SC 复刻日估法（2026-12-09 改默认 point）
#   'point'   =本服近8间隔的**中位点估**（窗宽 128 天，与 EN/TC 同构）← 默认
#   'interval'=本服近8间隔的 [min,max]（原口径，窗宽 ~177 天）
#   回测（16 个已复刻单六，严格无前视：只用首发前已复刻完成的间隔）：
#     两种估法**真值都落在窗内 16/16**；但「净过封天数」（提前+滞后−复刻池 14 天）
#     区间法中位 **163** 天（均值 179）vs 点估 **114** 天（均值 114）；
#     2024 后子样本 154 vs 114。⇒ 点估少封约 50 天而覆盖不丢，故改默认。
#   回退：`RERUN_EST=interval`。
RERUN_EST = os.environ.get('RERUN_EST', 'point')


def _base(name):
    # 🔴 必须剥 `自定义_`（2026-12-09 修）：overlay.json 里手工预登记的期次名带这个前缀
    #   （`自定义_现实之上六百米·复刻`），不剥则与 DB 首发池的 key 对不上 ⇒ 复刻永不被识别
    #   ⇒ 该活动永远停在队首，解封与封禁双向都错。
    return ((name or '').replace('自定义_', '')
            .replace('·复刻', '').replace('（复刻）', '').strip())


RELKEY = {'sc': 'scReleaseDate', 'en': 'enReleaseDate', 'tc': 'tcReleaseDate'}
FRESH_DAYS = 45   # 实装距首发 <=45 天 = 活动新五星（《单六寻访非首发五星》§0）


def rerun_state():
    """{活动名: dict(first, rerun, can, six, five, fresh5)}，只含 single 池。

    fresh5 = 首发池里「陪六星一起实装」的新五星（实装距首发 ≤45 天），
    复刻时留任 28/30；five 里其余的是无关老五星，复刻时 26/26 被换掉。
    """
    ops = json.load(open(srv.D + 'operators.json', encoding='utf-8'))
    byname = {v['scName']: v for v in ops.values() if v.get('scName')}
    rel = RELKEY.get(srv.CODE, 'scReleaseDate')
    g = collections.defaultdict(lambda: dict(first=None, rerun=None,
                                             can=None, six=[], five=[], fresh5=[]))
    for v in all_banners().values():
        if not isinstance(v, dict) or v.get('type') != 'single' or not v.get('startDate'):
            continue
        nm = _base(v.get('scName') or v.get('name'))
        d = dd(str(v['startDate'])[:10])
        tag = 'rerun' if '复刻' in (v.get('scName') or v.get('name') or '') else 'first'
        if g[nm][tag] is None or d < dd(g[nm][tag]):
            g[nm][tag] = str(v['startDate'])[:10]
        if v.get('canRerun') is not None:
            g[nm]['can'] = bool(v['canRerun'])
        if tag == 'first':
            for o in (v.get('upOperators') or []):
                n = o.get('scCharName') or o.get('name')
                r = o.get('rarity')
                if r == 6 and n and n not in g[nm]['six']:
                    g[nm]['six'].append(n)
                elif r == 5 and n:
                    if n not in g[nm]['five']:
                        g[nm]['five'].append(n)
                    rd = (byname.get(n) or {}).get(rel)
                    if rd:
                        age = (d - dd(str(rd)[:10])).days
                        if 0 <= age <= FRESH_DAYS and n not in g[nm]['fresh5']:
                            g[nm]['fresh5'].append(n)
    return dict(g)


def gaps_recent(state, n=N_GAP):
    rows = sorted((dd(x['rerun']), (dd(x['rerun']) - dd(x['first'])).days)
                  for x in state.values() if x['first'] and x['rerun'])
    return [v for _, v in rows[-n:]]


def head_candidate(state):
    """队首可复刻活动：canRerun=True、未复刻、首发日最早。"""
    rows = [(dd(x['first']), nm, x) for nm, x in state.items()
            if x['can'] and x['first'] and not x['rerun']]
    rows.sort()
    return rows[0] if rows else None


def _sc_banners():
    """SC 库 banner 列表（banners_sc.json + banners_custom_sc.json），绝不切 srv.CODE。

    ★ 2026-12-18：接入自定义卡池（优先级：正式库 > custom；同 type+startDate 时跳过 custom）。
    """
    import srv as _srv
    d = json.load(open(_srv.D + 'banners_sc.json', encoding='utf-8'))
    bs = d.get('banners', d) if isinstance(d, dict) else d
    if isinstance(bs, dict):
        bs = list(bs.values())
    bs = [v for v in (bs or []) if isinstance(v, dict)]
    seen = {(v.get('type'), str(v.get('startDate') or '')[:10]) for v in bs}
    cf = _srv.D + 'banners_custom_sc.json'
    if os.path.exists(cf):
        try:
            cd = json.load(open(cf, encoding='utf-8'))
            cb = cd.get('banners', cd) if isinstance(cd, dict) else cd
            if isinstance(cb, dict):
                cb = list(cb.values())
            for v in (cb or []):
                if not isinstance(v, dict):
                    continue
                k = (v.get('type'), str(v.get('startDate') or '')[:10])
                if k in seen:
                    continue
                seen.add(k)
                bs.append(v)
        except Exception:
            pass
    return bs


def _sc_rerun_of(nm):
    """SC 是否已复刻该活动，返回实际复刻日；否则 None。直接读 SC json，绝不切服。"""
    for v in _sc_banners():
        if not isinstance(v, dict) or v.get('type') != 'single' or not v.get('startDate'):
            continue
        if ('复刻' in (v.get('scName') or v.get('name') or '')
                and _base(v.get('scName') or v.get('name')) == nm):
            return dd(str(v['startDate'])[:10])
    return None


def _cross_lag_stats(c, recent=20):
    """跨服滞后（近 recent 活动）的中位/min/max；来自 cross_server_lag。"""
    try:
        import cross_server_lag as CL
        g = CL.collect()
    except Exception:
        return None
    rows = sorted((dd(v['sc']), (dd(v[c]) - dd(v['sc'])).days)
                  for nm, v in g.items() if v.get('sc') and v.get(c))
    if not rows:
        return None
    vv = [b for a, b in rows[-recent:]]
    return dict(mid=int(statistics.median(vv)), lo=min(vv), hi=max(vv))


def _live_roster(target, span_days=14):
    """目标轮换池期间正开着的单六池 → 该池**全名单**（六星 + 全部五星）。

    ★ 2026-12-09 补：这是比「预估窗口」硬得多的确定性约束——
      同一时刻一个人不可能在两个池子里。三服实测（区间重叠定义，
      即 single.start < double.end 且 double.start < single.end）：
      六星 **0/460**、五星 **1/920**（唯一一例 2020-06-11 真理，早期）。
    与第 3 层的「只拦活动新五星」不同：这里连**换入的老五星**一起拦
      （它们当期确实在这个池子里，只是我们发稿时还不知道是谁而已）。

    ⚠️ 这条只对**已知名单**（数据库或 overlay 已登记）生效；名单要等预载，
    早于预载的期次仍只能靠上面的预估窗口。
    """
    end = target + datetime.timedelta(days=span_days)
    out = {}
    for v in all_banners().values():
        if not isinstance(v, dict) or v.get('type') != 'single' or not v.get('startDate'):
            continue
        s = dd(str(v['startDate'])[:10])
        e = dd(str(v.get('endDate') or v['startDate'])[:10])
        if not (s < end and target < e):
            continue
        nm = _base(v.get('scName') or v.get('name'))
        for o in (v.get('upOperators') or []):
            n = o.get('scCharName') or o.get('name')
            if n:
                out[n] = '同期待开单六：%s（%s ~ %s）' % (nm, s, e)
    return out


def blocked_at(target, state=None, pad=None, n=N_GAP, legacy=None, pad_pre=None, pad_post=None):
    pad_pre = PAD if pad_pre is None else pad_pre
    pad_post = PAD if pad_post is None else pad_post
    pad = PAD if pad is None else pad
    if legacy is None:
        # 2026-12-18：只查**已加载**的模型模块（who 链已不 import predict；不能在这里
        #   再 import，否则整份 predict 会按 who 的 argv 重新执行顶层解析）。
        #   predict 主进程里模块名是 __main__，故补查；who 里两者都没有 ⇒ False。
        _P = sys.modules.get('predict')
        if _P is None:
            _m = sys.modules.get('__main__')
            if getattr(_m, 'RERUN_LEGACY', None) is not None:
                _P = _m
        legacy = bool(getattr(_P, 'RERUN_LEGACY', False)) if _P is not None else False
    """返回 (blocked_names, info)。队首窗口覆盖 target 时，本体（六+五星）都不进 double。"""
    live = _live_roster(target)
    state = state or rerun_state()
    gaps = gaps_recent(state, n)
    head = head_candidate(state)
    if not head:
        return set(live), dict(reason='无待复刻活动', gaps=gaps, live=sorted(live))
    first, nm, x = head
    if legacy or (srv.CODE == 'sc' and RERUN_EST != 'point'):
        # 旧口径：本服首发 + 本服近8间隔（SC 自身也走这条，SC 无跨服滞后）
        if not gaps:
            return set(live), dict(reason='无历史复刻间隔', gaps=gaps, live=sorted(live))
        lo, hi = min(gaps), max(gaps)
        est_from = first + datetime.timedelta(days=lo)
        est_to = first + datetime.timedelta(days=hi)
        method = 'legacy(本服间隔)' if legacy else 'sc(本服间隔区间)'
    elif srv.CODE == 'sc':
        # 点估：近 8 次间隔的中位（与 EN/TC 的「点估 + pad」一致）
        if not gaps:
            return set(live), dict(reason='无历史复刻间隔', gaps=gaps, live=sorted(live))
        mid = int(statistics.median(gaps))
        est_from = est_to = first + datetime.timedelta(days=mid)
        lo = hi = mid
        method = 'sc(本服间隔中位)'
    else:
        # 新口径：SC 复刻日 + 跨服滞后
        sc_re = _sc_rerun_of(nm)
        lg = _cross_lag_stats(srv.CODE)
        if lg is None:
            return set(live), dict(reason='无跨服滞后数据', gaps=gaps, live=sorted(live))
        if sc_re is None:
            # SC 也还没复刻：用 SC 本服间隔先估出 SC 复刻日区间（直接读 SC 文件，不切服）
            sc_gaps = _sc_gaps(n)
            if not sc_gaps:
                return set(live), dict(reason='SC无历史复刻间隔', gaps=gaps, live=sorted(live))
            lo, hi = min(sc_gaps), max(sc_gaps)
            sc_est_lo = first + datetime.timedelta(days=lo)
            sc_est_hi = first + datetime.timedelta(days=hi)
        else:
            sc_est_lo = sc_est_hi = sc_re
        # 点估用中位（回测 MAE 减半验证过的口径）；区间用近20的 min/max 只作参考，
        # 真正拦截窗口由外层 ±PAD 给出，避免 min/max 跨度（TC 145~237）把窗口撑得过大。
        sc_mid = sc_est_lo + datetime.timedelta(days=(sc_est_hi - sc_est_lo).days // 2)
        est_from = est_to = sc_mid + datetime.timedelta(days=lg['mid'])
        lo, hi = lg['mid'], lg['mid']
        method = 'sc复刻日+跨服滞后(中位)'
    d0 = est_from - datetime.timedelta(days=pad_pre)
    d1 = est_to + datetime.timedelta(days=pad_post)
    inside = d0 <= target <= d1
    # 六星 100% 留任；五星只拦「活动新五星」（实装≤45 天，留任 70/70），
    # 无关老五星 26/26 会被换掉，不能拦。
    names = set(x['six'] + x['fresh5']) if inside else set()
    # 叠加「当期正开着的单六池全名单」（确定性，见 _live_roster）
    names |= set(live)
    info = dict(activity=nm, first=str(first), lo=lo, hi=hi, method=method,
                est_from=str(est_from), est_to=str(est_to),
                block_from=str(d0), block_to=str(d1), pad_pre=pad_pre, pad_post=pad_post,
                target=str(target), inside=inside, live=sorted(live),
                names=sorted(names), gaps=gaps)
    return names, info


def _sc_gaps(n=N_GAP):
    """SC 本服近 n 次单六首发→复刻间隔（直接读 SC json，绝不切 srv.CODE）。"""
    import srv as _srv
    ops = json.load(open(_srv.D + 'operators.json', encoding='utf-8'))
    byname = {v['scName']: v for v in ops.values() if v.get('scName')}
    g = collections.defaultdict(lambda: dict(first=None, rerun=None))
    bs = _sc_banners()
    for v in bs:
        if not isinstance(v, dict) or v.get('type') != 'single' or not v.get('startDate'):
            continue
        nm = _base(v.get('scName') or v.get('name'))
        dt = str(v['startDate'])[:10]
        tag = 'rerun' if '复刻' in (v.get('scName') or v.get('name') or '') else 'first'
        if g[nm][tag] is None or dt < g[nm][tag]:
            g[nm][tag] = dt
    rows = sorted((dd(x['rerun']), (dd(x['rerun']) - dd(x['first'])).days)
                  for x in g.values() if x['first'] and x['rerun'])
    return [v for _, v in rows[-n:]]


def main():
    legacy = '--legacy' in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    target = dd(args[0]) if args else None
    if target is None:
        sys.argv = [sys.argv[0]]   # 避免 predict 把工具参数当自己的 flag
        import predict as P
        target = P.Model('double').TARGET
    state = rerun_state()
    gaps = gaps_recent(state)
    try:
        import predict as _P
        _pp = (_P.RERUN_PAD_PRE, _P.RERUN_PAD_POST)
    except Exception:
        _pp = (None, None)
    names, info = blocked_at(target, state, legacy=legacy,
                             pad_pre=_pp[0], pad_post=_pp[1])
    print('=== %s 单六复刻窗口（目标 %s，%s）==='
          % (srv.CODE.upper(), target, info.get('method', '-')))
    print('本服近 %d 次首发→复刻间隔：%s 天' % (N_GAP, info.get('gaps')))
    if 'activity' in info:
        print('队首待复刻活动：%s（首发 %s）' % (info['activity'], info['first']))
        print('  预计复刻：%s ~ %s' % (info['est_from'], info['est_to']))
        print('  拦截窗口（前%d/后%d 天）：%s ~ %s'
              % (info.get('pad_pre', PAD), info.get('pad_post', PAD),
                 info['block_from'], info['block_to']))
        print('  目标期在窗口内：%s' % ('是' if info['inside'] else '否'))
    if info.get('live'):
        print('  当期待开单六池全名单（确定性拦截）：%s' % '、'.join(info['live']))
    if 'activity' in info:
        print('  拦截名单：%s' % ('、'.join(sorted(names)) if names else '无'))
    else:
        print('  ', info.get('reason'))
    info.pop('target', None)
    print(json.dumps(dict(code=srv.CODE, target=str(target), **info),
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
