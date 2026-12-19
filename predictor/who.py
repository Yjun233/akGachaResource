# -*- coding: utf-8 -*-
"""单干员结论生成器（bot 用）—— 唯一入口

对应文档：`方案/单干员预测方案.md`

**用途**：给定服务器 + 预测时间，为指定干员生成结构化结论，供 bot 入库后直接查表回答。
不给人看表格，给人看也是这段话。

**字段**（每一项都是一句话）：服务器 / 干员 / 池 / 上次UP / 上次进店 /
下次UP / 下次进店 / 下次中坚甄选 / 迁入中坚

🔴 **已知 vs 预测**：
  · 【上次】是已知事实 ⇒ **精确到日 + 卡池期号**（如「2026-02-12 轮换池#178」）；
  · 【下次】是预测 ⇒ **不写期数、不精确到日**，用「X 年 A~B 月」；窗口起点就在本月时说「近 N 个月」。

**用法**：
    ARK_SERVER=sc python tools/who.py --sc 掠风 --at 2026-12-06
    python tools/who.py --tc 星熊 --at 2026-12-06 --fields up,shop
    python tools/who.py --sc 掠风 --json          # 供 bot 直接入库

参数：
    --at YYYY-MM-DD   预测基准日（默认今天）；只用该日之前已知的数据
    --fields a,b,c    up=下次UP  shop=下次进店  cla=下次中坚甄选  migrate=迁入中坚
                      默认全选；传空串表示四个预测都不写（只要已知部分）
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
STD_POOLS = ('double', 'joint', 'stdfes', 'single', 'limspr', 'limcel',
             'limsum', 'five', 'mainfes')

WIN_PAD = 14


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

    · 左侧就是本月（a 与 atd 同年同月）⇒ 「近 N 个月内」（N＝含本月在内的月数，同 `_when`）
    · 否则月份区间 `_mspan(a, b)`（2026-12-20 用户：别写「最近 3 期内（历史…）」这种，
      写「根据历史规律，预计会在 X 进店」；左侧本月就写「近 N 个月」）
    """
    a = atd
    b = _plus(atd, max(0, tmx))
    if a.year == atd.year and a.month == atd.month:
        n = (b.year - a.year) * 12 + (b.month - a.month) + 1
        return '近 %d 个月内' % n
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
    """已知记录 → '2026-02-12 轮换池#178' / '2025-12-05 单六池'。"""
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
                g.append((c - a).days)
    g.sort()
    _GAP[key] = g
    return g


def _beyond(g, c):
    """已等 c 天是否已超出历史区间的高段（⇒ 只能说"随时可能"，不能给窗口）。"""
    return bool(g) and c >= g[min(len(g) - 1, int(len(g) * 0.85))]


def _rest_window(g, c, minn=6):
    """间隔样本 g、已等 c 天 → 剩余等待的 (p25, p50, p75)。"""
    rest = sorted(max(0, x - c) for x in g if x > c)
    if len(rest) < minn:
        return None, len(rest)
    q = lambda p: rest[min(len(rest) - 1, int(len(rest) * p))]
    return (q(.25), q(.50), q(.75)), len(rest)


def _tail_hint(g, c, minn=6):
    """首进/首UP 的尾段：已等 c 天时，剩余等待的 (样本数, 最短, 最长)。

    已等得越久，剩下的样本越少、也越挤在短窗口里 —— 这时放弃给时间反而是错的。
    样本数 < minn 就说明「历史到过这个天数的人本来就少」，最长值可直接当作上界用。
    """
    rest = sorted(max(0, x - c) for x in g if x > c)
    if not rest:
        return 0, None, None
    return len(rest), rest[0], rest[-1]


def _window(fam, r, is_shop, c, at):
    """已等 c 天 → ((p25, p50, p75), 剩余样本数)。"""
    return _rest_window(_gaps(fam, r, is_shop, at), c)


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


def _shop_head(at, r=6):
    """标准池里「从未进店、未迁出、非限定」的人，按实装日升序（第 1 位＝首进队首）。"""
    atd = _vis(at)
    ops = P._v2_ops()
    out = []
    for n, v in ops.items():
        if v.get('rarity') != r or v.get('isLimited') or _last(n, True, atd):
            continue
        cdk = v.get(srv.CDK)
        if cdk and _dd(cdk) <= atd:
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
    if pos > 8:
        return ('首进队列第 %d / %d 位；前面 %d 人还没进过店，按历史节奏外推，'
                '预计在 %s轮到' % (pos, len(q), pos - 1, sp))
    return ('首进队列第 %d / %d 位；前面 %d 人还没进过店，按历史节奏预计在 %s轮到'
            % (pos, len(q), pos - 1, sp))


def _next_period_start(at):
    """标准轮换池「下一期」开启日：取库里最后的 double 池开始日，每 14 天往后推到 at 之后。"""
    at = _d(at)
    ds = [_dd(v['startDate']) for v in _banners().values()
          if isinstance(v, dict) and v.get('type') == 'double' and v.get('startDate')]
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
            out.append((ds[0] - b0).days)
    out.sort()
    _GAP[key] = out
    return out


def _is_near_txt(t):
    """文案是否为「近 N 个月」（窗口起点在当月的相对写法）。"""
    return bool(t) and t.startswith('近 ')


def _when(win, at, cut=None):
    """(p25, p50, p75) → 月份窗口；起点就在本月时说「近 N 个月」（N 含本月）。

    2026-12-19 用户定：不再用「近几期内 / 近几个月内」这种带「几」的模糊代词。
    区间右端统一补 WIN_PAD 天（远期队列系统性偏早，见 WIN_PAD 注释）。
    cut（可选）：把展示区间截到该日（迁入前口径不外溢过迁入节点；整段在 cut 后则压成 cut 当月）。
    """
    at = _d(at)
    if not win:
        return None
    a = _plus(at, win[0])
    b = _plus(at, win[2] + WIN_PAD)
    if cut is not None:
        cut = _d(cut)
        if a > cut:
            a = b = cut
        elif b > cut:
            b = cut
    if (a.year, a.month) == (at.year, at.month):
        n = (b.year - a.year) * 12 + (b.month - a.month) + 1
        return '近 %d 个月' % n
    return _mspan(a, b)


def _win_txt(win, at, cut=None):
    """窗口 → 文案（与 _when 同口径，右端同样补 WIN_PAD；cut 见 _when）。"""
    return _when(win, at, cut)


_RSTATE = None


def _rstate():
    global _RSTATE
    if _RSTATE is None:
        import single_rerun_window as RW
        _RSTATE = RW.rerun_state()
    return _RSTATE


def _rerun(n, at):
    at = _d(at)
    """(kind, 预计复刻日, 队列位次)。kind: head / queued / done / never / none"""
    st = _rstate()
    act = next((k for k, x in st.items() if n in x['six']), None)
    if act is None:
        return ('none', None, 0)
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
    if rank > 1:
        return ('queued', None, rank)
    import single_rerun_window as RW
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
            if not n or v.get(srv.CDK) or v.get('isLimited'):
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
    if v.get(srv.CDK) or v.get('isLimited'):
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

    · 限定干员：**照抄同期（同国服实装日）常驻干员的预计实装月份**
      （2026-12-19 用户定；限定与同批常驻历史 100% 同日实装）。
    · 本服实装日已给出且在未来 ⇒ 用该月（不精确到日，见方案 7.1）
    · 本服还没有实装日 ⇒ 用国服实装日 + 本服近 12 批实装滞后（p25~p75）估月份范围
    · 国服也还没实装 ⇒ 给国服月份
    """
    v = P._v2_ops().get(n) or {}
    if v.get('isLimited'):
        sc = v.get('scReleaseDate')
        if sc:
            sc10 = str(sc)[:10]
            spans = []
            for k, w in P._v2_ops().items():
                if k == n or w.get('isLimited'):
                    continue
                wsc = w.get('scReleaseDate')
                if wsc and str(wsc)[:10] == sc10:
                    sp = _rel_span(w, atd)
                    if sp:
                        spans.append(sp)
            if spans:
                a = min(x[0] for x in spans)
                b = max(x[1] for x in spans)
                if b < atd:
                    return '尚未实装；已到本服实装窗口（等官方公布）'
                return '尚未实装（预计 %s实装）' % _mspan(max(a, atd), b)
    rel = v.get(srv.REL)
    if rel:
        rd = _dd(rel)
        if rd > atd:
            return '尚未实装（预计 %s实装）' % _mspan(rd, rd)
        return None
    sc = v.get('scReleaseDate')
    if not sc:
        return None
    scd = _dd(sc)
    if atd < scd:
        return '尚未实装（国服预计 %s实装）' % _mspan(scd, scd)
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
    """下次UP 的前缀（正在UP中 / 刚结束UP）；与 core 的 lead 同式。"""
    atd = _vis(at)
    cur = _pool_span(n, at, active=True)
    lastp = _pool_span(n, at)
    if cur:
        return '正在 UP 中（%s）；' % _span_txt(cur[0], cur[1])
    if lastp and 0 <= (atd - lastp[1]).days <= 21:
        return '刚刚结束 UP（%s 收池）；' % lastp[1].isoformat()
    return ''


def _shop_lead(n, at):
    """下次进店 的前缀（正在进店位 / 刚刚进过店）；与 core 的 lead 同式。"""
    atd = _vis(at)
    cur = _pool_span(n, at, shop=True, active=True)
    lastp = _pool_span(n, at, shop=True)
    if cur:
        return '正在进店位（%s）；' % _span_txt(cur[0], cur[1])
    if lastp and 0 <= (atd - lastp[1]).days <= 21:
        return '刚刚进过店（%s 收池）；' % lastp[1].isoformat()
    return ''


def _body_after(txt, lead):
    """剥掉前缀 lead；再把「下次还很久，」这种相对短语去掉（拼接时改用口径短语）。"""
    b = txt[len(lead):] if lead and txt.startswith(lead) else txt
    for q in ('下次还很久，',):
        if b.startswith(q):
            b = b[len(q):]
    return b


def _brief_up(txt):
    """两说时把「下次UP」正文压成短句（2026-12-19 用户样例）。

    在 X 普通 UP，或者在 Y 进店 / 在 X 进店 / 在 X 普通 UP 或进店都有可能 / 在 X 普通 UP。
    认不出的形态原样返回。
    """
    t = txt.strip()
    m = re.match(r'^下次露面普通 UP 和(?:直接)?进店都有可能：普通 UP 预计在 (.*?)，(?:直接)?进店预计在 (.*)$', t)
    if m:
        return '在 %s普通 UP，或者在 %s进店' % (m.group(1), m.group(2))
    m = re.match(r'^要么先有一次普通 UP（(.*?)）；要么等(?:直接)?进店（(.*?)）$', t)
    if m:
        return '在 %s普通 UP，或者在 %s进店' % (m.group(1), m.group(2))
    m = re.match(r'^(.*)会有一次露面，是普通 UP 还是(?:直接)?进店不好说$', t)
    if m:
        return '在 %s普通 UP 或进店都有可能' % m.group(1)
    m = re.match(r'^下次露面大概率是(?:直接)?进店（(.*)）$', t)
    if m:
        return '在 %s进店' % m.group(1)
    if t.startswith('预计在 ') and not t.startswith('预计在 近'):
        return '在 %s普通 UP' % t[len('预计在 '):]
    if t.startswith('预计 ') and not t.startswith('预计 近'):
        return '在 %s普通 UP' % t[len('预计 '):]
    return t


def _brief_span(txt):
    """两说时把「下次进店」正文压成「在 X」。"""
    t = txt.strip()
    for pre in ('预计在 ', '预计 '):
        if t.startswith(pre):
            return '在 ' + t[len(pre):]
    return t


def _txt_up(n, r, at, kind, cla):
    """下次 UP 文案：标准干员按「迁入中坚」规则切口径（2026-12-19）。"""
    if kind == 'std':
        md = _mig_date(n, at, kind)
        last = _last(n, False, at)
        if md and last and not _future_hit(n, at) and not _not_yet(n, _vis(at)):
            atd = _vis(at)
            c = (atd - last[0]).days
            w, _ns = _window('std', r, False, c, atd)
            if w:
                u0, u1 = _span_dates(w, atd)
                lead = _up_lead(n, at)
                if u0 >= md:
                    t = _txt_up_core(n, r, at, 'cla', cla)
                    return t + '（%s迁入中坚后按中坚节奏）' % _ym(md)
                if md <= u1:
                    b_std = _body_after(_txt_up_core(n, r, at, 'std', cla, _no_mig=True, _cut=md), lead)
                    b_cla = _body_after(_txt_up_core(n, r, at, 'cla', cla), lead)
                    return (lead + '预计要么是轮换池：' + _brief_up(b_std)
                            + '；要么是中坚池：' + _brief_up(b_cla))
    return _txt_up_core(n, r, at, kind, cla)


def _txt_up_core(n, r, at, kind, cla, _no_mig=False, _cut=None):
    """下次 UP 的文案（core：只算给定池口径）。"""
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
    when = _when(win, atd, _cut)
    mig = '' if _no_mig else _mig_note(n, atd, kind, _plus(atd, win[2]) if win else None)

    rk, rd, rrank = _rerun(n, at)
    if rk == 'head' and rd:
        r0 = max(rd - datetime.timedelta(days=28), atd)
        r1 = max(rd + datetime.timedelta(days=28), atd)
        if win:
            u0, u1 = _plus(atd, win[0]), _plus(atd, win[2])
            if u1 <= r0:
                pass
            elif u0 >= r0:
                return '等 %s的单六复刻（比常规 UP 更早）' % _mspan(r0, r1)
            else:
                return '要么 %s左右常规 UP；要么一直等到 %s左右的复刻' % (
                    _mspan(u0, u1), _mspan(r0, r1))
        else:
            return '等 %s的单六复刻' % _mspan(r0, r1)
    tail = ''
    if rk == 'queued' and rrank:
        tail = '（单六复刻排在队列第 %d 位，短期不会）' % rrank

    if not last:
        fg = _first_gaps(fam, r, 'up', atd) if c is not None else []
        fwin, fns = _rest_window(fg, c) if fg else (None, 0)
        fwhen = _when(fwin, atd, _cut)
        hint = ''
        if fwin is None and fg and c is not None:
            tn, _, tmx = _tail_hint(fg, c)
            if tn and tmx is not None:
                k = max(1, -(-tmx // 7))
                hint = '根据历史规律，预计在%s会有一次' % _tail_range_txt(atd, tmx)
            elif not tn:
                hint = '已超历史上所有首次 UP 的等待纪录（最长 %d 天），只能等下一轮' % fg[-1]
        try:
            q = cla.m.firstup_queue(r)
        except Exception:
            q = []
        pos = (q.index(n) + 1) if n in q else None
        _noup = '迁入中坚后尚未 UP' if (fam == 'cla' and _is_cla_now(n, atd)) else '尚未首次 UP'
        if pos:
            return '%s，队列第 %d / %d 位；%s%s' % (
                _noup, pos, len(q), ('预计 %s' % fwhen) if fwhen else (hint or '无可靠时间'), mig)
        if fwhen:
            if fam == 'cla' and _is_cla_now(n, atd):
                return '迁入中坚后尚未 UP，%s大概率会有一次%s' % (fwhen, mig)
            return '过实装首出后尚未再 UP，%s大概率会有一次%s' % (fwhen, mig)
        return _noup + '，' + (hint or '暂无可靠时间') + mig

    cur = _pool_span(n, at, active=True)
    lastp = _pool_span(n, at)
    lead = ''
    if cur:
        lead = '正在 UP 中（%s）；' % _span_txt(cur[0], cur[1])
    elif lastp and 0 <= (atd - lastp[1]).days <= 21:
        lead = '刚刚结束 UP（%s 收池）；' % lastp[1].isoformat()

    if win is None:
        _gu2 = _gaps(fam, r, False, atd)
        _tn, _, _tmx = _tail_hint(_gu2, c)
        if _tmx is not None:
            return lead + ('根据历史规律，预计在%s会有一次' % _tail_range_txt(atd, _tmx)) + tail + mig
        body = ('已超历史常见区间，随时可能，但不宜当作近期事件'
                if _beyond(_gu2, c) else '历史样本不足，暂不给时间')
        return lead + body + tail + mig

    ls = _cla_last(n, True, at) if fam == 'cla' and _is_cla_now(n, atd) else _last(n, True, at)
    if not ls and r in (6, 5) and fam == 'std':
        qq = [x[1] for x in _shop_head(atd, r)]
        if n in qq:
            _pos = qq.index(n) + 1
            if r == 6:
                _relv = (P._v2_ops().get(n) or {}).get(srv.REL)
                _c0 = (atd - _dd(_relv)).days if _relv else None
                _span = _first_rhythm_span(atd, _pos, _c0)
            else:
                _span = _first_five_span(atd, n, r)
            if _span:
                _s0, _s1 = _span
                _u0, _u1 = _plus(atd, win[0]), _plus(atd, win[2])
                _stxt, _utxt = _mspan(_s0, _s1), _mspan(_u0, _u1)
                if _pos <= 3:
                    body = '下次露面大概率是首次进店（%s）' % _stxt
                elif _pos <= 5:
                    if _utxt == _stxt:
                        body = '%s会有一次露面，是先有一次普通 UP、还是直接首次进店不好说' % _utxt
                    elif _s0 < _u0:
                        body = '要么等到 %s首次进店；要么在 %s有一次普通 UP' % (_stxt, _utxt)
                    else:
                        body = '要么在 %s有一次普通 UP；要么等到 %s首次进店' % (_utxt, _stxt)
                else:
                    if _u1 < _s0:
                        body = '预计在 %s' % _utxt
                    else:
                        body = '首次进店前多半会先有一次普通 UP（预计在 %s），首次进店要等到 %s' % (
                            _utxt, _stxt)
                return lead + body + tail + mig

    ls = _cla_last(n, True, at) if fam == 'cla' and _is_cla_now(n, atd) else _last(n, True, at)
    sw = None
    _c_shop = None
    if ls:
        _c_shop = (atd - ls[0]).days
        sw, _ns = _window(fam, r, True, _c_shop, atd)
    elif fam == 'cla' and _is_cla_now(n, atd):
        _cd = (P._v2_ops().get(n) or {}).get(srv.CDK)
        if _cd:
            _c_shop = (atd - _dd(_cd)).days
            sw, _ns = _rest_window(_first_gaps('cla', r, 'shop', atd), _c_shop)
    if sw:
        if True:
            s0, s1 = _plus(atd, sw[0]), _plus(atd, sw[2])
            u0, u1 = _plus(atd, win[0]), _plus(atd, win[2])
            stxt, utxt = _win_txt(sw, atd, _cut), _win_txt(win, atd, _cut)
            shop_word = '直接进店' if kind == 'cla' else '进店'
            _near_u, _near_s = (win[1] <= 45), (sw[1] <= 45)
            cs = _c_shop
            _cla_p = None
            if fam == 'cla':
                _nr = _cla_nord(n, atd)
                _cla_p = _cla_shop_odds(r, _nr, cs)
            if _cla_p is not None:
                if _cla_p >= 0.75:
                    body = '下次露面大概率是%s（%s）' % (shop_word, stxt)
                    return lead + body + tail + mig
                if _cla_p > 0.25:
                    if utxt == stxt:
                        body = '%s会有一次露面，是普通 UP 还是%s不好说' % (utxt, shop_word)
                    else:
                        body = '下次露面普通 UP 和%s都有可能：普通 UP 预计在 %s，%s预计在 %s' % (
                            shop_word, utxt, shop_word, stxt)
                    return lead + body + tail + mig
            else:
                gg = _gaps(fam, r, True, atd)
                cpct = 100.0 * sum(1 for x in gg if x <= cs) / len(gg) if gg else 0.0
                gu = _gaps(fam, r, False, atd)
                cu = c if c is not None else 0
                upct = 100.0 * sum(1 for x in gu if x <= cu) / len(gu) if gu else 0.0
                if s1 < u0:
                    body = '下次露面大概率是%s（%s）' % (shop_word, stxt)
                    return lead + body + tail + mig
                if s0 <= u1 and not (_near_u and _near_s):
                    if cpct >= 40:
                        body = '下次露面大概率是%s（%s）' % (shop_word, stxt)
                        return lead + body + tail + mig
                    if u0 < s1 and upct >= 70:
                        if utxt == stxt:
                            body = '%s会有一次露面，是普通 UP 还是进店不好说' % utxt
                        else:
                            body = '要么先有一次普通 UP（%s）；要么等%s（%s）' % (utxt, shop_word, stxt)
                        return lead + body + tail + mig
                    if u0 < s1:
                        if utxt == stxt:
                            body = '%s会有一次露面，是普通 UP 还是%s不好说' % (utxt, shop_word)
                        else:
                            body = '下次露面普通 UP 和%s都有可能：普通 UP 预计在 %s，%s预计在 %s' % (
                                shop_word, utxt, shop_word, stxt)
                        return lead + body + tail + mig

    if _is_near_txt(when):
        body = ('%s大概率再有一次' % when) if lead else ('%s大概率 UP' % when)
    elif lead:
        body = '下次还很久，预计在 %s' % when
    else:
        body = '预计 %s' % when
    return lead + body + tail + mig


def _txt_shop(n, r, at, kind):
    """下次进店文案：标准干员按「迁入中坚」规则切口径（2026-12-19 用户定）。

    · 轮换池窗口起点已在迁入日之后 ⇒ 直接按中坚池口径（`kind='cla'`）算；
    · 迁入日落在窗口范围内 ⇒ 两种情况都说（迁入前轮换池口径 / 迁入后中坚口径）。
    """
    if kind == 'std':
        md = _mig_date(n, at, kind)
        last = _last(n, True, at)
        if md and last and not _future_hit(n, at, shop=True):
            atd = _vis(at)
            c = (atd - last[0]).days
            w, _ns = _window('std', r, True, c, atd)
            if w:
                s0, s1 = _span_dates(w, atd)
                if s0 >= md:
                    t = _txt_shop_core(n, r, at, 'cla')
                    return t + '（%s迁入中坚后按中坚节奏）' % _ym(md)
                if md <= s1:
                    lead = _shop_lead(n, at)
                    a0, a1 = _plus(atd, w[0]), min(s1, md)
                    part = '在 %s' % _mspan(a0, a1)
                    cb = _brief_span(_body_after(_txt_shop_core(n, r, at, 'cla'), lead))
                    return (lead + '预计要么是轮换池：' + part
                            + '；要么是中坚池：' + cb)
    return _txt_shop_core(n, r, at, kind)


def _txt_shop_core(n, r, at, kind, _no_mig=False):
    """下次进店（该员所在池的进店位）的文案（core：只算给定池口径）。"""
    atd = _vis(at)
    fh = _future_hit(n, at, shop=True)
    if fh:
        return '已官宣在 %s 进店' % _fmt_rec(fh[0], fh[1])
    fam = 'cla' if kind == 'cla' else 'std'
    last = _cla_last(n, True, at) if fam == 'cla' and _is_cla_now(n, atd) else _last(n, True, at)
    cur = _pool_span(n, at, shop=True, active=True)
    lastp = _pool_span(n, at, shop=True)
    if last:
        c = (atd - last[0]).days
        win, ns = _window(fam, r, True, c, atd)
    else:
        v = P._v2_ops().get(n, {})
        base = v.get(srv.CDK) if fam == 'cla' else v.get(srv.REL)
        if not base:
            return '暂无可靠时间'
        c = (atd - _dd(base)).days
        win, ns = _rest_window(_first_gaps(fam, r, 'shop', atd), c)
    when = _when(win, atd)
    mig = '' if _no_mig else _mig_note(n, atd, kind, _plus(atd, win[2]) if win else None)
    lead, never = '', False
    if cur:
        lead = '正在进店位（%s）；' % _span_txt(cur[0], cur[1])
    elif lastp and 0 <= (atd - lastp[1]).days <= 21:
        lead = '刚刚进过店（%s 收池）；' % lastp[1].isoformat()
    elif not last:
        lead = '迁入中坚后尚未进过店；' if (fam == 'cla' and _is_cla_now(n, atd)) else '从未进过店；'
        never = True
    if never and c is not None:
        if r == 6 and fam == 'std':
            txt = _txt_first_rhythm(n, atd, c)
            if txt:
                return txt + mig
        if r == 5 and fam == 'std':
            q5 = [x[1] for x in _shop_head(atd, 5)]
            if n in q5:
                _p = q5.index(n) + 1
                lead = ('首进队首；' if _p == 1 else
                        '首进队列第 %d / %d 位；前面 %d 人还没进过店，' % (_p, len(q5), _p - 1))
        fg = _first_gaps(fam, r, 'shop', atd)
        tn, _, tmx = _tail_hint(fg, c)
        if tmx is not None and (win is None or tmx <= 42):
            return lead + ('根据历史规律，预计会在%s进店' % _tail_range_txt(atd, tmx)) + mig
        if win is None:
            if fg and not tn:
                return lead + ('已超历史上所有首次进店的等待纪录（最长 %d 天），'
                               '没有先例可参照，随时可能' % fg[-1]) + mig
            return lead + '历史样本不足，暂不给时间' + mig
    elif win is None:
        _gs2 = _gaps(fam, r, True, atd)
        _tn, _, _tmx = _tail_hint(_gs2, c)
        if _tmx is not None:
            return lead + ('根据历史规律，预计会在%s进店' % _tail_range_txt(atd, _tmx)) + mig
        body = ('已超历史常见区间，随时可能，但不宜当作近期事件'
                if _beyond(_gs2, c) else '历史样本不足，暂不给时间')
        return lead + body + mig
    if _is_near_txt(when):
        body = '%s大概率进店' % when
    elif lead and not never:
        body = '下次还很久，预计在 %s' % when
    else:
        body = '预计 %s' % when
    return lead + body + mig


def _cla_dates(at, k=3):
    """未来 k 期甄选的预估开池日（按历史间隔中位外推；只用来讲"哪个月那期"）。"""
    at = _d(at)
    ds = sorted(_dd(v['startDate']) for v in _banners().values()
                if isinstance(v, dict) and v.get('type') == 'clafes' and v.get('startDate'))
    ds = [d for d in ds if d <= at]
    if len(ds) < 3:
        return []
    iv = sorted((b - a).days for a, b in zip(ds, ds[1:]))
    step = iv[len(iv) // 2]
    out, base = [], ds[-1]
    while len(out) < k:
        base = base + datetime.timedelta(days=step)
        out.append(base)
    return out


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
    """
    if kind == 'cla':
        return ''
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

        lu = _last(n, False, AT)
        ls = _last(n, True, AT)
        rec = dict(
            at=_at_txt(), server=srv.NAME, operator=n, rarity=r,
            op_type='中坚干员' if in_cla else ('限定干员' if lim else '标准干员'),
            last_up=((_fmt_rec(lu[0], lu[1])
                      + ('（该期是进店位）' if ls and lu[0] == ls[0] else '')) if lu
                     else ((_fmt_rec(*_debut_rec(n, ATD)) + '（实装首出）') if _debut_rec(n, ATD)
                           else '无记录')),
            last_shop=_fmt_rec(ls[0], ls[1]) if ls else '无记录',
        )
        if lim:
            _ny = _not_yet(n, ATD)
            rec['next_up'] = _ny if _ny else '限定干员，只在限定池出现，不给时点'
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
        print('上次UP：' + x['last_up'])
        print('上次进店：' + x['last_shop'])
        for k, lab in (('next_up', '下次UP'), ('next_shop', '下次进店'),
                       ('next_cla', '下次中坚甄选'), ('migrate', '迁入中坚')):
            if x.get(k):
                print('%s：%s' % (lab, x[k]))
    if AS_TABLE:
        print()
        print('| 干员 | 类型 | 上次UP | 下次UP |')
        print('| --- | --- | --- | --- |')
        for x in rows:
            print('| %s | %s | %s | %s |' % (x['operator'], x['op_type'],
                                             x['last_up'], x.get('next_up') or '—'))


if __name__ == '__main__':
    main()
