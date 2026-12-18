# -*- coding: utf-8 -*-
"""三服「干员 UP 预测」预构建 —— 产出 data/predictions_<srv>.json。

口径（2026-12-18 定）：
  · 预测基准时刻 = **运行当天**（who.py 只收日期，内部锚定当日 12:00）；
  · 粒度 = **每干员一条**（不做卡池名单预测），按服分文件；
  · 自定义卡池算进历史（who.py → srv.load_all() 已并入 banners_custom_<srv>.json）；
  · 三服**各开一个进程**、把全部 scName 一次性传进去 —— srv.REL / srv.CDK 是模块级
    常量，一个进程只能算一个服（见 srv.py 顶部）。

用法：
    python predictor/run_predictions.py                 # 三服全跑，写 data/predictions_*.json
    python predictor/run_predictions.py --servers sc    # 只跑一个服（排查用）
    python predictor/run_predictions.py --at 2026-12-18 # 指定基准日（默认今天，北京时间）

数据目录：`ARK_DATA_DIR`（CI 里指回仓库自己的 `data/`）；不设则用本仓库 `data/`。
⚠️ 只读数据、不复制：脚本永远从 ARK_DATA_DIR 取 operators / banners。

输入分级（按本脚本集合实际读盘的文件）：
  · 硬性（缺失即失败）：operators.json、banners_<srv>.json、banners_cla_<srv>.json；
  · 可选（缺失只告警）：banners_oth_<srv>.json、banners_custom_<srv>.json、
    overlay.json、_ltr_*.json、未来的信息.md —— 后几样本仓库**刻意不放**；
  · skins/modules/memoirs 不读（那是 events.py / project_media.py 的输入，两者都不在
    本管线内），所以不列为硬性输入。
"""
import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TZ = datetime.timezone(datetime.timedelta(hours=8))
SERVERS = ('sc', 'en', 'tc')

# 硬性输入（按服套模板）；operators.json 三服共用
#   banners_cla 严格说不是「崩」级的（srv.load_all 有存在性判断），但缺了会把中坚干员
#   全部误判成标准干员、next_cla 全空 —— 宁可失败也不发这种悄悄错掉的产物。
HARD = ('operators.json',
        'banners_%s.json', 'banners_cla_%s.json')
# 可选输入（缺失只告警）
SOFT = ('banners_oth_%s.json', 'banners_custom_%s.json')

# who.py --json 的字段契约（少一个就说明模型侧改了契约，宁可失败也别发残缺产物）
FIELDS = ('at', 'server', 'operator', 'rarity', 'op_type',
          'last_up', 'last_shop', 'next_up', 'next_shop', 'next_cla', 'migrate')


def data_dir():
    d = os.environ.get('ARK_DATA_DIR') or os.path.join(REPO, 'data')
    return os.path.abspath(d).replace('\\', '/') + '/'


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


MODEL_FILES = ('who.py', 'ops_base.py', 'srv.py', 'cla_newpool.py',
               'single_rerun_window.py', 'cross_server_lag.py')


def read_manifest():
    p = os.path.join(HERE, 'manifest.json')
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print('⚠️ manifest.json 读不出来：%r' % e)
        return {}


def model_info():
    """VERSION 里的版本号 + 按当前脚本内容重算的模型哈希。

    文件清单取 manifest.json 里记的那 6 个（与 pack.py 的口径一致），哈希在这里
    **现场重算**（不信 manifest 里的值）：万一有人直接改脚本却没重新打包，meta 记的
    仍是真正跑起来的那份代码，同时会打一条告警。
    """
    ver_path = os.path.join(HERE, 'VERSION')
    ver = ''
    if os.path.isfile(ver_path):
        with open(ver_path, encoding='utf-8') as f:
            ver = f.read().strip()
    mf = read_manifest()
    names = sorted((mf.get('files') or {}).keys()) or sorted(MODEL_FILES)
    shas = {n: sha256_file(os.path.join(HERE, n))
            for n in names if os.path.isfile(os.path.join(HERE, n))}
    body = ''.join('%s %s\n' % (n, s) for n, s in sorted(shas.items()))
    return ver, hashlib.sha256(body.encode('utf-8')).hexdigest()


def git(*args):
    try:
        r = subprocess.run(('git', '-C', REPO) + args, capture_output=True,
                           text=True, encoding='utf-8', errors='replace')
        return r.stdout.strip() if r.returncode == 0 else ''
    except Exception:
        return ''


def data_state(ddir):
    """(commit, dirty)：数据取自哪个提交 + 工作区里的数据是否又改过。

    ⚠️ 本管线跑在「数据已写完、还没提交」的位置，所以真实数据 = HEAD + 工作区改动。
       dirty=True 就是提醒读者：commit 只是基准，具体内容以工作区为准（同一次运行
       里 predictions_*.json 自身不算，它们是产物不是输入）。
    """
    commit = git('rev-parse', 'HEAD')
    out = git('status', '--porcelain', '--', ddir)
    lines = [x for x in out.splitlines()
             if x.strip() and 'predictions_' not in x]
    return commit, bool(lines)


def generated_at(srv, meta):
    """对应服的数据 generatedAt（metadata.json：国服 generatedAt / 外服 {srv}GeneratedAt）。"""
    key = 'generatedAt' if srv == 'sc' else '%sGeneratedAt' % srv
    return meta.get(key)


def check_inputs(ddir, srv):
    """硬性缺失 → 直接退出；可选缺失 → 告警。"""
    need = [f if '%s' not in f else f % srv for f in HARD]
    miss = [f for f in need if not os.path.isfile(os.path.join(ddir, f))]
    if miss:
        sys.exit('✗ 缺硬性输入（%s）：%s\n  数据目录：%s' %
                 (srv, '、'.join(miss), ddir))
    for f in SOFT:
        fn = f % srv
        if not os.path.isfile(os.path.join(ddir, fn)):
            print('⚠️ 可选输入缺失，已跳过：%s' % fn)


def run_server(srv, asOf, names, env):
    """跑 who.py（一个进程算完一个服的全部干员），返回 {scName: record}。"""
    cmd = [sys.executable, os.path.join(HERE, 'who.py'),
           '--' + srv, '--at', asOf, '--json'] + names
    print('▶ %s：%d 个干员 → who.py --%s --at %s' % (srv, len(names), srv, asOf))
    r = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True,
                       text=True, encoding='utf-8', errors='replace')
    if r.returncode != 0:
        sys.stderr.write(r.stderr or '')
        sys.exit('✗ %s 预测进程失败（exit %d）' % (srv, r.returncode))

    items = {}
    for ln in (r.stdout or '').splitlines():
        ln = ln.strip()
        if not ln.startswith('{'):
            if ln:                       # srv/events 的提示（custom 同名池、overlay 去重…）
                print('  ℹ️ %s' % ln)
            continue
        try:
            rec = json.loads(ln)
        except Exception:
            print('  ℹ️ 非 JSON 输出：%s' % ln[:120])
            continue
        if rec.get('error'):
            sys.exit('✗ %s：who.py 返回错误 %r（%s）' %
                     (srv, rec['error'], rec.get('operator')))
        lack = [k for k in FIELDS if k not in rec]
        if lack:
            sys.exit('✗ %s：%s 的字段不全，缺 %s' %
                     (srv, rec.get('operator'), '、'.join(lack)))
        items[rec['operator']] = rec

    lost = [n for n in names if n not in items]
    if lost:
        sys.exit('✗ %s：有 %d 个干员没有产出（例：%s）' %
                 (srv, len(lost), '、'.join(lost[:5])))
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--at', default=None, help='预测基准日 YYYY-MM-DD（默认运行当天，北京时间）')
    ap.add_argument('--servers', default=','.join(SERVERS), help='要跑的服，逗号分隔')
    a = ap.parse_args()

    asOf = a.at or datetime.datetime.now(TZ).date().isoformat()
    srv_list = [s.strip() for s in a.servers.split(',') if s.strip()]
    bad = [s for s in srv_list if s not in SERVERS]
    if bad:
        sys.exit('✗ 未知服务器：%s（只支持 sc/en/tc）' % '、'.join(bad))

    ddir = data_dir()
    if not os.path.isfile(os.path.join(ddir, 'operators.json')):
        sys.exit('✗ 找不到 operators.json\n  数据目录：%s' % ddir)

    with open(os.path.join(ddir, 'operators.json'), encoding='utf-8') as f:
        ops = json.load(f)
    # 名字排序固定 ⇒ 输入顺序与 operators.json 的键序无关，产物可复现
    names = sorted(v['scName'] for v in ops.values() if v.get('scName'))
    if not names:
        sys.exit('✗ operators.json 里没有任何 scName')

    meta_src = {}
    p = os.path.join(ddir, 'metadata.json')
    if os.path.isfile(p):
        with open(p, encoding='utf-8') as f:
            meta_src = json.load(f)

    ver, mhash = model_info()
    mf = read_manifest()
    if mf.get('modelHash') and mf['modelHash'] != mhash:
        print('⚠️ 脚本内容与 manifest.json 不一致（模型被直接改过？）'
              '——meta 仍按现场重算的哈希记录，建议重跑 pack.py')

    if not os.path.isfile(os.path.join(ddir, 'overlay.json')):
        print('ℹ️ 没有 overlay.json（已官宣未入库的期次不并入历史），跳过')

    commit, dirty = data_state(ddir)
    print('基准日 %s｜数据目录 %s｜模型 %s（%s）｜数据提交 %s%s'
          % (asOf, ddir, ver or '-', mhash[:12], (commit or '-')[:12],
             '（工作区有未提交改动）' if dirty else ''))

    env = dict(os.environ)
    env.update(ARK_DATA_DIR=ddir, PYTHONIOENCODING='utf-8',
               PYTHONDONTWRITEBYTECODE='1')   # 不在 predictor/ 里留 __pycache__
    env.pop('ARK_ROOT', None)                  # 让 srv 默认取仓库根（overlay.json 那里没有）

    for srv in srv_list:                  # 先把三服的输入都验一遍，避免写了一半才失败
        check_inputs(ddir, srv)

    for srv in srv_list:
        env['ARK_SERVER'] = srv
        items = run_server(srv, asOf, names, env)
        doc = {
            'meta': {
                'asOf': asOf,
                'server': srv,
                'dataGeneratedAt': generated_at(srv, meta_src),
                'dataCommit': commit or None,
                'dataDirty': dirty,
                'modelVersion': ver or None,
                'modelHash': mhash,
                'operatorCount': len(items),
            },
            'items': {n: items[n] for n in names},   # 固定按 scName 升序
        }
        out = os.path.join(ddir, 'predictions_%s.json' % srv)
        with open(out, 'w', encoding='utf-8', newline='\n') as f:
            # meta 在前、items 按 scName 升序（names 已排好序）—— 不依赖 sort_keys：
            # 插入顺序本身就是确定的，产物照样可复现，但人读起来 meta 是表头。
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write('\n')
        n_empty = sum(1 for r in items.values() if not r.get('next_up'))
        print('✓ %s → %s（%d 条，next_up 为空 %d 条）'
              % (srv, os.path.basename(out), len(items), n_empty))


if __name__ == '__main__':
    main()
