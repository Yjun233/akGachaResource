# -*- coding: utf-8 -*-
"""
服务端上下文 —— predict.py / forecast.py / events.py 共用的双服开关。

默认国服（sc）；命令行加 --en 或 --server=en 切国际服（en）。

★ 为什么可以只抽这么点东西：
  两服数据同源同构（同一个 operators.json、同一套 banners_*.json 家族、
  upOperators 字段完全一致），差异只有四处——
    ① 主卡池文件名      banners_{CODE}.json
    ② 中坚卡池文件名    banners_cla_{CODE}.json（国服另有历史名 banners_mid_sc.json）
    ③ 实装日字段        {CODE}ReleaseDate
    ④ 中坚迁入日字段    国服叫 classicDate（无 sc 前缀！），其余叫 {CODE}ClassicDate
  2026-10-12 实测：predict.py / forecast.py 里与服务端相关的硬编码一共只有这四处。

⚠️ 参数是「每服每池」独立的（TH / COOLPOOLS / CLA_* 等仍写在各自的文件里，
   需要按服区分时在文件内用 `if srv.CODE == 'en'` 覆盖，不要塞进本模块，
   否则两份出参之间的对应关系会散落在两个文件里）。
"""
import os, sys

_env = os.environ.get('ARK_SERVER')      # 多进程回测的子进程拿不到父 argv，用环境变量传递
CODE = _env if _env in ('sc', 'en', 'tc') else 'sc'
for _a in sys.argv:
    if _a in ('--en', '--server=en'):
        CODE = 'en'
    if _a in ('--tc', '--server=tc'):
        CODE = 'tc'
    if _a in ('--sc', '--server=sc'):
        CODE = 'sc'
# ⚠️ 繁中服（tc）数据自 2026-10-12 起入库，但**进店史阈值尚未单独标定**，
#    目前沿用国服的 22/18。要正式启用需按方案第 7 章的流程重跑网格。
NAME = {'sc': '国服', 'en': '国际服', 'tc': '繁中服'}[CODE]

# ★ 路径配置（2026-12-18，规范可搬运）：默认与原来一致（数据目录仍指本机 Arkstore；
#   根目录取 tools/ 的上一级）。把单干员预测搬到别处/别的机器时，用环境变量覆盖，不改代码：
#     ARK_DATA_DIR  数据目录（operators.json / banners_*.json / skins_… 等所在的 data 目录）
#     ARK_ROOT      工作区根（overlay.json、plans/ 在这里；默认 = tools/ 的上一级）
#   两者带不带结尾斜杠都行；下面统一成以 '/' 结尾（历史上 D 按字符串拼接用）。
def _dir_env(_name, _default):
    _v = (os.environ.get(_name) or _default).replace('\\', '/')
    return _v if _v.endswith('/') else _v + '/'


ROOT = _dir_env('ARK_ROOT', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
D = _dir_env('ARK_DATA_DIR', 'E:/Arkstore/akGachaWorkSpace/akGachaResource/data/')

REL = '%sReleaseDate' % CODE                            # 实装日字段
CDK = '%sClassicDate' % CODE                            # 中坚迁入日字段
#   ↑ 2026-10-12 用户改库后统一：国服原先叫 classicDate（无前缀），现三服一致为 {CODE}ClassicDate

# ★ 干员名字段（2026-10-12 用户改库后：按服分列）
#   operators.json  → scName / enName / tcName（另有 jpName）
#   banners_*.json  → upOperators 里**只有** scCharName（不按服分列）
#
# ⚠️ 关键在于两边必须落在**同一套名字**上：
#    banners 提供 UP 履历（冷却 cup / 出场 dup / 进店 csh 的 key），
#    operators 提供实装日 rel 与中坚迁入日 cd（按 {CODE} 取不同日期列）。
#    若 operators 按 enName、banners 按 scCharName，两个字典的键就对不上，
#    冷却与实装日会静默错位回零。故统一取国服名 scName / scCharName，
#    日期列仍按 {CODE}ReleaseDate / {CODE}ClassicDate 分服取。
NAME_KEY = 'scName'
CHAR_KEY = 'scCharName'


def norm_ops(ops):
    """operators.json：把 {CODE}Name 补成 'name'（已有 name 则不动）。"""
    for v in ops.values():
        if v.get('name') is None and v.get(NAME_KEY) is not None:
            v['name'] = v[NAME_KEY]
    return ops


def norm_banners(b):
    """banners_*.json：把 upOperators 里的 {CODE}CharName 补成 'name'。"""
    for v in b.values():
        for o in v.get('upOperators') or []:
            if o.get('name') is None and o.get(CHAR_KEY) is not None:
                o['name'] = o[CHAR_KEY]
    return b


def main_banner():
    """主卡池文件（standard 家族：double / joint / stdfes / single / 限定…）"""
    return 'banners_%s.json' % CODE


def cla_banner():
    """中坚卡池文件名候选（按序找第一个存在的），国服兼容 cla / mid 两代命名"""
    return ('banners_cla_%s.json' % CODE, 'banners_mid_%s.json' % CODE)


def custom_banner():
    """自定义卡池文件名（2026-12-18 接入；优先级：正式库其它 JSON > custom > overlay.json）"""
    return 'banners_custom_%s.json' % CODE


def load_custom(L, code=None):
    """读 banners_custom_{code}.json → {key: banner}（原样，不去重/不规整）。

    兼容 {"banners": {...}} 嵌套与平铺 {key: banner}；文件缺失或读坏 → {}。
    ⚠️ 优先级：数据库其它卡池 JSON > custom > overlay.json —— 去重在 load_all 里做。
    """
    f = 'banners_custom_%s.json' % (code or CODE)
    if not os.path.exists(D + f):
        return {}
    try:
        d = L(f)
    except Exception as _e:
        print('⚠️ %s 读取失败（已忽略）：%r' % (f, _e))
        return {}
    bs = d.get('banners', d) if isinstance(d, dict) else d
    if isinstance(bs, list):
        bs = {str(v.get('id') or v.get('scName') or _i): v
              for _i, v in enumerate(bs) if isinstance(v, dict)}
    if not isinstance(bs, dict):
        return {}
    return {k: v for k, v in bs.items()
            if isinstance(v, dict) and v.get('upOperators')}


def oth_banner():
    """其它活动池文件名（2026-12-18 接入：collab 联动寻访 / stdnew 跨年欢庆·标准 / clanew 跨年欢庆·中坚）"""
    return 'banners_oth_%s.json' % CODE


def load_oth(L, code=None):
    """读 banners_oth_{code}.json → {key: banner}（原样）。

    三类**日历型**卡池（upOperators 为空，只记时间）：
      collab  联动寻访（不进轮换/中坚；干员表亦无联动六星）
      stdnew  跨年欢庆·标准（=轮换必NEW池；并行，不顶替 double 格、不影响轮换池）
      clanew  跨年欢庆·中坚（=中坚必NEW池；**占 classic 的 14 天格**，cla_newpool 直接认它）
    与 main/cla 同属数据库层（优先于 custom / overlay）。兼容 {"banners": {...}} 与平铺；缺失/坏 → {}。
    """
    f = 'banners_oth_%s.json' % (code or CODE)
    if not os.path.exists(D + f):
        return {}
    try:
        d = L(f)
    except Exception as _e:
        print('⚠️ %s 读取失败（已忽略）：%r' % (f, _e))
        return {}
    bs = d.get('banners', d) if isinstance(d, dict) else d
    if isinstance(bs, list):
        bs = {str(v.get('id') or v.get('scName') or _i): v
              for _i, v in enumerate(bs) if isinstance(v, dict)}
    if not isinstance(bs, dict):
        return {}
    return {k: v for k, v in bs.items()
            if isinstance(v, dict) and v.get('type') and v.get('startDate')}


def normalize_order(b):
    """把 upOperators 统一重排成 [陪跑..., 进店]（isShop=False 在前）。

    为什么需要：下游 predict.slots() / first_gap() / forecast / deepdive / en_study
    都是**按位置**取的（g6[0]=陪跑、g6[1]=进店、g5[:2]=两个陪跑、g5[2]=进店）。
    2026-11-05 用户把正式库改成「按稀有度分组、组内进店在前」
    （double = [6店, 6陪, 5店, 5陪, 5陪]），不归一就会进店/陪跑整体互换
    （实测进店位最高概率从 55% 摊平到 10.8%，首次进店 d 也算错）。

    ⚠️ 稳定排序：同 isShop 的保持原相对顺序（single / 限定池全 False，不受影响）。
    ⚠️ 自读 json 的工具（deepdive / en_study）也要调用本函数。
    """
    for v in b.values():
        if isinstance(v, dict) and v.get('upOperators'):
            v['upOperators'] = sorted(
                v['upOperators'], key=lambda o: 1 if o.get('isShop') else 0)
    return b


_OV_NOTICE = set()     # overlay 去重提示的去重集合（同一进程内只提示一次）


def load_all(L):
    """合并主卡池 + 中坚卡池，返回 {key: banner}。L 为各工具的 json 读取函数。"""
    b = dict(L(main_banner()))
    for mid in cla_banner():
        if os.path.exists(D + mid):
            b.update(L(mid))
            break
    # ★ 2026-12-18：banners_oth_{CODE}.json —— collab（联动寻访）/ stdnew（跨年欢庆·标准）/
    #   clanew（跨年欢庆·中坚）。日历型卡池（upOperators 为空），与 main/cla 同属数据库层
    #   （优先于 custom / overlay）。按 key 并入，撞 key 时以 main/cla 为准。
    for _k, _v in load_oth(L).items():
        if _k not in b:
            b[_k] = _v
    # ★ 官宣 overlay（2026-10-19，用户提议）：官方已公布但**尚未入库**的名单，
    #   预测/宏观前合并进内存，等效于「已入库」——模型把它当历史期，
    #   下一期的冷却/进店史/期号（T = N+1）自动正确。
    #   文件：E:/WorkBuddyFiles/轮换饼学/overlay.json（用户维护），格式（2026-10-19 定）：
    #   { "version": 3, "exportedAt": "...", "banners": [
    #       { "scName":..., "type":..., "startDate":..., "endDate":...,
    #         "upOperators":[{...isShop...}], "server": "sc|en|tc", "uid": n }, ... ] }
    #   也兼容顶层数组或 {"items": [...]}。条目里 server 字段决定合并进哪一服。
    #   ★ 2026-12-02 加保险：overlay 与正式库出现**同一个卡池**（type+startDate 相同）时
    #   不再静默覆盖/重复追加，而是先比对名单——
    #     · 完全一致（名字/星级/进店位）⇒ 忽略 overlay 这一条，正式库为准，打印一行提示；
    #     · 不一致 ⇒ 直接中止（SystemExit），把两边的名单都打出来，不允许悄悄继续。
    #   逃生口：`OVERLAY_CONFLICT=force` 时降级为警告并覆盖（仅用于假设推演实验）。
    #   （旧行为：key 不同就会重复追加 ⇒ 同一 startDate 出现两次、期号虚高一位。）
    # ★ 2026-11-30：`OVERLAY_FILE` 环境变量可指向另一份 overlay（做「假设推演」用），
    #   默认仍是工作空间根的 overlay.json —— 不改默认行为。
    # ★ 正式库索引：(type, startDate) → banner，供下面的重叠检测用
    _dbidx = {}
    for _k, _v in b.items():
        if isinstance(_v, dict) and _v.get('startDate'):
            _dbidx[(_v.get('type'), str(_v.get('startDate'))[:10])] = _v

    # ★ 自定义卡池 banners_custom_{CODE}.json（2026-12-18 接入）
    #   优先级：数据库其它卡池 JSON（main/cla） > custom > overlay.json
    #   · 与数据库同 (type, startDate) ⇒ 数据库为准，跳过 custom（只提示一次）
    #   · 与 overlay 同池 ⇒ 由下面的重叠检测接管：名单一致→忽略 overlay；不一致→中止
    for _k, _v in load_custom(L).items():
        _t = _v.get('type')
        _sd = str(_v.get('startDate') or '')[:10]
        if not _t or not _sd:
            continue
        _mk = (_t, _sd)
        if _k in b or _mk in _dbidx:
            _m = ('custom_skip', _t, _sd)
            if _m not in _OV_NOTICE:
                _OV_NOTICE.add(_m)
                print('ℹ️ custom 卡池与数据库同池（%s %s %s）→ 以数据库为准，跳过 custom'
                      % (CODE.upper(), _t, _sd))
            continue
        # 与 overlay 同构：重排 [陪跑..., 进店]（下游按位置取）
        _v['upOperators'] = sorted(_v.get('upOperators') or [],
                                   key=lambda o: 1 if o.get('isShop') else 0)
        b[_k] = _v
        _dbidx[_mk] = _v

    def _sig(ops):
        """名单指纹：名字 + 星级 + 是否进店位（顺序无关）。"""
        return sorted((str(o.get('scCharName') or o.get('name') or '').strip(),
                       int(o.get('rarity') or 0), bool(o.get('isShop')))
                      for o in (ops or []))

    def _fmt(ops):
        """打印用的名单：进店位加「店」。"""
        out = []
        for o in (ops or []):
            nm = str(o.get('scCharName') or o.get('name') or '?')
            out.append('%s%s' % (nm, '（店）' if o.get('isShop') else ''))
        return ' / '.join(out)

    ov = os.environ.get('OVERLAY_FILE') or os.path.join(ROOT, 'overlay.json')
    if os.path.exists(ov):
        try:
            import json as _json
            data = _json.load(open(ov, encoding='utf-8'))
            if isinstance(data, dict):
                items = data.get('banners') or data.get('items') or []
            else:
                items = data
            for item in items:
                if not isinstance(item, dict):
                    continue
                # 新格式：条目本身就是 banner（带 server 字段）；兼容旧的 {banner:...} 包装
                bn = item.get('banner') or item
                if not bn.get('upOperators') or item.get('server') != CODE:
                    continue
                key = bn.get('scName') or ('overlay_%s_%s' % (
                    CODE, bn.get('startDate', '?')))
                # ⚠️ 正式库约定 upOperators 顺序 = [陪跑..., 进店]（isShop=False 在前），
                #    first_gap() 等按位置取 g6[1] 当进店者。用户手写的官宣 json 常是
                #    [进店, 陪跑]，必须在这里统一重排，否则首次进店节奏 d 会算错
                #    （EN 178 实测：进店者被当成陪跑的伊内丝 → d 虚高成 3）。
                bn['upOperators'] = sorted(
                    bn.get('upOperators') or [],
                    key=lambda o: 1 if o.get('isShop') else 0)
                # ★ 重叠检测（2026-12-02）：与正式库同一卡池时，比对名单
                _typ = bn.get('type')
                _sd = str(bn.get('startDate'))[:10]
                if not _typ:
                    _mk = (CODE, _sd, 'notype')
                    if _mk not in _OV_NOTICE:
                        _OV_NOTICE.add(_mk)
                        print('⚠️ overlay 条目缺 type 字段（%s %s）→ 无法做重叠检测，请补上'
                              % (CODE.upper(), _sd))
                _dup = _dbidx.get((_typ, _sd))
                if _dup is not None:
                    if _sig(_dup.get('upOperators')) == _sig(bn['upOperators']):
                        # load_all 会被多次调用（predict 内多处以不同目的读取），提示只打一次
                        _mk = (CODE, _typ, _sd)
                        if _mk not in _OV_NOTICE:
                            _OV_NOTICE.add(_mk)
                            print('ℹ️ overlay 去重：%s %s %s 正式库已有且名单一致 → 忽略 overlay 条目'
                                  % (CODE.upper(), _typ, _sd))
                        continue
                    _msg = (
                        '\n' + '=' * 84 + '\n'
                        '🔴 overlay 与正式库冲突：%s %s %s\n'
                        '   正式库：%s\n'
                        '   overlay：%s\n'
                        % (CODE.upper(), _typ, _sd,
                           _fmt(_dup.get('upOperators')), _fmt(bn['upOperators'])))
                    if os.environ.get('OVERLAY_CONFLICT') != 'force':
                        _msg += ('   两份名单不一致，已中止（不进行下一步）。\n'
                                 '   处理：① 核对哪份是对的；② 修正后删掉 overlay.json 里这条；\n'
                                 '   ③ 若确认要用 overlay 覆盖正式库（假设推演），设 OVERLAY_CONFLICT=force。\n'
                                 + '=' * 84)
                        raise SystemExit(_msg)
                    _mk = (CODE, _typ, _sd, 'force')
                    if _mk not in _OV_NOTICE:
                        _OV_NOTICE.add(_mk)
                        print(_msg + '   ⚠️ OVERLAY_CONFLICT=force：按 overlay 覆盖正式库。\n'
                              + '=' * 84)
                # 与正式库同构：过一遍 norm（scCharName → name）
                b[key] = norm_banners({key: bn})[key]
        except Exception as e:      # overlay 坏了不能阻塞预测，但必须出声
            print('⚠️ overlay.json 读取失败（已忽略）：%r' % e)

    # ★★ 顺序归一（2026-11-05）：只要 isShop 正确，upOperators 的**顺序无所谓**——
    #    这里统一重排成 [陪跑..., 进店]（isShop=False 在前），因为下游
    #    predict.slots() / first_gap() 是**按位置**取的：
    #      slots():    g6[0]=陪跑  g6[1]=进店   g5[:2]=两个陪跑  g5[2]=进店
    #      first_gap():g6[1] 当进店者 → 算「首次进店节奏 d」
    #    用户 2026-11-05 把正式库改成了「按稀有度分组、组内进店在前」
    #    （double 的五人是 [6店, 6陪, 5店, 5陪, 5陪]），不重排会让进店/陪跑
    #    **整体互换**——实测进店位最高概率从 55% 摊平到 10.8%、首次进店 d 也算错。
    #    ⚠️ 必须对所有 banner 做（不只 overlay），否则正式库与 overlay 两套顺序打架。
    #    ⚠️ 用稳定排序：同 isShop 的保持原相对顺序（single/限定池全 False，不受影响）。
    # ★ 补齐 upOperators 的 name 字段（= scCharName 的复制）：下游大量代码写 o['name']，
    #   而正式库只有 scCharName。以前靠各工具自己 norm，容易漏（deepdive 就漏了）。
    norm_banners(b)
    return normalize_order(b)


def media_file(kind):
    """外部事件素材：kind ∈ skins / modules / memoirs"""
    return '%s_%s.json' % (kind, CODE)
