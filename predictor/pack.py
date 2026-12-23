# -*- coding: utf-8 -*-
"""把「干员 UP 预测」模型从本地工作区打包进资源仓库（predictor/）。

模型是本人在 `轮换饼学/tools/` 里手工迭代的（2026-12-20 起模型仓已有 git），改完再
**人工复制**进本仓库，所以每次复制都必须留下可追溯的痕迹：

    VERSION       模型版本号（**内容变了才换号**，规则见下）
    manifest.json 逐文件 sha256 + 模型版本 + 模型提交 + 模型哈希 + 复制时间 + 来源路径

用法：
    python predictor/pack.py                        # 从默认来源复制
    python predictor/pack.py --src "D:/x/tools"     # 指定来源目录
    python predictor/pack.py --version 2026.12.19   # 手动指定版本号

版本号规则（2026-12-18 定）：
  · 6 个脚本的 bundle 哈希与旧 manifest.json 一致 ⇒ **沿用旧版本号**，只刷新复制时间；
  · 不一致 ⇒ 换成当天 `YYYY.MM.DD`；当天已经用过这个号就顺延 `-2` / `-3`…
  · `--version` 优先级最高（口径级改动可以自己起号）。

⚠️ 只复制下面 FILES 里这 6 个脚本：overlay.json、未来的信息.md、_ltr_*.json
   （以及 research/、bot/、plans/ 等）**不进仓库** —— 运行时缺失即静默跳过。
⚠️ 不含 predict.py / events.py / project_media.py：本管线只出单干员结论，
   用不到概率模型、媒体事件加成、皮肤模组预估。
⚠️ 复制时**统一换成 LF 换行**（源文件里 who.py / cla_newpool.py / single_rerun_window.py
   是 CRLF）。仓库的 .gitattributes 是 `* text=auto eol=lf`，CRLF 提交后本来也会被转成
   LF —— 先在打包时就转掉，manifest 的 sha256 才对得上 CI 检出后真正跑的那份文件。
⚠️ 复制时**删掉全部 `#` 注释**（整行 + 行尾）。文档字符串 / 三引号说明**保留**（它们不是
   注释，删了会改变 `__doc__`）；shebang 与编码声明行也保留（删了解释器认不出编码）。
   所以仓库里这 6 个文件是「去过注释的发布副本」，要读带注释的原版请看 `source` 记录的
   源目录 —— 逻辑改动一律在源目录做，再回来跑一次本脚本。
"""
import argparse
import datetime
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tokenize

HERE = os.path.dirname(os.path.abspath(__file__))
TZ = datetime.timezone(datetime.timedelta(hours=8))

# 默认来源：本机工作区；换机器时用 --src 或环境变量 ARK_PREDICTOR_SRC 覆盖
DEFAULT_SRC = 'E:/WorkBuddyFiles/轮换饼学/tools'

FILES = (
    ('who.py', '单干员结论生成器 —— 本管线唯一的调用入口'),
    ('ops_base.py', '公共数据层：日期工具 / 卡池加载 / 干员表 / History'),
    ('srv.py', '服务端上下文 + 数据目录 + 主池/中坚/其他/自定义的合并'),
    ('cla_newpool.py', '中坚必new池占的 14 天格'),
    ('single_rerun_window.py', '单六复刻窗口（确定事件，优先于常规 UP）'),
    ('cross_server_lag.py', '跨服开池滞后（外服复刻/必new 的定位基准）'),
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def norm_bytes(path):
    """读源码并统一成 **LF** 换行。

    本仓库的 .gitattributes 是 `* text=auto eol=lf`：CRLF 的源码提交时会被 git 转成
    LF，检出到 CI 就是 LF。若 manifest 按工作区的 CRLF 字节算哈希，CI 上重算的结果
    必然对不上（who.py / cla_newpool.py / single_rerun_window.py 的源文件就是 CRLF）。
    所以干脆在**打包时**就写成 LF —— manifest 记的哈希 = 仓库里真正存的那份 = CI 跑的那份。
    """
    with open(path, 'rb') as f:
        return f.read().replace(b'\r\n', b'\n').replace(b'\r', b'\n')


def strip_comments(text):
    """删掉 `#` 注释（整行 + 行尾），文档字符串原样保留。

    用 tokenize 定位 COMMENT token 再按列裁剪 —— 比正则安全：字符串 / 三引号 / f-string
    里的 `#` 不会被误伤。保留第 1 行 shebang 和第 1~2 行的编码声明（删了解释器认不出
    编码，那两行本身也是 `#`）。
    """
    lines = text.split('\n')
    keep = set()
    for i in (1, 2):
        s = lines[i - 1].strip() if i <= len(lines) else ''
        if s.startswith('#!') or re.match(r'^#.*coding[:=]', s):
            keep.add(i)
    whole, tail = set(), {}
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type != tokenize.COMMENT:
            continue
        row, col = tok.start
        if row in keep:
            continue
        if not lines[row - 1][:col].strip():
            whole.add(row)              # 整行都是注释 → 整行丢掉
        else:
            tail[row] = col             # 行尾注释 → 裁到代码末尾
    out = []
    for i, line in enumerate(lines, start=1):
        if i in whole:
            continue
        if i in tail:
            line = line[:tail[i]].rstrip()
        out.append(line)
    return '\n'.join(out)


def load_src(path):
    """源文件 → 进仓库的字节：LF 换行 + 去注释，并做一次语法自检。"""
    text = norm_bytes(path).decode('utf-8')
    out = strip_comments(text)
    try:
        compile(out, os.path.basename(path), 'exec')
    except SyntaxError as e:
        sys.exit('✗ 去注释后语法错误：%s 第 %s 行：%s（打包中止）'
                 % (os.path.basename(path), e.lineno, e.msg))
    return out.encode('utf-8')


def bundle_hash(shas):
    """模型哈希 = 排序后的「文件名 + 单文件 sha256」再取一次 sha256。

    只跟**内容**有关，与复制时间、路径无关 ⇒ 内容没变就一定不变。
    """
    body = ''.join('%s %s\n' % (n, s) for n, s in sorted(shas.items()))
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def today_ver():
    return datetime.datetime.now(TZ).strftime('%Y.%m.%d')


def next_version(old, today):
    """内容变了才换号：同一天第二次打包顺延 -2 / -3。"""
    if not old:
        return today
    if old == today:
        return today + '-2'
    m = re.match(r'^%s-(\d+)$' % re.escape(today), old)
    if m:
        return '%s-%d' % (today, int(m.group(1)) + 1)
    return today


def model_commit(src, names):
    """来源所在 git 仓库的短哈希（2026-12-23 起模型仓已有 git）；打包的脚本若有
    未提交改动就加 `-dirty`。来源不是 git 仓库 / 没装 git 时返回 None。"""
    def run(*args):
        return subprocess.run(('git', '-C') + args, capture_output=True, text=True,
                              encoding='utf-8', errors='replace').stdout.strip()
    try:
        top = run(src, 'rev-parse', '--show-toplevel')
        if not top:
            return None
        head = run(top, 'rev-parse', '--short', 'HEAD')
        if not head:
            return None
        rels = [os.path.relpath(os.path.join(src, n), top).replace('\\', '/') for n in names]
        st = run(top, 'status', '--porcelain', '--', *rels)
        return head + ('-dirty' if st else '')
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument('--src', default=os.environ.get('ARK_PREDICTOR_SRC') or DEFAULT_SRC)
    ap.add_argument('--version', default=None, help='手动指定模型版本号（默认按内容自动）')
    a = ap.parse_args()

    src = os.path.abspath(a.src)
    if not os.path.isdir(src):
        sys.exit('✗ 来源目录不存在：%s' % src)

    names = [n for n, _ in FILES]
    missing = [n for n in names if not os.path.isfile(os.path.join(src, n))]
    if missing:
        sys.exit('✗ 来源目录缺脚本：%s' % '、'.join(missing))

    raw = {n: load_src(os.path.join(src, n)) for n in names}
    src_sha = {n: hashlib.sha256(raw[n]).hexdigest() for n in names}
    new_hash = bundle_hash(src_sha)

    mf_path = os.path.join(HERE, 'manifest.json')
    ver_path = os.path.join(HERE, 'VERSION')
    old_mf = {}
    if os.path.isfile(mf_path):
        try:
            with open(mf_path, encoding='utf-8') as f:
                old_mf = json.load(f)
        except Exception as e:
            print('⚠️ 旧 manifest.json 读不出来，按首次打包处理：%r' % e)

    old_ver = (old_mf.get('modelVersion') or '').strip()
    if os.path.isfile(ver_path):          # VERSION 才是权威（manifest 可能被手改过）
        with open(ver_path, encoding='utf-8') as f:
            old_ver = f.read().strip() or old_ver

    if a.version:
        ver = a.version.strip()
    elif old_mf.get('modelHash') == new_hash and old_ver:
        ver = old_ver                      # 内容没变，不换号
    else:
        ver = next_version(old_ver, today_ver())

    # 复制（统一成 LF 的字节，不带 mtime —— 产物只跟内容有关）
    for n in names:
        with open(os.path.join(HERE, n), 'wb') as f:
            f.write(raw[n])

    # 复制后立刻验一遍，防止半截写入
    for n in names:
        got = sha256_file(os.path.join(HERE, n))
        if got != src_sha[n]:
            sys.exit('✗ 复制校验失败：%s' % n)

    with open(ver_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(ver + '\n')

    mcommit = model_commit(src, names)
    mf = {
        'modelVersion': ver,
        'modelCommit': mcommit,
        'modelHash': new_hash,
        'copiedAt': datetime.datetime.now(TZ).replace(microsecond=0).isoformat(),
        'source': src.replace('\\', '/'),
        'files': {n: dict(sha256=src_sha[n], bytes=len(raw[n])) for n in names},
    }
    with open(mf_path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(mf, f, ensure_ascii=False, indent=2)
        f.write('\n')

    changed = '未变' if old_mf.get('modelHash') == new_hash else '内容有更新'
    print('✓ 已打包 %d 个脚本 → predictor/（已去注释）' % len(names))
    print('  来源：%s' % mf['source'])
    print('  版本：%s（%s）' % (ver, changed))
    print('  模型提交：%s' % (mcommit or '-'))
    print('  模型哈希：%s' % new_hash)
    print('  复制时间：%s' % mf['copiedAt'])


if __name__ == '__main__':
    main()
