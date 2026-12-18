# -*- coding: utf-8 -*-
"""卡池历史底座 —— `predict.py`（整期名单）与 `who.py`（单干员预测）共用。

2026-12-18 从 `predict.py` 抽离（方案 §6.0.0 / 目录工具说明）：单干员链原先把整份
predict（3531 行、连带 events / LTR / plans 等）import 进来只为了 4 样东西
（`dd` / `all_banners` / `_v2_ops` / `Model('classic')` 的一小部分）。
现在这些公共部分放在本模块，**单一口径，两边都从这里取**：

  · `dd` / `L` / `load_banners` / `all_banners` / `_v2_ops`
  · `shiftout()` —— 中坚甄选 / 中坚必new池 的 14 天顺延（原 `predict._shiftout`；
    CLI 窗口 `CLA_WINDOWS` / `--no-cla-auto` / `NEWP_NOTE` 仍由 predict 的薄包装传入）
  · `History` —— 选中池子的历史底账（operators / series / _full / TARGET / END /
    cup / cupT / dup / csh / csh_std / cup_std / POOL）、`truncate()`、`firstup_queue()`

`predict.Model(History)` 是它的子类（另加 TH/PRUNE/run/fit…）；
`who.py` 的 `Cla` 直接用 `History('classic')`。

⚠️ 改这里的口径 = 同时影响整期预测与单干员预测 —— 改前先对拍两边输出。
"""
import os
import sys
import json
import datetime
import collections

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srv

D = srv.D


def dd(s):
    return datetime.date.fromisoformat(s)


def L(f):
    d = json.load(open(D + f, encoding='utf-8'))
    # 库改版后干员名按服分列（scName/enName/tcName），这里归一化为 'name'
    return srv.norm_ops(d) if f == 'operators.json' else d


def load_banners(f):
    d = L(f)
    if isinstance(d, dict) and isinstance(d.get('banners'), dict):
        return srv.norm_banners(d['banners'])
    return srv.norm_banners(d)


def all_banners():
    """标准寻访 + 中坚寻访（中坚文件名兼容 cla / mid 两代）+ oth/custom/overlay —— 按 srv.CODE 取服务端"""
    return srv.load_all(load_banners)


_V2_OPS = None


def _v2_ops():
    """{scName: operator} —— 与 banners 的 scCharName 同一名字空间（缓存）。"""
    global _V2_OPS
    if _V2_OPS is None:
        _V2_OPS = {v['scName']: v for v in json.load(
            open(os.path.join(srv.D, 'operators.json'), encoding='utf-8')
        ).values() if v.get('scName')}
    return _V2_OPS


def shiftout(t, pool='classic', cla_windows=(), cla_auto=True, note=None):
    """目标起始日若落在中坚甄选 / 必new池窗口内，整体顺延到下一个 14 天网格点。

    🔴 必new 自动顺延**只对 classic**：轮换池没有必new这回事，若目标期恰好落在
       国服 12-24 那格，无脑顺延就会把轮换池的期号整体推后两周。

    参数：
      cla_windows  显式指定的顺延窗口 [(start_date, end_date), ...]（predict 的 --cla-window）
      cla_auto     是否允许按 cla_newpool 自动顺延（predict 的 --no-cla-auto 关）
      note         长度 1 的 list；必要时写入说明文字（predict 的 NEWP_NOTE）；who 传 None
    """
    import cla_newpool
    while any(s <= t < e for s, e in cla_windows):
        t = t + datetime.timedelta(days=14)
    if cla_auto and not cla_windows and pool == 'classic':
        try:
            u = cla_newpool.unique_slot(t)
        except Exception:            # 数据异常时不阻塞出稿
            u = None
        if u == t:
            if note is not None:
                if t in set(cla_newpool.known_clanew()):
                    note[0] = ('中坚必new池：%s 已在数据库登记（banners_oth·clanew）'
                               '⇒ 本期顺延到 %s；可用 --no-cla-auto 关闭'
                               % (t.isoformat(), (t + datetime.timedelta(days=14)).isoformat()))
                else:
                    note[0] = ('中坚必new池：%s 这一格按年度规律推定（间隔 %s，两年一致）'
                               '⇒ 本期顺延到 %s；若今年不办，用 --no-cla-auto 关闭'
                               % (t.isoformat(), '364', (t + datetime.timedelta(days=14)).isoformat()))
            t = t + datetime.timedelta(days=14)
    return t


class History:
    """选中池子的历史底账（`predict.Model` 与 `who.Cla` 共用的那部分）。

    字段（口径与 predict.Model 完全一致）：
      ops / byname / cid / cd / rel
      series / _full / N / T / TARGET / END
      cup / cupT（冷却计入池的 UP 日；(日, 池型)）、dup / csh / csh_std / cup_std / POOL
    方法：
      truncate(HI)、firstup_queue(r, t=None)、_shift_target(t)、_pool0()
    ⚠️ cup/cupT/csh_std/cup_std 是全量构造、truncate 不重建 → 读取带 x < TARGET 过滤。
    """

    def __init__(self, pool='classic', COOL=None, fq_lim_on=False):
        self.pool = pool
        self.COOL = tuple(COOL) if COOL is not None else ('classic',)
        self.FQ_LIM_ON = bool(fq_lim_on)
        b = all_banners()
        self.ops = L('operators.json')
        self.byname = {v['name']: v for v in self.ops.values()}
        self.cid = {v['name']: k for k, v in self.ops.items()}
        # ⚠️ 中坚迁入日字段名两服不同：国服 classicDate（无前缀），其余 {CODE}ClassicDate
        self.cd = {v['name']: v[srv.CDK]
                   for v in self.ops.values() if v.get(srv.CDK)}
        # ★ 实装日：首次进店 / 首次UP 都按实装顺序排队
        self.rel = {v['name']: dd(v[srv.REL])
                    for v in self.ops.values() if v.get(srv.REL)}
        self.series = sorted([v for v in b.values() if v.get('type') == pool],
                             key=lambda v: v['startDate'])
        self._full = list(self.series)     # truncate 的基准，始终是全量
        self.N = len(self.series)
        self.T = self.N + 1
        self.TARGET = self._shift_target(dd(self.series[-1]['endDate']))
        self.END = self.TARGET + datetime.timedelta(days=14)
        self.cup = collections.defaultdict(list)     # 冷却计入池的 UP 日
        # ★ 2026-10-19：与 cup 同源的「带池型」版本，供 --pool-src 用。
        #   ⚠️ truncate() 不重建 cup/cupT（全量构造），故读取时必须带 x < TARGET 过滤。
        self.cupT = collections.defaultdict(list)    # (UP 日, 池型)
        for t in self.COOL:
            for v in b.values():
                if v.get('type') != t: continue
                for o in v['upOperators']:
                    # ★ 2026-10-14：限定池纳入轮换口径，但限定干员本人无视。
                    #   四类老池里没有 isLimited=True 的 UP，此过滤对它们无影响。
                    if o.get('isLimited'): continue
                    self.cup[o['name']].append(dd(v['startDate']))
                    self.cupT[o['name']].append((dd(v['startDate']), t))
        for n in self.cup: self.cup[n] = sorted(self.cup[n])
        for n in self.cupT: self.cupT[n] = sorted(self.cupT[n])
        self.dup = collections.defaultdict(list)     # 本池（自身池）出场日
        for v in self.series:
            for o in v['upOperators']:
                self.dup[o['name']].append(dd(v['startDate']))
        self.csh = collections.defaultdict(list)     # 本池进店日
        for v in self.series:
            for o in v['upOperators']:
                if o.get('isShop'): self.csh[o['name']].append(dd(v['startDate']))
        for n in self.csh: self.csh[n] = sorted(self.csh[n])
        # ★ 跨池进店史（2026-10-19 研究用）：干员在**标准池**的进店日。
        #   ⚠️ 与 cup 同：__init__ 全量构造、truncate() 不重建，读取必须带 x < TARGET 过滤。
        self.csh_std = collections.defaultdict(list)
        for v in b.values():
            if v.get('type') != 'double': continue
            for o in v['upOperators']:
                if o.get('isShop'): self.csh_std[o['name']].append(dd(v['startDate']))
        for n in self.csh_std: self.csh_std[n] = sorted(self.csh_std[n])
        # ★ 标准寻访的**出场**历史（含陪跑，不限于进店）——`--cla-cdx-up` 用。
        #   ⚠️ 同样是 __init__ 全量构造、truncate() 不重建 → 读取必须带 x < TARGET 过滤。
        self.cup_std = collections.defaultdict(list)
        for v in b.values():
            if v.get('type') != 'double':
                continue
            for o in v['upOperators']:
                self.cup_std[o['name']].append(dd(v['startDate']))
        for n in self.cup_std:
            self.cup_std[n] = sorted(self.cup_std[n])
        self.POOL = self._pool0()

    def _shift_target(self, t):
        """把「最后一期 endDate」顺延成目标期起始日。predict.Model 覆写为带 CLI 窗口的 _shiftout。"""
        return shiftout(t, self.pool)

    def truncate(self, HI):
        """走前推：只保留前 HI 期历史，并按同一口径重建全部派生数据。

        ⚠️ 必须走这里，不要直接改 self.series：派生数据在 __init__ 里算好，
        直接换 series 会让 csh / POOL / fit 与 series 不一致，回测结论不可信。
        ★ 2026-10-12 修：原先每次从「当前 series」截取，第二次 truncate 取到的是
        已被裁过的序列 —— 递增多次调用会静默少期（回测里必须每期新建 Model 才对）。
        现改为始终以 __init__ 记下的全量序列为准，同一个 Model 可反复 truncate。
        """
        full = self._full
        self.series = full[:HI]
        self.N = HI
        self.T = HI + 1
        # ★ 2026-10-13 修：回测期（HI < N）的目标期起始日直接取真值 full[HI].startDate；
        #   生产环境（HI == N，预测尚不存在的下一期）走顺延。
        if HI < len(full):
            self.TARGET = dd(full[HI]['startDate'])
        else:
            self.TARGET = self._shift_target(dd(full[HI - 1]['endDate']))
        self.END = self.TARGET + datetime.timedelta(days=14)
        self.dup = collections.defaultdict(list)
        self.csh = collections.defaultdict(list)
        for v in self.series:
            for o in v['upOperators']:
                self.dup[o['name']].append(dd(v['startDate']))
                if o.get('isShop'):
                    self.csh[o['name']].append(dd(v['startDate']))
        for n in self.csh:
            self.csh[n] = sorted(self.csh[n])
        for n in self.dup:
            self.dup[n] = sorted(self.dup[n])
        self.POOL = self._pool0()
        return self

    def _pool0(self):
        if self.pool == 'classic':
            return set(self.cd) | set(self.cup)
        return set(self.cup)          # double：在冷却池露过面的全部人

    def firstup_queue(self, r=6, t=None):
        """首次 **UP** 队列：实装后从未在「标准寻访组」以 UP 身份露过面的干员，
        按实装日升序。返回 [(实装日, name), ...]。队首 = 下一个最该发生
        "落地后第一次 up" 的人。

        口径（2026-10-20 定，predict.py 与 who.py 共用）：
        · single（实装当天的「落地首出」）**不算 UP 露面**；
          正确口径 = 除 `single` 外的所有 UP 池（double/joint/stdfes/lim*/mainfes/five）。
        · 一律带 `x < t` 过滤（cupT 全量构造、truncate 不重建）。
        · 过滤：星级、isLimited、未实装、已迁出（cd <= t）、实装超 700 天。
        """
        t = t or self.TARGET
        STD = tuple(x for x in self.COOL if x != 'single')
        out = []
        for n, v in self.byname.items():
            if v.get('rarity') != r or v.get('isLimited') or n not in self.rel:
                continue
            if self.rel[n] > t: continue                        # 未实装
            if self.cd.get(n) and dd(self.cd[n]) <= t: continue  # 已迁出
            if (t - self.rel[n]).days > 700: continue           # 700 天活跃窗口
            if self.FQ_LIM_ON:
                upped = any(x[0] < t and x[1] in STD for x in self.cupT.get(n, []))
            else:
                upped = any(x[0] < t and x[0] != self.rel[n]
                            for x in self.cupT.get(n, []))      # 排除实装那期
            if upped:
                continue                                        # 已首次 UP 露面过
            out.append((self.rel[n], n))
        return sorted(out)
