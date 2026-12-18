#!/usr/bin/env node
/**
 * fetch-custom-banners.mjs
 * ------------------------
 * 把站点「自定义卡池 → 复制为表格」导出的那张表（金山文档第 5 张「自定义卡池」）
 * 读进来，生成**网站级自定义卡池**数据：
 *
 *   data/banners_custom_sc.json / banners_custom_en.json / banners_custom_tc.json
 *   回填 data/metadata.json 的 `custom` 键（缓存版本号 + 条数镜像）
 *
 * ⚠️ 三份文件**总是产出**（2026-12-18 用户要求，口径同中坚那两份）：
 *    某一服一条卡池都没有时写成 `{ generatedAt, source, banners: {} }` 的**空壳**，
 *    不再出现「文件不存在」—— 站点 / 外部脚本因此不必区分「没有文件」和「文件里没有数据」。
 * ⚠️ 无产出的两种情况（表里 0 行 / 有行但全被正式数据覆盖）都会**打一条警告**，
 *    日志里再也不会与「成功入库」长得一样。
 *
 * ⭐ 卡池优先级（用户 2026-12-17 定）：
 *   **正式数据 > 网站自定义卡池 > 本地自定义卡池**
 *   - 本脚本读表时会**跳过正式数据里已经存在的卡池**（主表 + 中坚 + 其他寻访），
 *     与站点的去重口径完全一致（**寻访类型相同 + 开始日相差 ≤ 7 天**，`single` 还要求
 *     **六星干员集合一致**；不看卡池名、其余类型不比干员，用户 2026-12-18 定）；
 *   - 正式数据更新后，对应的网站自定义条目由 `--prune-only` 删除
 *     （`update-data.yml` 在抓完正式数据后调用）；
 *   - 站点加载后再把「被网站自定义覆盖的本地自设」从 localStorage 删掉。
 *
 * ⚠️ **删除只作用于 `akGachaResource/data/banners_custom_*.json`，绝不改金山表格**
 *    （用户 2026-12-17 补充确认）—— 表格是人工维护的原始输入，脚本只读。
 *
 * 表格结构见站点 `customTableRows()` 的表头：
 *   服务器 / 服务器ID / 类型ID / 类型名 / 卡池名称 / 卡池序号 /
 *   开始时间 / 结束时间 / 卡池开启类型 / 六星干员 / 五星干员 / 进店干员
 *   · 干员名用「、」分隔，星级按**列**（六星 / 五星）定，`charId` / `isLimited` 按名字查干员表补；
 *   · 日期与补零序号可能带一个强制文本的 `'`（站点导出时加的），这里统一剥掉。
 *
 * 用法：
 *   node scripts/fetch-custom-banners.mjs               读表 → 重建三份自定义 JSON（幂等）
 *   node scripts/fetch-custom-banners.mjs --prune-only  不读表，只按正式数据删掉已覆盖的条目
 *   node scripts/fetch-custom-banners.mjs --dry         只解析 / 统计，不写盘
 *
 * 凭证：与繁中服抓取同一个 AirScript 脚本令牌（`AIRSCRIPT_TOKEN`），解析顺序见 lib/airscript.mjs。
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { fetchWorkbook, normalizeGrid, resolveConfig } from './lib/airscript.mjs';
import { orderMeta } from './lib/meta.mjs';
import { sortUpOperators } from './lib/banner-ops.mjs';
import {
  CUSTOM_TYPES, NEAR_DAYS, RERUN_KINDS, SERVER_IDS, SOURCE, TYPE_LABEL,
  coveredBy, customFileName, loadOfficial, readCustom, readJSON, sortBannerMap,
} from './lib/custom-banners.mjs';
import './lib/http.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const DATA = path.join(ROOT, 'data');
const META_FILE = path.join(DATA, 'metadata.json');

/* 金山工作簿的**标签页顺序**（1-based）：1 繁中轮换记录 / 2 繁中中坚记录 /
   3 繁中中坚甄选记录 / 4 中坚转入时间 / 5 自定义卡池。
   ⚠️ 与 `scripts/airscript-sheet-reader.js` 文件头写的是同一份，改顺序要两边一起改。 */
const SHEET_INDEX = 5;
const SHEET_NAME = '自定义卡池';

const PRUNE_ONLY = process.argv.includes('--prune-only');
const DRY = process.argv.includes('--dry');

const s = (v) => (v === null || v === undefined ? '' : String(v).trim());
const pad4 = (n) => String(n).padStart(4, '0');

/** 单元格文本（剥掉站点导出的强制文本前导 `'`；半角 / 全角都认，最多一层） */
function cellText(v) {
  const t = s(v);
  const c0 = t.charAt(0);
  return (c0 === "'" || c0 === '＇') ? t.slice(1) : t;
}

/** 单元格 → YYYY-MM-DD（与 fetch-data-tc.mjs 的 `cellDate` 同口径：显示文本 / xlsx 序列号都吃） */
function cellDate(v) {
  const t = cellText(v);
  if (!t) return '';
  if (/^\d+(\.\d+)?$/.test(t) && Number(t) > 1000) {
    const d = new Date(Date.UTC(1899, 11, 30) + Math.round(Number(t)) * 86_400_000);
    if (Number.isNaN(d.getTime())) return '';
    return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}-${String(d.getUTCDate()).padStart(2, '0')}`;
  }
  const m = /(\d{4})[/-](\d{1,2})[/-](\d{1,2})/.exec(t);
  return m ? `${m[1]}-${m[2].padStart(2, '0')}-${m[3].padStart(2, '0')}` : '';
}

/** `甲、乙 / 丙` → ['甲','乙','丙']（与站点 `splitList` 的分隔符一致） */
const splitNames = (v) => s(v).split(/[、,，;；/／|｜\s]+/).map((x) => x.trim()).filter(Boolean);

/** 今天（本地时区；CI 里 `TZ=Asia/Shanghai` → 北京时间） */
function todayLocal() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** 读出第 5 张表的二维数组（**单表调用**：金山侧一次只读一张表，见 lib/airscript.mjs） */
async function readCustomSheet(config) {
  const book = await fetchWorkbook({ ...config, sheetIndex: SHEET_INDEX });
  /* 标签页名字偶尔会带尾空格 —— 按 trim 后的名字找，别因为一个空格整轮失败。 */
  const key = Object.keys(book).find((k) => k.trim() === SHEET_NAME)
    || (Object.keys(book).length === 1 ? Object.keys(book)[0] : null);
  const sheet = key ? book[key] : null;
  if (!sheet) {
    throw new Error(
      `工作簿第 ${SHEET_INDEX} 张表不是「${SHEET_NAME}」（实际读到：${Object.keys(book).join('、') || '（空）'}）。`
      + '请确认金山表格的标签页顺序没变，或同步修改 scripts/fetch-custom-banners.mjs 的 SHEET_INDEX。',
    );
  }
  if (String(sheet.sheet || '').trim() !== SHEET_NAME) {
    throw new Error(`第 ${SHEET_INDEX} 张表的实际名字是「${sheet.sheet}」，不是「${SHEET_NAME}」——标签页顺序可能变了。`);
  }
  return normalizeGrid(sheet.data);
}

/* ---------------------------------------------------------------- 表格 → 卡池 */

const HEAD_FIELDS = {
  srv: '服务器ID',
  type: '类型ID',
  name: '卡池名称',
  serial: '卡池序号',
  start: '开始时间',
  end: '结束时间',
  rerun: '卡池开启类型',
  six: '六星干员',
  five: '五星干员',
  shop: '进店干员',
};

/**
 * 表格行 → `{ sc|en|tc: { id → banner } }`。
 *
 * 跳过（并计数 / 告警）的四类：
 *   · 服务器 ID 不认识 / 类型不在白名单；
 *   · 日期缺失或结束不晚于开始；
 *   · 一个六星都没有（自设六类都必然有六星）；
 *   · 与**正式数据**或**表内先出现的行**撞车（判定 = 同类型 + 开始日相差 ≤ 7 天，
 *     `single` 另需六星集合一致；优先级高于网站自定义）。
 * ⚠️ 保留的行里，进店数量 / 星级对不上只告警，不拒收 —— 表格是人工维护的，
 *    错误数据应该被看见，但没必要因为一个进店位丢掉整期卡池。
 */
function parseSheet(rows, operators) {
  const warnings = [];
  const stat = { rows: 0, kept: 0, covered: 0, dup: 0, bad: 0 };
  const out = { sc: {}, en: {}, tc: {} };

  const headerIdx = rows.findIndex((r) => (r || []).some((c) => cellText(c) === HEAD_FIELDS.srv));
  if (headerIdx < 0) {
    throw new Error(`表里找不到表头「${HEAD_FIELDS.srv}」——请确认第 ${SHEET_INDEX} 张表是用站点「复制为表格」导出的。`);
  }
  const header = rows[headerIdx].map(cellText);
  const col = {};
  for (const [key, label] of Object.entries(HEAD_FIELDS)) {
    col[key] = header.indexOf(label);
    if (col[key] < 0) throw new Error(`表头缺少「${label}」列（实际表头：${header.join(' / ')}）`);
  }

  for (let i = headerIdx + 1; i < rows.length; i++) {
    const r = rows[i] || [];
    if (r.every((c) => !cellText(c))) continue;
    stat.rows += 1;
    const where = `第 ${i + 1} 行`;

    const srv = cellText(r[col.srv]).toLowerCase();
    if (!SERVER_IDS.includes(srv)) {
      stat.bad += 1;
      warnings.push(`${where}：服务器 ID「${cellText(r[col.srv])}」不认识（只收 ${SERVER_IDS.join(' / ')}），已跳过`);
      continue;
    }
    const type = cellText(r[col.type]);
    if (!CUSTOM_TYPES.includes(type)) {
      stat.bad += 1;
      warnings.push(`${where}：类型「${type}」不在自定义卡池白名单里，已跳过`);
      continue;
    }
    const start = cellDate(r[col.start]);
    const end = cellDate(r[col.end]);
    if (!start || !end || end <= start) {
      stat.bad += 1;
      warnings.push(`${where}：开始 / 结束时间不合法（${cellText(r[col.start])} ~ ${cellText(r[col.end])}），已跳过`);
      continue;
    }

    const sixNames = splitNames(r[col.six]);
    const fiveNames = splitNames(r[col.five]);
    const shopNames = new Set(splitNames(r[col.shop]));
    if (!sixNames.length) {
      stat.bad += 1;
      warnings.push(`${where}：没有六星干员，已跳过`);
      continue;
    }

    /* 星级以**表格列**为准（六星列 / 五星列）；干员表查得到时补 charId / isLimited，
       查不到也照收（与站点允许强存新干员一致），只提醒一声。 */
    const ups = [
      ...sixNames.map((name) => ({ name, rarity: 6 })),
      ...fiveNames.map((name) => ({ name, rarity: 5 })),
    ].map(({ name, rarity }) => {
      const op = operators[name];
      if (!op) warnings.push(`${where}：干员「${name}」不在干员表里（charId 留空、限定按 false）`);
      else if (Number(op.rarity) !== rarity) warnings.push(`${where}：${name} 填在 ${rarity} 星列，但干员表里是 ${op.rarity} 星`);
      return {
        scCharName: name,
        charId: op?.charId ?? null,
        rarity,
        isLimited: !!op?.isLimited,
        isShop: shopNames.has(name),
      };
    });

    const shopCount = ups.filter((o) => o.isShop).length;
    if ((type === 'double' || type === 'classic')) {
      if (shopCount !== 2
        || ups.filter((o) => o.isShop && o.rarity === 6).length !== 1
        || ups.filter((o) => o.isShop && o.rarity === 5).length !== 1) {
        stat.bad += 1;
        warnings.push(`${where}：${TYPE_LABEL[type]}的进店必须是 1 个六星 + 1 个五星（当前 ${shopCount} 个），已跳过`);
        continue;
      }
    } else if (shopCount !== 0) {
      stat.bad += 1;
      warnings.push(`${where}：${TYPE_LABEL[type]}不该填进店干员（当前 ${shopCount} 个），已跳过`);
      continue;
    }

    const serialText = cellText(r[col.serial]).replace(/^0+(?=\d)/, '');
    const serial = /^\d+$/.test(serialText) ? Number(serialText) : null;
    const rawName = cellText(r[col.name]);
    const fallbackName = type === 'single'
      ? `${sixNames[0]}池`
      : `${TYPE_LABEL[type]}${serial ?? ''}`;
    const scName = rawName
      ? (rawName.startsWith('自定义_') ? rawName : `自定义_${rawName}`)
      : `自定义_${fallbackName}`;

    const upsSorted = sortUpOperators(ups, {
      type,
      releaseOf: (o) => operators[o.scCharName]?.scReleaseDate ?? null,
    });

    const banner = {
      scName,
      enName: null,
      type,
      startDate: start,
      endDate: end,
      upOperators: upsSorted,
    };
    if (type === 'single') {
      const rerun = cellText(r[col.rerun]);
      const kind = RERUN_KINDS.includes(rerun) ? rerun : RERUN_KINDS[0];
      if (!RERUN_KINDS.includes(rerun)) warnings.push(`${where}：单六寻访的开启类型「${rerun}」不合法，按「${kind}」处理`);
      banner.rerunKind = kind;
      banner.canRerun = kind === RERUN_KINDS[0];
    }
    banner.custom = true;

    /* 与正式数据 / 表内先出现的行去重（优先级更高的一方留下） */
    const covered = coveredBy(banner, out[srv] ? Object.values(out[srv]) : []);
    if (covered) {
      stat.dup += 1;
      warnings.push(`${where}：与表内另一条重复（同类型、开始日相差 ≤ ${NEAR_DAYS} 天），已跳过`);
      continue;
    }

    /* ID：带 `w` 前缀（website），与本地自设的 `..._custom_<uid>`、正式卡池的拼音 / 序号段
       都**不会撞**（站点把几种来源拼进同一个列表时 `:key` 才不会重复）。 */
    const baseId = `${start.replace(/-/g, '')}_${type}_custom_${serial !== null ? `w${pad4(serial)}` : `wr${pad4(i + 1)}`}`;
    let id = baseId;
    for (let n = 2; out[srv][id]; n += 1) id = `${baseId}_${n}`;
    out[srv][id] = banner;
    stat.kept += 1;
  }

  return { out, warnings, stat };
}

/* ---------------------------------------------------------------- 写盘 */

const stable = (v) => `${JSON.stringify(v, null, 2)}\n`;

/** 内容一致就不写（沿用本仓库「不产生空提交」的约定）；返回是否真的写盘 */
async function put(file, text) {
  let old = null;
  try { old = await fs.readFile(file, 'utf8'); } catch { /* 首次产出 */ }
  if (old === text) return false;
  if (!DRY) await fs.writeFile(file, text, 'utf8');
  return true;
}

/**
 * 把各服的卡池写成 `banners_custom_<srv>.json`，并收集 `metadata.custom` 镜像。
 *
 * ⚠️ **三份文件总是产出**（2026-12-18 用户要求）：某一服一条卡池都没有时就写
 *    `{ generatedAt, source, banners: {} }` 空壳（口径与 `banners_cla_*` / `banners_oth_*` 一致）。
 *    空壳的 `generatedAt`：首次产出用今天，之后内容没变就沿用旧日期 —— 否则每天一次空提交。
 */
async function writeCustomFiles(files, today) {
  const customMeta = {};
  const wrote = [];
  for (const srv of SERVER_IDS) {
    const { exists, generatedAt, banners } = await readCustom(DATA, srv);
    const nextMap = sortBannerMap(files[srv]);
    /* ⚠️ 只比 `banners`：`generatedAt` 变了不算数据变化，否则天天一次空提交 */
    const same = JSON.stringify(banners) === JSON.stringify(nextMap);
    const nextAt = same ? (generatedAt || today) : today;
    if (!same || !exists) {
      const changed = await put(
        path.join(DATA, customFileName(srv)),
        stable({ generatedAt: nextAt, source: SOURCE, banners: nextMap }),
      );
      if (changed) wrote.push(customFileName(srv));
    }
    customMeta[srv] = { generatedAt: nextAt, count: Object.keys(nextMap).length };
  }
  return { customMeta, wrote };
}

/** metadata.custom 有变化才写（与 fetch-gamedata 的 cla / oth 镜像同一套约定） */
async function writeMetaCustom(customMeta) {
  const meta = await readJSON(META_FILE);
  if (!meta) {
    console.warn('⚠️ metadata.json 读不出来，跳过 custom 元信息更新');
    return;
  }
  if (!Object.keys(customMeta).length) return;
  const next = { ...meta, custom: { source: SOURCE, ...customMeta } };
  if (JSON.stringify(meta.custom || null) === JSON.stringify(next.custom)) return;
  if (!DRY) await fs.writeFile(META_FILE, stable(orderMeta(next)), 'utf8');
  console.log(`· metadata.json：custom 元信息已更新${DRY ? '（--dry，未写盘）' : ''}`);
}

/* ---------------------------------------------------------------- 两种模式 */

/**
 * 「本轮没有产出」的一声警告。
 * ⚠️ 同时在 Actions 里打一条 **annotation**：原始日志不登录看不了（2026-12-18 排查时踩到），
 *    而 annotation 走公开 API 就能查到 —— 事后能立刻分清「入库了 0 条」和「表里没东西」。
 */
function warnNoOutput(message) {
  console.warn(`⚠ ${message}`);
  if (process.env.GITHUB_ACTIONS === 'true') console.log(`::warning::${message}`);
}

/** `--prune-only`：正式数据已经覆盖的网站自定义条目删掉（不读表、不需要令牌） */
async function pruneOnly() {
  const today = todayLocal();
  const customMeta = {};
  let removedTotal = 0;
  for (const srv of SERVER_IDS) {
    const { exists, generatedAt, banners } = await readCustom(DATA, srv);
    if (!exists) continue;
    const official = await loadOfficial(DATA, srv);
    const kept = {};
    const removed = [];
    for (const [id, b] of Object.entries(banners)) {
      const hit = coveredBy(b, official);
      if (hit) removed.push(`${id}「${b.scName}」（${b.startDate}）→ 已被正式数据 ${hit.id} 覆盖`);
      else kept[id] = b;
    }
    if (removed.length) {
      const text = stable({ generatedAt: today, source: SOURCE, banners: sortBannerMap(kept) });
      if (!DRY) await fs.writeFile(path.join(DATA, customFileName(srv)), text, 'utf8');
      removedTotal += removed.length;
      console.log(`- ${srv}：删除 ${removed.length} 条网站自定义卡池`);
      for (const r of removed) console.log(`    ${r}`);
      customMeta[srv] = { generatedAt: today, count: Object.keys(kept).length };
    } else {
      customMeta[srv] = { generatedAt, count: Object.keys(banners).length };
    }
  }
  await writeMetaCustom(customMeta);
  console.log(removedTotal
    ? `\n✓ 共删除 ${removedTotal} 条已被正式数据覆盖的网站自定义卡池${DRY ? '（--dry，未写盘）' : ''}`
    : '\n✓ 没有需要删除的网站自定义卡池（正式数据与网站自定义无重叠）');
}

async function rebuildFromSheet() {
  const today = todayLocal();

  let config;
  try {
    config = await resolveConfig();
  } catch (e) {
    console.error(`✗ ${e.message}`);
    process.exit(1);
  }

  const operatorsRaw = JSON.parse(await fs.readFile(path.join(DATA, 'operators.json'), 'utf8'));
  const operators = {};
  for (const op of Object.values(operatorsRaw)) {
    if (op?.scName) operators[op.scName] = op;
  }

  console.log(`· 读取金山表格「${SHEET_NAME}」（第 ${SHEET_INDEX} 张 / file_id ${config.fileId}）：`);
  const rows = await readCustomSheet(config);
  const { out, warnings, stat } = parseSheet(rows, operators);

  /* 安全闸：表里明明有数据行，却一条都没通过校验 → 多半是表头 / 列位置被改坏了。
     这时**中止**，绝不能用「空结果」把现有的网站自定义卡池清空。 */
  if (stat.rows > 0 && stat.kept === 0) {
    for (const w of warnings.slice(0, 20)) console.warn(`  - ${w}`);
    throw new Error(
      `表里有 ${stat.rows} 行数据，但没有一条通过校验（表头 / 列位置可能变了）——已中止，`
      + '不会清空现有的 banners_custom_*.json。请先看上面的警告。',
    );
  }

  /* 与正式数据去重（优先级：正式数据 > 网站自定义）—— 必须在中坚 / 其他寻访合并之后比，
     否则自设的中坚池永远撞不上已公布的中坚池。 */
  const files = {};
  const coveredList = [];
  for (const srv of SERVER_IDS) {
    const official = await loadOfficial(DATA, srv);
    const kept = {};
    for (const [id, b] of Object.entries(out[srv])) {
      const hit = coveredBy(b, official);
      if (hit) {
        stat.covered += 1;
        coveredList.push(`${srv} ${id}「${b.scName}」（${b.startDate}）→ 正式数据 ${hit.id}`);
        continue;
      }
      kept[id] = b;
    }
    /* 表格是这一层的唯一来源：一条都没留下的服写**空壳**（不再回 null，见 writeCustomFiles） */
    files[srv] = kept;
  }

  /* 无产出的两种情形**各给一声警告**（2026-12-18 用户要求）：此前这两种情况都跟「成功入库」
     长得一模一样（绿 + 只有一句「内容无变化，未写盘」），上一个入库问题就是这么查了半天的。
     ⚠️ 两者的区别：0 行 = 表格还没填；有效 0 条 = 填了但全被正式数据覆盖，都不用改表格。 */
  const effective = stat.kept - stat.covered;
  if (stat.rows === 0) {
    warnNoOutput(`「${SHEET_NAME}」表里没有任何数据行（只有表头 / 空表），本轮不产出任何卡池`);
  } else if (effective === 0) {
    warnNoOutput(`「${SHEET_NAME}」表里 ${stat.rows} 行全部被正式数据覆盖，本轮不产出任何卡池`);
  }

  const { customMeta, wrote } = await writeCustomFiles(files, today);
  await writeMetaCustom(customMeta);

  console.log(`\n✓ 自定义卡池：读表 ${stat.rows} 行 → 有效 ${stat.kept - stat.covered} 条`
    + `（跳过：正式数据已有 ${stat.covered} / 表内重复 ${stat.dup} / 格式不对 ${stat.bad}）`);
  for (const srv of SERVER_IDS) {
    const n = Object.keys(files[srv] || {}).length;
    if (n || customMeta[srv]) console.log(`    ${srv}：${n} 条`);
  }
  console.log(`    ${wrote.length ? `实际写入：${wrote.join('、')}` : '内容无变化，未写盘'}`
    + `${DRY ? '（--dry，未写盘）' : ''}`);

  if (coveredList.length) {
    console.log(`\n  跳过（正式数据已有）${coveredList.length} 条：`);
    for (const c of coveredList.slice(0, 40)) console.log(`    ${c}`);
    if (coveredList.length > 40) console.log(`    ... 其余 ${coveredList.length - 40} 条已省略`);
  }
  if (warnings.length) {
    console.warn(`\n⚠ 共 ${warnings.length} 条警告：`);
    for (const w of warnings.slice(0, 40)) console.warn(`  - ${w}`);
    if (warnings.length > 40) console.warn(`  ... 其余 ${warnings.length - 40} 条已省略`);
  }
}

(PRUNE_ONLY ? pruneOnly() : rebuildFromSheet()).catch((e) => {
  console.error('✗ 生成失败:', e.message);
  process.exit(1);
});
