# akGachaResource

「[明日方舟寻访数据站](https://github.com/Yjun233/akGachaData)」的**静态资源仓库**：
存放卡池 / 干员数据、干员头像与干员 UP 预测产物，供站点（以及任何人）通过 **jsDelivr CDN** 直接读取。

- 📊 **卡池与干员数据**：国服来自 [PRTS Wiki](https://prts.wiki/)，国际服来自
  [arknights.wiki.gg](https://arknights.wiki.gg/)，繁中服由人工维护的金山在线表格生成
- 🧩 **皮肤 / 密录 / 模组的日期**与**中坚寻访（含中坚甄选）的干员名单**来自
  [ArknightsAssets/ArknightsGamedata](https://github.com/ArknightsAssets/ArknightsGamedata)
  —— 官方解包数据，三个服都有
- 🖼 **干员头像**：来自
  [ArknightsAssets/ArknightsAssets2](https://github.com/ArknightsAssets/ArknightsAssets2)（`cn` 分支），
  已压缩到 96×96
- 🤖 **干员 UP 预测**：`predictor/` 的模型基于本仓库的数据每天重算（**每干员一条**），
  产物是 `predictions_<srv>.json` —— **模型推算，不是官方数据**

## 直接用这些数据

```bash
# 干员表（**参与过寻访 UP** 的 5★/6★ 干员，以 charId 为键；**不是**全量五六星名册）
#   各服共用一份，用 scReleaseDate / enReleaseDate / tcReleaseDate 区分实装日
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/operators.json

# 卡池表（以卡池 ID 为键，不含新人和回归寻访）
#   按服务器分文件；「中坚寻访 / 中坚甄选」「联动寻访 / 跨年欢庆」在**单独文件**里
#   （官方解包来源，站点侧合并；其他寻访**不填干员**）
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_sc.json       # 国服
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_cla_sc.json   # 国服 · 中坚
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_oth_sc.json   # 国服 · 其他寻访
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_en.json       # 国际服
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_cla_en.json   # 国际服 · 中坚
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_oth_en.json   # 国际服 · 其他寻访
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_tc.json       # 繁中服
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_cla_tc.json   # 繁中服 · 中坚
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/banners_oth_tc.json   # 繁中服 · 其他寻访

# 元信息（生成时间、服务器列表、各服卡池数；中坚 / 其他寻访 / 网站自定义的更新日；
#   以及 predictions 的版本信息 asOf / modelVersion / modelCommit）
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/metadata.json

# 干员 UP 预测（每干员一条，按服务器分文件；**模型推算，不是官方数据**）
#   meta  = { asOf, server, serverName, modelVersion, modelCommit, dataCommit }
#   ⚠️ 2026-12-23 简化：去掉 dataGeneratedAt / dataDirty / modelHash / operatorCount
#      （模型仓已有 git ⇒ modelHash 换成 modelCommit；operatorCount = items 条数）
#      modelCommit = 模型仓 git 短哈希（打包的脚本有未提交改动时带 -dirty）
#   items = { <charId>: { charName, rarity, op_type,
#                         next_up, next_shop, next_cla, migrate } }
#   ⚠️ 2026-12-21 起产物**不再含 last_up / last_shop**：站点「上次 UP / 上次进店」
#      改按本站卡池数据（含自定义）现算，这两项只留在 who.py 的命令行输出里
#   ⚠️ 2026-12-23 起产物**不再含每条一个的 at**（它恒等于 asOf 当天 12:00:00），
#      预测基准日统一看 meta.asOf；也不再有 `server` / `operator`（与文件层级重复）
#   ⚠️ 2026-12-23 起 items 的键从 scName 换成 **charId**（operators.json 的键），
#      站点按干员表反查回 scName；顺序仍按 scName 升序（可复现）
#      charName = 简中名（scName），不查干员表也能直接读名字
#   meta.serverName = 该服正式名 + 常见别名（国服：国服/简中服/鹰角服；
#      国际服：国际服/日服/韩服/英文服/全球服/悠星服；繁中服：繁中服）
#   时点字段是**人类可读文案**（可能带排队位次，不一定是日期）；
#   空串 = 模型没有该项预测（站点显示「—」）
#   站点给它的缓存版本是 ?v=<asOf>.<modelVersion>（与全站 ?v= 分开）
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/predictions_sc.json   # 国服
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/predictions_en.json   # 国际服
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/predictions_tc.json   # 繁中服

# 干员皮肤 / 密录 / 模组（按服务器分文件；时间是 YYYY-MM-DD）
#   · 皮肤：**国服**主要来自 PRTS（含**复刻 / 下架窗口**）；少数组合包特典皮肤的窗口
#     用官方解包商店表补（PRTS 与 skin_table 里都没有它们的时间）；
#     en / tc 来自官方解包 —— 官方只有「首发上架日」，所以窗口按「首发日 + 14 天」兜底
#   · 密录 / 模组：三个服都来自官方解包
#   · 都只收 operators.json 里那些「参与过寻访 UP 的干员」
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/skins_sc.json      # 时装：上架窗口 + 获取途径
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/memoirs_sc.json    # 密录：第几批 + 推出日期
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/data/modules_sc.json    # 模组：第几个 + 推出日期
#   把 _sc 换成 _en / _tc 就是另外两个服（皮肤的国服那份字段最全；其余两份只有
#   scCharName / charId / skinIndex / name / jpName / onShelf）

# 干员头像（charId 见 operators.json）
https://cdn.jsdelivr.net/gh/Yjun233/akGachaResource@main/avatars/char_306_leizi.png
```

> ⚠️ 请用 `cdn.jsdelivr.net`。实测 `fastly.jsdelivr.net` 对本仓库的 **PNG 会 301 跳回**
> raw.githubusercontent.com（国内网络下会取不到），而 JSON 又是正常的。
> `gcore.jsdelivr.net` 也可用。

卡池 / 干员数据由 GitHub Actions **每周四 / 周五的北京时间 13:47** 自动更新，
没有更新时不产生提交。⚠️ GitHub 的定时任务目前**普遍延后数小时**（实测 4~7 小时，平台侧问题），
所以时间整体前移了 —— 实际落地多在当天傍晚。

**周六有两条**：**13:17** 的 `fetch-skins.yml`（PRTS 国服皮肤）与 **13:47** 的
`update-gamedata.yml`（官方解包 extras：模组 / 密录 / en·tc 皮肤；中坚归主工作流）。

**每天 22:53** 的 `fetch-daily.yml`：**繁中服卡池 + 网站自定义卡池**（同一个金山工作簿的
第 1 / 第 5 张表）→ **先单独提交数据** → **再跑三服干员 UP 预测** → **预测产物单独提交**。
预测是派生数据、依赖外部模型，**与数据提交解耦**：预测失败只让该 workflow 最后一步报红，
不会拦掉当天已经入库的卡池数据；这也是产物里 `meta.dataCommit` 能对得上本轮数据提交的原因。

PRTS / wiki.gg / 官方解包这几条读的都是公开数据源，**不需要任何令牌**。繁中服与自定义卡池的
数据源是人工维护的金山在线表格，经 **AirScript webhook** 读取 —— 需要给仓库配
`AIRSCRIPT_TOKEN` 这个 Secret（脚本令牌半年过期，到期去金山「脚本信息」里延期）。

## 目录

```
data/       operators.json · metadata.json
            banners_<srv>.json（卡池）· banners_cla_<srv>.json（中坚寻访 / 中坚甄选）
            banners_oth_<srv>.json（联动寻访 / 跨年欢庆，**不填干员**）
            banners_custom_<srv>.json（**网站自定义卡池**：正式数据 > 本站 > 本地自设）
            predictions_<srv>.json（**干员 UP 预测**：每干员一条 + meta 版本信息）
            skins_<srv>.json · memoirs_<srv>.json · modules_<srv>.json
            —— 皮肤 / 密录 / 模组，srv = sc（国服）/ en（国际服）/ tc（繁中服）
avatars/    <charId>.png（96×96）
predictor/  run_predictions.py（入口：三服各一个进程 → data/predictions_<srv>.json）
            who.py 等 6 个模型脚本 · pack.py（从本地「轮换饼学/tools」打包模型）
            VERSION（模型版本号）· manifest.json（逐文件 sha256 + 模型哈希 + 复制时间）
scripts/    fetch-data.mjs（国服）· fetch-data-en.mjs（国际服）· fetch-data-tc.mjs（繁中服）
            fetch-custom-banners.mjs（网站自定义卡池，金山第 5 张表）
            fetch-skins.mjs（国服皮肤，PRTS）· fetch-avatars.mjs（抓头像）
            fetch-gamedata.mjs（官方解包：中坚 / 其他寻访 + 模组 / 密录 / 皮肤）
            lib/（数据脚本共用的小工具，含 AirScript 调用封装）
            airscript-sheet-reader.js   ⚠️ 不是 Node 脚本，要整段粘到金山文档的 AirScript 编辑器里
```

## 卡池类型

| 大类 | type |
| --- | --- |
| 标准寻访 | `double` `joint` `stdfes` `mainfes` `single` `five` |
| 中坚寻访 | `classic` `clafes` |
| 限定寻访 | `limcel`（庆典）`limspr`（春节）`limsum`（夏季） |

## 自己跑一遍

```bash
npm install
npm run build            # 一键全量：国服 → 国际服 → 繁中服 → 自定义卡池 → 官方解包 → 国服皮肤 → 头像
                         #   （繁中服 / 自定义卡池需要 AIRSCRIPT_TOKEN，没配的话跑不通会中断）
npm run build:data       # 从 PRTS Wiki 重爬**国服**卡池 / 干员 → data/
npm run build:data:en    # 从 arknights.wiki.gg 抓**国际服**数据 → data/
npm run build:data:tc    # 从**金山在线表格**（AirScript webhook）生成繁中服数据
                         #   需要脚本令牌：设环境变量 AIRSCRIPT_TOKEN，或写成一行放到
                         #   scripts/.airscript_token（已 gitignore）—— 详见 scripts/lib/airscript.mjs
npm run build:custom     # **网站自定义卡池**：金山第 5 张表 → data/banners_custom_<srv>.json
                         #   --prune-only 只删除已被正式数据覆盖的条目（不读表、不需要令牌）
                         #   --dry 只解析 / 统计，不写盘
npm run build:gamedata   # 从**官方解包数据**抽取：中坚寻访 / 中坚甄选 + 模组 / 密录 / 皮肤
                         #   → data/banners_cla_<server>.json · modules_/memoirs_/skins_<server>.json
                         #   --check 只对撞不落盘；--only=mid|extras 只做其中一块；
                         #   --servers sc,en,tc 只跑指定服务器
                         #   ⚠️ 本地被代理挡住时用 --local <解包仓库副本>（其中 character_table.json
                         #   有 20MB+，jsDelivr 供不了，只能走本地 / raw；CI 上 raw 可直连）
npm run build:skins      # 从 PRTS Wiki 抓**国服皮肤**（含复刻窗口）→ data/skins_sc.json
                         #   加 --dry 可只看统计不写盘
npm run build:avatars    # 补齐头像 → avatars/（只拉缺失的），并重建 data/avatar_shas.json

# 干员 UP 预测（纯 Python，只用标准库；模型在 predictor/）
python predictor/run_predictions.py                 # 三服全跑 → data/predictions_<srv>.json
                                                    #   + metadata.predictions（asOf / modelVersion / modelCommit）
python predictor/run_predictions.py --servers sc    # 只跑一个服（排查用）
python predictor/run_predictions.py --at 2026-12-18 # 指定基准日（默认今天，北京时间）
#   默认读本仓库 data/，可用 ARK_DATA_DIR 指向别处；只读数据、不复制
#   模型本体由 pack.py 从本地「轮换饼学/tools」复制进来，VERSION + manifest.json 留痕
```

头像默认存 96×96；要原始尺寸：`node scripts/fetch-avatars.mjs --size=180`。

## 本地联调（给站点用）

站点仓库的 `public/data` 与 `public/avatars` 是指向本仓库 `data/` / `avatars/` 的**目录联接**
（Junction / symlink），本地改完数据不用提交、不用推送就能在站点看到效果：

```bat
:: Windows：在 akGachaData\public 下执行（Junction 不需要管理员权限）
mklink /J data ..\..\akGachaResource\data
mklink /J avatars ..\..\akGachaResource\avatars
```

```bash
# Linux / macOS：在 workspace 根目录执行
ln -s ../../akGachaResource/data akGachaData/public/data
ln -s ../../akGachaResource/avatars akGachaData/public/avatars
```

站点开发模式默认读本地；想强制走 CDN 用 `VITE_RESOURCE=cdn pnpm dev`。

## 声明

本仓库是个人非商业的数据整理项目。《明日方舟》相关素材与数据的著作权归
上海鹰角网络科技有限公司所有，数据来源为 PRTS Wiki、arknights.wiki.gg、
ArknightsAssets/ArknightsGamedata 与人工维护的金山在线表格。
「干员 UP 预测」（`predictions_<srv>.json`）是模型基于上述公开数据推算的结果，
**不是官方信息**，仅供参考。
