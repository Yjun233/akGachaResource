/**
 * lib/gamedata.mjs
 * ----------
 * **官方解包数据**（`ArknightsAssets/ArknightsGamedata`）的读取与解析 —— 目前用在两处：
 *   ① 「常驻中坚寻访 / 中坚甄选」（其余卡池类型官方没有干员名单，见预研文档 §3）；
 *   ②  **异格关系**（`char_meta_table.json` 的 `spCharGroups`）→ `operators.json` 的 `alter`。
 *
 * ⚠️ 口径与实测依据全在 `akGachaDocs/resource/官方解包数据（ArknightsGamedata）预研.md`
 *    （字段语义、为什么只做中坚、进店位怎么认、以及 §9 的目标工作流）。本文件只负责实现。
 *
 * 仓库形状：master 下按服分目录 `cn / en / jp / kr / tw`，每服 `gamedata/excel/*.json`。
 *
 * ⚠️ **本机 `raw.githubusercontent.com` 会被 HTTP_PROXY 挡掉**（CONNECT tunnel 502），
 *    所以支持用环境变量 `GAMEDATA_BASE` 覆盖基础地址（实测 jsDelivr 可通）：
 *      GAMEDATA_BASE=https://cdn.jsdelivr.net/gh/ArknightsAssets/ArknightsGamedata@master
 *    **CI 上没这个代理、raw 能直连**，所以默认值就是 raw。
 *
 * ⚠️ 表很大（`character_table` 约 19MB），所以：
 *   · **生产路径**先用 `readDataVersion()` 比版本，没变就整段跳过；
 *   · **本地开发**用 `--local <解包仓库本地副本>` 直接读盘，完全不联网。
 *
 * 📌 进店位怎么认（实测 cn 75/75、tw 54/54 成立）：
 *    `CLASSIC` / `CLASSIC_DOUBLE` 的 `dynMeta`：
 *      `main6RarityCharId` = **进店六星**，`sub6RarityCharId` = 陪跑六星，
 *      `rare5CharList[0]`  = **进店五星**，`rare5CharList[1..2]` = 陪跑五星。
 *    ⚠️ 2026-11-04 起 `upOperators` **不再照抄官方的 index 顺序**，统一走
 *       `lib/banner-ops.mjs` 的 `sortUpOperators()`（用户定的口径）：
 *       星级 → 进店/陪跑 → 实装日 → charId 数字。中坚属于「进店 → 陪跑」那一类。
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import { sortUpOperators } from './banner-ops.mjs';

const REPO = 'ArknightsAssets/ArknightsGamedata';
const REF = 'master';

/** 我们这边（站点/资源仓库）的服务器 id ↔ 解包仓库的目录名
 *  ⚠️ `jp` 只是**名字的来源**（`operators.json` 的 `jpName`），我们并没有做日服站；
 *     它跟 `en` 一样是「解包仓库里有、我们这边不展示」的目录。 */
export const SERVER_DIR = { sc: 'cn', en: 'en', tc: 'tw', jp: 'jp' };

/** 中坚系列的两个 type → 展示名（与站点 `constants.js` 的 TYPE_LABEL 一致，但别跨仓 import） */
export const MID_LABEL = { classic: '常驻中坚寻访', clafes: '中坚甄选' };

/** 其他寻访的三个 type → 展示名（站点 `constants.js` 的 TYPE_LABEL 同名） */
export const OTHER_LABEL = {
  collab: '联动寻访',
  stdnew: '跨年欢庆·标准',
  clanew: '跨年欢庆·中坚',
};
export const OTHER_TYPES = ['collab', 'stdnew', 'clanew'];

/** 站点 type ↔ 解包 `gachaRuleType` */
const OTHER_RULE = {
  collab: 'LINKAGE',
  stdnew: 'ATTAIN',
  clanew: 'CLASSIC_ATTAIN',
};

/** 联动复刻的名字后缀（`进攻·防守·战术交汇·复刻` / `…·复刻2`），用来识别同系列 */
const RERUN_SUFFIX = /·复刻(\d*)$/;
const stripRerun = (name) => name.replace(RERUN_SUFFIX, '');

const baseUrl = () =>
  (process.env.GAMEDATA_BASE || `https://raw.githubusercontent.com/${REPO}/${REF}`).replace(/\/+$/, '');

const tableUrl = (dir, table) => `${baseUrl()}/${dir}/gamedata/excel/${table}`;
const tablePath = (local, dir, table) => path.join(local, dir, 'gamedata', 'excel', table);

/** 带退避重试的文本抓取（jsDelivr 偶发 404、raw 偶发限流，重试一次就好） */
export async function fetchText(url, tries = 4) {
  let last;
  for (let i = 1; i <= tries; i++) {
    try {
      const res = await fetch(url, { redirect: 'follow' });
      if (res.ok) return await res.text();
      last = new Error(`HTTP ${res.status}`);
    } catch (e) {
      last = e;
    }
    if (i < tries) await new Promise((r) => setTimeout(r, 700 * i));
  }
  throw new Error(`拉取失败 ${url}：${last && last.message}`);
}

/**
 * 读一个 excel 表。
 * @param {string} dir   解包仓库里的目录名（cn / en / tw）
 * @param {string} table 表文件名（带 .json）
 * @param {{local?: string|null}} [opts] `local` = 本地副本根目录，给了就不联网
 */
export async function loadTable(dir, table, { local = null } = {}) {
  if (local) return JSON.parse(await fs.readFile(tablePath(local, dir, table), 'utf8'));
  return JSON.parse(await fetchText(tableUrl(dir, table)));
}

/**
 * 该服的 `data_version.txt`（几十字节，用来判「解包数据有没有变」）。
 * ⚠️ 原文件是 **CRLF** 结尾 —— 必须归一成 LF 再入库，否则换行符会**原样写进**
 *    `banners_cla_*.json` 的 `dataVersion` 字符串里（值变成 `…rel77.0\r\nChange:…`），
 *    既污染 JSON 又与全仓库 LF 约定冲突。
 */
export async function readDataVersion(dir, { local = null } = {}) {
  const raw = local
    ? await fs.readFile(tablePath(local, dir, 'data_version.txt'), 'utf8')
    : await fetchText(tableUrl(dir, 'data_version.txt'));
  return raw.replace(/\r\n?/g, '\n').trim();
}

/**
 * charId → 该服**本地化名**。
 * ⚠️ 对撞 / 输出时**不要**用别的服的名字：我们三服的 `upOperators[].name` 统一是**简体中文名**，
 *    所以真正做匹配时要拿 **cn** 的名字表（见 `bannersOf()` 的 `nameOf` 参数）。
 */
export async function loadNames(dir, { local = null } = {}) {
  const tbl = await loadTable(dir, 'character_table.json', { local });
  const out = {};
  for (const [id, v] of Object.entries(tbl)) if (v && v.name) out[id] = v.name;
  return out;
}

/**
 * charId → `{ name, appellation, nationId, groupId, teamId, mainPower, subPower, profession }`
 * （**一次读表**拿全）。
 *
 * 为什么要有它：`loadNames()` 与 `loadAffiliations()` 各读一遍 `character_table.json`，
 * 而这张表 **21MB** —— 一处要用到「本地化名 + appellation + 阵营」时读三次太浪费。
 * `fetch-data.mjs` 就是这种情形（`scName` 用 cn.name、`appellation` 当 en/jp 名的兜底、
 * 阵营用 mainPower/subPower）→ 用这个函数 **cn 表只读一次**。
 *
 * @param {string} dir 目录名（cn / en / jp / tw）
 * @returns {Promise<Map<string, {name:string|null, appellation:string|null,
 *   nationId:string|null, groupId:string|null, teamId:string|null,
 *   mainPower:object|null, subPower:object[]|null, profession:string|null}>>}
 */
/**
 * 解包 `character_table.json` 的 **`profession`** → 中文职业名（写进 `operators.json` 的 `profession`，
 * 用户 2026-11-01 要求新增）。
 *
 * 解包原值是**大写英文代号**（`PIONEER` / `WARRIOR` / …），只有这 8 种。
 * 存**中文**而不是原始代号：① 与 `obtainMethod` 这类"给人看的枚举"一致；
 * ② 游戏哪天改译名，数据重跑就跟着变，站点侧不用再维护一张映射表。
 * ⚠️ 解包里还有 `TOKEN`（召唤物）/ `TRAP`（陷阱）两个值，它们不是干员，走不到这里。
 * ⚠️ **三服一致**（同一个 charId 的职业在任何服务器都一样）→ 只读 cn 一张表即可，
 *    与 `nationId` / `groupId` 同理。
 */
export const PROFESSION_LABEL = {
  PIONEER: '先锋',
  WARRIOR: '近卫',
  TANK: '重装',
  SNIPER: '狙击',
  CASTER: '术师',
  MEDIC: '医疗',
  SUPPORT: '辅助',
  SPECIAL: '特种',
};

/** 原始代号 → 中文职业名。认不出的原始值**原样返回**（将来若新增第九职业，至少不丢信息）。 */
export const professionLabel = (raw) => (raw ? (PROFESSION_LABEL[raw] || raw) : null);

export async function loadCharInfo(dir, { local = null } = {}) {
  const tbl = await loadTable(dir, 'character_table.json', { local });
  const out = new Map();
  for (const [id, v] of Object.entries(tbl)) {
    if (!v) continue;
    out.set(id, {
      name: v.name || null,
      appellation: v.appellation || null,
      nationId: v.nationId || null,
      groupId: v.groupId || null,
      teamId: v.teamId || null,
      /* 阵营的新口径（2026-11-18 重构）—— 见 `buildPower()`；这两项原样带出，
         由调用方决定怎么合并（顶层那三个字段只是 mainPower 的投影，实际用不到）。 */
      mainPower: v.mainPower || null,
      subPower: Array.isArray(v.subPower) ? v.subPower : null,
      profession: v.profession || null,
    });
  }
  return out;
}

/**
 * 解包 `character_table.json` 的一项 → `operators.json` 的 **`power`（阵营数组）**。
 *
 * 口径（2026-11-18 用户定，取代原先把阵营拆成 `group` / `subGroup` 两个字段的做法）：
 *   · **数组** = `[mainPower, ...subPower]` —— `mainPower` 是对象、`subPower` 本来就是数组，
 *     把 `mainPower` 放到**最前面**（用户原话：「把 mainPower 的值塞到数组最前面就行」）；
 *   · 每项统一成 **`{ nationId, groupId }`** 两个键：
 *     - `nationId` = **国家 / 地区**（`lungmen` 龙门 / `rhodes` 罗德岛 / `kazimierz` 卡西米尔）；
 *     - `groupId` = **组织 / 小队**；⚠️ **不再单独保留 `teamId`** —— 解包的 `teamId` 有值时
 *       **并入 `groupId`**（`groupId ?? teamId`）。两者实测**互斥**（全表 0 例同时有值），
 *       且两个命名空间不重叠（teamId 集合 ∩ groupId 集合 = ∅），所以并进去不会有歧义；
 *   · **丢掉两个字段都空的项**（解包里 `mainPower` 恒存在，低星/召唤物那种三项全空）；
 *     全空时给**空数组 `[]`**（不是 `null`）；
 *   · **不排序、不去重、不补全** —— 数组顺序 = 解包顺序（main 在前、sub 依次），
 *     `nationId` 相同的项也可能共存（实测 5 位干员的数组里 nationId 重复，但没有完全相同的两项）。
 *
 * ⚠️ **三服取值完全一致**（cn / en / tw 同名 charId 的 mainPower/subPower 逐位相同）→
 *    **只读 cn 一张表**即可（en / tw 表里没有的新干员是「该服还没上」，不是值不同）。
 * ⚠️ 实测（2026-11-18，cn 表 1437 条 / 本项目在册 235 位）：
 *    数组长度 1 / 2 / 3 的分别 **179 / 50 / 6** 位，`subPower` 共 62 项，
 *    其中 **16 项**的 `groupId` 实际来自 `teamId`（如 `action4` / `sees` / `reserve1`）。
 *    在册 235 位**没有一位**是 `[]`。
 */
const powerItem = (p) => ({
  nationId: p?.nationId || null,
  groupId: p?.groupId || p?.teamId || null,
});

/**
 * @param {object} v `character_table.json` 的条目（或任何带 `mainPower` / `subPower` 的对象）
 * @returns {{nationId: string|null, groupId: string|null}[]} 可能是 `[]`
 */
export function buildPower(v) {
  const items = [v?.mainPower, ...(v?.subPower || [])]
    .filter(Boolean)
    .map(powerItem)
    .filter((p) => p.nationId || p.groupId);
  return items;
}

/**
 * charId → **阵营原始三项**（`nationId` / `groupId` / `teamId`）。
 *
 * ⚠️ 2026-11-18 起落盘口径已改成 `power` 数组（见 `buildPower()`）—— 这里只保留
 *    「想拿原始三项」的通用读取口，**别再往 `operators.json` 写 `group` / `subGroup`**。
 *    （目前没有调用方；`fetch-data.mjs` 走 `loadCharInfo()` 一次读表拿全。）
 *
 * @returns {Promise<Map<string, {nationId:string|null, groupId:string|null, teamId:string|null}>>}
 */
export async function loadAffiliations(dir, { local = null } = {}) {
  const tbl = await loadTable(dir, 'character_table.json', { local });
  const out = new Map();
  for (const [id, v] of Object.entries(tbl)) {
    if (!v) continue;
    out.set(id, {
      nationId: v.nationId || null,
      groupId: v.groupId || null,
      teamId: v.teamId || null,
    });
  }
  return out;
}

/**
 * 读 `char_meta_table.json` 的 **`spCharGroups`（异格分组）**。
 *
 * 形状：`{ 本体charId: [本体charId, 异格charId, …] }` —— 键是**本体**，值是整组。
 * ⚠️ **绝大多数组只有一个元素**（没有同族的干员也各占一条）：
 *    实测 cn **420 组**里只有 **37 组**是多成员（合共 **38 个**异格 charId）。
 */
export async function loadSpCharGroups(dir, { local = null } = {}) {
  const tbl = await loadTable(dir, 'char_meta_table.json', { local });
  return tbl?.spCharGroups || {};
}

/**
 * 由异格分组 + 「在册干员」集合，算出 `charId → [同组的其它 charId…]`
 * （写进 `operators.json` 每个干员条目的 `alter` 字段）。
 *
 * 口径（用户 2026-10-06 定）：**组内「在册」的成员两两互填** ——
 *   · 本体填异格、**异格也填本体**；
 *   · 一组有 3 个成员（如「陈」+「假日威龙陈」+「赤刃明霄陈」）时，
 *     **每个成员都填另外两个**。
 *
 * 只在册的成员参与 —— **不在册的成员一律不出现**（用户：「charId 没在 `operators.json`
 * 存储的干员则不存入」）。所以：
 *   · 本体不在册（实测 **13 组**本体是 3~4★）→ 该组的异格**填不到别人**，`alter` 为空
 *     （如「承曦格雷伊」的本体格雷伊是 4★；其余 6 组的异格本就是 5~6★，但同样只剩自己一个）；
 *   · 异格不在册 → 它不出现在任何人的 `alter` 里（实测 1 例：「淬羽赫默」没进过寻访）。
 *   · 结论：**只有「在册成员 ≥ 2」的组才会产生非空 `alter`**。
 *
 * → 实测结果：**47 位**干员有非空 `alter`，合共 **50 个** charId
 *   （22 组两人互填 = 44，加上「陈」那组三人各填两个 = 6）。
 *
 * @param {Record<string, string[]>} spCharGroups `loadSpCharGroups()` 的返回值
 * @param {Set<string>} validIds 在册 charId 集合（= `operators.json` 的键）
 * @returns {Map<string, string[]>} 只有**非空**的才在表里；其余干员由调用方给 `[]`
 */
export function buildAlterMap(spCharGroups, validIds) {
  const out = new Map();
  for (const [base, ids] of Object.entries(spCharGroups || {})) {
    /* 组内去重后**只留「在册」的**；不足 2 个就没有可互填的对象 */
    const group = [...new Set([base, ...(ids || [])])].filter((id) => validIds.has(id));
    if (group.length < 2) continue;
    for (const id of group) out.set(id, group.filter((x) => x !== id));
  }
  return out;
}

/** Unix 秒 → 北京时间日期（`YYYY-MM-DD`）。官方 openTime/endTime 都是**秒** */
/**
 * 各服解包目录的**时区偏移**（小时）—— 用来把 UTC 时间戳换成「该服玩家看到的那一天」。
 *
 * ⚠️⚠️ **不能一律 +8**（2026-11-16 用户指出）：解包时间戳是 UTC 秒，而各服都按**当地中午前后**
 * 开池 / 上架，换算成本地时间后其实是**同一天**：
 *     `uniequip_002_mgllan`：国服 08-03 04:00Z（北京 12:00）/ 日服 03:00Z（东京 12:00）/
 *     国际服 19:00Z（美西 12:00）—— 三服都是 08-03。
 * 之前统一 +8 会把国际服那条推到 **08-04**，看起来像「国际服比国服晚一天」。
 * 实测 491 条模组：各服按自己的时区取日期 → **491/491 一致**；统一按北京时间只有 321/491。
 *
 * · `cn` 北京 +8、`tw` 台北 +8（与国服同区）
 * · `jp` 东京 +9
 * · `en` 美西 −7（国际服按太平洋时间作息；实测 −4/−5/−7/−8 对**日期**结果都一样，
 *   因为时间戳都在 12:00~19:00Z，怎么偏都不跨天）
 */
export const SERVER_TZ = { cn: 8, tw: 8, jp: 9, en: -7 };

/** 目录 → 时区偏移；认不出来的退回 +8（国服口径） */
export const tzOf = (dir) => (dir in SERVER_TZ ? SERVER_TZ[dir] : 8);

/**
 * UTC 秒 → `YYYY-MM-DD`（按**该服的时区**取日期）。
 * @param {number} sec 解包时间戳（UTC 秒）
 * @param {number} [tz] 时区偏移（小时），默认 +8 = 国服口径。见 `SERVER_TZ`
 */
export const unixDate = (sec, tz = 8) => new Date((Number(sec) + tz * 3600) * 1000).toISOString().slice(0, 10);

/**
 * 组一个 `upOperators` 项 —— 字段名与 `banners_<server>.json` 一致
 * （`scCharName` + `charId`，2026-10-12 改名；原来是裸 `name`）。
 * @param {string} charId 官方 charId（**在解包路径上本来就有**，不需要按名字反查）
 * @param {Record<string,string>} nameOf charId → 中文名
 */
function makeOp(charId, nameOf, rarity, isShop) {
  return {
    scCharName: nameOf[charId] || null,
    charId: charId || null,
    rarity,
    isLimited: false,
    isShop: Boolean(isShop),
  };
}

/**
 * 从一个服的 `gacha_table.json` 里抽出**中坚系列**卡池。
 *
 * @param {object} gacha        `gacha_table.json` 的解析结果
 * @param {Record<string,string>} nameOf charId → 名字（**三服统一用 cn 的名字表**）
 * @param {object} [opts]
 * @param {(charId:string)=>string|null} [opts.releaseOf] charId → 国服实装日（排 `upOperators` 用）
 * @returns {{classic: object[], clafes: object[]}} 已按开始日升序、并且**已编好 id / scName**
 */
export function extractMid(gacha, nameOf, { releaseOf = null, tz = 8 } = {}) {
  const pools = (gacha && gacha.gachaPoolClient) || [];
  const named = (id) => nameOf[id] || null;
  /* ⚠️ `sortUpOperators` 的回调收的是**整个 op 对象**，而解包侧只方便按 charId 查
     （名字/实装日都在 cn 表里按 charId 索引）→ 这里包一层，别直接把它塞进去
     （2026-11-04 第一版就是直接传的，结果实装日全成 null、甄选池退化成按 charId 排）。 */
  const relOfOp = releaseOf ? (op) => releaseOf(op.charId) : null;

  /* ---- 常驻中坚寻访：CLASSIC + CLASSIC_DOUBLE（同一个东西，2025-03 换代，见预研 §3） ---- */
  const classic = pools
    .filter(
      (p) =>
        (p.gachaRuleType === 'CLASSIC' || p.gachaRuleType === 'CLASSIC_DOUBLE') &&
        p.dynMeta &&
        p.dynMeta.main6RarityCharId
    )
    .sort((a, b) => a.openTime - b.openTime)
    .map((p) => {
      const m = p.dynMeta;
      const r5 = (m.rare5CharList || []);
      const ups = [
        makeOp(m.sub6RarityCharId, nameOf, 6, false),        // 陪跑六星
        makeOp(m.main6RarityCharId, nameOf, 6, true),        // 进店六星
        ...r5.slice(1).map((id) => makeOp(id, nameOf, 5, false)),     // 陪跑五星
        r5[0] ? makeOp(r5[0], nameOf, 5, true) : null,              // 进店五星（官方 index0）
      ].filter((o) => o.scCharName);
      return {
        type: 'classic',
        startDate: unixDate(p.openTime, tz),
        endDate: unixDate(p.endTime, tz),
        upOperators: sortUpOperators(ups, { type: 'classic', releaseOf: relOfOp }),
      };
    });

  /* ---- 中坚甄选：FESCLASSIC，`rarityPickCharDict` 是**候选池**（玩家自选），口径与我们现有数据一致 ---- */
  const clafes = pools
    .filter((p) => p.gachaRuleType === 'FESCLASSIC' && p.dynMeta && p.dynMeta.rarityPickCharDict)
    .sort((a, b) => a.openTime - b.openTime)
    .map((p) => {
      const d = p.dynMeta.rarityPickCharDict;
      const ups = [
        ...(d.TIER_6 || []).map((c) => makeOp(c, nameOf, 6, false)),
        ...(d.TIER_5 || []).map((c) => makeOp(c, nameOf, 5, false)),
      ].filter((o) => o.scCharName);
      return {
        type: 'clafes',
        startDate: unixDate(p.openTime, tz),
        endDate: unixDate(p.endTime, tz),
        upOperators: sortUpOperators(ups, { type: 'clafes', releaseOf: relOfOp }),
      };
    });

  assignIds(classic);
  assignIds(clafes);
  return { classic, clafes };
}

/**
 * 给同一 type 的卡池按**开始日升序**编序号，并生成 `scName` / `id`。
 * 口径与现有数据完全一致：`scName = <展示名><序号>`，`id = YYYYMMDD_<type>_<4 位序号>`。
 * ⚠️ 现有三服的中坚系列名字**正好就是**「常驻中坚寻访1..N」「中坚甄选1..N」（实测），
 *    所以这里重新编号不会改名。
 * ⚠️ 2026-10-12 起卡池的 `name` 已删（与 `scName` 重复），只留 `scName`。
 */
export function assignIds(list) {
  list.forEach((b, i) => {
    const n = i + 1;
    b.scName = `${MID_LABEL[b.type]}${n}`;
    b.enName = null;
    b.id = `${b.startDate.replace(/-/g, '')}_${b.type}_${String(n).padStart(4, '0')}`;
  });
  return list;
}

/** 把 `{classic: [], clafes: []}` 摊平成 `id → banner` 的字典（= `banners_<server>.json` 的形状） */
export function toBannerMap({ classic, clafes }) {
  const out = {};
  for (const b of [...classic, ...clafes]) {
    const { id, ...rest } = b;
    out[id] = rest;
  }
  return out;
}

/**
 * 从 `gacha_table.json` 抽出**其他寻访**（联动 / 跨年欢庆·标准 / 跨年欢庆·中坚）。
 *
 * 口径（用户 2026-12-10 定）：
 *   · `LINKAGE` → `collab`；同名卡池按开启时间先「首发」后「复刻」，
 *     `canRerun` 一律 `false`。同名的复刻会加 `·复刻` 后缀（`·复刻2`…）保证卡池名唯一；
 *   · `ATTAIN` → `stdnew`；
 *   · `CLASSIC_ATTAIN` → `clanew`，名字统一加**按时间顺序的编号后缀**（`跨年欢庆·中坚1`…）。
 *   · 这批卡池**不填干员**（`upOperators: []`），站点显示为「—」。
 *
 * ⚠️ 国际服 / 繁中服的 `gachaPoolName` 是本地化的，直接落盘会让跨服对比对不上。
 *    所以 `refNames` 传**国服**同 type 的展示名（按开始日升序），按序号对齐；
 *    国服自己是 `null`，直接用官方名。序号对不齐时回退官方名。
 *
 * @param {object} gacha `gacha_table.json`
 * @param {object} [opts]
 * @param {number} [opts.tz] 该服时区（见 `SERVER_TZ`）
 * @param {Record<string,string[]>|null} [opts.refNames] 国服各 type 的展示名，按开始日升序
 * @returns {{collab: object[], stdnew: object[], clanew: object[]}} 已按开始日升序、编好 id / scName
 */
export function extractOther(gacha, { tz = 8, refNames = null } = {}) {
  const pools = (gacha && gacha.gachaPoolClient) || [];
  const out = { collab: [], stdnew: [], clanew: [] };

  for (const type of OTHER_TYPES) {
    const list = pools
      .filter((p) => p.gachaRuleType === OTHER_RULE[type])
      .sort((a, b) => a.openTime - b.openTime);
    /** 联动同系列（去掉复刻后缀）出现次数 → 0=首发、1=第一次复刻… */
    const kindCount = new Map();

    list.forEach((p, i) => {
      const official = String(p.gachaPoolName || '').trim();
      let scName = type === 'clanew'
        ? `${OTHER_LABEL.clanew}${i + 1}`
        : (refNames?.[type]?.[i] || official || OTHER_LABEL[type]);

      const b = {
        type,
        startDate: unixDate(p.openTime, tz),
        endDate: unixDate(p.endTime, tz),
        upOperators: [],
      };

      if (type === 'collab') {
        const series = stripRerun(scName);
        const prior = kindCount.get(series) || 0;
        kindCount.set(series, prior + 1);
        b.rerunKind = prior ? '复刻' : '首发';
        b.canRerun = false;
        /* 国服官方名同名；国际服/繁中服的 refName 已经带过后缀，不要再叠一次 */
        if (prior > 0 && !RERUN_SUFFIX.test(scName)) {
          scName = `${scName}·复刻${prior > 1 ? prior : ''}`;
        }
      }

      b.scName = scName;
      out[type].push(b);
    });

    assignOtherIds(out[type], type);
  }

  return out;
}

/** 其他寻访的编号：`id = YYYYMMDD_<type>_<4 位序号>`；`scName` 已在上一步定好，不再覆盖 */
function assignOtherIds(list, type) {
  list.forEach((b, i) => {
    const n = i + 1;
    b.enName = null;
    b.id = `${b.startDate.replace(/-/g, '')}_${type}_${String(n).padStart(4, '0')}`;
  });
  return list;
}

/** 把 `extractOther()` 的结果摊平成 `id → banner` 的字典（= `banners_oth_<server>.json` 的形状） */
export function toOtherBannerMap({ collab, stdnew, clanew }) {
  const out = {};
  for (const b of [...collab, ...stdnew, ...clanew]) {
    const { id, ...rest } = b;
    out[id] = rest;
  }
  return out;
}

/** 中坚系列的类型集合（给「PRTS 那几个脚本要跳过哪些卡池」用） */
export const MID_TYPES = ['classic', 'clafes'];
