# -*- coding: utf-8 -*-
"""单干员结论生成器（bot 用）—— 唯一入口

对应文档：`方案/单干员预测方案.md`

**用途**：给定服务器 + 预测时间，为指定干员生成结构化结论，供 bot 入库后直接查表回答。
不给人看表格，给人看也是这段话。

**字段**（每一项都是一句话）：服务器 / 干员 / 星级 / 类型 /
下次UP / 下次进店 / 下次中坚甄选 / 迁入中坚
（**2026-12-21 用户定：不再输出【上次UP】【上次进店】两个字段**；历史记录仍在内部计算中使用）

🔴 **已知 vs 预测**：
  · 输出只保留预测字段与状态；历史上【上次】是已知事实（精确到日 + 期号，写实池名），该输出字段已删；
  · 【下次】是预测 ⇒ **不写期数、不精确到日**，用「X 年 A~B 月」；窗口起点就在本月时说「近 N 个月」。
    且池名用**上位词「标准池」**：未来不知道会落轮换池还是点名池，写死「轮换池」会把范围说窄
    （2026-12-20 用户定）。

**用法**：
    ARK_SERVER=sc python tools/who.py --sc 掠风 --at 2026-12-06
    python tools/who.py --tc 星熊 --at 2026-12-06 --fields up,shop
    python tools/who.py --sc 掠风 --json          # 供 bot 直接入库

参数：
    --at YYYY-MM-DD   预测基准日（默认今天）；只用该日之前已知的数据
    --fields a,b,c    up=下次UP  shop=下次进店  cla=下次中坚甄选  migrate=迁入中坚
                      默认全选；传空串表示四个预测都不写（只输出头部信息）
    --json            输出 JSON lines（英文键）
    --table           末尾额外打一张速览表（排查用）

⚠️ 一进程只查一服：`srv.REL` / `srv.CDK` 是模块级常量，import 时定死。
"""
import sys
import os
import re
import json
import collections
import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

CODE = 'sc'
AT = None
TZ = datetime.timezone(datetime.timedelta(hours=8))
FIELDS = 'up,shop,cla,migrate'
NAMES = []
AS_JSON = False
AS_TABLE = False

args = sys.argv[1:]
i = 0
while i < len(args):
    a = args[i]
    if a in ('--sc', '--en', '--tc'):
        CODE = a[2:]
    elif a == '--at':
        AT = args[i + 1]; i += 1
    elif a == '--fields':
        if i + 1 < len(args) and not args[i + 1].startswith('--'):
            FIELDS = args[i + 1]; i += 1
        else:
            FIELDS = ''
    elif a == '--json':
        AS_JSON = True
    elif a == '--table':
        AS_TABLE = True
    elif a.startswith('--'):
        pass
    else:
        NAMES.append(a)
    i += 1

if not NAMES:
    print(__doc__)
    sys.exit(0)

WANT = set(x.strip() for x in FIELDS.split(',') if x.strip())

os.environ['ARK_SERVER'] = CODE

import srv
srv.CODE = CODE
import ops_base as P

def _parse_at(x):
    """'YYYY-MM-DD[ HH:MM[:SS]]' → 北京时间 aware datetime；只有日期时按当天 12:00 算。"""
    x = (x or '').strip().replace('/', '-').replace('T', ' ')
    if not x:
        return datetime.datetime.now(TZ).replace(microsecond=0)
    fmt = '%Y-%m-%d %H:%M:%S' if x.count(':') == 2 else (
        '%Y-%m-%d %H:%M' if ':' in x else '%Y-%m-%d 12:00:00')
    if ':' not in x:
        x += ' 12:00:00'
    elif x.count(':') == 1:
        x += ':00'
    return datetime.datetime.strptime(x, '%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ)


def _at_txt():
    """输出用：2026-12-06 02:30:00（时区一律北京时间，方案里有注明，输出不再重复）。"""
    return AT.strftime('%Y-%m-%d %H:%M:%S')


def _d(x):
    """datetime → date；date 原样返回（分布类计算都按「日」）。"""
    return x.date() if isinstance(x, datetime.datetime) else x


AT = _parse_at(AT)
ATD = AT.date()

POOL_SHORT = {
    'double': '轮换池', 'classic': '中坚池', 'clafes': '甄选',
    'joint': '联合行动', 'stdfes': '定向甄选', 'mainfes': '前路回响',
    'five': '双五池', 'single': '单六池',
    'limspr': '限定池', 'limcel': '限定池', 'limsum': '限定池',
}
NUMED = ('double', 'classic', 'clafes', 'joint', 'stdfes', 'mainfes')
STD_POOLS = P.STD_COOL

WIN_PAD = 14

SHOP_SHIFT = float(os.environ.get('WHO_SHOP_SHIFT', '0.25') or 0)
SHOP_SHIFT_CELLS = {('std', 6), ('std', 5), ('cla', 6)}

SHOP_RIGHT = float(os.environ.get('WHO_SHOP_RIGHT', '0.65') or 0.65)
SHOP_RIGHT_CELLS = {('std', 5)}


def _shop_shift_win(fam, r, win, ok=True):
    """进店窗口的 SHOP_SHIFT 等宽前移（`[p25,右端+WIN_PAD]` 整体前移 `k×(右端−p25)`，窗宽不变）。

    🔴 **v2.3.60 起本函数只由 `_window(is_shop=True)` 内部调用，外部不应该再直接调它。**

    历史（为什么改成内置）：原来是「每个消费点记得移位」，结果漏了 **5 次**——
      · v2.3.41 漏 `_txt_up_core` 的 `sw`（SC 赫德雷 UP 1~4 月 vs 进店 1~3 月）；
      · v2.3.45 漏 `_txt_shop` 的**迁入临界判定**（但书 UP 说 4 月进店、进店栏整段跳过轮换池）；
      · v2.3.46 漏 `_txt_up` 的 `u1 < md` 档（白铁 UP 说 3~6 月进店）；
      · v2.3.51 新增 `_pool_branch_std()` 时漏了 A 支窗口（但书 p75、TC 火哨）；
      · 同期的 `_window` 本身不带移位，等于默认「忘掉」。
    每次症状都是**同一件事在两栏给出不同月份或不同分支**。

    现在方向反过来：`_window(is_shop=True)` **默认移位**，不该移位的例外显式传
    `shift=False`（目前只有迁入临界两说；首进/首UP 走 `_first_gaps`、中坚「迁入后
    尚未进店」走 `_cla_shop_win_mig`，两者**都不经 `_window(is_shop=True)`**，天然不移）。
    漏写的后果从「静默给错月份」变成「值明显偏后」，回归更容易看出来。

    `ok=False` 时原样返回（供 `_window(shift=False)` 透传）。
    """
    if not (ok and SHOP_SHIFT and win):
        return win
    if (('cla' if fam == 'cla' else 'std'), r) not in SHOP_SHIFT_CELLS:
        return win
    sh = SHOP_SHIFT * (win[2] - win[0])
    return (win[0] - sh, win[1] - sh, win[2] - sh)


def _nm(o):
    return o.get('scCharName') or o.get('name')


def _dd(x):
    return P.dd(str(x)[:10])


def _vis(at):
    """「已开池」的日期栅栏 🔴

    卡池按 开始日 04:00 开 —— at 在 04:00 之前时，当天的池**还没开**，
    只能算到昨天。否则 11-19 03:50 查询会把当天 04:00 才开的 #198 当成已发生。
    """
    if isinstance(at, datetime.datetime):
        return at.date() if at.hour >= 4 else at.date() - datetime.timedelta(days=1)
    return at


def _mspan(a, b):
    """'2027 年 2~4 月'。"""
    if a.year == b.year and a.month == b.month:
        return '%d 年 %d 月' % (a.year, a.month)
    if a.year == b.year:
        return '%d 年 %d~%d 月' % (a.year, a.month, b.month)
    return '%d 年 %d 月 ~ %d 年 %d 月' % (a.year, a.month, b.year, b.month)


def _plus(at, d):
    return at + datetime.timedelta(days=int(d))


def _tail_range_txt(atd, tmx):
    """尾段上界 tmx 天 → 「在 X 内/在 X」里的月份说法：区间从本月起到 atd+tmx 所在月。

    · 一律写月份区间 `_mspan(a, b)`（2026-12-20 用户：统一成月份区间，「近 N 个月」不直观）
    """
    a = atd
    b = _plus(atd, max(0, tmx))
    return _mspan(a, b)


_BAN = None
_LEN = None
_RECS = None
_CM = None


def _banners():
    global _BAN
    if _BAN is None:
        _BAN = P.all_banners()
    return _BAN


def _poollen():
    """{type: {startDate: 期号}}。

    期号优先取卡池名末尾的数字（「常驻标准寻访199」→199）——已官宣未入库的期次
    也能拿到真实期号；名字里没有数字时退回「按开池日排序的序号」。
    """
    global _LEN
    if _LEN is None:
        import re
        named = collections.defaultdict(dict)
        order = collections.defaultdict(list)
        for v in _banners().values():
            if not isinstance(v, dict) or not v.get('startDate'):
                continue
            t, d = v.get('type'), str(v['startDate'])[:10]
            order[t].append(d)
            m = re.search(r'(\d+)\s*$', str(v.get('scName') or ''))
            if m:
                named[t][d] = int(m.group(1))
        _LEN = {}
        for t, ds in order.items():
            ds = sorted(set(ds))
            _LEN[t] = {d: named[t].get(d, i + 1) for i, d in enumerate(ds)}
    return _LEN


def _debut(n, d):
    """该条记录是否就是实装当天（实装那次不算「已露面」）。"""
    rel = P._v2_ops().get(n, {}).get(srv.REL)
    return bool(rel) and str(rel)[:10] == d.isoformat()


def _records():
    """{name: [(date, type, is_shop)]}，升序，**不含甄选**（甄选不计入露面/进店史）。"""
    global _RECS
    if _RECS is not None:
        return _RECS
    rec = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        t = v.get('type')
        if t == 'clafes':
            continue
        d = _dd(v['startDate'])
        for o in v.get('upOperators') or []:
            n = _nm(o)
            if _debut(n, d):
                continue
            rec[n].append((d, t, bool(o.get('isShop'))))
    for n in rec:
        rec[n].sort()
    _RECS = rec
    return _RECS


def _fmt_rec(d, typ):
    """已知记录 → '2026-02-12 轮换池#178' / '2025-12-05 单六池'（事实照实写，不换成上位词）。"""
    sh = POOL_SHORT.get(typ, typ)
    if typ in NUMED:
        num = _poollen().get(typ, {}).get(d.isoformat())
        if num:
            return '%s %s#%d' % (d.isoformat(), sh, num)
    return '%s %s' % (d.isoformat(), sh)


def _debut_rec(n, at):
    at = _d(at)
    """实装当天那条卡池记录 —— 只用于【上次UP】的展示，不参与分布与队列。"""
    rel = P._v2_ops().get(n, {}).get(srv.REL)
    if not rel:
        return None
    d0 = _dd(rel)
    if d0 > at:
        return None
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        if _dd(v['startDate']) != d0 or v.get('type') == 'clafes':
            continue
        for o in v.get('upOperators') or []:
            if _nm(o) == n:
                return (d0, v.get('type'))
    return None


def _last(n, shop, at):
    at = _vis(at)
    """at 之前最近一条 UP（shop=False）或进店（shop=True）记录。

    🔴 at 是 datetime 时走 _vis（04:00 前当天不算已开池），传 date 则原样用。
    """
    rs = [x for x in _records().get(n, []) if x[0] <= at and (x[2] if shop else True)]
    return max(rs) if rs else None


def _cla_last(n, shop, at):
    """中坚口径的「上一条记录」：**只看 classic 池（迁入后才算）**。

    ⚠️ 2026-12-20 用户（极光）：`_last()` 不分池，把迁入前的轮换池进店/UP 也算了进来，
    导致中坚的 c_shop / c_up 从迁入前起算（极光 cs=954 ← 2024-05-09 轮换池#132），与只由 classic 建的
    `_gaps('cla', …)` 分布对不上。中坚的预测历史一律只用 classic；【上次UP/上次进店】展示仍用 `_last()`。
    """
    at = _vis(at)
    rs = [x for x in _records().get(n, []) if x[1] == 'classic' and x[0] <= at
          and (x[2] if shop else True)]
    return max(rs) if rs else None


def _is_cla_now(n, atd):
    """该员此刻是否已是中坚干员（有迁入日且 ≤ atd）。

    区分两件事：① 中坚干员（迁入后）的预测历史只取 classic（`_cla_last`）；
    ② 标准干员在 future 窗口里按「中坚节奏」套模型（`_txt_up_core(kind='cla')` 由 `_txt_up` 调用）——
    这种还没迁入（CDK 为空），历史要用 `_last()` 全池记录（2026-12-20 仇白变「暂无可靠时间」即误用①）。
    """
    cd = (P._v2_ops().get(n) or {}).get(srv.CDK)
    return bool(cd) and _dd(cd) <= atd


_CLA_POOL = {}


def _cla_pool_dates(r):
    """中坚在册该星级干员的迁移日（升序，缓存）。"""
    if r not in _CLA_POOL:
        ops = P._v2_ops()
        _CLA_POOL[r] = sorted(_dd(v[srv.CDK]) for v in ops.values()
                              if v.get('rarity') == r and not v.get('isLimited') and v.get(srv.CDK))
    return _CLA_POOL[r]


def _cla_pool_at(r, d):
    """d 日已迁入该星级的在册人数。"""
    d = _d(d)
    return sum(1 for x in _cla_pool_dates(r) if x <= d)


def _cla_norm(r, gap, start_d, at, end_d=None):
    """中坚间隔按「当前池 / 区间中点时池」归一（2026-12-20 v2.3.33，塞雷娅）。

    露面/进店间隔 ≈ 365 × 在册人数 / 年位置数；每年迁入一批让池子阶跃扩容。
    SC 6★ 池 21→33→41→48、5★ 38→54→61→68。历史间隔混了 2023 小池时代（短），直接拿来算当前窗口偏早。
    取**区间中点**的在册数（跨迁入的旧周期已在增长中完成，用起点会过度放大）：
    SC 归一后 6★ 进店 p25/p50/p75 770/803/896（理论 365×48/21=834）、露面 344/407/459（理论 417）；
    5★ 进店 970/1023/1061、露面 297/406/441（理论 394）。对比「起点池」：6★进店 916/998/1120、5★ 1200+ 过度放大。
    """
    if not gap:
        return gap
    cur = _cla_pool_at(r, _d(at))
    sd = _d(start_d)
    if end_d is not None:
        mid = _plus(sd, max(0, (_d(end_d) - sd).days) // 2)
    else:
        mid = sd
    p0 = _cla_pool_at(r, mid)
    return int(round(gap * cur / p0)) if p0 else gap


_GAP = {}


def _gaps(fam, r, is_shop, at):
    at = _d(at)
    """间隔分布（池族 × 星级 × UP/进店），只用 at 之前发生的记录。"""
    key = (fam, r, is_shop, at)
    if key in _GAP:
        return _GAP[key]
    types = ('classic',) if fam == 'cla' else STD_POOLS
    h = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        if v.get('type') not in types:
            continue
        d = _dd(v['startDate'])
        if d >= at:
            continue
        for o in v.get('upOperators') or []:
            if is_shop and not o.get('isShop'):
                continue
            if _debut(_nm(o), d):
                continue
            h[_nm(o)].append(d)
    ops = P._v2_ops()
    g = []
    for n, ds in h.items():
        if ops.get(n, {}).get('rarity') != r:
            continue
        ds = sorted(set(ds))
        for a, c in zip(ds, ds[1:]):
            if (c - a).days > 0:
                gap = (c - a).days
                if fam == 'cla':
                    gap = _cla_norm(r, gap, a, at, c)
                g.append(gap)
    g.sort()
    _GAP[key] = g
    return g


def _beyond(g, c):
    """已等 c 天是否已超出历史区间的高段（⇒ 只能说"随时可能"，不能给窗口）。"""
    return bool(g) and c >= g[min(len(g) - 1, int(len(g) * 0.85))]


def _rest_window(g, c, minn=6, hi_p=.75):
    """间隔样本 g、已等 c 天 → 剩余等待的 (p25, p50, hi_p)。

    🔴 2026-12-20 用户（国服阿罗玛）：`2026 年 12 月 ~ 2027 年 6 月` 这种 6 个月宽的直接进店窗
    等于没说。诊断：不是算错，是该格分布右尾极长——5★ 标准池「进店→下次进店」间隔
    n=106，p25/p50/p75 = 322/364/476，p90=672、max=994，最长的 8 条锚点全在 2019-2020
    开服期。她已等 297 天（≈ 历史中位），剩余等待因此从 39 天铺到 207 天，窗宽 168 天。
    ⇒ 右端由 p75 收到 **p65**（`SHOP_SHOP_P`），窗宽压到约 3.7 个月。

    为什么只收进店、不收 UP：UP 窗的覆盖率本来就高（三服 83/80/74%），窗宽中位 4~5 月，
    收右端是纯损失；进店窗才是「宽到没信息量」的那一栏。传参默认 .75 ⇒ 不传的调用点行为不变。

    A/B（at=2025Q1~2026Q3 逐季，只统计有进店记录的重复进店路径）：
      国服 5★ 98.6%→87.5%、国际 92.6%→?、繁中 83.1%→62.1%；
      日历跨度中位从 10/8/13 月 → 8/6/11 月。见方案 §6.0.1u。
    """
    rest = sorted(max(0, x - c) for x in g if x > c)
    if len(rest) < minn:
        return None, len(rest)
    q = lambda p: rest[min(len(rest) - 1, int(len(rest) * p))]
    return (q(.25), q(.50), q(hi_p)), len(rest)


def _tail_hint(g, c, minn=6):
    """首进/首UP 的尾段：已等 c 天时，剩余等待的 (样本数, 最短, 最长)。

    已等得越久，剩下的样本越少、也越挤在短窗口里 —— 这时放弃给时间反而是错的。
    样本数 < minn 就说明「历史到过这个天数的人本来就少」，最长值可直接当作上界用。
    """
    rest = sorted(max(0, x - c) for x in g if x > c)
    if not rest:
        return 0, None, None
    return len(rest), rest[0], rest[-1]


def _shop_hi_p(fam, r):
    """进店窗的右端分位点——**唯一判据**（`_window` 与首进那条 `_rest_window` 都用它）。"""
    return SHOP_RIGHT if (('cla' if fam == 'cla' else 'std'), r) in SHOP_RIGHT_CELLS else .75


def _window(fam, r, is_shop, c, at, shift=True):
    """已等 c 天 → ((p25, p50, 右端), 剩余样本数)。

    🔴 2026-12-20：**5★ 标准池的进店**（`is_shop=True` 且 `('std', 5)`）右端取 p65，
    其余一律 p75。只收这一格的理由见 `_rest_window` / `SHOP_RIGHT_CELLS` 的注释。
    回退开关：`WHO_SHOP_RIGHT=0.75`。

    🔴 **v2.3.60：`SHOP_SHIFT` 内置到本函数**（`is_shop=True` 时默认移位），
    调用方**不再需要自己调 `_shop_shift_win()`**。改之前是「每个消费点记得移位」，
    结果漏了 5 次（v2.3.41 / 45 / 46 / 51，另加「`_window` 本身不带移位」这个默认陷阱），
    每次都让同一件事在两栏给出不同月份。
    现在反向：默认移位，**不该移位的例外显式传 `shift=False`**——漏写的后果从「静默出错」
    变成「值明显偏后」（更容易在回归里看出来）。
    `shift=False` 的合法场景（均不属回测样本）：
      · 迁入临界的「要么标准池/要么中坚池」两说（回测按单一池口径切）。
    另有两条路**压根不经过本函数**（因此也不需传 `shift=False`）：
      · 首进队列 / 首 UP：走 `_first_gaps` + `_rest_window`；
      · 中坚「迁入后尚未进店」：走 `_cla_shop_win_mig`（v2.3.62 起，只用 `_gaps(is_shop=False)`）。
    """
    hi_p = _shop_hi_p(fam, r) if is_shop else .75
    win, ns = _rest_window(_gaps(fam, r, is_shop, at), c, hi_p=hi_p)
    if is_shop:
        win = _shop_shift_win(fam, r, win, ok=shift)
    return win, ns


_COND_GAP = {}


def _cla_cond_gaps(r, kind, atd):
    """中坚（classic）**条件间隔**分布：`kind='shop'` = 普通UP→进店，`'up'` = 普通UP→普通UP。

    与 `_gaps('cla', r, False)`（任意露面→露面）的区别：后者把「下一次是陪跑」与
    「下一次是进店」两类混在一起，而首次进店路径问的恰恰是「**下一次露面就是进店**还有多久」。
    实测（norm, p25/p50/p75）：一般露面 SC5★ 297/406/441 vs up→进店 **250/266/353**，
    EN 303/406/442 vs **238/323/408**，TC 317/411/441 vs **229/303/389**
    ⇒ 混用系统性偏长 50~120 天（`研究/中坚进店窗校准立项-2026-12-24.md` §2.1）。

    口径：只取 classic、只取 atd 之前的记录、锚点与终点都不含实装首出、
    `_cla_norm` 按当前池/区间中点池归一（同 `_gaps`）。`'up'` 这一支六星样本极少
    （SC 5 / EN 3 / TC 0）⇒ `_rest_window(minn=6)` 会返回 None，调用方退回 fallback。
    """
    atd = _d(atd)
    key = (r, kind, atd)
    if key in _COND_GAP:
        return _COND_GAP[key]
    h = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or v.get('type') != 'classic' or not v.get('startDate'):
            continue
        d = _dd(v['startDate'])
        if d >= atd:
            continue
        for o in v.get('upOperators') or []:
            if _debut(_nm(o), d):
                continue
            h[_nm(o)].append((d, bool(o.get('isShop'))))
    ops = P._v2_ops()
    g = []
    for n, seq in h.items():
        if ops.get(n, {}).get('rarity') != r:
            continue
        seq.sort()
        for (d1, s1), (d2, s2) in zip(seq, seq[1:]):
            if s1 or d2 >= atd:
                continue
            gap = (d2 - d1).days
            if gap <= 0:
                continue
            if (s2 and kind == 'shop') or ((not s2) and kind == 'up'):
                g.append(_cla_norm(r, gap, d1, atd, d2))
    g.sort()
    _COND_GAP[key] = g
    return g


_RHYTHM = {}


def _first_rhythm(at):
    """标准池**六星进店位**的「首进」节律（按期，不按天）。

    d ＝ 距上一次「进店位开出首进」的期数（上一期就是首进 ⇒ d=0）。
    三服一致的形态：d=0 只有 4~8%、d=1 26~32%、**d=2 79~88%**、d≥3 80~100%，
    历史最长只空到 5~6 期。返回 (d, 上次首进日期, {d: (期数, 首进数)})。
    """
    at = _d(at)
    if at in _RHYTHM:
        return _RHYTHM[at]
    ps = sorted((_dd(v['startDate']), v) for v in _banners().values()
                if isinstance(v, dict) and v.get('type') == 'double'
                and v.get('startDate') and _dd(v['startDate']) <= at)
    recs = _records()

    def is_first(name, s):
        return not any(x[0] < s and x[2] for x in recs.get(name, []))

    tab = collections.defaultdict(lambda: [0, 0])
    prev, cur, dlast = None, None, None
    for i, (s, v) in enumerate(ps):
        cand = [o for o in (v.get('upOperators') or [])
                if o.get('isShop') and o.get('rarity') == 6]
        if not cand:
            continue
        f = is_first(_nm(cand[0]), s)
        if prev is not None:
            cur = i - prev - 1
            tab[cur][0] += 1
            tab[cur][1] += 1 if f else 0
        if f:
            prev, dlast = i, s
    if prev is not None and len(ps) - 1 == prev:
        cur = -1
    out = (cur, dlast, dict(tab))
    _RHYTHM[at] = out
    return out


_FIRSTUP_Q = {}
_FIRSTUP_H = {}


def _std_firstup_queue(r, atd):
    """标准寻访组「首次 UP 队列」→ [name, ...]（按实装日升序，第 1 位＝队首）。

    口径与 `ops_base.History.firstup_queue()` 完全同一份（v2.3.68 起 who 用它）：
      · 从未在标准寻访组以 UP 身份露过面（实装那期不算，`COOL = STD_POOLS`）；
      · 已实装、未限定、未离开标准池（`ExcludeDate`）；
      · 实装 ≤ 700 天（活跃窗口）。
    ⚠️ v2.3.68 之前 `_txt_up_core` 拿的是 `cla.m.firstup_queue(r)`：
      ① 那是 `History('classic')`，只认 classic 池 ⇒ 队列里全是中坚干员，标准池新人根本不在；
      ② 返回值是 `(实装日, name)` 元组，`n in q` 拿字符串比元组 **恒 False** ⇒ `pos` 永远是 None，
         「队列第 k / N 位」这句从没输出过（仅 2026-12-20 前后短暂存在）。两处一起修。
    """
    key = (r, atd)
    if key not in _FIRSTUP_Q:
        h = _FIRSTUP_H.get(atd)
        if h is None:
            h = _FIRSTUP_H[atd] = P.History('double', P.STD_COOL)
        _FIRSTUP_Q[key] = [n for _d, n in h.firstup_queue(r, atd)]
    return _FIRSTUP_Q[key]


def _shop_head(at, r=6):
    """标准池里「从未进店、未迁出、非限定」的人，按实装日升序（第 1 位＝首进队首）；「未迁出」看 ExcludeDate。"""
    atd = _vis(at)
    ops = P._v2_ops()
    out = []
    for n, v in ops.items():
        if v.get('rarity') != r or v.get('isLimited') or _last(n, True, atd):
            continue
        ex = v.get(srv.EXCL)
        if ex and _dd(ex) <= atd:
            continue
        rel = v.get(srv.REL)
        if rel and _dd(rel) <= atd:
            out.append((_dd(rel), n))
    out.sort()
    return out


def _first_rhythm_span(at, pos, c):
    """六星「从未进店」按首进节律的预计窗口 (lo, hi) —— `_txt_first_rhythm` 与 `_txt_up` 共用。

    · 队首（pos=1）：见方案 §6.0.3c（nd=距上次首进的期数+1；nd≥2 或 已等 c≥700 天 ⇒ 两期内）；
      否则 2~3 期。
    · 第 k 位（k≥2）：**2026-12-19 升级**——旧式 3k−1 ~ 3k+3 来自早年样本，偏晚。
      2024+ 三服实测（距首次进店期数 p25~p90）：k=2 3~6、k=3 5~9、k=4 7~12、k=5 10~15、
      k=6 12~18、k=8 17~24 ⇒ 约 3k−3 ~ 3k 期；k>8 按同一斜率外推。
      （按 d 分层后 pos≥2 的分布几乎不变：前位何时走不影响队列中段的等待形状。）
    """
    d, last_first, tab = _first_rhythm(at)
    nd = (d + 1) if d is not None else 0
    if pos == 1:
        if nd >= 2 or (nd >= 1 and c is not None and c >= 700):
            return _periods_dates(at, 1, 2)
        return _periods_dates(at, 2, 3)
    return _periods_dates(at, max(1, 3 * pos - 3), 3 * pos)


def _first_five_span(at, n, r=5):
    """五星「标准池、从未进店」的首次进店窗口 (lo, hi)：实装→首进的剩余等待分布（同 next_shop）。

    五星没有六星那种池级首进节律（无 d 锁定、每期可有多个首进），沿用 `_first_gaps` + 已等天数 c0。
    """
    atd = _vis(at)
    rel = (P._v2_ops().get(n) or {}).get(srv.REL)
    if not rel:
        return None
    c0 = (atd - _dd(rel)).days
    fg = _first_gaps('std', r, 'shop', atd)
    w, _ns = _rest_window(fg, c0)
    if not w:
        return None
    return _plus(atd, w[0]), _plus(atd, w[2])


def _cla_nord(n, atd):
    """中坚池：自上次中坚「进店」以来该员在中坚池出过几次普通 UP（非进店）。

    中坚的进店周期是按「进店 → 普通 UP × k → 进店」走的（三服一致）：
      六星 k 多为 1（约 87% 下一次露面即进店），五星 k 多为 2（1 次普通 UP 后再露面才进店）；
      自上次进店还没出过普通 UP（nord=0）时，下一次露面几乎一定是普通 UP（进店 0~5%）。
    返回 None 表示没有中坚进店记录。
    """
    recs = [x for x in _records().get(n, []) if x[1] == 'classic' and x[0] < atd]
    shops = [x[0] for x in recs if x[2]]
    if shops:
        base = shops[-1]
    else:
        cd = (P._v2_ops().get(n) or {}).get(srv.CDK)
        if not cd:
            return None
        base = _dd(cd)
    return sum(1 for x in recs if not x[2] and x[0] > base)


def _cla_shop_odds(r, nord, cs):
    """中坚池：在 (星级, nord, 距上次进店 cs 天) 状态下，下一次露面是「直接进店」的经验概率。

    分桶来自三服 classic 历史（每期快照，pooled；见 `研究/中坚进店周期与普通UP-2026-12-19.md`）：
      六星 nord=1：cs<200 46% / 200~350 83% / 350~450 92% / 450~550 99% / ≥550 100%；nord≥2 100%；nord=0 ~3%
      五星 nord≥2 95%；否则 0~20%。
    """
    if nord is None:
        return None
    if r == 6:
        if nord >= 2:
            return 1.0
        if nord == 1:
            if cs < 200:
                return 0.46
            if cs < 350:
                return 0.83
            if cs < 450:
                return 0.92
            if cs < 550:
                return 0.99
            return 1.0
        return 0.03
    if nord >= 2:
        return 0.95
    if nord == 1 and cs >= 650:
        return 0.2
    return 0.05


_CLA_FIRST_SHOP_ODDS = {
    'sc': {(5, 1): 0.39, (5, 2): 0.88, (6, 1): 0.95},
    'en': {(5, 1): 0.55, (5, 2): 0.76, (6, 1): 0.95},
    'tc': {(5, 1): 0.54, (5, 2): 0.88, (6, 1): 0.95},
}


def _cla_first_shop_odds(r, nord):
    """中坚首次路径（迁入后尚未进店、已有 ≥1 次普通 UP）的进店概率；nord 截到 2，见上表。"""
    if not nord:
        return None
    tab = _CLA_FIRST_SHOP_ODDS.get(srv.CODE)
    if not tab:
        return None
    return tab.get((r, min(nord, 2)))


def _cla_first_shop(n, atd):
    """首次路径判定：此刻已是中坚干员、且迁入后尚未在中坚进过店（没有任何 classic 进店记录）。"""
    return _is_cla_now(n, atd) and _cla_last(n, True, atd) is None


def _cla_first_wins(n, r, at, atd):
    """中坚首次路径（迁入后尚未进店、已有 ≥1 次普通 UP）的三条窗口（v2.3.66）。

    返回 `(A, U, B)`：
      · `A` = **直接进店窗**：普通UP→进店的条件间隔，从「距上次普通UP cu 天」起算；
      · `U` = **先陪跑窗**：普通UP→普通UP 的条件间隔（下一次露面仍是普通陪跑）；
      · `B` = **陪跑后再进店**：`U` 叠一个「普通UP→进店」间隔（`_rest_window(cond_shop, 0)`）。
    `A`/`U`/`B` 任一算不出为 None（六星 `'up'` 支样本 SC5/EN3/TC0 ⇒ `U` 多为 None，
    但六星首次路径 p=0.94~0.95 恒走「直接进店」支，用不到 `U`）。
    """
    lu = _cla_last(n, False, at)
    if not lu:
        return None, None, None
    cu = (atd - lu[0]).days
    gs = _cla_cond_gaps(r, 'shop', atd)
    gu = _cla_cond_gaps(r, 'up', atd)
    wall = _gaps('cla', r, False, atd)
    A, _ = _rest_window(gs, cu)
    if not A:
        A, _ = _rest_window(wall, cu)
    U, _ = _rest_window(gu, cu)
    if not U:
        U, _ = _rest_window(wall, cu)
    step, _ = _rest_window(gs, 0)
    if not step:
        step, _ = _rest_window(wall, 0)
    B = None
    if U and step:
        B = (U[0] + step[0], U[1] + step[1], U[2] + step[2])
    return A, U, B


def _cla_first_branch(n, r, at, atd):
    """中坚首次路径的分支三件套：`(kind, p, A, U, B)`（v2.3.66）。

    两栏（`next_up` / `next_shop`）都调它 → 天然「要么都拆、要么都不拆」。
    `kind` 由 `p` 经 `_cla_kind_from_p` 得（阈值唯一一处）；不是首次路径返回 None。
    """
    if not _cla_first_shop(n, atd):
        return None
    nr = _cla_nord(n, atd)
    p = _cla_first_shop_odds(r, nr)
    if p is None:
        return None
    A, U, B = _cla_first_wins(n, r, at, atd)
    return _cla_kind_from_p(p), p, A, U, B


def _cla_kind_odds(n, r, atd, cs):
    """中坚「下次露面是进店」的概率——**首次路径与重复路径各查各的表**（v2.3.66）。

    首次路径没有「上次进店」，`cs`（距上次进店天数）在这个人群里根本没有定义，
    不能拿去查 `_cla_shop_odds` 的 cs 分桶（v2.3.66 前正是把 c_mig 当 cs 传进去，
    6★ 恒落 1.0、5★ 恒落 0.05）。这里在 `_next_kind` / `_shop_prob_p` 两处统一收口，
    保证概率表与 `_cla_shop_win_mig` 的分档用的是同一张表。
    """
    nord = _cla_nord(n, atd)
    if _cla_first_shop(n, atd):
        return _cla_first_shop_odds(r, nord)
    return _cla_shop_odds(r, nord, cs)


def _cla_kind_from_p(p):
    """中坚概率 → 分档（`>=0.75` 直接进店 / `>0.25` 两可 / 其余先陪跑）——**阈值唯一一处**。"""
    if p is None:
        return None
    if p >= 0.75:
        return 'shop'
    if p > 0.25:
        return 'both'
    return 'up'


_NEVERP = {}
_FIRSTK = {}

_UP_SHOP_LAG0 = {
    0: (253, 26),
    1: (141, 48),
    2: (18, 18),
    3: (12, 12),
}
_UP_SHOP_LAG1 = {
    0: (1, 0),
    1: (142, 125),
    2: (127, 127),
    3: (34, 34),
    4: (6, 6),
}
_UP_SHOP_LO, _UP_SHOP_HI = 0.25, 0.65
_UP_SHOP_CERT = 0.95


def _up_shop_prob(r, cpct, lag):
    """标准池六星：给定 (进店到期度 cpct, lag=cs−cu) 时，下一次露面是进店位的经验概率。

    🔴 2026-12-20：**不再接受 upct**。lag==0 时 cu==cs，upct 只是 cpct 在另一个分布上的
    换算、无独立信息；lag>0 时 upct 增量也≈0 且方向不稳。旧的两维查表会互相抵消，
    把「真两可的 34%」和「几乎必进店的 88%」混成 92%，这就是 12-08 误判的根源。
    n<8 时退回该列总体比例；只对六星标定，其他星级返回 None（调用方退回原判据）。
    """
    if r != 6 or cpct is None:
        return None
    i = min(4, int(cpct // 20))
    tab = _UP_SHOP_LAG0 if (lag is not None and lag <= 0) else _UP_SHOP_LAG1
    n, h = tab.get(i, (0, 0))
    if n >= 8:
        return 1.0 * h / n
    tot_n = sum(v[0] for v in tab.values())
    tot_h = sum(v[1] for v in tab.values())
    return (1.0 * tot_h / tot_n) if tot_n else None


def _cla_cbucket(c):
    for i, hi in enumerate((150, 250, 350, 450)):
        if c < hi:
            return i
    return 4


def _cla_never_shop_prob(r, c, atd):
    """中坚池：迁入后一次都没上过中坚（无 classic 记录）的人，已等 c 天后**下一次露面是直接进店**的经验比例。

    2026-12-20（用户看号角）：这类人的上次露面已不可考，不能套 `_cla_shop_odds` 的 nord=0（3%，那只针对
    「上次进店后没再出过普通 UP」的已露面者）。用三服 classic 快照统计：t 时刻仍未露面 → 下一次露面是否进店，
    按距迁入 c 分桶（<150 / 150~250 / 250~350 / 350~450 / ≥450）；桶内 n<8 时退回该服该星级总体比例。
    实测：SC 6★ c 250~350 = 83.3%（20/24）、EN 42%/19%、TC 38%/22%；五星各服 16~25%。
    """
    atd = _d(atd)
    key = (r, atd)
    if key not in _NEVERP:
        ops = P._v2_ops()
        seq = collections.defaultdict(list)
        for v in _banners().values():
            if not isinstance(v, dict) or v.get('type') != 'classic' or not v.get('startDate'):
                continue
            d = _dd(v['startDate'])
            if d >= atd:
                continue
            for o in v.get('upOperators') or []:
                seq[_nm(o)].append((d, bool(o.get('isShop'))))
        snaps = sorted({d for ss in seq.values() for d, _ in ss})
        tab = [[0, 0] for _ in range(5)]
        tot = [0, 0]
        for t in snaps:
            for n, vv in ops.items():
                if vv.get('rarity') != r or vv.get('isLimited'):
                    continue
                cd = vv.get(srv.CDK)
                if not cd:
                    continue
                cd = _dd(cd)
                if cd >= t:
                    continue
                ss = seq.get(n) or []
                if any(d < t for d, _ in ss):
                    continue
                fut = [x for x in ss if x[0] >= t]
                if not fut:
                    continue
                k = _cla_cbucket((t - cd).days)
                tab[k][1] += 1
                tot[1] += 1
                if fut[0][1]:
                    tab[k][0] += 1
                    tot[0] += 1
        _NEVERP[key] = (tab, tot)
    tab, tot = _NEVERP[key]
    a, b = tab[_cla_cbucket(c)]
    if b >= 8:
        return 1.0 * a / b
    return (1.0 * tot[0] / tot[1]) if tot[1] else None


def _first_kind_gaps(r, want_shop, atd):
    """中坚：迁入 → 首次露面的间隔，但**只取首次露面是直接进店 / 普通 UP 的那部分**。

    与 `_first_gaps('cla', r, 'shop')` 不同：后者是「迁入→第一次进店」（可先是普通 UP 再进店）；
    这里要的是「下一次露面若为进店 / 普通 UP」的条件窗口，供未露面者的两可句用。
    """
    atd = _d(atd)
    key = (r, want_shop, atd)
    if key in _FIRSTK:
        return _FIRSTK[key]
    h = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or v.get('type') != 'classic' or not v.get('startDate'):
            continue
        d = _dd(v['startDate'])
        if d >= atd:
            continue
        for o in v.get('upOperators') or []:
            h[_nm(o)].append((d, bool(o.get('isShop'))))
    ops = P._v2_ops()
    out = []
    for n, ss in h.items():
        vv = ops.get(n) or {}
        if vv.get('rarity') != r or vv.get('isLimited'):
            continue
        cd = vv.get(srv.CDK)
        if not cd:
            continue
        cd = _dd(cd)
        if cd >= atd:
            continue
        ss = sorted(x for x in ss if x[0] >= cd)
        if ss and bool(ss[0][1]) == want_shop:
            out.append(_cla_norm(r, (ss[0][0] - cd).days, cd, atd, ss[0][0]))
    out.sort()
    _FIRSTK[key] = out
    return out


def _cla_kind_win(r, want_shop, c, atd):
    """首次露面类型条件窗 → (win, 尾段文本)；都无则 (None, None)。"""
    g = _first_kind_gaps(r, want_shop, atd)
    w, _ns = _rest_window(g, c)
    if w:
        return w, None
    tn, _, tmx = _tail_hint(g, c)
    if tmx is not None:
        return None, _tail_range_txt(atd, tmx)
    return None, None


_ORD2SHOP = {}


def _first_ord_to_shop_q(r, atd):
    """中坚：迁入后首次露面是**普通 UP** 的人，从首次普通 UP 到首次进店的间隔分位（p25/p50/p75，Kaplan-Meier + 池容量归一）。

    2026-12-20（夜半）：中坚五星要先出 2 次普通 UP 才到店（nord≥2 才 90~100% 直接进店），
    所以「下次进店」不能只看迁入→首进分布，得把「先普通 UP」这段间隔接在首次露面之后。

    ⚠️ 2026-12-20 用户两条修正：
    1. 右删失：只统计已完成会低估（SC 5★ 截断 2025-06→2026-12：252/364/448 → 266/378/490）⇒ 用 KM，
       首次普通 UP 已发生但截至 atd 未进店的按删失日计。
    2. 右移**不均匀、每年中坚迁入时跳一档**（用户）：经典池位置固定（每期 2 六星 / 3 五星、每年约 21 期），
       露面间隔 ≈ 365 × 在册中坚人数 / 年位置数；每年迁入一批 ⇒ 池子扩容一次、周期上台阶。
       SC 5★ 在册 38→54(+16)→61(+7)→68(+7)，半年度露面间隔中位 224→322→378 天，与 365×池/63 吻合。
       ⇒ 把每条历史间隔按「当前池 / 当时池」缩放后再 KM（用当前池，不预支下一批迁入）。
       实测 SC 5★：raw KM 280/406/490 → 池归一 **458/688/802**；SC 6★ raw 168/224/294 → 326/407/480。
    """
    atd = _d(atd)
    key = (r, atd)
    if key in _ORD2SHOP:
        return _ORD2SHOP[key]
    h = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or v.get('type') != 'classic' or not v.get('startDate'):
            continue
        d = _dd(v['startDate'])
        if d >= atd:
            continue
        for o in v.get('upOperators') or []:
            h[_nm(o)].append((d, bool(o.get('isShop'))))
    ops = P._v2_ops()
    pool_dates = sorted(_dd(v.get(srv.CDK)) for v in ops.values()
                        if v.get('rarity') == r and not v.get('isLimited') and v.get(srv.CDK))
    def pool_at(d):
        return sum(1 for x in pool_dates if x <= d)
    cur_pool = pool_at(atd)
    data = []
    for n, ss in h.items():
        vv = ops.get(n) or {}
        if vv.get('rarity') != r or vv.get('isLimited'):
            continue
        cd = vv.get(srv.CDK)
        if not cd:
            continue
        cd = _dd(cd)
        if cd >= atd:
            continue
        ss = sorted(x for x in ss if cd <= x[0] < atd)
        if not ss or ss[0][1]:
            continue
        t0 = ss[0][0]
        shops = [x[0] for x in ss if x[1] and x[0] > t0]
        end_d = shops[0] if shops else atd
        mid = _plus(t0, (end_d - t0).days // 2)
        p0 = pool_at(mid)
        fac = (1.0 * cur_pool / p0) if p0 else 1.0
        if shops:
            data.append((int(round((shops[0] - t0).days * fac)), 1))
        else:
            data.append((int(round((atd - t0).days * fac)), 0))
    data.sort()
    q = None
    n_ev = sum(d[1] for d in data)
    if n_ev >= 6:
        n_risk = len(data)
        S = 1.0
        pts = []
        i = 0
        while i < len(data):
            t = data[i][0]
            d = c = 0
            while i < len(data) and data[i][0] == t:
                if data[i][1]:
                    d += 1
                else:
                    c += 1
                i += 1
            if d:
                S *= (1.0 - d / n_risk)
                pts.append((t, S))
            n_risk -= (d + c)

        def kq(p):
            target = 1.0 - p
            for t, sv in pts:
                if sv <= target + 1e-12:
                    return t
            return None
        a, b_, c_ = kq(.25), kq(.50), kq(.75)
        if a is not None and b_ is not None and c_ is not None:
            q = (a, b_, c_)
    _ORD2SHOP[key] = q
    return q

def _txt_first_rhythm(n, at, c):
    """六星「从未进店」的时间：池级首进节律（d）× 等待天数 / 队列位次。

    三服 d=2 起就该开（79~88%）；d=1 时还要看等待多久——<700 天只有 4~17%，
    ≥700 天升到 44~63%。第 k 位按 3k−3 ~ 3k 期（2024+ 分位），时间一律给月份范围。

    2026-12-19（用户定）：时间一律换成**月份范围**（`_periods_span`），不写期数。
    """
    q = [x[1] for x in _shop_head(at, 6)]
    if n not in q:
        return None
    pos = q.index(n) + 1
    d, last_first, tab = _first_rhythm(at)
    nd = (d + 1) if d is not None else 0
    hi = max(tab) if tab else 6
    s0, s1 = _first_rhythm_span(at, pos, c)
    sp = _mspan(s0, s1)
    if pos == 1:
        if nd == 0:
            lf = ('%s' % last_first.isoformat()) if last_first else '上一期'
            return ('首进队首；上一期（%s）刚出现首次进店，预计在 %s会进店' % (lf, sp))
        if nd >= 3:
            return ('首进队首；已连续 %d 期未出现首次进店（历史最多 %d 期），'
                    '预计在 %s会进店' % (nd, hi, sp))
        if nd == 2:
            return ('首进队首；已连续 2 期未出现首次进店，预计在 %s会进店' % sp)
        if c >= 700:
            sep = '一' if nd == 1 else str(nd)
            lf = ('%s开启' % last_first.isoformat()) if last_first else '—'
            return ('首进队首；上个首进（%s）刚隔%s期；按历史规律，四到六成会在两期内进店，'
                    '预计在 %s，机会不小' % (lf, sep, sp))
        return '首进队首；已连续 1 期未出现首次进店，预计在 %s会进店' % sp
    return ('首进队列第 %d / %d 位；预计在 %s' % (pos, len(q), sp))


def _next_period_start(at):
    """标准轮换池「下一期」开启日：取库里**不晚于 at** 的最后一个 double 池开始日，再每 14 天推到 at 之后。

    ⚠️ v2.3.74 修：原写法取 `max(全部 double 池)`（含 at 之后才开的那些），在**历史时点**
    （回测 `--at 2025-01-01`）上会把「下一期」锚成 2027 年，首进队列窗口整体跑到两年后
    （烛煌那类 pos≤3 的回测命中因此掉到 26%）。实盘（at 在最新之后）两种写法结果相同，
    所以此前没暴露。这里按 `at` 截止取，与其余分布一律「只用 at 之前记录」同口径。
    """
    at = _d(at)
    ds = [_dd(v['startDate']) for v in _banners().values()
          if isinstance(v, dict) and v.get('type') == 'double' and v.get('startDate')
          and _dd(v['startDate']) <= at]
    if not ds:
        return at + datetime.timedelta(days=7)
    d = max(ds)
    while d <= at:
        d += datetime.timedelta(days=14)
    return d


def _periods_dates(at, lo=1, hi=None):
    """从下一期起的第 lo~hi 期 → (起始日, 结束日)。"""
    hi = lo if hi is None else hi
    d0 = _next_period_start(at)
    a = d0 + datetime.timedelta(days=14 * max(0, lo - 1))
    b = d0 + datetime.timedelta(days=14 * hi - 1)
    return a, b


def _periods_span(at, lo=1, hi=None):
    """从下一期起的第 lo~hi 期 → 月份范围（lo=1 就是下一期；不写期数，见 7.1）。"""
    a, b = _periods_dates(at, lo, hi)
    return _mspan(a, b)


def _first_gaps(fam, r, mode, at):
    at = _d(at)
    """「实装(中坚为迁入) → 首次 UP/进店」的天数分布。

    从未发生过的人不能用「间隔」估——他还没有过一个间隔。用这条分布才对。
    """
    key = ('first', fam, r, mode, at)
    if key in _GAP:
        return _GAP[key]
    types = ('classic',) if fam == 'cla' else STD_POOLS
    h = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        if v.get('type') not in types:
            continue
        d = _dd(v['startDate'])
        if d >= at:
            continue
        for o in v.get('upOperators') or []:
            if mode == 'shop' and not o.get('isShop'):
                continue
            if _debut(_nm(o), d):
                continue
            h[_nm(o)].append(d)
    ops = P._v2_ops()
    out = []
    for n, ds in h.items():
        v = ops.get(n) or {}
        if v.get('rarity') != r:
            continue
        base = v.get(srv.CDK) if fam == 'cla' else v.get(srv.REL)
        if not base:
            continue
        b0 = _dd(base)
        ds = sorted(x for x in set(ds) if x >= b0)
        if ds:
            gap = (ds[0] - b0).days
            if fam == 'cla':
                gap = _cla_norm(r, gap, b0, at, ds[0])
            out.append(gap)
    out.sort()
    _GAP[key] = out
    return out


def _is_near_win(win, at, cut=None, floor=None):
    """窗口起点是否就在当月（截断规则同 `_when`）——决定「本月内就有」的近句还是「下次还很久」。

    2026-12-20 用户：文案统一成月份区间、不再写「近 N 个月」，所以改按日期判而不是看文本前缀。
    """
    at = _d(at)
    if not win:
        return False
    a = _plus(at, win[0])
    if cut is not None:
        cut = _d(cut)
        if a > cut:
            a = cut
    if floor is not None:
        floor = _d(floor)
        if a < floor:
            a = floor
    return (a.year, a.month) == (at.year, at.month)


def _when(win, at, cut=None, floor=None):
    """(p25, p50, p75) → 月份区间（如 `2026 年 12 月 ~ 2027 年 2 月`；同一月则 `2027 年 1 月`）。

    2026-12-19：不用带「几」的模糊代词；2026-12-20 用户：统一月份区间，不再写「近 N 个月」。
    区间右端统一补 WIN_PAD 天（远期队列系统性偏早，见 WIN_PAD 注释）。
    cut（可选）：把展示区间截到该日（迁入前口径不外溢过迁入节点）。
    floor（可选，v2.3.64）：把展示区间**左端抬到**该日（中坚段不得早于迁入日）
    ——与 cut 对称：整段在 floor 之前 ⇒ 该口径下没有窗口，返回 None。

    🔴 **cut 只在窗口真有部分落在 cut 之前时才截**（v2.3.45 修）。
    原实现是「整段在 cut 之后 ⇒ `a = b = cut`」，等于把一个 4 个月长的窗口压成截断当月，
    凭空造出「2027 年 4 月进店」这种断言——SC 子月/晓歌/斥罪/火哨 都因此被写成
    `next_up` 说 4 月进店、`next_shop` 完全没提。整段在 cut 之后应该是**空区间**（返回 None）：
    这个口径下本来就没有落在迁入前的进店机会，该由调用方换口径（中坚池）而不是硬塞一个月。
    """
    at = _d(at)
    if not win:
        return None
    a = _plus(at, win[0])
    b = _plus(at, win[2] + WIN_PAD)
    if cut is not None:
        cut = _d(cut)
        if a > cut:
            return None
        if b > cut:
            b = cut
    if floor is not None:
        floor = _d(floor)
        if b < floor:
            return None
        if a < floor:
            a = floor
    return _mspan(a, b)


def _win_txt(win, at, cut=None, floor=None):
    """窗口 → 文案（与 _when 同口径，右端同样补 WIN_PAD；cut/floor 见 _when）。"""
    return _when(win, at, cut, floor=floor)


_RSTATE = None


def _rstate():
    global _RSTATE
    if _RSTATE is None:
        import single_rerun_window as RW
        _RSTATE = RW.rerun_state()
    return _RSTATE


def _rerun(n, at):
    at = _d(at)
    """(kind, 预计复刻日, 队列位次)。kind: head / queued / done / never / none

    ⚠️ 2026-12-20（用户：国服撷英调香师的下次UP，应该像缇缇那样提及单六复刻吧？）
      原来只匹配 `six`（六星），**五星「活动新五星」(`fresh5`) 根本不在队列里** ⇒ 五星
      永远不会提复刻池。但复刻时活动新五星留任 70/70（《单六寻访非首发五星》§0），
      与六星一样必定在复刻池露面；无关老五星则 26/26 被换掉，不能算。
      ⇒ 判据与 `blocked_at()` 的 `names = six + fresh5` 保持同一份。
    """
    st = _rstate()
    acts = sorted(((x['first'] or '', k) for k, x in st.items()
                   if n in x['six'] or n in x['fresh5']))
    if not acts:
        return ('none', None, 0)
    act = acts[0][1]
    x = st[act]
    if x.get('rerun'):
        return ('done', None, 0)
    if x.get('can') is False:
        return ('never', None, 0)
    q = sorted((y['first'], k) for k, y in st.items()
               if y.get('can') and y.get('first') and not y.get('rerun'))
    names = [k for _, k in q]
    if act not in names:
        return ('queued', None, 0)
    rank = names.index(act) + 1
    import single_rerun_window as RW
    if rank > 1:
        return ('queued', RW.activity_est(act, st), rank)
    _, info = RW.blocked_at(at, state=st)
    a, b = _dd(info['est_from']), _dd(info['est_to'])
    return ('head', a + datetime.timedelta(days=(b - a).days // 2), 1)


_MIG_HIST = None


_LIM_NAMES = None
_MIG_GROUPS = None


def _lim_names():
    """本服「限定寻访」（limspr/limcel/limsum）里出现过的干员名：用来识别「限定池首发组」。"""
    global _LIM_NAMES
    if _LIM_NAMES is None:
        st = set()
        for v in _banners().values():
            if isinstance(v, dict) and v.get('type') in ('limspr', 'limcel', 'limsum'):
                for o in v.get('upOperators') or []:
                    n = _nm(o)
                    if n:
                        st.add(n)
        _LIM_NAMES = st
    return _LIM_NAMES


def _mig_groups():
    """未迁入、非限定干员 → 按**国服实装日**分的「首发卡池组」升序（三服同一份内容序，47 组）。

    · 组＝同国服实装日的常驻首发；现行每组正好 6★+5★ 一对。同日五六星绝不跨批（三服 0 例外）。
    · 不能按本服实装日排：EN/TC 有时与国服顺序不同（例 EN 鸿雪早于多萝西实装），但迁入跟内容走。
    · 'limited' 标记该组是否出在限定寻访（含当期陪跑的常驻五六星）。
    """
    global _MIG_GROUPS
    if _MIG_GROUPS is None:
        g = collections.defaultdict(list)
        for v in P._v2_ops().values():
            n = v.get('scName')
            if not n or v.get(srv.CDK) or v.get(srv.EXCL) or v.get('isLimited'):
                continue
            sc = str(v.get('scReleaseDate') or '')[:10]
            if sc:
                g[sc].append(n)
        lim = _lim_names()
        _MIG_GROUPS = [dict(date=d, names=sorted(ns), limited=any(x in lim for x in ns))
                       for d, ns in sorted(g.items())]
    return _MIG_GROUPS


def _mig_hist():
    """历次中坚迁入批次：[(批次日, 本批组数)] 升序（组按国服实装日）。"""
    global _MIG_HIST
    if _MIG_HIST is None:
        g = collections.defaultdict(set)
        for v in P._v2_ops().values():
            cd = v.get(srv.CDK)
            sc = str(v.get('scReleaseDate') or '')[:10]
            if cd and sc and v.get('scName') and not v.get('isLimited'):
                g[str(cd)[:10]].add(sc)
        _MIG_HIST = sorted((_dd(d), len(s)) for d, s in g.items())
    return _MIG_HIST


def _mig_cut(r=None):
    """下一批的预计组容量：本服近两批组数的较大值（SC 8 / EN 7 / TC 8）；参数 r 仅兼容旧调用。"""
    rows = _mig_hist()
    if not rows:
        return 7
    vals = [n for _, n in rows[-2:]]
    return max(vals) if vals and max(vals) > 0 else 7


def _mig_next_date(at, step=1):
    """第 step 批（1=下一批）迁入的预估日。

    · 库里已有、晚于 at 的批次日先用（回溯查询不穿越）；
    · 走完以后按本服最近一次批次日的「下一年同月同日」顺延（年度节奏，各服月份不同）。
    """
    rows = _mig_hist()
    if not rows:
        return None
    at = _d(at)
    dates = sorted(d for d, _ in rows)
    last = dates[-1]
    fut = [d for d in dates if d > at]
    if len(fut) >= step:
        return fut[step - 1]
    extra = step - len(fut) if fut else step
    base_year = fut[-1].year if fut else last.year
    y = base_year + extra
    try:
        return last.replace(year=y)
    except ValueError:
        return datetime.date(y, last.month, 28)


def _mig_boundaries(groups=None):
    """「限定池首发组」之前的累计组数边界（升序，排除 0）——历批都止于限定池组前。"""
    groups = groups if groups is not None else _mig_groups()
    return [i for i, g in enumerate(groups) if g['limited'] and i >= 1]


def _mig_cutoff(step):
    """第 step 批结束时的累计组数：容量步进后贴到最近的「限定池前」边界（并列取较晚）。"""
    groups = _mig_groups()
    bounds = _mig_boundaries(groups)
    cap = _mig_cut()
    cum = 0
    for _ in range(max(1, step)):
        target = cum + cap
        cand = [b for b in bounds if b > cum]
        if cand:
            cum = min(cand, key=lambda b: (abs(b - target), -b))
        else:
            cum = target
    return min(cum, len(groups))


def _mig_step(rk):
    """组位次 → 第几批迁入（1=下一批）。"""
    for k in range(1, 12):
        if rk <= _mig_cutoff(k):
            return k
    return 12


def _migrate(n):
    """(组位次, 组总数)：未迁入非限定干员按「国服实装日组」排队（同组 5★+6★ 同批，2026-12-19 改）。"""
    v = P._v2_ops().get(n) or {}
    if v.get(srv.CDK) or v.get(srv.EXCL) or v.get('isLimited'):
        return None, 0
    for i, g in enumerate(_mig_groups(), 1):
        if n in g['names']:
            return i, len(_mig_groups())
    return None, 0


def _mig_rank(n):
    """(本星级位次, 本星级未迁入总数)：**文案展示用，六星 / 五星各排各的队**（2026-12-19 用户定）。

    · 队序＝`_mig_groups()` 组序，同组内按名；组只是「同批」单元，不拿来计数。
    · 三服现行每组 1×6★+1×5★ 共 47 组 ⇒ 各星级各 47 人，位次数值与组位次相同，但口径独立。
    · 批次判定仍用组位次（`_migrate` / `_mig_step`），这里是纯展示。
    """
    v = P._v2_ops().get(n) or {}
    r = v.get('rarity')
    if not r:
        return None, 0
    ops = P._v2_ops()
    seen = 0
    hit = None
    for g in _mig_groups():
        same = [x for x in g['names'] if (ops.get(x) or {}).get('rarity') == r]
        if n in same and hit is None:
            hit = seen + same.index(n) + 1
        seen += len(same)
    return hit, seen


class Cla(object):
    """中坚甄选：缺席 k 次 → 下一次入选的条件概率。"""

    def __init__(self, at):
        at = _d(at)
        self.m = P.History('classic')
        idx = [i + 1 for i, v in enumerate(self.m._full) if _dd(v['startDate']) <= at]
        self.m.truncate(idx[-1] if idx else 0)
        vs = sorted([v for v in _banners().values()
                     if isinstance(v, dict) and v.get('type') == 'clafes'
                     and v.get('startDate') and _dd(v['startDate']) <= at],
                    key=lambda v: v['startDate'])
        self.vs = vs
        self.inb = [set(_nm(o) for o in v['upOperators']) for v in vs]
        self.starts = [_dd(v['startDate']) for v in vs]
        self.C = {r: self._curve(r) for r in (6, 5)}

    def _curve(self, r):
        stat = collections.defaultdict(lambda: [0, 0])
        for n in [x for x in self.m.cd if self.m.byname.get(x, {}).get('rarity') == r]:
            cd = _dd(self.m.cd[n])
            miss = 0
            for i, s in enumerate(self.inb):
                if self.starts[i] < cd:
                    continue
                b = stat[miss]
                b[1] += 1
                if n in s:
                    b[0] += 1
                    miss = 0
                else:
                    miss += 1
        return stat

    def state(self, n):
        r = self.m.byname[n]['rarity']
        cd = _dd(self.m.cd[n])
        hist = [i + 1 for i in range(len(self.vs))
                if self.starts[i] >= cd and n in self.inb[i]]
        eligible = [i + 1 for i in range(len(self.vs)) if self.starts[i] >= cd]
        miss = (len([x for x in eligible if x > hist[-1]]) if hist else len(eligible))
        out = []
        for d in range(0, 3):
            a, b = self.C[r].get(miss + d, [0, 0])
            out.append((a / b if b else None, b))
        return r, miss, out


def _future_hit(n, at, shop=None):
    """at 之后、库里已有但**还没开**的卡池（＝已官宣未开启）里有没有该员。

    🔴 04:00 栅栏：开池日 04:00 之前的查询，当天那条仍未开启 ⇒ 算「已官宣」。
    """
    at = at if isinstance(at, datetime.datetime) else datetime.datetime.combine(
        _d(at), datetime.time(12, 0), tzinfo=TZ)
    hits = []
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        d = _dd(v['startDate'])
        sdt = datetime.datetime.combine(d, datetime.time(4, 0), tzinfo=TZ)
        if sdt <= at:
            continue
        for o in v.get('upOperators') or []:
            if _nm(o) != n:
                continue
            if shop is True and not o.get('isShop'):
                continue
            if shop is False and o.get('isShop'):
                continue
            hits.append((d, v.get('type')))
    return min(hits) if hits else None


_REL_LAG = {}


def _rel_lag():
    """本服相对国服「实装日」的滞后（天）：近 12 个已实装批次的中位，取 p25/p50/p75。

    同批干员（同一国服实装日）先去重成批次，避免一次多干员的卡池重复计权。
    返回 (p25, p50, p75)；样本不足或本服＝国服时返回 None。
    """
    if srv.CODE == 'sc':
        return None
    if srv.CODE in _REL_LAG:
        return _REL_LAG[srv.CODE]
    batches = collections.defaultdict(list)
    for v in P._v2_ops().values():
        sc = v.get('scReleaseDate')
        rd = v.get(srv.REL)
        if not sc or not rd:
            continue
        lag = (_dd(rd) - _dd(sc)).days
        if lag >= 0:
            batches[str(sc)[:10]].append(lag)
    rows = sorted((d, sorted(x)[len(x) // 2]) for d, x in batches.items())[-12:]
    lags = sorted(x[1] for x in rows)
    out = None
    if len(lags) >= 4:
        q = lambda qq: lags[max(0, min(len(lags) - 1, int(len(lags) * qq)))]
        out = (q(.25), q(.50), q(.75))
    _REL_LAG[srv.CODE] = out
    return out


def _rel_span(v, atd):
    """某干员在本服的实装月份范围 (date, date)；已实装或估不出时返回 None。"""
    rel = v.get(srv.REL)
    if rel:
        rd = _dd(rel)
        return (rd, rd) if rd > atd else None
    sc = v.get('scReleaseDate')
    if not sc:
        return None
    scd = _dd(sc)
    if atd < scd:
        return (scd, scd)
    st = _rel_lag()
    if not st:
        return None
    return (scd + datetime.timedelta(days=st[0]), scd + datetime.timedelta(days=st[2]))


def _not_yet(n, atd):
    """该员在本服**尚未实装**时返回一句实装时间文案（实装日期范围），否则 None。

    判定顺序（v2.3.72，用户 12-25：「像国际服的珊比这类干员，operators.json 里面已经
    写入了国际服实装日期，单干员预测可以直接拿来用」）：
    · **本服实装日已给出**（`operators.json` 的 `enReleaseDate` / `tcReleaseDate`）且在未来
      ⇒ 直接用它（不精确到日，见方案 7.1）。**先于任何估算**——限定干员也一样，
      原先限定分支抢在 rel 之前「照抄同期常驻」，自己明明有日期却被 sibling 盖住。
    · 本服没有实装日 · 限定干员 ⇒ **照抄同期（同国服实装日）常驻干员的预计实装月份**
      （2026-12-19 用户定；限定与同批常驻历史 100% 同日实装）。
    · 本服没有实装日 · 非限定 ⇒ 用国服实装日 + 本服近 12 批实装滞后（p25~p75）估月份范围
    · 国服也还没实装 ⇒ 给国服月份
    """
    v = P._v2_ops().get(n) or {}
    rel = v.get(srv.REL)
    if rel:
        rd = _dd(rel)
        if rd > atd:
            return '尚未实装（%s 实装）' % rd.isoformat()
        return None
    if v.get('isLimited'):
        sc = v.get('scReleaseDate')
        if sc:
            sc10 = str(sc)[:10]
            sibs, spans, exact_rel = [], [], []
            for k, w in P._v2_ops().items():
                if k == n or w.get('isLimited'):
                    continue
                wsc = w.get('scReleaseDate')
                if wsc and str(wsc)[:10] == sc10:
                    sibs.append(w)
                    sp = _rel_span(w, atd)
                    if sp:
                        spans.append(sp)
                    if w.get(srv.REL) and _dd(w.get(srv.REL)) > atd:
                        exact_rel.append(_dd(w.get(srv.REL)))
            if exact_rel and len(exact_rel) == len(sibs) and len(set(exact_rel)) == 1:
                return '尚未实装（%s 实装）' % exact_rel[0].isoformat()
            if spans:
                a = min(x[0] for x in spans)
                b = max(x[1] for x in spans)
                if b < atd:
                    return '尚未实装；已到本服实装窗口（等官方公布）'
                return '尚未实装（预计 %s实装）' % _mspan(max(a, atd), b)
    sc = v.get('scReleaseDate')
    if not sc:
        return None
    scd = _dd(sc)
    if atd < scd:
        return '尚未实装（国服 %s 实装）' % scd.isoformat()
    st = _rel_lag()
    if not st:
        return '尚未实装；暂无实装日期'
    a = scd + datetime.timedelta(days=st[0])
    b = scd + datetime.timedelta(days=st[2])
    if b < atd:
        return '尚未实装；按国服实装节奏推算，已到本服实装窗口（等官方公布）'
    return ('尚未实装；按国服 %s实装与外服实装节奏推算，预计 %s实装'
            % (_mspan(scd, scd), _mspan(max(a, atd), b)))


def _span_txt(s, e):
    """池内只说开始日（12-08 用户定：对外不写 04:00~03:59 这类时刻区间）。

    内部判「是否在池内」仍按 04:00 / 03:59 栅栏（见 _pool_span），但那是对外不必
    交代的换算细节；报「2026-11-26 开启」就够用。e 保留是为了调用点不必改。
    """
    return '%s 开启' % s.isoformat()


def _pool_span(n, at, shop=None, active=False):
    """含 n 的卡池 -> (start, end, type, is_shop)。

    active=True 只认「at 落在 开始日 04:00 ~ 结束日 03:59 之内」的那一个；
    默认取 at 之前最近的一个（含刚结束）。
    """
    at = at if isinstance(at, datetime.datetime) else datetime.datetime.combine(
        _d(at), datetime.time(12, 0), tzinfo=TZ)
    cand = []
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        s0 = _dd(v['startDate'])
        e0 = _dd(v.get('endDate') or v['startDate'])
        sdt = datetime.datetime.combine(s0, datetime.time(4, 0), tzinfo=TZ)
        edt = datetime.datetime.combine(e0, datetime.time(4, 0), tzinfo=TZ)
        if active and not (sdt <= at < edt):
            continue
        if sdt > at:
            continue
        for o in v.get('upOperators') or []:
            if _nm(o) != n:
                continue
            if shop is True and not o.get('isShop'):
                continue
            if shop is False and o.get('isShop'):
                continue
            if _debut(n, s0):
                continue
            cand.append((s0, e0, v.get('type'), bool(o.get('isShop'))))
            break
    return max(cand, key=lambda x: x[0]) if cand else None


def _mig_note(n, at, kind, wend=None):
    """迁入中坚对后续节奏的影响 —— 仅当预测窗口会跨过迁入日时才写。"""
    if kind == 'cla':
        return ''
    at = _d(at)
    wend = _d(wend) if wend else None
    rk, tot = _migrate(n)
    if not rk:
        return ''
    step = _mig_step(rk)
    if step > 2:
        return ''
    md = _mig_next_date(at, step)
    if not md or (wend and wend < md):
        return ''
    if step == 1:
        return '（%d 年 %d 月会迁入中坚，此后明显变慢）' % (md.year, md.month)
    return '（约 %d 年 %d 月迁入中坚，此后明显变慢）' % (md.year, md.month)


def _ym(d):
    """date → '2027 年 3 月'（月份口径，同 _mspan 的单月写法）。"""
    return '%d 年 %d 月' % (d.year, d.month)


def _span_dates(win, at):
    """窗口 (p25,p50,p75) → (起点日, 展示右端日)（右端同 _when 补 WIN_PAD）。"""
    atd = _vis(at)
    return _plus(atd, win[0]), _plus(atd, win[2] + WIN_PAD)


def _mig_date(n, at, kind):
    """标准干员预计迁入中坚的日期（按位次 ÷ 每批容量推批次）；不适用 → None。

    2026-12-19 用户定：窗口起点已在迁入日后 ⇒ 直接按中坚池口径；迁入日在窗口内 ⇒ 两种都说。
    """
    if kind != 'std':
        return None
    rk, tot = _migrate(n)
    if not rk:
        return None
    return _mig_next_date(at, _mig_step(rk))


def _up_lead(n, at):
    """下次UP 的前缀（只在「正在 UP 中」时有）。

    🔴 2026-12-20 用户：「刚刚结束 UP 不用再在预测文案里写出来」。理由：这句话是**已知事实**，
    已经在【上次UP】里写过了；预测字段只该说「接下来会怎样」，把刚结束的事再报一遍是噪音。
    （`next_shop` 的「刚刚进过店」暂保留，用户只点了 UP 这一条。）
    """
    cur = _pool_span(n, at, active=True)
    if cur:
        return '正在 UP 中（%s）；' % _span_txt(cur[0], cur[1])
    return ''


def _shop_lead(n, at):
    """下次进店 的前缀（只在「正在进店位」时有）。

    🔴 2026-12-20 用户：「刚刚进过店（… 收池）；」也去掉（同 `_up_lead` 的「刚刚结束 UP」）。
    理由一致：那是已知事实，【上次进店】已经写过了；预测字段只讲接下来会怎样。
    """
    cur = _pool_span(n, at, shop=True, active=True)
    if cur:
        return '正在进店位（%s）；' % _span_txt(cur[0], cur[1])
    return ''


def _body_after(txt, lead):
    """剥掉前缀 lead 与拼接用的相对短语，供迁入两说把两段正文接起来。

    剥两类：
      · 「下次还很久，」（历史句式，v2.3.50 后已不再产出，保留做历史库兼容）；
      · 「下次预计 」（v2.3.53）。🔴 必须剥：迁入两说会拼成
        `预计要么是标准池：下次预计 2027 年 3~4 月；要么是中坚池：下次预计 …`，
        同一个「下次预计」出现两遍。外层已经有一个「下次预计」了。
    """
    b = txt[len(lead):] if lead and txt.startswith(lead) else txt
    for q in ('下次还很久，', '下次预计 ', '下次预计'):
        if b.startswith(q):
            b = b[len(q):]
            break
    return b


def _shop_prob_p(fam, r, n, atd, c, cs):
    """`_next_kind` 用的那个概率 p（六星查表 / 中坚查 nord / 非六星 None）。

    单独抽出来是为了让文案层能拿到数值——`_shop_first_txt_p()` 要按 p 决定
    写「为进店」还是「大概率为进店」。与 `_next_kind` 内部走同一套查法，
    改阈值时两处自动一致。
    """
    if fam == 'cla':
        return _cla_kind_odds(n, r, atd, cs)
    gg = _gaps(fam, r, True, atd)
    cpct = 100.0 * sum(1 for x in gg if x <= cs) / len(gg) if gg else 0.0
    lag = (cs - c) if (cs is not None and c is not None) else None
    return _up_shop_prob(r, cpct, lag)


def _next_kind(fam, r, n, atd, c, cs, win, sw, _cut=None):
    """「下一次露面」到底是普通 UP 还是进店 —— **唯一判据**，两栏共用。

    🔴 2026-12-20 用户：「现行算法会不会产生【一边拆，一边不拆】的情况？最理想是天然形成
    【要么都拆，要么都不拆】，不需要靠强行同步」。审计结论：**会**，实测 2 例
    （SC 圣约送葬人、白铁）——判据原先只写在 `_txt_up_core` 里，`_txt_shop_core` 完全不知道
    它存在，于是 `next_up` 拆成「普通 UP / 进店」两支，`next_shop` 却仍只给一个窗口。
    这跟 v2.3.47 的 `_pool_split` 同一类病：判据散在多处，改一处漏一处。

    本函数把判据提成纯函数，**两栏各自调它、传同一组输入**，天然同步（不是事后对齐）。

    返回：
      'shop'  —— 下次露面就是进店（概率高，或进店窗整段早于 UP 窗）
      'up'    —— 下次露面几乎必然普通 UP（进店还没到期）
      'both'  —— 真两可，两支都得报（概率落 25~65% 带；或非六星退回百分位判据时交叠）
      None    —— 没有进店窗（`sw` 缺），谈不上分支，调用方走单支

    ⚠️ 本函数**不做窗口计算**，也不做迁入截断——`win`/`sw` 由调用方按自己口径算好
    （含 `_shop_shift_win()`、`_pool_split()`），这里只回答「属于哪一支」。
    """
    if not sw or not win:
        return None
    u0, u1 = _plus(atd, win[0]), _plus(atd, win[2])
    s0, s1 = _plus(atd, sw[0]), _plus(atd, sw[2])
    if fam == 'cla':
        _p = _cla_kind_odds(n, r, atd, cs)
        if _p is None:
            return None
        if _p >= 0.75:
            return 'shop'
        if _p > 0.25:
            return 'both'
        return 'up'
    gg = _gaps(fam, r, True, atd)
    cpct = 100.0 * sum(1 for x in gg if x <= cs) / len(gg) if gg else 0.0
    _lag = (cs - c) if (cs is not None and c is not None) else None
    _p = _up_shop_prob(r, cpct, _lag)
    if _p is not None:
        if _p >= _UP_SHOP_HI:
            return 'shop'
        if _p > _UP_SHOP_LO:
            return 'both'
        return 'up'
    if s1 < u0:
        return 'shop'
    if cpct >= 40:
        return 'shop'
    gu = _gaps(fam, r, False, atd)
    upct = 100.0 * sum(1 for x in gu if x <= c) / len(gu) if gu else 0.0
    if u0 < s1 and upct >= 70:
        return 'both'
    if u0 < s1:
        return 'both'
    return 'up'


def _up_to_shop_gaps(fam, r, at):
    """「普通 UP 露面 → 下一次进店」的间隔分布（B 支专用）。

    2026-12-20 新建。口径：锚点是一次进店露面，其后**先出现一次普通 UP**、再出现进店，
    取「普通UP日 → 那次进店日」的天数。与 `_gaps(fam, r, True)` 的区别是后者
    无条件从「进店→下次进店」，把 A 支（中间没有普通 UP）也混进来了——实测混着取分位
    A/B 两支都不像（A 126/210/308、B 294/322/378）。这里只取 B 支那一段。

    实测（六星）：SC 126/154/196（n=78）、EN 125/154/196（n=67）、TC 126/140/182（n=54）。
    """
    key = ('uptoshop', fam, r, at)
    if key in _GAP:
        return _GAP[key]
    types = ('classic',) if fam == 'cla' else STD_POOLS
    h = collections.defaultdict(list)
    for v in _banners().values():
        if not isinstance(v, dict) or not v.get('startDate'):
            continue
        if v.get('type') not in types:
            continue
        d = _dd(v['startDate'])
        if d >= at:
            continue
        for o in v.get('upOperators') or []:
            if _debut(_nm(o), d):
                continue
            h[_nm(o)].append((d, bool(o.get('isShop'))))
    ops = P._v2_ops()
    g = []
    for n, seq in h.items():
        if ops.get(n, {}).get('rarity') != r:
            continue
        seq.sort()
        for i in range(len(seq) - 1):
            if not seq[i][1]:
                continue
            if seq[i + 1][1]:
                continue
            for j in range(i + 2, len(seq)):
                if seq[j][1]:
                    gap = (seq[j][0] - seq[i + 1][0]).days
                    if gap > 0:
                        g.append(gap)
                    break
    g.sort()
    _GAP[key] = g
    return g


def _first_up_shop_gaps(r, atd):
    """标准池「从未进店」首次进店路径的 **最后一次普通 UP → 首次进店** 间隔分布（v2.3.78）。

    只取**首次**进店那条路径：该员有首次进店记录（< atd）、且那次首进之前出过普通 UP 时，
    取「首进前最后一次普通 UP → 首次进店」的天数。
    ⚠️ 不能复用 `_up_to_shop_gaps`：那支是**重复进店**路径（上次进店之后又 UP 过）、
       且取首尾两段之和（SC 5★ 204/252/336），量级完全不同。

    实测（三服 2023-06 起，at=2026-12-26；p10 即「最小可行间隔」G）：
      SC 6★ n=69 p10 70 中位 128 p75 182；5★ n=88 p10 64 中位 126 p75 168
      EN 6★ n=63 p10 56 中位 126 p75 178；5★ n=82 p10 56 中位 112 p75 140
      TC 6★ n=61 p10 75 中位 140 p75 196；5★ n=77 p10 56 中位 110 p75 154
    p10 随时间稳定（SC 6★ 2024-07 起一直是 70；5★ 64；EN 56；TC 6★ 56→70→75 缓升）。
    """
    key = ('firstupshop', r, _d(atd))
    if key in _GAP:
        return _GAP[key]
    recs = _records()
    ops = P._v2_ops()
    g = []
    for n, v in ops.items():
        if v.get('rarity') != r or v.get('isLimited'):
            continue
        seq = sorted([x for x in recs.get(n, []) if x[1] in STD_POOLS], key=lambda x: x[0])
        si = [i for i, x in enumerate(seq) if x[2]]
        if not si:
            continue
        fs = seq[si[0]][0]
        if fs >= atd:
            continue
        ups = [x[0] for x in seq[:si[0]] if not x[2]]
        if not ups:
            continue
        gap = (fs - ups[-1]).days
        if gap > 0:
            g.append(gap)
    g.sort()
    _GAP[key] = g
    return g


def _first_fork(r, pos, s0, s1, u0, u1, atd):
    """标准池「从未进店但露过面」的**首进岔路判定**——`next_up` 与 `next_shop` 共用（v2.3.76，v2.3.78 定稿）。

    参数：s0/s1＝首进窗口**原值**（未补 pad；5★ 在内部补 `WIN_PAD`，与 next_shop 同窗）；
          u0/u1＝普通 UP 窗口（u1 已含 `WIN_PAD`）。
    返回 (mode, s_txt)：
      · 'direct'：下次露面就是首次进店（下次进店也直接报此窗）——两种情形：
          ① pos<=3；
          ② pos 4~5 且 `s0<=u0`（首进窗先开）；
          ③ **pos 4~5、u0<s0，但 `u0 + G > s0`**（普通 UP 最快也要 G 天后才可能发生，
             那时首进窗已开——这一档实测 94~98% 是「先首进」，v2.3.78 起不再拆支）。
      · 'fork'  ：4~5 位、`u0<s0` 且 `u0 + G <= s0`（普通 UP 确实来得及在首进之前出现）
        ⇒ 两可，且**两路互斥、时间拉开**（见 `_first_shop_ctx` 的 X/Z）。
      · 'fork6' ：pos≥6 且 `s0 < u1p + G`（v2.3.80）——下一次露面多就是普通 UP，
        若首进窗起点还早于「普通 UP 窗右端 + G」，两窗并读会出现冷却过短的路径
        ⇒ 也拆两支：X＝u 窗前半段、Y＝首进窗、Z＝`[X末+G, …]`（见 §6.0.1ap）。
      · None    ：不适用（pos≥6 且首进窗已晚于 u1p+G / 窗口缺）。

    返回 (mode, s_txt, G)：
      · 'fork' 时 G = 首次路径「最后一次普通 UP → 首次进店」的 p10（最小可行间隔）；
      · 其它 mode 时 G = None。

    🔴 v2.3.78（用户 12-26：「怎么又改回去了？……下次UP 分支涉及进店时，下次进店也要有分支，
      一一对应；而且『先 3~4 月普通 UP，再 4~6 月首次进店』两次 UP 距离太近」）——
      v2.3.77 为撤 B 支把 fork 档普通 UP 支右端截到 s0（隐德来希 3~4 月 vs 首进 4~6 月），
      但「3~4 月普通 UP → 4~6 月首次进店」两次露面仅隔 2~8 周，违反同员最短间隔
      （首次路径 UP→首进 p10 56~75 天，见 `_first_up_shop_gaps`）；且 next_shop 只剩单窗，
      与 next_up 的两支不是一一对应。
      实测（三服 2023-06 起，fork 档按 `s0-u0` 分档，「先首进」占比）：
        `u0+G <= s0`（普通 UP 窗真正在前）: SC 6★ 47% / 5★ 11% · EN 6★ 35% / 5★ 9% · TC 6★ 42% / 5★ 0%
        `u0+G > s0`（普通 UP 来不及先开）:  SC 6★ 94% / 5★ 34% · EN 6★ 94% / 5★ 33% · TC 6★ 98% / 5★ 28%
      ⇒ 分两档：来得及的拆两支（且 X 右端留出 G 天），来不及的直接报首进（与 next_shop 同窗）。
    """
    s1d = s1 + datetime.timedelta(days=WIN_PAD) if r == 5 else s1
    if not u0 or not u1:
        return (None, _mspan(s0, s1d), None)
    g = _first_up_shop_gaps(r, atd)
    G = g[min(len(g) - 1, int(len(g) * 0.10))] if g else 56
    if pos > 5:
        if s0 < u1 + datetime.timedelta(days=G):
            return ('fork6', _mspan(s0, s1d), G)
        return (None, _mspan(s0, s1d), None)
    if pos <= 3 or s0 <= u0 or u0 + datetime.timedelta(days=G) > s0:
        return ('direct', _mspan(s0, s1d), None)
    return ('fork', _mspan(s0, s1d), G)


def _first_shop_ctx(n, r, at, atd):
    """标准池 · 从未进店 · 露过面 · 在首进队列 → 首进岔路上下文（v2.3.76，**两栏共用**）。

    `next_up` 与 `next_shop` 都调它，判据只此一处（同 `_next_kind` 的纪律）。
    返回 None（不适用）或 dict：
      pos / s0 / s1 / s_txt / u0 / u1 / win / mode / nq
      · mode=='fork' 时另给（v2.3.78）：
        G     最小间隔（天）
        x0,x1 普通 UP 支（next_up「要么 X普通 UP」）的日期区间＝`[u0, min(u1+pad, s0-G)]`
        z0,z1 先UP 支的进店窗（next_shop「普通 UP 后在 Z进店」）＝`[s0, s1d+28]`
      · mode=='fork6'（v2.3.80，pos≥6 且首进窗起点 < u1p+G）同样给 G/x0,x1/z0,z1，但取法不同：
        x0,x1 ＝ u 窗前半段 `[u0, min(u0+(u1p−u0)/2, 首进窗首月上月末)]`（保证 X 末月 < Y 首月）；
        z0,z1 ＝ `[max(s0, x1+G), max(s1d+28, x1+g75)]`；若 z0 与 s0 同月（B 支没把首进窗推后），
        则把 `s_txt` 扩成并窗 `[s0, z1]`（next_up 的 Y 与 next_shop 的单窗都用它）。
    """
    if r not in (6, 5) or _last(n, True, at):
        return None
    if not _last(n, False, at):
        return None
    q = [x[1] for x in _shop_head(atd, r)]
    if n not in q:
        return None
    pos = q.index(n) + 1
    if r == 6:
        relv = P._v2_ops().get(n, {}).get(srv.REL)
        c0 = (atd - _dd(relv)).days if relv else None
        span = _first_rhythm_span(atd, pos, c0)
    else:
        span = _first_five_span(atd, n, r)
    if not span:
        return None
    lu = _last(n, False, at)
    cu = (atd - lu[0]).days
    win, _ns = _window('std', r, False, cu, atd)
    if not win:
        return None
    s0, s1 = span
    u0, u1 = _plus(atd, win[0]), _plus(atd, win[2])
    mode, s_txt, G = _first_fork(r, pos, s0, s1, u0, u1 + datetime.timedelta(days=WIN_PAD), atd)
    x0 = x1 = z0 = z1 = None
    _merged = False
    if mode == 'fork':
        x0, x1 = u0, min(u1 + datetime.timedelta(days=WIN_PAD), s0 - datetime.timedelta(days=G))
        z0, z1 = s0, (s1 + datetime.timedelta(days=WIN_PAD) if r == 5 else s1) + datetime.timedelta(days=28)
    elif mode == 'fork6':
        x0 = u0
        x1 = u0 + datetime.timedelta(days=max(0, (u1 + datetime.timedelta(days=WIN_PAD) - u0).days // 2))
        s1d = s1 + datetime.timedelta(days=WIN_PAD) if r == 5 else s1
        _prev_end = datetime.date(s0.year, s0.month, 1) - datetime.timedelta(days=1)
        if _prev_end >= u0:
            x1 = min(x1, _prev_end)
        gg = _first_up_shop_gaps(r, atd)
        g75 = gg[min(len(gg) - 1, int(len(gg) * 0.75))] if gg else G
        z0 = x1 + datetime.timedelta(days=G)
        if z0 < s0:
            z0 = s0
        z1 = max(s1d + datetime.timedelta(days=28), x1 + datetime.timedelta(days=g75))
        if z0.year == s0.year and z0.month == s0.month:
            z0 = s0
            s_txt = _mspan(s0, z1)
            _merged = True
        z1 = max(z1, s1d)
    return dict(pos=pos, s0=s0, s1=s1, s_txt=s_txt, u0=u0, u1=u1, win=win,
                mode=mode, nq=len(q), G=G, x0=x0, x1=x1, z0=z0, z1=z1, merged=_merged)


def _shop_via_span(win, atd, fam, r):
    """B 支的进店窗（日期区间）：**露面窗 + 普通UP→进店间隔**。

    ⚠️ 不是把进店窗整体平移，也不是直接拿无条件进店窗：B 支是「先露一次面（普通 UP），
    再等一段才进店」，所以起点要接在**露面窗右端**之上、右端再接 p75 间隔。
    返回 (lo, hi) 日期；样本不足 6 条返回 None，调用方退回单支。
    """
    g = _up_to_shop_gaps(fam, r, atd)
    if not g or len(g) < 6:
        return None
    q = lambda p: g[min(len(g) - 1, int(len(g) * p))]
    u0 = _plus(atd, win[0])
    u1 = _plus(atd, win[2])
    return (u0 + datetime.timedelta(days=q(.25)),
            u1 + datetime.timedelta(days=q(.75)))


def _shop_or_txt(utxt, stxt, word='普通 UP', shop_word='进店', pre='预计'):
    """两可（并列两窗）：**时间在前**，`预计要么 A；要么 B`。

    2026-12-20 用户定（v2.3.44）：跟着 v2.3.43 统一成时间在前。
    原写法 `下次露面普通 UP 和进店都有可能：普通 UP 预计在 A，进店预计在 B`
    把结论顶在最前、月份堆在后面，扫读时要来回对。

    🔴 2026-12-24 用户（v2.3.67）：**去掉句尾「，两者都有可能」，统一改成「要么…要么…」**
    （与 `_shop_fork_txt` / `next_shop` 两支同一句式）。原先把并列档与岔路档分开的理由
    （「两窗不对立」）在读者端没有区分度，句尾那个尾巴还白占一截。
    """
    return _shop_fork_txt(utxt, stxt, word, shop_word, pre)


def _shop_fork_txt(utxt, stxt, word='普通 UP', shop_word='进店', pre='预计'):
    """真两可（互斥岔路）：**时间在前**，`预计要么 A…；要么 B…`。

    2026-12-20 用户定（v2.3.44）：由「要么先有一次普通 UP（A）；要么等进店（B）」改来，
    去掉「先有一次 / 等」这两个顺序暗示（两个窗口本来就可能倒挂），前缀补「预计」，
    与 `next_shop` 各栏及 v2.3.13 迁入两说（`预计要么是标准池：…；要么是中坚池：…`）同一句式。
    """
    return '%s要么 %s%s；要么 %s%s' % (pre, utxt, word, stxt, shop_word)


def _shop_same_txt(span, word='普通 UP', shop_word='进店', pre='预计'):
    """两窗月份完全相同时的合并句（时间在前，性质留白）。

    原是「X 会有一次露面，是普通 UP 还是进店不好说」，v2.3.44 补「预计」。
    """
    return '%s %s会有一次露面，是%s还是%s不好说' % (pre, span, word, shop_word)


def _shop_first_txt(span, shop_word='进店'):
    """「下次露面就是进店」的合拢句：**预计 + 区间在前、结论在后**。

    2026-12-20 用户定（原文案「下次露面大概率是直接进店（2027 年 10 月 ~ 2028 年 2 月）」）：
    改成 `预计 2027 年 10 月 ~ 2028 年 2 月（大概率为进店）` —— 时间在前好扫读，
    概率修饰跟着时间走，也免得读者先看到结论再回头找月份。
    前缀 `预计` 与其余各栏（`预计 2028 年 3~7 月`）保持一致；
    该成员**只有一件事要报**（不会同时有普通 UP），所以不再写「下次露面」这类主语。
    """
    return '预计 %s（大概率为%s）' % (span, shop_word)


def _shop_first_txt_p(span, p, shop_word='进店', pre='预计'):
    """同 `_shop_first_txt`，但按进店概率 `p` 决定要不要带「大概率为」。

    🔴 2026-12-20 用户（国服锏）：「虽然下次UP写的是『（大概率为进店）』，实际上应该是
    基本确定为进店了吧？那是不是可以把『大概率为』这几个字删了？」

    她说得对。查概率表：三服 116 条「大概率为」里 **31 条 p=1.00、86 条 p≥0.95**，
    只有 12 条是 0.88 —— 这些桶的实际进店率就是满额（LAG0 桶2/3 18/18、12/12；
    LAG1 桶2/3/4 127/127、34/34、6/6），说「大概」反而低估了。

    分档（阈值 `_UP_SHOP_CERT`）：
      · p ≥ 0.95 ⇒ `预计 X（进店）`  —— 括号里只留结论词，与「（大概率为进店）」同位置、
        同句式，只是去掉了概率修饰（用户 2026-12-20 选定的写法）
      · 否则     ⇒ `预计 X（大概率为进店）`
    p=None（未标定，如非六星兜底）时按「大概」处理。
    """
    if p is not None and p >= _UP_SHOP_CERT:
        return '%s %s（%s）' % (pre, span, shop_word)
    return '%s %s（大概率为%s）' % (pre, span, shop_word)


def _brief_up(txt, word='普通 UP'):
    """两说时把「下次 UP」正文压成短句（2026-12-19 用户样例）。

    在 X 普通 UP（中坚池＝陪跑），或者在 Y 进店 / 在 X 进店 / 在 X 普通 UP（陪跑）或进店都有可能。
    word：标准轮换池段用「普通 UP」；中坚池段用「陪跑」（2026-12-20 用户：中坚池改回陪跑）。认不出的形态原样返回。
    """
    t = txt.strip()
    m = re.match(r'^预计 (.*?)(?:普通 UP|陪跑)，或者 (.*?)(直接)?进店，两者都有可能$', t)
    if m:
        return '在 %s%s，或者在 %s%s进店' % (m.group(1), word, m.group(2), m.group(3) or '')
    m = re.match(r'^(?:预计)?要么 (.*?)(?:普通 UP|陪跑)；要么 (.*?)(直接)?进店$', t)
    if m:
        return '在 %s%s，或者在 %s%s进店' % (m.group(1), word, m.group(2), m.group(3) or '')
    m = re.match(r'^(?:预计)?要么 (.*?)(?:普通 UP|陪跑)；要么 (.*?)(?:直接)?首次进店$', t)
    if m:
        return '在 %s%s，或者在 %s进店' % (m.group(1), word, m.group(2))
    m = re.match(r'^(?:预计)? (.*?)（大概率为(?:直接)?首次进店）$', t)
    if m:
        return '在 %s进店' % m.group(1)
    m = re.match(r'^(?:预计)? (.*?)会有一次露面，是(?:普通 UP|陪跑) ?还是(?:直接)?首次进店不好说$', t)
    if m:
        return '在 %s%s或进店都有可能' % (m.group(1), word)
    m = re.match(r'^预计 (.*?)会有一次露面，是(?:普通 UP|陪跑) ?还是(直接)?进店不好说$', t)
    if m:
        return '在 %s%s或%s进店都有可能' % (m.group(1), word, m.group(2) or '')
    m = re.match(r'^下次露面(?:普通 UP|陪跑) ?和(?:直接)?进店都有可能：(?:普通 UP|陪跑) ?预计在 (.*?)，(?:直接)?进店预计在 (.*)$', t)
    if m:
        return '在 %s%s，或者在 %s进店' % (m.group(1), word, m.group(2))
    m = re.match(r'^要么先有一次(?:普通 UP|陪跑) ?（(.*?)）；要么等(?:直接)?进店（(.*?)）$', t)
    if m:
        return '在 %s%s，或者在 %s进店' % (m.group(1), word, m.group(2))
    m = re.match(r'^(.*)会有一次露面，是(?:普通 UP|陪跑) ?还是(?:直接)?进店不好说$', t)
    if m:
        return '在 %s%s或进店都有可能' % (m.group(1), word)
    m = re.match(r'^预计 (.*?)（大概率为(?:直接)?进店）$', t)
    if m:
        return '在 %s进店' % m.group(1)
    m = re.match(r'^下次露面大概率是(?:直接)?进店（(.*)）$', t)
    if m:
        return '在 %s进店' % m.group(1)
    if t.startswith('预计在 '):
        return '在 %s%s' % (t[len('预计在 '):], word)
    if t.startswith('预计 '):
        return '在 %s%s' % (t[len('预计 '):], word)
    return t


def _brief_span(txt):
    """两说时把「下次进店」正文压成「在 X」。"""
    t = txt.strip()
    for pre in ('预计在 ', '预计 '):
        if t.startswith(pre):
            return '在 ' + t[len(pre):]
    return t


def _pool_split(win, atd, md):
    """🔴 **窗口 → 池归属**。迁入临界唯一判定点（v2.3.47）。

    标准干员会被迁入中坚，于是「某个窗口属于轮换池还是中坚池」决定了整句文案怎么拼。
    这件事以前散在 `_txt_up` 和 `_txt_shop` 里各判一次，而且判的时候用的窗口还不一定是同一个
    （一个套了 `SHOP_SHIFT` 前移、另一个没套），于是同一件事在两栏里给出不同答案：

      · v2.3.41  `_txt_up_core` 的店面窗 `sw` 漏套移位 ⇒ 赫德雷 next_up 1~4 月 vs next_shop 1~3 月；
      · v2.3.45  `_txt_shop` 的迁入判定用未前移窗口 ⇒ 但书 next_up 说 4 月进店、next_shop 整段没提；
      · v2.3.46  `_txt_up` 漏了 `u1 < md` 这一档的截断 ⇒ 白铁 next_up 说 3~6 月进店、next_shop 只到 3~4 月。

    三次都是「同一件事判两遍、判据还不完全一样」。现在把判定收到这里，两栏都只消费结果。

    参数
      win : 窗口 `(p25, p50, p75)`；**调用方必须传已套好 `SHOP_SHIFT` 的版本**
      atd : 基准日（`_vis(at)`）
      md  : 迁入日（`_mig_date()`）；`None` 表示不适用（已是中坚 / 队列太远无批次）

    返回 dict
      mode  : 'whole'   整段在迁入日之后 ⇒ 全按中坚池口径
              'split'   窗口跨迁入日     ⇒ 两段都说
              'before'  整段在迁入日之前 ⇒ 全按轮换池，但窗口须截到 md
              'none'    无窗口 / 不适用
      s0,s1 : 轮换池段 `[s0, s1]`（'split' 时 s1 已截到 md；'whole'/'none' 时为 None）
      c0,c1 : 中坚段（'whole' 时即整窗；'split' 时从 md 起算，由 core 自己给；此处不填）
      md    : 原样带回
      cut   : 该传给 `_txt_*_core(_cut=)` 的截断日（'before'/'split' 为 md，否则 None）

    ⚠️ **'before' 不是“不提迁入就完事”**：进店窗仍可能越过 md（白铁前移后 03-04~05-27），
       必须把 `cut` 传下去，否则会报出一个属于中坚池之后的月份。也不能改成两说——
       UP 窗整段在迁入前，那期间根本没有中坚段。

    ⚠️ **本函数不做移位**。移位是「该不该在回测口径下前移」的问题（首进/首UP/两说分支都不移），
       与「窗口归哪个池」是两个正交的判断，混在一起又会变成判两遍。调用方各自移好再传进来。
    """
    if not win:
        return {'mode': 'none', 's0': None, 's1': None, 'md': md, 'cut': None}
    if md is None:
        return {'mode': 'whole', 's0': None, 's1': None, 'md': None, 'cut': None}
    s0, s1 = _span_dates(win, atd)
    if s0 >= md:
        return {'mode': 'whole', 's0': None, 's1': None, 'md': md, 'cut': None}
    if md <= s1:
        return {'mode': 'split', 's0': s0, 's1': md, 'md': md, 'cut': md}
    return {'mode': 'before', 's0': s0, 's1': s1, 'md': md, 'cut': md}


def _up_eff_win(n, r, at, atd, c, w):
    """`next_up` 这一栏**实际在讲**的窗口——迁入临界判定（`_pool_split`）该拿它去判（v2.3.63）。

    起因（用户看国服鸿雪）：「下次进店给了两种可能性（标准池 / 中坚池），为啥下次UP只有一种
    标准池进店的可能性？」——`_txt_up_core` 里 `_next_kind` 判出 `shop` / `both` 时，正文报
    的是**进店窗 `sw`**（或两窗并列），但 `_txt_up` 判「窗口是否跨迁入日」时仍拿露面窗 `w`：
    鸿雪 w = 2027-01-14~04-06 整段早于迁入日 04-16 ⇒ `before` ⇒ 不写中坚段；而 sw =
    02-04~05-13 跨 04-16 ⇒ `next_shop` 是 `split` 两说。两栏各说各的。

    · `shop`  ⇒ 进店窗 `sw`（下次露面就是进店，露面窗根本不出现）；
    · `both`  ⇒ 两窗并集（两件事都会写进去，任一跨迁入日就得两说）；
    · `up` / 判不出 / 无进店记录 ⇒ 原露面窗 `w`（行为与前完全一致）。

    ⚠️ 与 `_next_kind` 传**同一组输入**（同一个 `w`、`cs`、`sw`），否则又是「同一件事判两遍」。
    """
    ls = _last(n, True, at)
    if not ls:
        return w
    cs = (atd - ls[0]).days
    sw, _ = _window('std', r, True, cs, atd)
    if not sw:
        return w
    k = _next_kind('std', r, n, atd, c, cs, w, sw)
    if k == 'shop':
        return sw
    if k == 'both':
        return (min(w[0], sw[0]), min(w[1], sw[1]), max(w[2], sw[2]))
    return w


def _txt_up(n, r, at, kind, cla):
    """下次 UP 文案：标准干员按「迁入中坚」规则切口径（2026-12-19）。

    池归属判定统一走 `_pool_split()`（v2.3.47）。三档文案：
      · whole  ⇒ 全按中坚池口径，句尾注「（YYYY 年 M 月迁入中坚后按中坚节奏）」；
      · split  ⇒ `预计要么是标准池：…；要么是中坚池：…`；
      · before ⇒ 单口径轮换池，但进店窗截到迁入日（`_cut=md`）。**不写中坚段**——
        UP 窗整段在迁入前，那期间没有中坚池可去。

    🔴 v2.3.63：判迁入临界时传的是 `_up_eff_win()`（本栏实际在讲的窗口），不再是露面窗 `w`
    ——否则 `shop`/`both` 档会出现「UP 只给标准池、进店给了标准池+中坚池」（鸿雪等 7 人）。
    """
    if kind == 'std':
        md = _mig_date(n, at, kind)
        last = _last(n, False, at)
        if md and last and not _future_hit(n, at) and not _not_yet(n, _vis(at)):
            atd = _vis(at)
            c = (atd - last[0]).days
            w, _ns = _window('std', r, False, c, atd)
            if w:
                sp = _pool_split(_up_eff_win(n, r, at, atd, c, w), atd, md)
                lead = _up_lead(n, at)
                if sp['mode'] == 'whole':
                    t = _txt_up_core(n, r, at, 'cla', cla)
                    return t + '（%s迁入中坚后按中坚节奏）' % _ym(md)
                if sp['mode'] == 'split':
                    b_std = _body_after(_txt_up_core(n, r, at, 'std', cla, _no_mig=True, _cut=sp['cut']), lead)
                    b_cla = _body_after(_txt_up_core(n, r, at, 'cla', cla, _floor=md), lead)
                    _pre = '下次预计' if lead else '预计'
                    return (lead + _pre + '要么是标准池：' + _brief_up(b_std)
                            + '；要么是中坚池：' + _brief_up(b_cla, '陪跑'))
                raw = _txt_up_core(n, r, at, 'std', cla, _no_mig=True, _cut=sp['cut'])
                b = _body_after(raw, lead)
                if b:
                    if b != raw:
                        head = raw[len(lead):] if (lead and raw.startswith(lead)) else raw
                        pre = head[:len(head) - len(b)] if head.endswith(b) else ''
                        return lead + pre + b
                    return lead + b
    return _txt_up_core(n, r, at, kind, cla)


def _cla_shop_win_mig(n, r, at, atd, c_mig, fallback=None):
    """中坚「迁入后尚未进过店」的进店窗——**两栏共用这一份实现**。

    为什么抽：`_txt_up_core`（要算 `sw` 才能判 `_next_kind`）与 `_txt_shop_core`
    （要算 `win`）原先各写一遍同一套分档，已经**长出了两个版本**
    （`_txt_up_core` 那边 nord=0 的 else 分支是死代码：该函数在 `not last` 时早已 return）。

    分档（`_cla_shop_odds` / `_cla_never_shop_prob`，见各自注释）：
      · nord≥1 且 p>0.25 ⇒ 下次露面就是进店 ⇒ 进店窗 = 露面窗（按「距上次 UP」算）；
      · nord≥1 且 p≤0.25（五星 nord=1，桑葚那类）⇒ 这次露面仍是普通 UP、再下一次才进店
        ⇒ 链式窗 = 露面窗 + 一个完整露面间隔；
      · 没有 classic UP 记录（`_txt_shop_core` 的 not last 路径才会到）⇒
        按 `_cla_never_shop_prob` 分三档（号角/夜半那套）。
    算不出时返回 `fallback`（两处调用方各传自己的「原值」，语义各自保持原样）。

    🔴 **本函数只造「不该移位」的窗口：只用 `_rest_window` + `_gaps(is_shop=False)`，
    绝不调用 `_window(..., is_shop=True)`。**
    这些窗口不是回测样本（回测按「有上次进店记录的重复进店」切），按口径不得套 `SHOP_SHIFT`。
    v2.3.60 把移位建进 `_window(is_shop=True)` 之后，这类分支的安全性只靠「没去调它」——
    这里改成结构上就碰不到移位路径（连 `_window` 都不调）。
    """
    if not c_mig or c_mig < 0:
        return fallback
    nr = _cla_nord(n, atd)
    lu = _cla_last(n, False, at)
    first = _cla_first_shop(n, atd)
    if nr:
        if first:
            p = _cla_first_shop_odds(r, nr)
            g = _cla_cond_gaps(r, 'shop', atd)
            gstep = g
        else:
            p = _cla_shop_odds(r, nr, c_mig)
            g = _gaps('cla', r, False, atd)
            gstep = g
        if not lu:
            return fallback
        cu = (atd - lu[0]).days
        uw, _ = _rest_window(g, cu)
        if not uw and first:
            uw, _ = _rest_window(_gaps('cla', r, False, atd), cu)
        if p is None or p > 0.25:
            return uw or fallback
        step, _ = _rest_window(gstep, 0)
        if not step and first:
            step, _ = _rest_window(_gaps('cla', r, False, atd), 0)
        if uw and step:
            return (uw[0] + step[0], uw[1] + step[1], uw[2] + step[2])
        return step or fallback
    p = _cla_never_shop_prob(r, c_mig, atd)
    if p is not None:
        if p >= 0.75:
            ws, _wt = _cla_kind_win(r, True, c_mig, atd)
            if ws:
                return ws
        elif p <= 0.25:
            wo, _wot = _cla_kind_win(r, False, c_mig, atd)
            dq = _first_ord_to_shop_q(r, atd)
            if wo and dq:
                return (wo[0] + dq[0], wo[1] + dq[1], wo[2] + dq[2])
    return fallback


def _rerun_fork(u0, u1, r0, r1, lead):
    """常规 UP 窗 `[u0, u1]` 与复刻窗 `[r0, r1]` 比先后 → 文案（v2.3.70 收成一处）。

    队首（`rk=='head'`）与队内非队首（`rk=='queued'`）原本各写一遍同一个三档判断，
    2026-12-25 用户看国服怒潮凛冬：「预计要么 2027 年 2~5 月左右常规 UP；要么一直等到
    2027 年 3~5 月左右的复刻池」——「2~5 月」的后半截（3~5 月）与复刻窗重叠，等于既说
    「要么复刻池」又把复刻池期间写进「常规 UP」的可能月份，自相矛盾。

    病根：交叠档只拿 `u0` 与 `r0` 比（`u0 < r0 ≤ u1`），却把**整个** `[u0, u1]` 打印出来；
    而「要么…要么…」的语义是「UP 赶在复刻之前发生」⇒ 条件 UP 窗应是 `[u0, min(u1, r0)]`。
    实测（三服 141 个已复刻单六的本体对）：`[-28, 0)` 天（复刻前一个月内）double 露面
    **0/141**；提前 29~58 天才有 6/141（SC 5、EN 0、TC 1）⇒ 截到 `r0`（复刻窗起点）
    而不再往 `r0` 之前多截（`RERUN_PAD_PRE=58` 是预测侧拦截用的宽保险，偏保守，不用来裁文案）。

    返回 None 表示 `u1 ≤ r0`（常规 UP 更早，调用方保持原结论/原注记）。
    """
    if u1 <= r0:
        return None
    if u0 >= r0:
        return '等 %s的复刻池（比常规 UP 更早）' % _mspan(r0, r1)
    return '%s要么 %s左右常规 UP；要么一直等到 %s左右的复刻池' % (
        '下次预计' if lead else '预计', _mspan(u0, r0), _mspan(r0, r1))


def _txt_up_core(n, r, at, kind, cla, _no_mig=False, _cut=None, _floor=None):
    """下次 UP 的文案（core：只算给定池口径）。

    _cut：展示右端不越过该日；_floor：展示左端不早于该日（中坚段不早于迁入日，v2.3.64）。
    """
    atd = _vis(at)
    fh = _future_hit(n, at)
    if fh:
        return '已官宣在 %s UP' % _fmt_rec(fh[0], fh[1])
    ny = _not_yet(n, atd)
    if ny:
        return ny

    last = _cla_last(n, False, at) if kind == 'cla' and _is_cla_now(n, atd) else _last(n, False, at)
    v = P._v2_ops().get(n, {})
    base = v.get(srv.CDK) if kind == 'cla' else v.get(srv.REL)
    c = (atd - last[0]).days if last else ((atd - _dd(base)).days if base else None)
    fam = 'cla' if kind == 'cla' else 'std'
    win, ns = _window(fam, r, False, c, atd) if c is not None else (None, 0)
    if fam == 'cla' and c is not None and _is_cla_now(n, atd) and _cla_first_shop(n, atd):
        _wu, _ = _rest_window(_cla_cond_gaps(r, 'up', atd), c)
        if _wu:
            win = _wu
    when = _when(win, atd, _cut, floor=_floor)
    mig = '' if _no_mig else _mig_note(n, atd, kind, _plus(atd, win[2]) if win else None)
    lead = _up_lead(n, at)

    rk, rd, rrank = _rerun(n, at)
    if rk == 'head' and rd:
        r0 = max(rd - datetime.timedelta(days=28), atd)
        r1 = max(rd + datetime.timedelta(days=28), atd)
        if win:
            _t = _rerun_fork(_plus(atd, win[0]), _plus(atd, win[2]), r0, r1, lead)
            if _t is not None:
                return _t
        else:
            return '等 %s的复刻池' % _mspan(r0, r1)
    tail = ''
    if rk == 'queued' and rrank:
        if rd and win:
            _r0 = max(rd - datetime.timedelta(days=28), atd)
            _r1 = max(rd + datetime.timedelta(days=28), atd)
            _t = _rerun_fork(_plus(atd, win[0]), _plus(atd, win[2]), _r0, _r1, lead)
            if _t is not None:
                return _t
        if not tail:
            tail = '（复刻池排在队列第 %d 位，短期不会）' % rrank

    if not last:
        fg = _first_gaps(fam, r, 'up', atd) if c is not None else []
        fwin, fns = _rest_window(fg, c) if fg else (None, 0)
        fwhen = _when(fwin, atd, _cut, floor=_floor)
        hint = ''
        if fwin is None and fg and c is not None:
            tn, _, tmx = _tail_hint(fg, c)
            if tn and tmx is not None:
                k = max(1, -(-tmx // 7))
                hint = '根据历史规律，预计在 %s会有一次' % _tail_range_txt(atd, tmx)
            elif not tn:
                hint = '已超历史上所有首次 UP 的等待纪录（最长 %d 天），只能等下一轮' % fg[-1]
        if fam == 'cla' and _is_cla_now(n, atd):
            q = []
        else:
            q = _std_firstup_queue(r, atd)
        pos = (q.index(n) + 1) if n in q else None
        _noup = '迁入中坚后尚未 UP' if (fam == 'cla' and _is_cla_now(n, atd)) else '尚未首次 UP'
        if fam == 'cla' and _is_cla_now(n, atd) and c is not None:
            _p = _cla_never_shop_prob(r, c, atd)
            if _p is not None:
                _ws, _wst = _cla_kind_win(r, True, c, atd)
                _wos, _wot = _cla_kind_win(r, False, c, atd)
                _wstxt = _when(_ws, atd, _cut, floor=_floor) if _ws else _wst
                _wotxt = _when(_wos, atd, _cut, floor=_floor) if _wos else _wot
                if _p >= 0.75 and _wstxt:
                    _p_w = _cla_never_shop_prob(r, (atd - _dd(P._v2_ops().get(n, {}).get(srv.CDK))).days
                                                if P._v2_ops().get(n, {}).get(srv.CDK) else 0, atd)
                    return '迁入中坚后尚未 UP，%s%s' % (_shop_first_txt_p(_wstxt, _p_w, '直接进店'), mig)
                if _p > 0.25 and _wotxt:
                    _wsh, _nsh = _rest_window(_first_gaps('cla', r, 'shop', atd), c)
                    _wshtxt = _when(_wsh, atd, _cut, floor=_floor)
                    if not _wshtxt:
                        _tn, _, _tmx = _tail_hint(_first_gaps('cla', r, 'shop', atd), c)
                        _wshtxt = _tail_range_txt(atd, _tmx) if _tmx is not None else None
                    if _wshtxt:
                        return ('迁入中坚后尚未 UP，%s%s'
                                % (_shop_or_txt(_wotxt, _wshtxt, '陪跑', '直接进店'), mig))
        if pos:
            _qpre = ('首次 UP 队首；' if pos == 1 else
                     '首次 UP 队列第 %d / %d 位；' % (pos, len(q)))
            return _qpre + ('预计 %s' % fwhen if fwhen else (hint or '无可靠时间')) + mig
        if fwhen:
            if fam == 'cla' and _is_cla_now(n, atd):
                return '迁入中坚后尚未 UP，预计 %s%s' % (fwhen, mig)
            return '实装后未 UP 过，预计 %s%s' % (fwhen, mig)
        return _noup + '，' + (hint or '暂无可靠时间') + mig


    if win is None:
        _gu2 = _gaps(fam, r, False, atd)
        _tn, _, _tmx = _tail_hint(_gu2, c)
        if _tmx is not None:
            return lead + ('根据历史规律，预计在 %s会有一次' % _tail_range_txt(atd, _tmx)) + tail + mig
        body = ('已超历史常见区间，随时可能，但不宜当作近期事件'
                if _beyond(_gu2, c) else '历史样本不足，暂不给时间')
        return lead + body + tail + mig

    if fam == 'std' and when:
        _fc = _first_shop_ctx(n, r, at, atd)
        if _fc:
            _pos = _fc['pos']
            _stxt, _utxt = _fc['s_txt'], when
            _pre = '下次预计' if lead else '预计'
            if _fc['mode'] == 'direct':
                body = '%s %s（大概率为首次进店）' % (_pre, _stxt)
            elif _fc['mode'] in ('fork', 'fork6'):
                _x0, _x1 = _fc['x0'], _fc['x1']
                if _cut is not None or _floor is not None:
                    if _cut is not None:
                        _x1 = min(_x1, _d(_cut))
                    if _floor is not None:
                        _x0 = max(_x0, _d(_floor))
                _xt = _mspan(_x0, _x1) if _x0 <= _x1 else None
                _shop_word = '直接首次进店'
                if _xt is None:
                    if _fc['mode'] == 'fork6':
                        body = '%s %s' % (_pre, _utxt)
                    else:
                        body = '%s %s（大概率为首次进店）' % (_pre, _stxt)
                elif _xt == _stxt:
                    body = _shop_same_txt(_xt, '普通 UP', _shop_word, _pre)
                else:
                    body = _shop_fork_txt(_xt, _stxt, '普通 UP', _shop_word, _pre)
            else:
                body = '%s %s' % (_pre, _utxt)
            return lead + body + tail + mig

    ls = _cla_last(n, True, at) if fam == 'cla' and _is_cla_now(n, atd) else _last(n, True, at)
    sw = None
    _sw_tail = None
    _c_shop = None
    if ls:
        _c_shop = (atd - ls[0]).days
        sw, _ns = _window(fam, r, True, _c_shop, atd)
    elif fam == 'cla' and _is_cla_now(n, atd):
        _cd = (P._v2_ops().get(n) or {}).get(srv.CDK)
        if _cd:
            _c_shop = (atd - _dd(_cd)).days
            sw = _cla_shop_win_mig(n, r, at, atd, _c_shop, fallback=win)
    if sw or _sw_tail is not None:
        if sw:
            s0, s1 = _plus(atd, sw[0]), _plus(atd, sw[2])
            stxt = _win_txt(sw, atd, _cut, floor=_floor)
            if not stxt:
                sw = None
                s0 = s1 = None
        if sw or _sw_tail is not None:
            if not sw:
                s0 = s1 = None
                stxt = _sw_tail
            u0, u1 = _plus(atd, win[0]), _plus(atd, win[2])
            utxt = _win_txt(win, atd, _cut, floor=_floor)
        cs = _c_shop
        _kind = _next_kind(fam, r, n, atd, c, cs, win, sw, _cut)
        _word = '陪跑' if fam == 'cla' else '普通 UP'
        shop_word = '直接进店' if _kind == 'both' else '进店'
        _near_u = win[1] <= 45
        _near_s = (sw[1] <= 45) if sw else False
        if _kind == 'shop':
            _p_shop = _shop_prob_p(fam, r, n, atd, c, cs)
            body = _shop_first_txt_p(stxt, _p_shop, shop_word,
                                     pre='下次预计' if lead else '预计')
            return lead + body + tail + mig
        if _kind == 'both' and not (_near_u and _near_s):
            _pre = '下次预计' if lead else '预计'
            if utxt == stxt:
                body = _shop_same_txt(utxt, _word, shop_word, _pre)
            else:
                body = _shop_or_txt(utxt, stxt, _word, shop_word, _pre)
            return lead + body + tail + mig


    if _is_near_win(win, at, _cut, floor=_floor):
        body = ('下次预计 %s' % when) if lead else ('预计 %s' % when)
    elif lead:
        body = '下次预计 %s' % when
    else:
        body = '预计 %s' % when
    return lead + body + tail + mig


def _txt_shop(n, r, at, kind):
    """下次进店文案：标准干员按「迁入中坚」规则切口径（2026-12-19 用户定）。

    池归属判定统一走 `_pool_split()`（v2.3.47）——与 `_txt_up` **同一函数、同一条前移后的窗口**。
       · whole  ⇒ 全按中坚池口径，句尾注迁入；
       · split  ⇒ `预计要么是标准池：在 X；要么是中坚池：在 Y`；
       · before ⇒ 单口径轮换池（窗口截到迁入日）。

    🔴 这里曾经用过 `_window()` 的**未前移**值判「是否跨迁入日」，而 `_txt_up` 用前移后的值，
    差 5 天就分叉（v2.3.45 但书）。现在两边都先 `_shop_shift_win()` 再交给 `_pool_split()`。
    """
    if kind == 'std':
        md = _mig_date(n, at, kind)
        last = _last(n, True, at)
        if md and last and not _future_hit(n, at, shop=True):
            atd = _vis(at)
            c = (atd - last[0]).days
            w, _ns = _window('std', r, True, c, atd)
            sp = _pool_split(w, atd, md)
            if sp['mode'] == 'whole':
                t = _txt_shop_core(n, r, at, 'cla')
                return t + '（%s迁入中坚后按中坚节奏）' % _ym(md)
            if sp['mode'] == 'split':
                lead = _shop_lead(n, at)
                part = _pool_branch_std(n, r, at, sp, lead) or ('在 %s' % _mspan(sp['s0'], sp['s1']))
                cb = _brief_span(_body_after(_txt_shop_core(n, r, at, 'cla', _no_shift=True, _floor=md), lead))
                _pre = '下次预计' if lead else '预计'
                return (lead + _pre + '要么是标准池：' + part
                        + '；要么是中坚池：' + cb)
    return _txt_shop_core(n, r, at, kind)


def _pool_branch_std(n, r, at, sp, lead):
    """迁入临界「标准池」那一段的内部文案——需要时拆成「直接进店 / 先UP后进店」两支。

    为什么单独抽：`next_shop` 的迁入两说（`_pool_split().mode == 'split'`）把标准池段
    截到迁入日，`sp['s1']` 已经不是原窗口；但「下次露面是普通 UP 还是进店」这个判据
    跟截断无关（它看的是进店到期度）。所以这里用**未截断**的进店窗判据，
    再把两支各自截到迁入日。

    返回 `None` 表示不需要拆（判据不是 'both'），调用方走单窗口。
    """
    atd = _vis(at)
    last_s = _last(n, True, at)
    last_u = _last(n, False, at)
    if not (last_s and last_u):
        return None
    cs = (atd - last_s[0]).days
    cu = (atd - last_u[0]).days
    win_s, _ = _window('std', r, True, cs, atd)
    win_u, _ = _window('std', r, False, cu, atd)
    if not (win_s and win_u):
        return None
    kind = _next_kind('std', r, n, atd, cu, cs, win_u, win_s, sp.get('cut'))
    if kind != 'both':
        return None
    md = sp.get('md')
    a_txt = _win_txt(win_s, atd, md)
    u_txt = _win_txt(win_u, atd, md)
    via = _shop_via_span(win_u, atd, 'std', r)
    if not (u_txt and via):
        return None
    b_txt = _mspan(via[0], via[1])
    if md is not None and via[0] > md:
        b_txt = None
    elif md is not None and via[1] > md:
        b_txt = _mspan(via[0], md)
    _sep = '，或者普通 UP 后在 %s进店'
    if not a_txt:
        if not b_txt:
            return None
        return '普通 UP 后在 %s进店' % b_txt
    _a0, _a1 = _span_dates(win_s, atd)
    if md is not None and _a1 > md:
        _a1 = md
    _b0, _b1 = via
    if md is not None and _b1 > md:
        _b1 = md
    if not b_txt or (_b0 >= _a0 and _b1 <= _a1):
        return None
    return '在 %s直接进店' % a_txt + _sep % b_txt


def _txt_shop_core(n, r, at, kind, _no_mig=False, _no_shift=False, _floor=None):
    """下次进店（该员所在池的进店位）的文案（core：只算给定池口径）。

    _no_shift：迁入临界「要么标准池/要么中坚池」两说分支专用——该分支的两段窗口
    不是回测样本（回测按单一池口径切），不得套 SHOP_SHIFT。
    _floor：展示左端不早于该日（中坚段不早于迁入日，v2.3.64）。
    """
    atd = _vis(at)
    fh = _future_hit(n, at, shop=True)
    if fh:
        return '已官宣在 %s 进店' % _fmt_rec(fh[0], fh[1])
    fam = 'cla' if kind == 'cla' else 'std'
    last = _cla_last(n, True, at) if fam == 'cla' and _is_cla_now(n, atd) else _last(n, True, at)
    cur = _pool_span(n, at, shop=True, active=True)
    if last:
        c = (atd - last[0]).days
        win, ns = _window(fam, r, True, c, atd, shift=not _no_shift)
    else:
        v = P._v2_ops().get(n, {})
        base = v.get(srv.CDK) if fam == 'cla' else v.get(srv.REL)
        if not base:
            return '暂无可靠时间'
        c = (atd - _dd(base)).days
        win, ns = _rest_window(_first_gaps(fam, r, 'shop', atd), c)
    _cla_win = False
    if fam == 'cla' and not last and _is_cla_now(n, atd) and c is not None:
        _w = _cla_shop_win_mig(n, r, at, atd, c, fallback=None)
        if _w:
            win = _w
            _cla_win = True
    when = _when(win, atd, floor=_floor)
    _uwin0, _kind = None, None
    _fb = None
    if fam == 'cla' and not _no_mig and _is_cla_now(n, atd) and _cla_first_shop(n, atd):
        _fb = _cla_first_branch(n, r, at, atd)
        if _fb:
            _kind = _fb[0]
    if last and not _no_mig and _kind is None:
        _lu_k = _cla_last(n, False, at) if (fam == 'cla' and _is_cla_now(n, atd)) else _last(n, False, at)
        if _lu_k:
            _cu_k = (atd - _lu_k[0]).days
            _uwin0, _ = _window(fam, r, False, _cu_k, atd)
            if _uwin0:
                _kind = _next_kind(fam, r, n, atd, _cu_k, c, _uwin0, win)
    mig = '' if _no_mig else _mig_note(n, atd, kind, _plus(atd, win[2]) if win else None)
    lead, never = '', False
    if cur:
        lead = '正在进店位（%s）；' % _span_txt(cur[0], cur[1])
    elif not last:
        lead = '迁入中坚后尚未进过店；' if (fam == 'cla' and _is_cla_now(n, atd)) else '从未进过店；'
        never = True
    if never and c is not None and not _cla_win:
        if fam == 'std' and r in (6, 5):
            _fc = _first_shop_ctx(n, r, at, atd)
            if _fc and _fc['mode'] in ('fork', 'fork6'):
                _pre2 = ('首进队首；' if _fc['pos'] == 1 else
                         '首进队列第 %d / %d 位；' % (_fc['pos'], _fc['nq']))
                _a_txt = _fc['s_txt']
                _z_txt = _mspan(_fc['z0'], _fc['z1'])
                if _a_txt == _z_txt:
                    return _pre2 + '预计在 %s首次进店' % _a_txt + mig
                return (_pre2 + '预计要么在 %s直接首次进店；要么普通 UP 后在 %s首次进店'
                        % (_a_txt, _z_txt)) + mig
        if r == 6 and fam == 'std':
            txt = _txt_first_rhythm(n, atd, c)
            if txt:
                return txt + mig
        if r == 5 and fam == 'std':
            q5 = [x[1] for x in _shop_head(atd, 5)]
            if n in q5:
                _p = q5.index(n) + 1
                lead = ('首进队首；' if _p == 1 else
                        '首进队列第 %d / %d 位；' % (_p, len(q5)))
        fg = _first_gaps(fam, r, 'shop', atd)
        tn, _, tmx = _tail_hint(fg, c)
        if tmx is not None and (win is None or tmx <= 42):
            return lead + ('根据历史规律，预计会在 %s进店' % _tail_range_txt(atd, tmx)) + mig
        if win is None:
            if fg and not tn:
                return lead + ('已超历史上所有首次进店的等待纪录（最长 %d 天），'
                               '没有先例可参照，随时可能' % fg[-1]) + mig
            return lead + '历史样本不足，暂不给时间' + mig
    elif win is None:
        _gs2 = _gaps(fam, r, True, atd)
        _tn, _, _tmx = _tail_hint(_gs2, c)
        if _tmx is not None:
            return lead + ('根据历史规律，预计会在 %s进店' % _tail_range_txt(atd, _tmx)) + mig
        body = ('已超历史常见区间，随时可能，但不宜当作近期事件'
                if _beyond(_gs2, c) else '历史样本不足，暂不给时间')
        return lead + body + mig
    if _kind == 'both' and (_fb or (last and not never)):
        _uword = '陪跑' if fam == 'cla' else '普通 UP '
        if _fb:
            _A = _fb[2]
            _B = _fb[4]
            a_txt = _when(_A, atd, floor=_floor) if _A else None
            b_txt = _mspan(atd + datetime.timedelta(days=_B[0]), atd + datetime.timedelta(days=_B[2])) if _B else None
            if a_txt and b_txt:
                return (lead + ('下次预计' if lead else '预计')
                        + '要么在 %s直接进店；要么%s后在 %s进店'
                        % (a_txt, _uword, b_txt)) + mig
        _up_last = _cla_last(n, False, at) if (fam == 'cla' and _is_cla_now(n, atd)) else _last(n, False, at)
        if _up_last:
            _cu = (atd - _up_last[0]).days
            _uwin, _ = _window(fam, r, False, _cu, atd)
            if _uwin:
                _via = _shop_via_span(_uwin, atd, fam, r)
                if _via:
                    a_txt = _when(win, atd, floor=_floor)
                    b_txt = _mspan(_via[0], _via[1])
                    return (lead + ('下次预计' if lead else '预计')
                            + '要么在 %s直接进店；要么%s后在 %s进店'
                            % (a_txt, _uword, b_txt)) + mig
    if _is_near_win(win, at, floor=_floor):
        body = ('下次预计 %s' % when) if lead else ('预计 %s' % when)
    elif lead and not never:
        body = '下次预计 %s' % when
    else:
        body = '预计 %s' % when
    return lead + body + mig


def _cla_dates(at, k=3):
    """未来 k 期甄选的预估开池日（按历史节奏外推；只用来讲"哪个月那期"）。

    🔴 **v2.3.46：步长改用「平均间隔」而不是「中位间隔」。**
    原实现 `iv = sorted(间隔); step = iv[len(iv)//2]` 在间隔数为**偶数**时取到上中位，
    系统性偏大——国服甄选间隔是 84/98 **交替**（14 个间隔：7 个 84、7 个 98），
    `iv[7]` 拿到 98 而不是 91，于是每期多推 7 天，四期后累积 28 天，
    月份从「2/5/8/11」漂成「2/5/9/12」，越往后越离谱（2028 年 3 月、6 月…）。
    国服真实节奏是**严格季更**（2023-05 起 15 期全是 5/8/11/2 循环），平均间隔正好 91 天。

    改用 `(末期 − 首期) / 间隔数` 后：国服 91.0 天（自校正，永远落在 2/5/8/11），
    EN 87.5、TC 79.3（这两服本来就不严格季更，保持按实测平均外推）。
    回测（逐期只用历史外推下一期）MAE：中位法 SC 13.4 / EN 14.0 / TC 25.7 天
    → 平均法 **10.3 / 13.2 / 21.9 天**，三服全部改善。

    ⚠️ 用浮点累加再取整（`round(step*i)`），逐期累加 `int(step)` 会把小数部分丢光。
    """
    at = _d(at)
    ds = sorted(_dd(v['startDate']) for v in _banners().values()
                if isinstance(v, dict) and v.get('type') == 'clafes' and v.get('startDate'))
    ds = [d for d in ds if d <= at]
    if len(ds) < 3:
        return []
    step = (ds[-1] - ds[0]).days / float(len(ds) - 1)
    base = ds[-1]
    return [base + datetime.timedelta(days=round(step * i)) for i in range(1, k + 1)]


def _cla_phrase(hit):
    """hit=[(落在该期的无条件概率, 期日)]（最近期起）→ 四档措辞（§6.0.2b）。"""
    ym = lambda d: '%d 年 %d 月' % (d.year, d.month)
    first = hit[0]
    order = sorted(hit, key=lambda x: -x[0])
    best = order[0]
    second = order[1] if len(order) > 1 else None
    if best[1] != first[1] and best[0] >= 0.3:
        s0 = '更可能在 %s的那期' % ym(best[1])
        if first[0] >= 0.18:
            s0 += '，也可能早到 %s' % ym(first[1])
        return s0
    if first[0] >= 0.5:
        s0 = '最可能在 %s的那期' % ym(first[1])
        if second and second[0] >= 0.18:
            s0 += '，有可能会在 %s' % ym(second[1])
        return s0
    if second and second[0] >= first[0] * 0.8:
        return '%s 和 %s 两期机会差不多' % (ym(first[1]), ym(second[1]))
    s0 = '最可能在 %s的那期，但把握一般' % ym(first[1])
    if second and second[0] >= 0.18:
        s0 += '，也可能等到 %s' % ym(second[1])
    return s0


def _txt_cla(n, cla, at):
    """下次中坚甄选：最可能在某月那期，也可能拖到再下一期。"""
    if n not in cla.m.cd:
        return ''
    r, miss, ahead = cla.state(n)
    per = _cla_dates(at, 3)
    if not per:
        return ''
    hit, still = [], 1.0
    for i, (pv, cnt) in enumerate(ahead):
        if i >= len(per):
            break
        q = (pv or 0.0) if cnt >= 5 else 0.0
        hit.append((still * q, per[i]))
        still *= (1 - q)
    if not any(x[0] > 0 for x in hit):
        return '缺席时长过久，暂无历史规律参考，接下来哪期都有可能。'
    return _cla_phrase(hit)


def _txt_cla_future(n, cla, at, md):
    """**未迁入的标准干员**：受中坚影响时同步预测「下次中坚甄选」（2026-12-19 用户定）。

    · 迁入前没有甄选资格 ⇒ 只从 md 之后的第一期甄选起算；
    · 刚入池按「缺席 0 次」起算（与 `Cla._curve` 的 miss 口径一致：从迁入后第一期开始计数）；
    · 四档措辞同 `_txt_cla`，句首注明「迁入中坚（YYYY 年 M 月）后」。
    """
    r = (P._v2_ops().get(n) or {}).get('rarity')
    per = [d for d in _cla_dates(at, 16) if d >= md]
    if not per:
        return ''
    hit, still = [], 1.0
    for i, d in enumerate(per[:3]):
        a, b = cla.C[r].get(i, [0, 0])
        q = (a / b) if b >= 5 else 0.0
        hit.append((still * q, d))
        still *= (1 - q)
    if not any(x[0] > 0 for x in hit):
        return ''
    return '迁入中坚（%d 年 %d 月）后，' % (md.year, md.month) + _cla_phrase(hit)


def _txt_migrate(n, at, kind):
    """迁入中坚：按国服实装日组排队（同组 5★+6★ 同批）；下一批截止贴到最近的限定池前边界。

    文案位次按**星级各排各的队**（`_mig_rank`）；批次判定仍用组位次 `_mig_step`。
    已迁入者（2026-12-20 用户定）：写「于<本服 ClassicDate>迁入中坚池」。
    """
    if kind == 'cla':
        cd = (P._v2_ops().get(n) or {}).get(srv.CDK)
        return '于%s迁入中坚池' % str(cd)[:10] if cd else ''
    rk, tot = _migrate(n)
    if not rk:
        return ''
    step = _mig_step(rk)
    rkk, totk = _mig_rank(n)
    rar = (P._v2_ops().get(n) or {}).get('rarity')
    star = {6: '六星', 5: '五星'}.get(rar, '')
    pres = '%s未迁入队列第 %d / %d 位' % (star, rkk, totk)
    d1, d2, d3 = _mig_next_date(at, 1), _mig_next_date(at, 2), _mig_next_date(at, 3)
    if step == 1 and d1:
        return '%s，下一批（%d 年 %d 月）大概率迁入，之后 UP 会明显变慢' % (
            pres, d1.year, d1.month)
    if step == 2 and d2:
        return '%s，约 %d 年 %d 月（再下一批）可能迁入，之后 UP 会明显变慢' % (
            pres, d2.year, d2.month)
    if step == 3 and d3:
        return '%s，约 %d 年 %d 月前后迁入（按每批约 %d 位外推）' % (
            pres, d3.year, d3.month, _mig_cut())
    return '%s，短期不会迁入' % pres


def main():
    cla = Cla(ATD)
    ops = P._v2_ops()
    rows = []
    for n in NAMES:
        info = ops.get(n)
        if not info:
            msg = '查无此人：%s（名字要与 operators.json 的 scName 一致）' % n
            if AS_JSON:
                print(json.dumps(dict(at=_at_txt(), server=srv.NAME,
                                      operator=n, error='not_found'),
                                 ensure_ascii=False))
            else:
                print(msg)
            continue
        r = info.get('rarity')
        lim = bool(info.get('isLimited'))
        in_cla = n in cla.m.cd and _dd(cla.m.cd[n]) < ATD
        kind = 'cla' if in_cla else ('lim' if lim else 'std')

        rec = dict(
            at=_at_txt(), server=srv.NAME, operator=n, rarity=r,
            op_type='中坚干员' if in_cla else ('限定干员' if lim else '标准干员'),
        )
        if lim:
            if 'up' in WANT:
                _fh = _future_hit(n, AT)
                rec['next_up'] = ('已官宣在 %s UP' % _fmt_rec(_fh[0], _fh[1]) if _fh
                                  else (_not_yet(n, _vis(AT)) or ''))
            else:
                rec['next_up'] = ''
            rec['next_shop'] = ''
            rec['next_cla'] = ''
            rec['migrate'] = ''
        else:
            rec['next_up'] = _txt_up(n, r, AT, kind, cla) if 'up' in WANT else ''
            rec['next_shop'] = _txt_shop(n, r, AT, kind) if 'shop' in WANT else ''
            rec['next_cla'] = _txt_cla(n, cla, AT) if 'cla' in WANT else ''
            if not rec['next_cla'] and kind == 'std' and 'cla' in WANT:
                _ut = rec['next_up'] or _txt_up(n, r, AT, kind, cla)
                _st = rec['next_shop'] or _txt_shop(n, r, AT, kind)
                if '迁入' in _ut + _st or '中坚池' in _ut + _st:
                    _md = _mig_date(n, AT, 'std')
                    if _md:
                        rec['next_cla'] = _txt_cla_future(n, cla, AT, _md)
            rec['migrate'] = _txt_migrate(n, AT, kind) if 'migrate' in WANT else ''
        rows.append(rec)

    if AS_JSON:
        for x in rows:
            print(json.dumps(x, ensure_ascii=False))
        return

    for x in rows:
        print('─' * 60)
        print('预测时间：' + x['at'])
        print('服务器：' + x['server'])
        print('干员：%s（%d★）' % (x['operator'], x['rarity']))
        print('干员类型：' + x['op_type'])
        for k, lab in (('next_up', '下次UP'), ('next_shop', '下次进店'),
                       ('next_cla', '下次中坚甄选'), ('migrate', '迁入中坚')):
            if x.get(k):
                print('%s：%s' % (lab, x[k]))
    if AS_TABLE:
        print()
        print('| 干员 | 类型 | 下次UP |')
        print('| --- | --- | --- |')
        for x in rows:
            print('| %s | %s | %s |' % (x['operator'], x['op_type'],
                                        x.get('next_up') or '—'))


if __name__ == '__main__':
    main()
