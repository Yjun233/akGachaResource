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
    ④ 中坚日期字段      {CODE}ClassicDate（迁入中坚日）/ {CODE}ExcludeDate（离开标准池日）
  2026-10-12 实测：predict.py / forecast.py 里与服务端相关的硬编码一共只有这四处。
  2026-12-20 用户优化 operators.json：拆成 ExcludeDate（离开标准池日）与 ClassicDate（迁入中坚日），
  三服均带 {CODE} 前缀（原国服无前缀的 classicDate 已废）。

⚠️ 参数是「每服每池」独立的（TH / COOLPOOLS / CLA_* 等仍写在各自的文件里，
   需要按服区分时在文件内用 `if srv.CODE == 'en'` 覆盖，不要塞进本模块，
   否则两份出参之间的对应关系会散落在两个文件里）。
"""
import os, sys

_env = os.environ.get('ARK_SERVER')
CODE = _env if _env in ('sc', 'en', 'tc') else 'sc'
for _a in sys.argv:
    if _a in ('--en', '--server=en'):
        CODE = 'en'
    if _a in ('--tc', '--server=tc'):
        CODE = 'tc'
    if _a in ('--sc', '--server=sc'):
        CODE = 'sc'
NAME = {'sc': '国服', 'en': '国际服', 'tc': '繁中服'}[CODE]

def _dir_env(_name, _default):
    _v = (os.environ.get(_name) or _default).replace('\\', '/')
    return _v if _v.endswith('/') else _v + '/'


ROOT = _dir_env('ARK_ROOT', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
D = _dir_env('ARK_DATA_DIR', 'E:/Arkstore/akGachaWorkSpace/akGachaResource/data/')

REL = '%sReleaseDate' % CODE
CDK = '%sClassicDate' % CODE
EXCL = '%sExcludeDate' % CODE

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


_OV_NOTICE = set()


def load_all(L):
    """合并主卡池 + 中坚卡池，返回 {key: banner}。L 为各工具的 json 读取函数。"""
    b = dict(L(main_banner()))
    for mid in cla_banner():
        if os.path.exists(D + mid):
            b.update(L(mid))
            break
    for _k, _v in load_oth(L).items():
        if _k not in b:
            b[_k] = _v
    _dbidx = {}
    for _k, _v in b.items():
        if isinstance(_v, dict) and _v.get('startDate'):
            _dbidx[(_v.get('type'), str(_v.get('startDate'))[:10])] = _v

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
                bn = item.get('banner') or item
                if not bn.get('upOperators') or item.get('server') != CODE:
                    continue
                key = bn.get('scName') or ('overlay_%s_%s' % (
                    CODE, bn.get('startDate', '?')))
                bn['upOperators'] = sorted(
                    bn.get('upOperators') or [],
                    key=lambda o: 1 if o.get('isShop') else 0)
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
                b[key] = norm_banners({key: bn})[key]
        except Exception as e:
            print('⚠️ overlay.json 读取失败（已忽略）：%r' % e)

    norm_banners(b)
    return normalize_order(b)


def media_file(kind):
    """外部事件素材：kind ∈ skins / modules / memoirs"""
    return '%s_%s.json' % (kind, CODE)
