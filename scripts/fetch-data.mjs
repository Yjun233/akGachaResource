#!/usr/bin/env node
/**
 * fetch-data.mjs
 * 从 PRTS Wiki 抓取明日方舟寻访（卡池）数据，解析 wikitext 并生成静态 JSON。
 *
 * 输出（data/，本仓库根目录下的 data 目录）：
 *   operators.json         以 charId 为键的干员表（仅 5★/6★）
 *                          ⚠️ **2026-10-12 字段改名**：`name` → `scName`、`classicDate` →
 *                             `scClassicDate`，并**新增 `jpName`**（日文名）。
 *                          含 scReleaseDate（国服实装日）/ enReleaseDate / tcReleaseDate。
 *                          `enName` / `jpName` 的来源是**三级兜底**（用户 2026-10-12 定）：
 *                            ① 官方解包对应服的 `character_table.json`（en / jp 目录）
 *                            ② **wiki.gg** —— 一个 cargoquery 同时给
 *                               「干员页名（= 国际服英文名）」与 `jpname`（日文名）
 *                            ③ `enName` 用国服的 `appellation`（拉丁字母代号）兜底；
 *                               ⭐ **`jpName` 的末级是「照抄 enName」**（用户 2026-10-12 定）
 *                          ①整表读不到时（网络问题）整列沿用旧值，绝不写 appellation；
 *                          ②只在①读到了、且确实有缺口时才请求（失败即跳过这一层）。
 *                          `tcName`（繁中名，2026-12-17 加）**只有两层**：解包 `tw/…` 的 `name`
 *                             → ⭐ **照抄 `scName`**（繁中服上架比国服慢，新干员官方还没有繁中名；
 *                             没有 wiki.gg 那一层 —— 国际服 wiki 没有繁中名）。
 *                          `alter` = **同一个异格组里其它成员**的 charId 数组（没有就是 `[]`）。
 *                          组内「在册」的成员**两两互填**（本体填异格、异格也填本体；
 *                          三人组如「陈」则各填另外两个），**不在册的成员一律不出现**。
 *                          数据来自官方解包 `char_meta_table.json` 的 `spCharGroups`，
 *                          口径见 lib/gamedata.mjs。
 *                          网络拿不到官方表时**沿用旧文件里的 alter**，不会让脚本失败。
 *                          另有 `power` = **阵营数组**（2026-11-18 重构，取代原来的
 *                          `group` / `subGroup`）：`[{ nationId, groupId }, …]`，
 *                          来自官方解包 `character_table.json` 的 `mainPower`（在前）+ `subPower`；
 *                          解包的 `teamId` 有值时并入 `groupId`（⚠️ 两者**互斥**，取 `??` 不拼接）。
 *                          都是**原始内部 id**、**三服一致**。同样「拿不到就沿用旧值」。
 *                          另有 `actLine` = **该干员的实装活动剧情线**（「为了明日 / 方舟 /
 *                          岁岁今朝 / 夏日律动 …」，拿不到为 `null`）。
 *                          ⚠️ **纯解包推导**（`lib/op-activity.mjs`），不碰 PRTS；
 *                          **只在 `--with-activities` 时重算**，其余轮次沿用旧值。
 *                          （旧字段 `actType` / `actName` 已于 2026-10-08 删除。）
 *   banners_sc.json        国服卡池表（以卡池 ID 为键；en / tc 两个分文件
 *                          由各自的脚本产出，本脚本只读 banners_en.json 用于反查英文名）
 *                          ⚠️ **2026-10-12 起卡池名只有 `scName` / `enName` 两个字段**
 *                          （去掉了与 `scName` 完全重复的 `name`）：
 *                          `scName` = 国服中文名；
 *                          `enName` = 国际服英文名，按干员集合反查 banners_en.json，
 *                                     没有英文名的（带序号的池子三服同名）为 null。
 *                          `upOperators` 项也从裸 `name` 改为 `scCharName` + `charId`
 *                          （`charId` 在 PRTS 的 Cargo 里本来就有，不需要按名字反查）。
 *                          详见 scripts/lib/banner-names.mjs
 *                          另有 `canRerun` / `rerunKind`（**只给单六寻访**）——
 *                          ⭐ 自 2026-10-08 起**都由官方解包推导**（`lib/op-activity.mjs`），
 *                          见文件末尾那段说明。卡池的 `actType` / `actName` **同日删除**。
 *   metadata.json          元信息（含服务器列表）
 *
 * ⚠️ 不再输出 `banner-categories.json`：type → 大类的映射已移入站点侧
 *    `akGachaData/src/lib/constants.js` 的 `BANNER_CATEGORIES`。
 *
 * 限定寻访会细分为 limcel（庆典）/ limspr（春节）/ limsum（夏季），见 `limitedSubtype()`；
 * **ID 里的类型段与 `type` 一致**（2026-10-01 起，此前限定池的 ID 一律写 `limited`）。
 *
 * ⚠️ **干员剧情线（`actLine`）与单六寻访的 `rerunKind` / `canRerun` 只在带
 *    `--with-activities` 时算**（CI 里只有**周五**那一轮带，见 .github/workflows/update-data.yml；
 *    手动触发一律带）—— 变化很慢，没必要每次跑都读那 33MB 解包表。
 *    **不算的那几次必须从旧文件回填**（见 main 里 else 那支），否则重写会把字段抹掉。
 *
 * ⚠️ **`actLine`（干员）、`rerunKind` / `canRerun`（单六寻访）自 2026-10-08 起全部
 *    改为「纯官方解包」推导**（`lib/op-activity.mjs`）：
 *      · 「活动 → 剧情线」在 `stage_table.json` 里是完整显式关系；
 *      · 卡池 → 活动靠 `gacha_table.openTime == activity_table.startTime` 精确匹配；
 *      · 主线章节开放日写死在 `MAINLINE_OPEN_DATES`；
 *      · 复刻与否靠 `gacha_table` 里**同名池的出现序号**（0 首发 / 1 返场 / ≥2 复刻）。
 *    **PRTS 的活动页请求因此归零**（此前要抓 2 次类别成员 + 若干活动页正文）。
 *    口径 / 实测（actLine 与旧值 224/230 一致、canRerun 与旧实现 84/84 同值）见
 *    akGachaDocs/resource/干员实装活动剧情线预研.md。
 *    它额外要读解包的 `stage_table.json`（26MB）等四张表。
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { pinyin } from 'pinyin-pro';
import { metaStable, orderMeta } from './lib/meta.mjs';
import { buildNameIndex, countNameGroups, createNameMatcher, nameGroupOf } from './lib/banner-names.mjs';
import { resortSeriesBanners, sortUpOperators } from './lib/banner-ops.mjs';
import {
  buildAlterMap, buildPower, loadCharInfo, loadNames, loadSpCharGroups, professionLabel,
} from './lib/gamedata.mjs';
import { loadActivityTables, resolveOperatorActivities, canRerunOf, rerunKindOf } from './lib/op-activity.mjs';
import { fetchWikiOperatorMap } from './lib/wiki-gg.mjs';
import { PROXY } from './lib/http.mjs';
import { attemptedAddresses, pinTo, unpin, usableIp } from './lib/prts-net.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');

/** 官方解包仓库的**本地副本**根目录（给了就完全不联网读盘）—— 见文件末尾「异格」那段 */
const GAMEDATA_LOCAL = process.env.GAMEDATA_LOCAL || null;
const OUT_DIR = path.join(ROOT, 'data');

/* 服务器：本脚本只负责**国服**（PRTS Wiki）。国际服见 fetch-data-en.mjs（wiki.gg）、
   繁中服见 fetch-data-tc.mjs（金山文档 AirScript）。
   卡池按服务器分文件（banners_sc.json / banners_en.json / banners_tc.json），
   干员表共用一份，靠 *ReleaseDate 字段区分各服实装日。 */
const DEFAULT_SERVER = 'sc';
const SERVERS = [
  { id: 'sc', label: '国服', available: true },
  { id: 'en', label: '国际服', available: false },
  { id: 'tc', label: '繁中服', available: false },
];

/** 国服这三个数据来源页（写进 metadata.sourcePages）；其余来源由各自脚本追加 */
const CN_SOURCE_PAGES = [
  '卡池一览/常驻标准寻访',
  '卡池一览/限时寻访',
  '寻访规则',
  // ⚠️ 「卡池一览/常驻中坚寻访&中坚甄选」2026-10-06 起不再作为来源 ——
  //    中坚改由官方解包数据提供，见 scripts/fetch-gamedata.mjs
];

/** ⚠️ **已停用**的来源页：旧 metadata 里可能还留着，写回时要**主动滤掉**（见 sourcePages 那段） */
const RETIRED_SOURCE_PAGES = ['卡池一览/常驻中坚寻访&中坚甄选'];

const API = 'https://prts.wiki/api.php';

// ---------------------------------------------------------------- 通用请求

const HEADERS = {
  'User-Agent':
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
  Accept: 'application/json, text/plain, */*',
  'Accept-Language': 'zh-CN,zh;q=0.9',
  Referer: 'https://prts.wiki/',
  Origin: 'https://prts.wiki',
};

/* 限定寻访细分为三类（用户要求）：
   庆典 limcel / 春节 limspr / 夏季 limsum
   依据是 wiki 链接文案里的【限定寻访·庆典】这类标记（rowText 里拿得到），
   统计结果：庆典 13 / 春节 8 / 夏季 6。
   万一以后 wiki 改版没了标记，就按起始月份兜底（5、11 月 = 庆典，1-2 月 = 春节，8 月 = 夏季）。 */
const LIM_SUBTYPE = { 庆典: 'limcel', 春节: 'limspr', 夏季: 'limsum' };

function limitedSubtype(rowText, startDate) {
  const m = String(rowText).match(/限定寻访[·・](庆典|春节|夏季)/);
  if (m) return LIM_SUBTYPE[m[1]];
  const mm = Number(String(startDate).slice(5, 7));
  if (mm === 1 || mm === 2) return 'limspr';
  if (mm === 8) return 'limsum';
  return 'limcel';
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* 「地址连不上」类错误 —— 只有这类换 DNS 重新解析才有意义（见 lib/prts-net.mjs 文件头）。
   ⚠️ 别把普通 socket 错误 / HTTP 状态码塞进来：那类东西重试同一个地址就能过去。 */
const CONNECT_ERRORS = new Set([
  'UND_ERR_CONNECT_TIMEOUT', 'ETIMEDOUT', 'ECONNREFUSED', 'ENETUNREACH', 'EHOSTUNREACH',
]);

const PRTS_HOST = new URL(API).hostname;

/* 当前钉住的 IP —— 抓取脚本会并发发几个请求，它们同时失败时都会走到兜底，
   这里收一下：IP 没变就只当成「继续用」，不再重复换 dispatcher、也不再刷日志。 */
let pinnedIp = '';

async function requestJson(params, { tries = 5, method = 'GET' } = {}) {
  let lastErr;
  /* 已经连不上的地址（跨重试累积）—— 兜底换 IP 时排除掉，否则备选清单里还会挑回它 */
  const bad = new Set();
  for (let i = 0; i < tries; i++) {
    try {
      let res;
      if (method === 'POST') {
        res = await fetch(API, {
          method: 'POST',
          headers: { ...HEADERS, 'Content-Type': 'application/x-www-form-urlencoded' },
          body: new URLSearchParams(params),
        });
      } else {
        res = await fetch(`${API}?${new URLSearchParams(params)}`, { headers: HEADERS });
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      if (json.error) throw new Error(`API error: ${json.error.info || JSON.stringify(json.error)}`);
      return json;
    } catch (e) {
      lastErr = e;
      /* ⚠️ undici 抛的 "fetch failed" 本身毫无信息量，真正的原因在 e.cause
         （ECONNRESET / ENOTFOUND / TLS 握手失败 / Cloudflare 拦截 …）。
         在 CI 里排查网络问题时这一行是关键，别删。 */
      const c = e && e.cause;
      const detail = c ? `${c.code || c.name || ''} ${c.message || ''}`.trim() : '';
      console.error(`  · 第 ${i + 1}/${tries} 次请求失败: ${e.message}${detail ? ' ← ' + detail : ''}`);

      /* 连不上（典型：DNS 把域名解析到本地不可达的那批 CDN 节点）——
         这种失败**等再久也没用**，必须换地址重试。2026-11-06 实证见 lib/prts-net.mjs。 */
      if (CONNECT_ERRORS.has(c && c.code)) {
        for (const ip of attemptedAddresses(e)) bad.add(ip);
        if (!PROXY && i < tries - 1) {
          const pick = await usableIp(PRTS_HOST, { exclude: [...bad] });
          if (pick) {
            if (pick.ip !== pinnedIp) {
              pinTo(PRTS_HOST, pick.ip);
              pinnedIp = pick.ip;
              console.error(`  · 解析到的地址都连不上，改钉 ${pick.ip}（来自 ${pick.source}）重试`);
            }
            bad.add(pick.ip);
            continue; /* ⚠️ 不 sleep：这一轮已经耗在建连超时上了 */
          }
          console.error('  · 备用解析也没找到能连上的地址，退回系统解析重试');
          unpin(); /* 上一轮钉的地址已经进了 bad，别再钉着它 */
          pinnedIp = '';
        }
      }
      await sleep(1200 * (i + 1));
    }
  }
  const c = lastErr && lastErr.cause;
  const tail = c ? `${c.code || c.name || ''} ${c.message || ''}`.trim() : '';
  throw new Error(`请求失败 (${method} ${JSON.stringify(params).slice(0, 160)}): `
    + `${lastErr && lastErr.message}${tail ? ' ← ' + tail : ''}`);
}

/** Cargo 查询（自动分页） */
async function cargoQuery({ tables, fields, join_on, where }) {
  const rows = [];
  const limit = 500;
  for (let offset = 0; ; offset += limit) {
    const params = { action: 'cargoquery', tables, fields, format: 'json', limit, offset };
    if (join_on) params.join_on = join_on;
    if (where) params.where = where;
    const json = await requestJson(params);
    const page = (json.cargoquery || []).map((r) => r.title);
    rows.push(...page);
    if (page.length < limit) break;
    if (offset > 10000) break; // 安全阀
  }
  return rows;
}

/** 取页面 wikitext */
async function fetchWikitext(titles) {
  const json = await requestJson({
    action: 'query',
    prop: 'revisions',
    titles: Array.isArray(titles) ? titles.join('|') : titles,
    rvprop: 'content',
    rvslots: 'main',
    format: 'json',
    formatversion: 2,
  });
  const out = {};
  for (const p of json.query.pages) {
    if (p.revisions) out[p.title] = p.revisions[0].slots.main.content;
    else console.warn(`  ! 页面不存在: ${p.title}`);
  }
  return out;
}

// ---------------------------------------------------------------- 工具函数

const BEIJING_OFFSET_MS = 8 * 60 * 60 * 1000;

/** 北京时间下的今天 YYYY-MM-DD */
function todayBeijing() {
  const t = new Date(Date.now() + BEIJING_OFFSET_MS);
  return t.toISOString().slice(0, 10);
}

/** 只取 YYYY-MM-DD（PRTS 偶有不补零的 `2022-12-1`，一并规范） */
function toDate(str) {
  const m = /(\d{4})-(\d{1,2})-(\d{1,2})/.exec(str || '');
  return m ? `${pad4(m[1])}-${m[2].padStart(2, '0')}-${m[3].padStart(2, '0')}` : null;
}

/**
 * 从时间区间文本里取出 [start, end]。
 *
 * ⚠️ PRTS 的日期**不补零**：写过 `2022-12-1 16:00~2022-12-15 03:59`
 * （「雪融之诺 复刻」）。旧实现死认 `\d{2}`，月/日是个位数时整段**匹配不上**，
 * 结果只捞到结束日 → startDate === endDate（该期整体后移 14 天，同日池序号匹配窗口
 * 从 ±2 天被撑到 ±15 天）。这里放宽到 1~2 位再补零。
 */
function parseTimeRange(text) {
  const dates = [...String(text).matchAll(/(\d{4})-(\d{1,2})-(\d{1,2})/g)].map(
    (m) => `${pad4(m[1])}-${m[2].padStart(2, '0')}-${m[3].padStart(2, '0')}`,
  );
  if (dates.length === 0) return [null, null];
  return [dates[0], dates[1] || dates[0]];
}

/** 汉字 -> 拼音首字母，过滤掉非汉字字符 */
function pinyinInitials(str) {
  const han = String(str).replace(/[^\u4e00-\u9fa5]/g, '');
  if (!han) return '';
  return pinyin(han, { pattern: 'first', toneType: 'none', type: 'array' }).join('').toLowerCase();
}

const pad4 = (n) => String(n).padStart(4, '0');

// ---------------------------------------------------------------- wikitext 解析

/** 把一个 wikitext 表格拆成「行」（忽略嵌套表格里的 |-） */
function parseTableRows(content) {
  const lines = content.split('\n');
  const rows = [];
  let depth = 0;
  let base = null;
  let cur = null;
  for (const line of lines) {
    const t = line.trim();
    if (t.startsWith('{|')) {
      depth += 1;
      if (base === null) base = depth;
      if (cur) cur.push(line);
      continue;
    }
    if (t.startsWith('|}')) {
      depth -= 1;
      if (cur) cur.push(line);
      continue;
    }
    if (base !== null && depth === base && t.startsWith('|-')) {
      if (cur) rows.push(cur);
      cur = [];
      continue;
    }
    if (cur) cur.push(line);
  }
  if (cur) rows.push(cur);
  return rows.filter((r) => r.length > 0);
}

/** 把一行的原始文本拆成单元格 */
function parseCells(rowLines) {
  const cells = [];
  let depth = 0;
  for (const line of rowLines) {
    const t = line.trim();
    if (t.startsWith('{|')) {
      depth += 1;
      if (cells.length) cells[cells.length - 1].push(line);
      continue;
    }
    if (t.startsWith('|}')) {
      depth -= 1;
      if (cells.length) cells[cells.length - 1].push(line);
      continue;
    }
    if (depth === 0 && t.startsWith('|') && !t.startsWith('|-')) {
      let body = t.slice(1);
      const p = body.indexOf('|');
      if (p !== -1 && body.slice(0, p).includes('=')) body = body.slice(p + 1);
      cells.push([body]);
      continue;
    }
    if (cells.length) cells[cells.length - 1].push(line);
  }
  return cells.map((c) => c.join('\n'));
}

const AVATAR_RE = /\{\{\s*干员头像\s*\|([^}]*)\}\}/g;

/** 从一个单元格里抽取 {{干员头像|名字|参数}} */
function extractAvatars(cellText) {
  const result = [];
  for (const m of String(cellText).matchAll(AVATAR_RE)) {
    const parts = m[1].split('|').map((s) => s.trim());
    const name = parts.shift();
    if (!name) continue;
    const args = {};
    for (const p of parts) {
      if (!p) continue;
      const eq = p.indexOf('=');
      if (eq === -1) args[p] = true;
      else args[p.slice(0, eq).trim()] = p.slice(eq + 1).trim();
    }
    result.push({ name, args });
  }
  return result;
}

const isShopArg = (args) => Boolean(args.shop || args.shop2);

/** 取单元格里最后一个 [[链接]] 的显示名 */
function lastLinkText(cellText) {
  const links = [...String(cellText).matchAll(/\[\[([^\[\]]+)\]\]/g)].map((m) => m[1]);
  if (!links.length) return null;
  const last = links[links.length - 1];
  const idx = last.indexOf('|');
  return (idx === -1 ? last : last.slice(idx + 1)).trim();
}

/** 把 wikitext 标题归一化：去掉命名空间前缀与图片扩展名 */
function baseTitle(t) {
  const s = String(t).trim();
  const cut = Math.max(s.lastIndexOf('/'), s.lastIndexOf(':'));
  const base = cut === -1 ? s : s.slice(cut + 1);
  return base.replace(/\.(jpg|jpeg|png|gif|webp)$/i, '');
}

/**
 * 从卡池单元格里提取「真实序号」。
 * 依次尝试：链接目标 / 显示文本 / link= 参数 / 文件名的末尾数字。
 * 例：[[文件:一周年联合行动.jpg|…|link=寻访模拟/联合行动02]] → 02
 */
function serialFromCell(cellText) {
  const titles = [];
  for (const m of String(cellText).matchAll(/\[\[([^\[\]]+)\]\]/g)) {
    const raw = m[1];
    const idx = raw.indexOf('|');
    titles.push(idx === -1 ? raw : raw.slice(0, idx));
    if (idx !== -1) titles.push(raw.slice(idx + 1));
  }
  for (const m of String(cellText).matchAll(/link=([^|\]\n]+)/g)) titles.push(m[1]);
  for (const t of titles) {
    const digits = /(\d+)$/.exec(baseTitle(t));
    if (digits) return digits[1];
  }
  return null;
}

/** 从甄选/跨年这类嵌套表格里拆出 6★ 与 5★ 候选列表 */
function parseSelectionCell(rowText) {
  const idx6 = rowText.indexOf('可甄选6★干员');
  const idx5 = rowText.indexOf('可甄选5★干员');
  if (idx6 === -1 || idx5 === -1) return { six: [], five: [] };
  return {
    six: extractAvatars(rowText.slice(idx6, idx5)),
    five: extractAvatars(rowText.slice(idx5)),
  };
}

// ---------------------------------------------------------------- 数据抓取

/** 干员：char_obtain 关联 chara。
 *  星级只查到 4★（rarity 0 起：3=4★、4=5★、5=6★）—— 同一份 rows 既出干员表
 *  （obtainMethod 命中三类寻访 + 5/6★），也当卡池解析的星级表用（剔 4★ / opMeta 兜底），
 *  不再单独查全稀有度的 chara 表。
 *  ⚠️ obtainMethod 条件覆盖到 4★ 才安全：2026-10-03 实测，出现在卡池单元格里的
 *     53 条 4★ 记录 obtainMethod 全是「公开招募 标准寻访 中坚寻访」，LIKE 均命中。
 *     万一将来有不匹配的 4★ 进了单元格，它查不到星级、会按列位置 fallback 成 5/6★
 *     留下，并触发「出现未知干员」警告 —— 看到这条警告就回来放宽这里的 where。 */
async function fetchOperators() {
  console.log('· 抓取干员列表 ...');
  const rows = await cargoQuery({
    tables: 'char_obtain=CO,chara=C',
    fields:
      'CO._pageName=page,CO.cnOnlineTime=cnOnlineTime,CO.obtainMethod=obtainMethod,C.charId=charId,C.rarity=rarity',
    join_on: 'CO._pageName=C._pageName',
    where: "C.rarity IN (3,4,5) AND (CO.obtainMethod LIKE '%标准寻访%' "
      + "OR CO.obtainMethod LIKE '%限定寻访%' OR CO.obtainMethod LIKE '%中坚寻访%')",
  });

  return { rows };
}

/** 国服：离开标准池的日期（第 5 节「移出时间」）与进入中坚池的日期（第 11 节「收录时间」） */
async function fetchClassicDates() {
  console.log('· 抓取寻访规则（中坚移出 / 收录批次）...');
  const params = {
    action: 'parse',
    page: '寻访规则',
    prop: 'wikitext',
    format: 'json',
    formatversion: 2,
  };
  const [s5, s11] = await Promise.all([
    requestJson({ ...params, section: 5 }),
    requestJson({ ...params, section: 11 }),
  ]);

  /* 两节的表格结构相同：每个批次一个 `{|` 块，含「移出时间：YYYY-MM-DD」或「收录时间：YYYY-MM-DD」，
     后面跟 ★5/★6 名单（`!★★★★★★` 换行后 `|名字 / 名字`）。 */
  const parse = (wikitext, label) => {
    const map = new Map();
    const dateRe = new RegExp(`${label}：?\\s*([\\d-]+)`);
    for (const block of wikitext.split(/\{\|/).filter((b) => b.includes(label))) {
      const date = toDate(dateRe.exec(block)?.[1] || '');
      if (!date) continue;
      for (const m of block.matchAll(/[\u2605]{5,6}\s*\n\|([^\n]+)/g)) {
        for (const name of m[1].split('/').map((s) => s.trim())) {
          if (name) map.set(name, date);
        }
      }
    }
    return map;
  };
  const excludeMap = parse(s5.parse.wikitext, '移出时间');
  const enterMap = parse(s11.parse.wikitext, '收录时间');
  console.log(`  → 移出 ${excludeMap.size} 位 / 收录 ${enterMap.size} 位`);
  return { excludeMap, enterMap };
}

/** 卡池页：index -> 各年度子页 */
async function fetchBannerPages() {
  console.log('· 抓取卡池页面 ...');
  const out = {};

  /* ⚠️ 只抓「常驻标准寻访」这个索引页 —— 「常驻中坚寻访&中坚甄选」**2026-10-06 起不再抓**
     （中坚已改由官方解包提供，理由见下面 classic / clafes 那段注释）。 */
  const indexPages = ['卡池一览/常驻标准寻访'];
  const index = await fetchWikitext(indexPages);
  const subPages = [];
  for (const [title, content] of Object.entries(index)) {
    const names = [...content.matchAll(/pageName=([^|}\n]*)/g)]
      .map((m) => m[1].trim())
      .filter(Boolean);
    out[title] = { isIndex: true, subPages: names };
    subPages.push(...names);
  }

  // 年度子页分两批抓取，避免单次请求过长
  for (let i = 0; i < subPages.length; i += 4) {
    Object.assign(out, await fetchWikitext(subPages.slice(i, i + 4)));
    await sleep(250);
  }

  Object.assign(out, await fetchWikitext('卡池一览/限时寻访'));
  return out;
}

// ---------------------------------------------------------------- 组装卡池

/** 带真实序号的固定系列卡池，展示名用「系列名 + 序号（不补零）」 */
const SEQ_PREFIX = {
  joint: '联合行动',
  stdfes: '定向甄选',
  mainfes: '前路回响',
};

/**
 * ⚠️ 以前这里有个 `CATEGORIES`（type → 大类）并输出成 `banner-categories.json`。
 * 现已删除：该映射与服务器无关、也不随数据更新，没必要当数据文件分发，
 * 已并入站点侧的 `akGachaData/src/lib/constants.js` 的 `BANNER_CATEGORIES`。
 * **别再把它加回来** —— 否则跟站点常量会两处维护、容易走样。
 */

/**
 * 本站**明确不收录**的卡池类型关键词（用户 2026-10-30 定）。
 *
 * 背景：【**卫戍寻访**】（2026-11-08 开的「感谢庆典」定向寻访，10 个固定六星）是
 * **本站 11 种类型之外**的新形态，用户明确「不收录」。它可能被误收的两条路径：
 *   ① PRTS 放进「卡池一览/限时寻访 → 非标准寻访」小节 —— 那一节的判据是
 *      「名字必须含『限定寻访』」，本身就能挡住（除非 PRTS 用了怪写法）；
 *   ② PRTS 放进**标准寻访**小节 —— 那里没这个判据，只能靠下面的关键词挡。
 *
 * ⚠️ **只有「明确知道不要的」才进这个名单** —— 用户 2026-10-30 特意强调：
 *    **不认识的**不该挡（编辑手误给现有池增删了干员、或将来出真·新系列，都要照收 + 打 warning，
 *    这样能在站点上一眼看见、回去纠正）。所以名单是**黑名单**，「未识别」分支是**照收**。
 * ⚠️ 匹配对象是**整行 wikitext**（`rowText`），不是解析出来的名字 ——
 *    这样即使 PRTS 把关键词藏在链接目标里（`[[卫戍寻访|某标题]]`）也挡得住。
 * ⚠️ 加了以后跑一次 `build:data`，日志会打印「· 按规则跳过：<日期> <名字> —— 本站不收录（<关键词>）」。
 */
const SKIP_BANNER_KEYWORDS = ['卫戍寻访'];

/** 该行是否属于「本站不收录」的卡池类型 —— 命中则返回关键词，否则 null */
export function bannerSkipReason(rowText) {
  const text = String(rowText || '');
  return SKIP_BANNER_KEYWORDS.find((k) => text.includes(k)) || null;
}

/**
 * 这几类 warning **必须人工核对**，在 GitHub Actions 上会被额外挂成注解（run 页面顶部黄条）——
 * 否则它们只躺在几千行日志中间，等于没提醒。2026-10-30 加。
 * ⚠️ 「类型未识别」之所以重要：编辑手误（给某个池多写/少写一个干员）就会命中它，
 *    而那种池现在是**照收**的（用户要求：不许静默跳过），所以必须让它显眼。
 */
const MUST_SEE_WARNINGS = ['类型未识别', 'ID 重复', '缺少名称'];

/** 该条 warning 是否要挂成 GitHub Actions 注解 */
export function isMustSeeWarning(w) {
  return MUST_SEE_WARNINGS.some((k) => String(w).includes(k));
}

/** GitHub Actions 的注解行（换行会被截断，先压成一行） */
export function ghaWarningLine(w) {
  return `::warning::${String(w).replace(/\r?\n/g, ' ')}`;
}

/** 由各卡池页面构建卡池列表
 *  @param opMeta (name) => { stars, scReleaseDate } —— 用于判断「首次 UP」（实装日期 == 卡池开始日期）
 *  @returns {{ list, warnings, skipped }} `skipped` = **按名单主动不收录**的卡池（只有这一种；
 *           未识别的类型是**照收**的，走 warnings） */
export function buildBanners(pages, opMeta) {
  const banners = [];
  const warnings = [];
  /** 按名单主动跳过的卡池：`{ startDate, name, reason }` —— 打日志用，不进 warnings（不是错误） */
  const skipped = [];

  const metaOf = (n) => (opMeta ? opMeta(n) : { stars: 0, scReleaseDate: null });

  /** 5★ 恰好两位、且都在本卡池首次 UP（即实装日期 == 卡池开始日期）→「双五寻访」 */
  const isDoubleNewFive = (rawOps, startDate) => {
    const fives = rawOps.filter((a) => metaOf(a.name).stars === 5);
    return fives.length === 2 && fives.every((a) => metaOf(a.name).scReleaseDate === startDate);
  };

  const pickOps = (cells, sixIdx, fiveIdx) => {
    const six = extractAvatars(cells[sixIdx] || '');
    const five = extractAvatars(cells[fiveIdx] || '');
    return [...six, ...five].map((a) => ({ ...a, col: six.includes(a) ? 6 : 5 }));
  };

  // ---- 常驻标准寻访 -> double
  const stdIndex = pages['卡池一览/常驻标准寻访'];
  for (const sub of stdIndex.subPages) {
    const content = pages[sub];
    if (!content) continue;
    for (const row of parseTableRows(content)) {
      const cells = parseCells(row);
      if (cells.length < 5) continue;
      const serial = cells[0].replace(/\s+/g, '');
      if (!/^\d+$/.test(serial)) continue;
      const [startDate, endDate] = parseTimeRange(cells[2]);
      if (!startDate) continue;
      banners.push({
        id: `${startDate.replace(/-/g, '')}_double_${pad4(serial)}`,
        name: `常驻标准寻访${Number(serial)}`,
        type: 'double',
        startDate,
        endDate,
        rawOps: pickOps(cells, 3, 4),
      });
    }
  }

  /* ---- 常驻中坚寻访 & 中坚甄选：**2026-10-06 起不再从 PRTS 抓** ----
     改由**官方解包数据**提供 → `scripts/fetch-gamedata.mjs` 产出 `data/banners_cla_<server>.json`，
     站点侧（`loadData.js`）合并。原因见 `akGachaDocs/resource/官方解包数据（ArknightsGamedata）预研.md`：
     wiki 的中坚数据会**漏写**（中坚甄选少一个六星）也会**记错进店位**，而官方解包有完整的
     干员名单 + 明确的进店位（`main6RarityCharId` / `rare5CharList[0]`），且三服都有。
     ⚠️ 连带两处也改了：上面 `indexPages` 里已移除那个索引页（所以本函数不再抓它的子页）；
     `CN_SOURCE_PAGES` 里也去掉了它。
     ⚠️ 但「寻访规则」页**仍要抓** —— `scClassicDate`（干员转入中坚的批次，2026-10-12 前叫
     `classicDate`）来自那里，见 `fetchClassicDates()`。 */

  // ---- 限时寻访 -> limited / joint / stdfes / mainfes / single / five
  const limitedContent = pages['卡池一览/限时寻访'];
  if (!limitedContent) throw new Error('缺少 卡池一览/限时寻访 页面');

  const sections = splitSections(limitedContent);
  for (const [sectionName, content] of sections) {
    const isNonStandard = sectionName.includes('非标准寻访');
    for (const row of parseTableRows(content)) {
      const cells = parseCells(row);
      if (cells.length < 3) continue;
      const linkCell = cells[0];
      const [startDate, endDate] = parseTimeRange(cells[1]);
      if (!startDate) continue;
      const name = lastLinkText(linkCell);
      if (!name) {
        warnings.push(`限时寻访缺少名称: ${linkCell.slice(0, 60)}`);
        continue;
      }
      const rowText = row.join('\n');
      const isSelection = rowText.includes('可甄选6★干员');
      const datePart = startDate.replace(/-/g, '');

      /* ① 本站不收录的类型（卫戍寻访 等）—— 不看它在哪个小节，直接跳过。
         这里挡在 isNonStandard 之前，所以「PRTS 换个位置/换个写法」也漏不进来。 */
      const skipHit = bannerSkipReason(rowText) || bannerSkipReason(name);
      if (skipHit) {
        skipped.push({ startDate, name, reason: `本站不收录（${skipHit}）` });
        continue;
      }

      if (isNonStandard) {
        // 限定寻访以外（联动 / 跨年欢庆）一律排除
        if (!name.includes('限定寻访')) continue;
        const bannerName = name.replace(/【[^】]*】/g, '').trim() || name;
        const initials = pinyinInitials(bannerName);
        /* 类型段与 type 保持一致（limcel / limspr / limsum）——
           2026-10-01 之前这里一律写 `limited`，与细分后的 type 不一致，容易误判。 */
        const type = limitedSubtype(rowText, startDate);
        banners.push({
          id: `${datePart}_${type}_${initials}`,
          name: bannerName,
          type,
          startDate,
          endDate,
          rawOps: pickOps(cells, 2, 3),
        });
      } else {
        const sel = isSelection ? parseSelectionCell(rowText) : null;
        const rawOps = isSelection
          ? [
              ...sel.six.map((a) => ({ ...a, col: 6 })),
              ...sel.five.map((a) => ({ ...a, col: 5 })),
            ]
          : pickOps(cells, 2, 3);
        const sixCount = rawOps.filter((a) => a.col === 6).length;

        // 带序号的固定系列：序号取卡池页面名里的「真实序号」（不补零用于展示，补零用于 ID）
        const seqType = name.includes('联合行动')
          ? 'joint'
          : name.includes('定向甄选')
            ? 'stdfes'
            : name.includes('前路回响')
              ? 'mainfes'
              : null;

        let type;
        let serial = null;
        /** 走到「未识别的多六星池」分支时置 true —— 决定 id / 展示名用**拼音**而不是系列序号 */
        let unrecognized = false;
        if (seqType) {
          type = seqType;
          const fromCell = serialFromCell(linkCell);
          const fromName = /(\d+)/.exec(name)?.[1] ?? null;
          serial = Number(fromCell ?? fromName ?? 0);
        } else if (isDoubleNewFive(rawOps, startDate)) {
          // 双五寻访：两位 5★ 均为本池首次 UP
          type = 'five';
        } else if (sixCount === 1) {
          // 单六寻访：仅 1 个六星 UP
          type = 'single';
        } else if (sixCount === 0) {
          type = 'five';
        } else {
          /* 未识别的多六星池 → **照收**（`joint`）+ 打 warning（2026-10-30 定：**不静默跳过**）。
             ⚠️ 这个分支最常被「编辑手误」命中，例如给某个单六池多写了一个六星（1 → 2 个六星）。
                用户明确要求：**这种情况不该挡** —— 收进来能在站点上一眼看见那条对不上任何
                「联合行动」的卡池，才方便回去纠正；静默跳过只会让数据「看起来干净」而问题潜伏。
                所以判据是「**已知不要的**才挡（见上面的 `SKIP_BANNER_KEYWORDS`），
                **不认识的**一律收下并报警」。
             ⚠️ 但不再叫「联合行动0」、也不再占 `joint` 的序号 —— `serial` 保持 null，
                下面的 `isSeq` 为 false，于是 id 用**名字拼音**、展示名用**原始卡池名**。
                这样既不会让「联合行动1..23」的序号出现空洞/0000，
                也保留了真实池名，便于对照 PRTS 原文。
             ⚠️ 真·新系列（如 2026-11-08 的【卫戍寻访】）如果将来要收，往上面 `seqType`
                那个三元链里加一行关键词即可；不想收就往 `SKIP_BANNER_KEYWORDS` 加词。 */
          warnings.push(`限时寻访标准池类型未识别（${sixCount} 个六星，暂按 joint 收、请人工核对）: ${name} ${startDate}`);
          type = 'joint';
          unrecognized = true;
        }

        const isSeq = !unrecognized && (type === 'joint' || type === 'stdfes' || type === 'mainfes');
        const suffix = isSeq ? pad4(serial) : pinyinInitials(name);
        banners.push({
          id: `${datePart}_${type}_${suffix}`,
          name: isSeq ? `${SEQ_PREFIX[type]}${serial}` : name,
          type,
          startDate,
          endDate,
          rawOps,
        });
      }
    }
  }

  // 去重 & 排序
  const seen = new Map();
  for (const b of banners) {
    if (seen.has(b.id)) {
      warnings.push(`卡池 ID 重复（已跳过）: ${b.id} / ${b.name} / ${b.startDate}`);
      continue;
    }
    seen.set(b.id, b);
  }
  const list = [...seen.values()].sort((a, b) =>
    a.startDate === b.startDate ? a.id.localeCompare(b.id) : a.startDate.localeCompare(b.startDate),
  );
  return { list, warnings, skipped };
}

/** 按 ==标题== 切分页面内容 */
function splitSections(content) {
  const lines = content.split('\n');
  const sections = [];
  let title = '__lead__';
  let buf = [];
  for (const line of lines) {
    const m = /^==\s*([^=]+?)\s*==\s*$/.exec(line.trim());
    if (m) {
      sections.push([title, buf.join('\n')]);
      title = m[1];
      buf = [];
      continue;
    }
    buf.push(line);
  }
  sections.push([title, buf.join('\n')]);
  return sections;
}

// ---------------------------------------------------------------- 主流程

async function main() {
  const [operatorData, classic, pages] = await Promise.all([
    fetchOperators(),
    fetchClassicDates(),
    fetchBannerPages(),
  ]);

  /* ---- 读旧文件：本脚本**不负责**国际服 / 繁中服字段 ----
     国际服数据由 `fetch-data-en.mjs` 产出（enReleaseDate / enClassicDate 以及 banners_en.json），
     繁中服由 `fetch-data-tc.mjs` 产出（tcReleaseDate / tcClassicDate / banners_tc.json）。
     本脚本只重建国服部分，所以要把这些**原样保留**，否则跑一次 build:data 就会把其它服抹掉。
     ⚠️ 例外：`enName` / `jpName` / `tcName` 现在**由本脚本**写（解包表 + wiki.gg / scName 兜底，
        见 main 里那段），不再依赖 en / tc 脚本 —— 所以上面初始化时仍先取 prev 值只是为了
        「表读不到时兜底」。`tcName` 2026-12-17 加，**不归** `fetch-data-tc.mjs` 管
        （那个脚本只写 tcReleaseDate / tcClassicDate）。
     同理 metadata 里非默认服务器的 available / bannerCount 也由 en 脚本负责。 */
  const readPrev = async (name) => {
    try { return JSON.parse(await fs.readFile(path.join(OUT_DIR, name), 'utf8')); } catch { return null; }
  };
  const prevOperators = (await readPrev('operators.json')) || {};
  const prevMeta = (await readPrev('metadata.json')) || { servers: [] };

  // 姓名 -> 星级（4-6★）：供卡池解析剔 4★ / opMeta 兜底。
  // 与干员列表同源（rows，注意中文名字段是 page 不是 name），
  // 1-3★ 不查 —— 它们永远不会出现在卡池单元格里。
  const rarityByName = new Map();
  const obtainByName = new Map();
  for (const c of operatorData.rows) {
    const stars = Number(c.rarity || 0) + 1;
    if (!rarityByName.has(c.page)) rarityByName.set(c.page, stars);
    if (!obtainByName.has(c.page)) obtainByName.set(c.page, c.obtainMethod || '');
  }
  console.log(`· 干员星级表（4-6★）${rarityByName.size} 条`);

  // 干员表：obtainMethod 命中三类寻访且星级 >= 5
  const operators = {};
  const obtainByChar = new Map();
  for (const row of operatorData.rows) {
    if (!row.charId) continue;
    if (!obtainByChar.has(row.charId)) obtainByChar.set(row.charId, row);
  }
  let skippedNoRarity = 0;
  for (const [charId, row] of obtainByChar) {
    const obtainMethod = row.obtainMethod || '';
    if (!/标准寻访|中坚寻访|限定寻访/.test(obtainMethod)) continue;
    const stars = Number(row.rarity || 0) + 1;
    if (stars < 5) continue;
    const scReleaseDate = toDate(row.cnOnlineTime);
    if (!scReleaseDate) {
      skippedNoRarity += 1;
      continue;
    }
    const prev = prevOperators[charId] || {};
    operators[charId] = {
      scName: row.page,                       // 国服中文名（2026-10-12 由 `name` 改名）
      enName: prev.enName ?? null,            // 国际服英文名（下面用解包 en 表覆盖）
      jpName: prev.jpName ?? null,            // 日服日文名（下面用解包 jp 表覆盖）
      tcName: prev.tcName ?? null,            // 繁中服繁中名（下面用解包 tw 表覆盖）
      charId,
      rarity: stars,
      scReleaseDate,                          // 国服实装日
      enReleaseDate: prev.enReleaseDate ?? null,  // 国际服实装日（由 fetch-data-en.mjs 填）
      tcReleaseDate: prev.tcReleaseDate ?? null,  // 繁中服实装日（由 fetch-data-tc.mjs 填）
      obtainMethod,
      isLimited: /限定寻访/.test(obtainMethod),
      scExcludeDate: classic.excludeMap.get(row.page) || null,  // 国服离开标准/限定寻访的日期（2026-12-20 新增）
      scClassicDate: classic.enterMap.get(row.page) || null,    // 国服进入中坚寻访的日期（2026-12-20 口径变更，此前存的是移出日）
      enExcludeDate: prev.enExcludeDate ?? null,  // 国际服离开标准/限定寻访的日期（由 fetch-data-en.mjs 填）
      enClassicDate: prev.enClassicDate ?? null,  // 国际服进入中坚寻访的日期（同上）
      tcExcludeDate: prev.tcExcludeDate ?? null,  // 繁中服离开标准/限定寻访的日期（由 fetch-data-tc.mjs 填）
      tcClassicDate: prev.tcClassicDate ?? null,  // 繁中服进入中坚寻访的日期（同上）
      alter: [],                                  // 该干员的**异格** charId 数组（下面统一填）
      /* 阵营（官方解包 `character_table.json`）—— **`power` 数组**（2026-11-18 重构，
         取代原来的 `group` / `subGroup` 两个字段）：
         `[{ nationId, groupId }, …]`，`mainPower` 在前、`subPower` 依次；
         解包的 `teamId` 有值时**并入 `groupId`**（两者互斥，实测 0 例同时有）。
         都是**原始内部 id**（`lungmen` / `penguin` …），不是本地化名。取值**三服一致** → 只读 cn。
         口径见 `lib/gamedata.mjs` 的 `buildPower()`；下面统一填，拿不到表时沿用旧值。 */
      power: prev.power ?? [],
      /* 职业（官方解包 `character_table.json` 的 `profession`，2026-11-01 加）——
         存**中文**（`先锋` / `近卫` / …），取值三服一致 → 只读 cn。
         认不出的原始代号原样保留（见 lib/gamedata.mjs 的 professionLabel）。 */
      profession: prev.profession ?? null,
      /* 实装活动剧情线（国服口径，**纯解包推导**）—— 见 `lib/op-activity.mjs`。
         ⚠️ **只在带 `--with-activities` 时才算**，其余轮次从旧文件回填（下面统一处理）。 */
      actLine: prev.actLine ?? null,
    };
  }
  console.log(
    `· 干员 ${Object.keys(operators).length} 位（跳过无日期 ${skippedNoRarity}）`,
  );

  /* ---- 异格（alter）----
     来自官方解包的 `char_meta_table.json` → `spCharGroups`（`{ 本体: [本体, 异格…] }`）。
     口径见 `lib/gamedata.mjs` 的 `buildAlterMap`：**组内「在册」的成员两两互填**
     （本体填异格、异格也填本体；「陈」那种三人组就是各填另外两个），
     **不在册的成员一律不出现** → 只有在册成员 ≥ 2 的组才有非空 `alter`。
     ⚠️ 官方表**拿不到时沿用旧文件里的 alter**（本地没配 GAMEDATA_BASE 或网络不通），
       绝不因此让整个脚本失败 —— 异格关系变化很慢，晚一轮没有影响。 */
  const opIds = new Set(Object.keys(operators));
  let alterMap = new Map();
  let alterOk = false;
  try {
    alterMap = buildAlterMap(await loadSpCharGroups('cn', { local: GAMEDATA_LOCAL }), opIds);
    alterOk = true;
  } catch (err) {
    console.warn(`⚠ 异格关系取不到（${err.message}）—— 沿用旧 operators.json 里的 alter`);
  }
  let alterN = 0;
  for (const [charId, op] of Object.entries(operators)) {
    const fromMeta = alterMap.get(charId);
    if (fromMeta) {
      op.alter = fromMeta;
      alterN += fromMeta.length;
    } else {
      op.alter = alterOk ? [] : (prevOperators[charId]?.alter ?? []);
    }
  }
  console.log(`· 异格：${alterMap.size} 位干员有非空 alter（共 ${alterN} 个 charId）`
    + (alterOk ? '' : '（沿用旧值）'));

  /* ---- 阵营（`power` 数组）+ 国服 appellation（一次读 cn 表拿全）----
     来自官方解包 `character_table.json` 的 `mainPower` / `subPower`（口径见 `buildPower()`）。
     ⚠️ 与上面 alter 同一个策略：**拿不到表就沿用旧值**，绝不让脚本失败。
     ⚠️ 这份 cn 表 **21MB**，是本脚本目前读的**最大**一张表（比 char_meta 大一个量级）——
        它是**无条件**读的（不像 `actLine` / `rerunKind` 那样挂在 `--with-activities` 下），
        因为阵营是**干员身份属性**、跟活动无关，且新干员可能在**周四**就入库。
     ⚠️ 每项的 `groupId` 取 `groupId || teamId` —— 实测两者**互斥**（0 例同时有值），**不要拼起来**。
     ⭐ 2026-10-12 起同一次读表还顺手收下 `appellation`（= 官方拉丁字母代号，如 `Exusiai`）——
        en / jp 名字的**兜底**用它（见下）。 */
  let affMap = new Map();
  let cnApp = new Map();
  try {
    for (const [id, v] of await loadCharInfo('cn', { local: GAMEDATA_LOCAL })) {
      affMap.set(id, {
        power: buildPower(v), profession: v.profession,
      });
      if (v.appellation) cnApp.set(id, v.appellation);
    }
  } catch (err) {
    console.warn(`⚠ 阵营取不到（${err.message}）—— 沿用旧 operators.json 里的 power`);
  }
  let affPower = 0;      // 有非空 power 的人数
  let affItems = 0;      // power 项总数（含 sub）
  let affMulti = 0;      // power 长度 > 1 的人数
  let affFromPrev = 0;
  let profN = 0;
  const profCount = {};
  for (const [charId, op] of Object.entries(operators)) {
    const a = affMap.get(charId);
    const pv = prevOperators[charId];
    if (a) {
      op.power = a.power;
      op.profession = professionLabel(a.profession);
    } else {
      op.power = pv?.power ?? [];
      op.profession = pv?.profession ?? null;
      if (pv && ('power' in pv)) affFromPrev += 1;
    }
    if (op.power.length) affPower += 1;
    if (op.power.length > 1) affMulti += 1;
    affItems += op.power.length;
    if (op.profession) {
      profN += 1;
      profCount[op.profession] = (profCount[op.profession] || 0) + 1;
    }
  }
  console.log(`· 阵营：${affPower} 位有 power（共 ${affItems} 项，其中 ${affMulti} 位不止一项）`
    + (affMap.size ? '' : `（表没读到，${affFromPrev} 位沿用旧值）`));
  const profDetail = Object.entries(profCount)
    .sort((x, y) => y[1] - x[1])
    .map(([k, n]) => `${k} ${n}`).join(' / ');
  console.log(`· 职业：${profN} 位有 profession`
    + (profDetail ? `（${profDetail}）` : '')
    + (affMap.size ? '' : '（表没读到，沿用旧值）'));
  /* ⚠️ 表**读到了**却有人没有 profession → charId 对不上 / 新干员还没进表。
     这种情况不会让脚本失败，但数据里会出现 null，站点那边会当成「职业未知」——
     打一条 warning 放到 CI 日志里，别让它静默。 */
  if (affMap.size && profN < Object.keys(operators).length) {
    const missing = Object.keys(operators).length - profN;
    console.warn(`⚠ 职业：${missing} 位没有 profession（cn 表读到 ${affMap.size} 条，可能 charId 对不上或新干员未入库）`);
  }

  /* ---- en / jp / tc 本地化名（en·jp 2026-10-12 加；tc 2026-12-17 加）----
     用户定：**解包（对应服）拿不到时先以 wiki.gg 为准，wiki 也没有才退到国服 `appellation`**。
       · `enName`：解包 `en/gamedata/excel/character_table.json` 的 `name`（= 国际服客户端里的英文名）
                    → **wiki.gg 干员页名** → `cn.appellation`
       · `jpName`：解包 `jp/…` 的 `name`（**日文假名**，与 en 是两套独立文本；实测 222 位里 220 位不同）
                    → **wiki.gg 的 `OperatorFiles.jpname`** → **复制 `enName`**（用户 2026-10-12 定）
        ⚠️ jpName 的**末级不是 `appellation`，而是「照抄 enName」** —— 理由是 `appellation` 只是
           官方拉丁代号、常常不是个像样的名字（`Позёмка`、`Kaltsit·Esperanta`），
           而 enName 至少是「这一位在国际服叫什么」，可读性好得多。
           ⚠️ 因为 enName 自己的末级就是 `appellation`，所以这条链实际上是
           `jp 解包 → wiki jpname → (en 解包 → wiki 页名 → appellation)`。
       · `tcName`：解包 `tw/…` 的 `name`（**繁中字形**）→ **照抄 `scName`**（用户 2026-12-17 定）
                    ⚠️ **没有 wiki.gg 中间层** —— wiki.gg 是国际服 wiki，只有页名与 `jpname`，
                    没有繁中名（别为了「对齐三层」去硬凑）。
                    ⚠️ 末级照抄 `scName` 的理由：繁中服比国服慢一两个月，新干员官方还没上架、
                    **根本不存在繁中名**（实测 2026-12-17：237 位里 12 位缺）→ 取「最接近的官方
                    中文名」即国服名（⚠️ 这 12 位因此是**简体字形**，繁中服上架后下一轮自动转正）。
     ⚠️ **解包表整表读不到（网络问题）时整列沿用旧值**，绝不写成「全员 appellation」——
        否则一次网络抖动就会把 232 个名字全改一遍。
     ⚠️ wiki.gg 只在「解包表读到了、且**确实有缺口**」时才请求 —— 省一次网络；
        请求失败就当没这一层（直接退到 appellation，即加入 wiki 之前的行为）。
     📌 实测（2026-10-12）：en / jp 解包表都缺同样的 **10 位**新干员，而 **wiki.gg 10 位全有**
        （页面上 `isUnreleased=0`，即已上架国际服）→ **enName 靠它全部补齐**。
        ⚠️ 但 wiki 的 `jpname` 在这些新干员上**多数留空**（10 位里只有 2 位有值）→ jpName 只补到 2 位，
        其余 8 位**照抄 enName**（英文名，如 `De Toledo` / `Aphrissa`）。
     ⚠️ **`jpname` 在 Cargo 的 `OperatorFiles` 表**（`Operators` 表**没有**它，别找错表）；
        它与干员页 infobox 的 `|jpname=` 是同一份数据 → 和「页名 + 星级」**同一个请求**就拿到了。
     ⚠️ 这三张解包表各 **19MB**，加上 cn 那张，本脚本每轮要读 **≈78MB**（tc 那张 2026-12-17 起）。
        换来的好处是**不依赖调度轮次**（不像 `actLine` 那样非周五就 null）。 */
  let enNames = null;
  let jpNames = null;
  let tcNames = null;
  try {
    enNames = await loadNames('en', { local: GAMEDATA_LOCAL });
  } catch (err) {
    console.warn(`⚠ en 名字表取不到（${err.message}）—— 沿用旧 operators.json 的 enName`);
  }
  try {
    jpNames = await loadNames('jp', { local: GAMEDATA_LOCAL });
  } catch (err) {
    console.warn(`⚠ jp 名字表取不到（${err.message}）—— 沿用旧 operators.json 的 jpName`);
  }
  /* 解包仓库里繁中服的目录叫 `tw`（站点侧叫 `tc`，见 lib/gamedata.mjs 的 SERVER_DIR） */
  try {
    tcNames = await loadNames('tw', { local: GAMEDATA_LOCAL });
  } catch (err) {
    console.warn(`⚠ tw 名字表取不到（${err.message}）—— 沿用旧 operators.json 的 tcName`);
  }

  /* 解包表缺哪些位 → 只有真有缺口才去 wiki.gg 补。
     ⭐ 一个 cargoquery（`Operators ⋈ OperatorFiles`）**同时**给到：
        `O._pageName`（= 国际服英文名）与 `OperatorFiles.jpname`（= 日文名）
        ⚠️ `jpname` **在 `OperatorFiles` 表**，不在 `Operators` 表 —— 别找错表。 */
  const allIds = Object.keys(operators);
  const enMiss = enNames ? allIds.filter((id) => !enNames[id]) : [];
  const jpMiss = jpNames ? allIds.filter((id) => !jpNames[id]) : [];
  let wikiNames = new Map();        // charId → { enName: 干员页名, rarity, jpName }
  if (enMiss.length || jpMiss.length) {
    try {
      wikiNames = await fetchWikiOperatorMap();
    } catch (err) {
      console.warn(`⚠ wiki.gg 干员映射取不到（${err.message}）—— 缺口直接退到 cn.appellation`);
    }
  }
  const wikiEnOf = (id) => wikiNames.get(id)?.enName || null;
  const wikiJpOf = (id) => wikiNames.get(id)?.jpName || null;

  let enFromGd = 0;
  let enFromWiki = 0;
  let jpFromGd = 0;
  let jpFromWiki = 0;
  let jpFromEnName = 0;
  let tcFromGd = 0;
  let tcFromScName = 0;
  for (const [charId, op] of Object.entries(operators)) {
    const app = cnApp.get(charId) || null;
    const wEn = wikiEnOf(charId);
    const wJp = wikiJpOf(charId);
    if (enNames) {
      op.enName = enNames[charId] || wEn || app;
      if (enNames[charId]) enFromGd += 1;
      else if (wEn) enFromWiki += 1;
    } else {
      op.enName = prevOperators[charId]?.enName ?? null;
    }
    /* ⚠️ 末级是**照抄 enName**（不是 appellation）—— 见上面注释。
       ⚠️ 顺序要紧：enName 必须在**上面**就算好（`op.enName` 此刻已定）。 */
    if (jpNames) {
      op.jpName = jpNames[charId] || wJp || op.enName || null;
      if (jpNames[charId]) jpFromGd += 1;
      else if (wJp) jpFromWiki += 1;
      else jpFromEnName += 1;
    } else {
      op.jpName = prevOperators[charId]?.jpName ?? null;
    }
    /* 繁中名：只有解包一层（wiki.gg 没有繁中名），缺口照抄 `scName` —— 见上面注释。
       ⚠️ 取 `op.scName` 而不是 `prevOperators`：本轮 PRTS 抓到的国服名才是最新的。 */
    if (tcNames) {
      op.tcName = tcNames[charId] || op.scName || null;
      if (tcNames[charId]) tcFromGd += 1;
      else tcFromScName += 1;
    } else {
      op.tcName = prevOperators[charId]?.tcName ?? null;
    }
  }
  const nOps = allIds.length;
  console.log(`· 本地化名：enName ${enFromGd} 位来自解包 + ${enFromWiki} 位来自 wiki.gg`
    + `（其余 ${nOps - enFromGd - enFromWiki} 位用 cn.appellation 兜底）`
    + `；jpName ${jpFromGd} 位来自解包 + ${jpFromWiki} 位来自 wiki.gg`
    + ` + ${jpFromEnName} 位照抄 enName`
    + `；tcName ${tcFromGd} 位来自解包 + ${tcFromScName} 位照抄 scName`);

  const opByScName = new Map(Object.values(operators).map((o) => [o.scName, o]));

  /** 供卡池解析使用：任意干员的星级 + 国服实装日（4★ 无日期，但本规则只关心 5★） */
  const opMeta = (name) => {
    const op = opByScName.get(name);
    return {
      stars: rarityByName.get(name) ?? (op ? op.rarity : 0),
      scReleaseDate: op ? op.scReleaseDate : null,
    };
  };

  // 组装卡池 + 解析 UP 干员
  const { list, warnings, skipped } = buildBanners(pages, opMeta);
  for (const s of skipped) {
    console.log(`  · 按规则跳过：${s.startDate} ${s.name} —— ${s.reason}`);
  }

  const banners = {};
  let dropped = 0;
  const droppedNames = [];
  for (const b of list) {
    const upOperators = [];
    const dedup = new Set();
    for (const a of b.rawOps) {
      const rarity = rarityByName.get(a.name) ?? (a.col === 6 ? 6 : 5);
      if (rarity < 5) {
        dropped += 1;
        droppedNames.push(`${a.name}（${obtainByName.get(a.name) || '无记录'}）`);
        continue; // 4★ 不纳入范围
      }
      const known = opByScName.get(a.name);
      if (!known) warnings.push(`卡池 ${b.id} 出现未知干员: ${a.name}`);
      const key = `${a.name}|${isShopArg(a.args)}`;
      if (dedup.has(key)) continue;
      dedup.add(key);
      upOperators.push({
        scCharName: a.name,                        // 国服中文名（2026-10-12 由裸 `name` 改名）
        charId: known ? known.charId : null,        // 同一位干员在 operators.json 里的键
        rarity,
        isLimited: known ? known.isLimited : Boolean(a.args.limited),
        isShop: isShopArg(a.args),
      });
    }
    /* 统一排序（2026-11-04 用户定，口径见 `lib/banner-ops.mjs` 的文件头）：
       星级 → 限定/首发/进店 → 实装日从早到晚 → charId 数字。
       ⚠️ 实装日**只认国服 `scReleaseDate`**（实装先后是游戏设定，三服一致）——
          用各服自己的 release 日会让同一期在三服排出不同顺序。 */
    const sortedUps = sortUpOperators(upOperators, {
      type: b.type,
      releaseOf: (o) => opByScName.get(o.scCharName)?.scReleaseDate ?? null,
    });
    banners[b.id] = {
      scName: b.name,       // 国服中文名（2026-10-12 起去掉了重复的 `name`，只留这一列）
      enName: null,         // 国际服英文名，第二遍回填
      type: b.type,
      startDate: b.startDate,
      endDate: b.endDate,
      upOperators: sortedUps,
    };
  }
  console.log(`· 卡池 ${Object.keys(banners).length} 个（剔除 4★ 记录 ${dropped} 条）`);
  /* 复刻 / 返场池的「首发组」要沿用同系列首发池（2026-11-13，见 lib/banner-ops.mjs 文件头）——
     逐池排序那一刻还看不到别的池，所以整套数据齐了再精修一遍。 */
  const resorted = resortSeriesBanners(banners, {
    releaseOf: (o) => opByScName.get(o.scCharName)?.scReleaseDate ?? null,
  });
  if (resorted) console.log(`  复刻池首发组归位：调整了 ${resorted} 个池的干员顺序`);
  if (droppedNames.length) {
    console.log(`  被剔除的 4★（含 obtainMethod，用于核对筛选口径）: `
      + droppedNames.slice(0, 30).join('、'));
  }

  /* ---- 卡池的英文名（enName）----
     `banners_en.json` 是国际服脚本的地盘，本脚本**只读**。按干员集合把同一批池子对起来
     （只有限定 / 单六 / 双五三类有英文名，见 lib/banner-names.mjs）。
     ⚠️ 必须**按开始日升序**逐个查（banners 就是按 list 的顺序插入的）—— 复刻池与首跑池
        干员集合相同，靠「第 N 次出现」配对；`ownCounts` 用来处理国服特有的「返场」池。
     ⚠️ 国际服比国服慢，最新的几个池子对不上属正常 —— 不计入 warnings，只报个数。
     ⚠️ CI 里国际服那步在国服之后，所以这里读到的是**上一轮**的 banners_en.json；
        名字极少变，滞后一轮无影响，而且下一轮就自动补上。 */
  let enNameHits = 0;
  const enNameMiss = [];
  const prevEnBanners = await readPrev('banners_en.json');
  if (prevEnBanners) {
    const matchEnName = createNameMatcher(buildNameIndex(prevEnBanners), {
      overflow: false,
      ownCounts: countNameGroups(banners),
    });
    for (const [id, b] of Object.entries(banners)) {
      if (!nameGroupOf(b.type)) continue;
      const hit = matchEnName(b);
      if (hit) {
        /* 优先取对方明确给出的英文名；旧版 banners_en.json 还没有 `enName` 字段，
           那时它的 `name` 就是英文名 —— 保留这一步只作**过渡期**兜底
           （2026-10-12 起新格式已删 `name`，这行届时自动落空为 null）。 */
        b.enName = hit.enName || hit.name || null;
        enNameHits += 1;
      } else {
        enNameMiss.push(`${id} ${b.scName}（${b.startDate}）`);
      }
    }
  }
  const enNameTotal = Object.values(banners).filter((b) => b.enName).length;
  console.log(`· 卡池英文名：${enNameTotal} 个有 enName / ${enNameMiss.length} 个限定·单六·双五池暂时对不上国际服`
    + `${prevEnBanners ? '' : '（banners_en.json 不存在，全部留空）'}`);

  /* ---- 单六寻访的 `rerunKind` / `canRerun`（**纯解包**）----
     ⚠️ **只在带 `--with-activities`（CI 里只有周五那次带，见 update-data.yml）时才算**：
        解包表要 33MB，没必要每次跑都读。
     ⚠️ **不算的那几次必须从旧文件回填** —— 否则重写 banners_sc.json 会把上次算好的字段抹掉。
     ⚠️ **只给 `single`**（常驻轮换池谈「会不会复刻」没意义）。
     ⭐ 2026-10-08 起：`rerunKind` 与 `canRerun` 都由 `lib/op-activity.mjs` 的
        `rerunKindOf()` / `canRerunOf()` 从**解包同名池的出现序号**推导
        —— 不再看 PRTS 池名的「复刻 / 返场」后缀，也不再走 PRTS 活动页。
        （卡池的 `actType` / `actName` 两个旧字段**同日一并删除**。） */
  const withActivities = process.argv.includes('--with-activities')
    || process.env.WITH_ACTIVITIES === '1';
  const bannerFileName = `banners_${DEFAULT_SERVER}.json`;
  const bannerTotal = Object.keys(banners).length;
  const singleTotal = Object.values(banners).filter((b) => b.type === 'single').length;
  /* 解包表：`canRerun` / `rerunKind` 与干员的 `actLine` 都要用。
     ⚠️ 官方表拿不到时**沿用旧文件里的对应字段**，绝不让脚本失败。 */
  let tables = null;
  if (withActivities) {
    try {
      tables = await loadActivityTables('cn', { local: GAMEDATA_LOCAL });
    } catch (err) {
      console.warn(`⚠ 官方解包（活动/剧情线）取不到（${err.message}）—— canRerun / rerunKind / actLine 沿用旧值`);
    }
  }
  if (withActivities) {
    for (const b of Object.values(banners)) {
      if (b.type !== 'single') continue;
      /* 解包里同一池名会重复出现（首发 + 每次复刻各一条）：
         序号 0 = 首发、1 = 返场、≥2 = 复刻（`rerunKindOf`）。
         `canRerun` = 首发 && 最近活动（±14 天）是 SS（支线故事）&& 不在例外表里。 */
      b.rerunKind = tables ? rerunKindOf(b, tables) : '首发';
      b.canRerun = tables ? canRerunOf(b, tables) : false;
    }
    const kinds = {};
    for (const b of Object.values(banners)) {
      if (b.type === 'single') kinds[b.rerunKind] = (kinds[b.rerunKind] || 0) + 1;
    }
    const canRerunCount = Object.values(banners).filter((b) => b.canRerun).length;
    console.log(`· 单六寻访复刻判定（纯解包）：${singleTotal} 个中 `
      + `${Object.entries(kinds).map(([k, v]) => `${k} ${v}`).join(' / ')}`
      + `；canRerun=true 的 ${canRerunCount} 个`);

    /* ---- 干员的「实装活动」：`operators.json` 的 `actLine`（**纯解包**）----
       算法与全部坑见 `lib/op-activity.mjs` 的文件头 + `akGachaDocs/resource/干员实装活动剧情线预研.md`。
       ⚠️ 要读 `stage_table.json`（26MB）等四张表，所以**只在这一支里做**。
       ⚠️ 官方表拿不到时**沿用旧文件里的 actLine**，绝不让脚本失败。 */
    if (tables) {
      const byOp = resolveOperatorActivities({
        banners: Object.values(banners), operators: Object.values(operators), tables,
      });
      const stat = {};
      let filled = 0;
      for (const op of Object.values(operators)) {
        /* ⚠️ 键是**干员中文名** `scName`（2026-10-12 由 `name` 改名）——
           改名前这里写的是 `op.name`，改名后会**静默查不到**（全是 undefined → 一条都不更新）。 */
        const got = byOp[op.scName];
        if (!got) continue;
        op.actLine = got.actLine;
        if (got.actLine) filled += 1;
        stat[got.actLine || '（无）'] = (stat[got.actLine || '（无）'] || 0) + 1;
      }
      console.log(`· 干员实装剧情线（纯解包）：${filled}/${Object.keys(operators).length} 位有剧情线`
        + `　${Object.entries(stat).map(([k, v]) => `${k} ${v}`).join(' / ')}`);
    } else {
      console.log('· 干员实装剧情线：官方解包不可用 → 沿用旧 operators.json 里的 actLine');
    }
  } else {
    const prev = (await readPrev(bannerFileName)) || {};
    let kept = 0;
    let fresh = 0;
    for (const [id, b] of Object.entries(banners)) {
      if (b.type === 'single') {
        /* ⚠️ 赋值顺序必须与上面「计算」那段**完全一致**（rerunKind 在前）：
           否则 JSON 的键序不同 → 字符串比对不相等 → 每次跑都误判成「有变化」而写盘。 */
        b.rerunKind = prev[id]?.rerunKind ?? null;
        b.canRerun = prev[id]?.canRerun ?? false;
        if (prev[id] && 'rerunKind' in prev[id]) kept += 1; else fresh += 1;
      }
    }
    console.log(`· 单六寻访复刻判定：本次不算（非周五、也没带 --with-activities）→ 从上次快照回填 ${kept} 个`
      + `${fresh ? `；${fresh} 个新池暂缺 rerunKind（下周五补上）` : ''}`);
    const opKept = Object.values(operators).filter((o) => 'actLine' in o).length;
    console.log(`· 干员实装剧情线：本次不抓 → 从上次快照回填 ${opKept} 位`);
  }

  // 校验
  const dates = Object.values(banners).map((b) => b.startDate).sort();
  const bannerCount = Object.keys(banners).length;
  const meta = {
    generatedAt: todayBeijing(),
    /* 另外两个服务器的「数据更新日」由各自的脚本维护，这里原样沿用：
       enGeneratedAt 由 fetch-data-en.mjs 在**它自己的产出有变化**时更新；
       tcGeneratedAt 由 fetch-data-tc.mjs 填成 banners_tc.json 的修改日。 */
    enGeneratedAt: prevMeta.enGeneratedAt ?? null,
    tcGeneratedAt: prevMeta.tcGeneratedAt ?? null,
    /* 中坚系列（官方解包）的元信息由 `fetch-gamedata.mjs` 维护。
       ⚠️ 本脚本的 `meta` 是**全新对象**（另外两个脚本是从旧文件读出来的，天然保留未知键），
       所以这里**必须显式沿用** —— 否则本脚本每跑一次都会把 `cla` 抹掉。 */
    ...(prevMeta.cla ? { cla: prevMeta.cla } : {}),
    /* 其他寻访（联动 / 跨年欢庆）同理，由 `fetch-gamedata.mjs` 维护、这里原样沿用。 */
    ...(prevMeta.oth ? { oth: prevMeta.oth } : {}),
    /* 网站自定义卡池的元信息由 `fetch-custom-banners.mjs` 维护（2026-12-17 加）——
       同样是「本脚本构造全新对象」的坑，必须显式沿用，否则跑一次 build:data 就会抹掉。 */
    ...(prevMeta.custom ? { custom: prevMeta.custom } : {}),
    /* 干员 UP 预测的版本信息由 `predictor/run_predictions.py` 维护（2026-12-18 加）——
       同一个坑：本脚本构造全新对象，不显式沿用就会被下一次 build:data 抹掉
       （抹掉后版本串会跟着变一次，白刷一遍全站缓存）。 */
    ...(prevMeta.predictions ? { predictions: prevMeta.predictions } : {}),
    defaultServer: DEFAULT_SERVER,
    /* 服务器列表：前端据此渲染「服务器」下拉框（只列 available 的项）。
       卡池规模按服务器统计；干员表各服共用一份 operators.json，靠 *ReleaseDate 区分。 */
    /* 默认服务器的数字由本脚本算；其余服务器（国际服 / 繁中服）的
       available / bannerCount / 日期区间由各自的脚本负责
       （见 fetch-data-en.mjs / fetch-data-tc.mjs），
       这里原样沿用旧文件，免得把别的服务器的状态覆盖掉。 */
    servers: SERVERS.map((s) => {
      if (s.id === DEFAULT_SERVER) {
        return {
          id: s.id,
          label: s.label,
          available: true,
          bannerCount,
          earliestBanner: dates[0] || null,
          latestBanner: dates[dates.length - 1] || null,
        };
      }
      const prev = (prevMeta.servers || []).find((x) => x.id === s.id);
      return prev
        ? { ...prev, label: s.label }
        : { id: s.id, label: s.label, available: s.available, bannerCount: 0, earliestBanner: null, latestBanner: null };
    }),
    source: 'https://prts.wiki',
    /* ⚠️ 国服自己的 4 个来源页 + **沿用旧文件里别人追加的**（国际服写 arknights.wiki.gg、
       繁中服写金山文档）。写成并集、别写死 —— 否则每跑一次国服脚本就会把
       另两个脚本追加的来源项抹掉，它们再跑又加回来，来回都是“有变化”，
       在 CI 里就是一堆空提交。 */
    sourcePages: [
      ...CN_SOURCE_PAGES,
      /* ⚠️ 只沿用**别人追加的**来源页（国际服 / 繁中服），并且要把**已停用的国服页**滤掉 ——
         否则「卡池一览/常驻中坚寻访&中坚甄选」会一直残留在旧 metadata 里
         （它已不在 CN_SOURCE_PAGES 里，但因为不属于 CN_SOURCE_PAGES 就被当成「别人加的」留下了）。 */
      ...((prevMeta.sourcePages || []).filter((p) => !CN_SOURCE_PAGES.includes(p) && !RETIRED_SOURCE_PAGES.includes(p))),
    ],
    operatorCount: Object.keys(operators).length,
  };

  validate(operators, banners, meta);

  /* ---- 只在内容真的变了才写盘 ----
     为什么要这样：GitHub Actions 每周定时跑一次。若数据没更新却照样写文件，
     `generatedAt` 就会白跳一天，还会产生一堆「内容其实没变」的空提交 ——
     而站点把 `generatedAt` 当作**参考日期的初始值**，乱跳会直接影响统计口径。
     所以：内容一致 → 不写盘、沿用旧的 generatedAt → git 看不到改动 → 工作流不提交。 */
  await fs.mkdir(OUT_DIR, { recursive: true });

  const bannerFile = `banners_${DEFAULT_SERVER}.json`;
  const readOld = async (name) => {
    try { return await fs.readFile(path.join(OUT_DIR, name), 'utf8'); } catch { return null; }
  };
  const stab = (v) => JSON.stringify(v, null, 2) + '\n';
  /** 内容一致就不写；返回是否真的写了 */
  const put = async (name, text) => {
    if (await readOld(name) === text) return false;
    await fs.writeFile(path.join(OUT_DIR, name), text, 'utf8');
    return true;
  };

  const nextOps = stab(operators);
  const nextBanners = stab(banners);

  /* 元信息要**先剔掉三个「更新日」再比对** —— 否则只因为日期变了就永远“有变化”。
     （enGeneratedAt / tcGeneratedAt 由另外两个脚本维护，这里也要一起剔，
       不然每次跑都会把对方写的日期看成“变化”，凭空产生一次提交。） */
  const metaNoDate = metaStable(meta);
  const prevMetaRaw = await readOld('metadata.json');
  let prevGeneratedAt = null;
  let prevMetaNoDate = null;
  if (prevMetaRaw) {
    try {
      prevMetaNoDate = metaStable(JSON.parse(prevMetaRaw));
      prevGeneratedAt = JSON.parse(prevMetaRaw).generatedAt || null;
    } catch { prevMetaNoDate = null; } // 旧文件坏了就当成“有变化”
  }

  const dataChanged = prevMetaRaw === null
    || (await readOld('operators.json')) !== nextOps
    || (await readOld(bannerFile)) !== nextBanners
    || stab(metaNoDate) !== (prevMetaNoDate === null ? null : stab(prevMetaNoDate));

  /* 没变化 → 沿用旧的快照日；有变化 → 今天 */
  const generatedAt = dataChanged ? todayBeijing() : (prevGeneratedAt || todayBeijing());
  /* 展开时 generatedAt 已在 meta 里，覆盖它不会改变 key 的顺序（否则又会“看起来变了”）；
     再过一遍 orderMeta 统一键序，避免与另外两个脚本写出的键序不同而互相看成“改过了”。 */
  const finalMeta = orderMeta({ ...meta, generatedAt });

  const wrote = [
    (await put('operators.json', nextOps)) && 'operators.json',
    (await put(bannerFile, nextBanners)) && bannerFile,
    (await put('metadata.json', stab(finalMeta))) && 'metadata.json',
  ].filter(Boolean);

  if (warnings.length) {
    console.warn(`\n⚠ 共 ${warnings.length} 条警告：`);
    for (const w of warnings.slice(0, 40)) console.warn('  - ' + w);
    if (warnings.length > 40) console.warn(`  ... 其余 ${warnings.length - 40} 条已省略`);
    /* 在 GitHub Actions 上，把「必须人工核对」的几类再挂成**注解**（run 页面顶部的黄条）。
       ⚠️ 注解不会让 job 失败（工作流那几步本来就是 continue-on-error）；
          这里也刻意不 fail —— 手误要的是「被看见」，不是「挡住整轮更新」。 */
    if (process.env.GITHUB_ACTIONS === 'true') {
      for (const w of warnings.filter(isMustSeeWarning).slice(0, 10)) {
        console.log(ghaWarningLine(w));
      }
    }
  }

  if (!wrote.length) {
    console.log('\n✓ 数据无变化（干员 / 卡池 / 元信息都与上次一致）');
    console.log(`  未写盘，generatedAt 保持 ${generatedAt}`);
    return;
  }
  console.log('\n✓ 数据生成完成');
  console.log(`  干员 ${meta.operatorCount} 位 / 卡池 ${bannerCount} 个`);
  console.log(`  卡池时间范围 ${dates[0] || '—'} ~ ${dates[dates.length - 1] || '—'}`);
  console.log(`  本次实际写入：${wrote.join('、')}`);
  console.log(`  generatedAt ${generatedAt}${dataChanged ? '' : '（沿用）'}`);
  console.log(`  输出目录 ${path.relative(ROOT, OUT_DIR)}`);
}

function validate(operators, banners, meta) {
  const problems = [];
  const sc = meta.servers.find((s) => s.id === meta.defaultServer) || {};
  if (meta.operatorCount < 50) problems.push(`干员数量异常偏少: ${meta.operatorCount}`);
  if ((sc.bannerCount || 0) < 50) problems.push(`卡池数量异常偏少: ${sc.bannerCount}`);
  for (const [id, b] of Object.entries(banners)) {
    for (const f of ['scName', 'type', 'startDate', 'endDate']) {
      if (!b[f]) problems.push(`卡池 ${id} 缺少字段 ${f}`);
    }
    /* enName 可以为 null（带序号的池子三服同名、国际服还没出的池子也还没英文名），
       但这个字段本身必须存在，否则站点侧没法区分「没有英文名」和「忘了写」。 */
    if (!('enName' in b)) problems.push(`卡池 ${id} 缺少字段 enName`);
    /* ⚠️ 2026-10-12 起卡池**不应再有** `name`（与 `scName` 重复）—— 留一条反向检查，
       免得哪天有人照旧稿又把它写回来。 */
    if ('name' in b) problems.push(`卡池 ${id} 仍有已废弃的字段 name`);
    if (!Array.isArray(b.upOperators) || b.upOperators.length === 0) {
      problems.push(`卡池 ${id} 没有 UP 干员`);
    }
    for (const op of b.upOperators) {
      for (const f of ['scCharName', 'charId', 'rarity', 'isLimited', 'isShop']) {
        if (op[f] === undefined) problems.push(`卡池 ${id} 的 UP 干员缺少字段 ${f}`);
      }
      if ('name' in op) problems.push(`卡池 ${id} 的 UP 干员仍有已废弃的字段 name`);
    }
  }
  for (const [cid, op] of Object.entries(operators)) {
    for (const f of ['scName', 'enName', 'jpName', 'charId', 'rarity', 'scReleaseDate',
      'enReleaseDate', 'tcReleaseDate', 'obtainMethod', 'isLimited',
      'scExcludeDate', 'scClassicDate', 'enExcludeDate', 'enClassicDate',
      'tcExcludeDate', 'tcClassicDate', 'profession']) {
      if (op[f] === undefined) problems.push(`干员 ${cid} 缺少字段 ${f}`);
    }
    if ('name' in op) problems.push(`干员 ${cid} 仍有已废弃的字段 name`);
    if ('classicDate' in op) problems.push(`干员 ${cid} 仍有已废弃的字段 classicDate`);
    if (!op.scReleaseDate) problems.push(`干员 ${cid} 缺少国服实装日`);
    if (![5, 6].includes(op.rarity)) problems.push(`干员 ${cid} 星级异常: ${op.rarity}`);
  }
  if (problems.length) {
    console.error('\n✗ 数据校验未通过：');
    for (const p of problems.slice(0, 30)) console.error('  - ' + p);
    throw new Error(`数据校验失败，共 ${problems.length} 个问题`);
  }
  console.log('· 数据校验通过');
}

/* 只有「直接 node 跑本文件」时才执行主流程。
   被 `import` 进来时（本地实验 / 以后的解析单测）只拿导出的纯函数，**不联网、不写盘**。 */
const isMain = !!process.argv[1]
  && path.resolve(process.argv[1]).toLowerCase() === fileURLToPath(import.meta.url).toLowerCase();
if (isMain) {
  main().catch((e) => {
    console.error('\n✗ 构建失败: ' + e.message);
    process.exit(1);
  });
}
