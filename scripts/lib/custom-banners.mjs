/**
 * custom-banners.mjs
 * ------------------
 * **网站自定义卡池**（`data/banners_custom_<srv>.json`）的共用工具。
 *
 * 数据流（2026-12-17 用户定）：
 *   站点「自定义卡池 → 复制为表格」→ 人工粘进金山文档第 5 张表（「自定义卡池」）
 *   → 每天北京时间 22:53 的 `fetch-daily.yml` 跑 `fetch-custom-banners.mjs` 读表入库
 *   → 产出 `banners_custom_<srv>.json`，站点加载后作为**中间优先级**展示。
 *
 * ⭐ **卡池优先级：正式数据 > 网站自定义卡池 > 本地自定义卡池**。
 *    · 正式数据（`banners_<srv>` + `banners_cla_<srv>` + `banners_oth_<srv>`）一更新，
 *      就要把**网站自定义**里对应的条目删掉（`--prune-only`，由 `update-data.yml` 调用）；
 *    · 网站自定义一更新，站点侧会把**本地自定义**里对应的条目删掉（浏览器 localStorage，
 *      见 `akGachaData/src/lib/loadData.js`）。
 *    ⚠️ 删除**只作用于本文件管的 JSON**（`akGachaResource/data/banners_custom_*.json`），
 *       **绝不回写金山表格** —— 表格是人工维护的原始输入（用户 2026-12-17 补充确认）。
 *
 * 「同一场卡池」的判据与站点侧完全一致（`akGachaData/src/lib/customBanners.js` 的 `coveredBy`）：
 *   **寻访类型相同** 且 **开始日相差 ≤ 7 天**；`single` 额外要求**六星干员集合一致**（用户 2026-12-18 定）。
 *   · **不看卡池名** —— 名字是手工填的，写错不该让重复判定失效；
 *   · **其余类型不比较干员集合** —— 自设常常只填了部分干员（例：复刻池漏填一个五星）；
 *   · `single` 是例外：同一周可能并存首发 / 复刻两条单六，只能靠六星区分。
 *   两边必须同一套口径，否则会出现「站点认为撞了、脚本认为没撞」的漂移。
 */

import fs from 'node:fs/promises';
import path from 'node:path';

/** 本站允许的自定义卡池类型（与站点 `customBanners.js` 的 `CUSTOM_TYPES` 完全一致） */
export const CUSTOM_TYPES = ['double', 'joint', 'stdfes', 'single', 'classic', 'clafes'];

/** 判「同一场」的时间阈值（天）—— 开始日相差 ≤ 7 天（与站点 `NEAR_DAYS` 一致） */
export const NEAR_DAYS = 7;

/** 三服 id（与 `metadata.servers` 一致） */
export const SERVER_IDS = ['sc', 'en', 'tc'];

/** 文件头的 `source` —— 站点不读它，只作为数据出处留档 */
export const SOURCE = '金山文档·自定义卡池（AirScript 云端读取）';

/** 单六寻访的「卡池开启类型」—— 与站点 `RERUN_KINDS` 一致 */
export const RERUN_KINDS = ['首发', '返场', '复刻'];

/** 类型展示名（序号型名字兜底用）—— 与站点 `TYPE_LABEL` 的六类一致 */
export const TYPE_LABEL = {
  double: '常驻标准寻访',
  joint: '联合行动',
  stdfes: '定向甄选',
  single: '单六寻访',
  classic: '常驻中坚寻访',
  clafes: '中坚甄选',
};

/** `data/banners_custom_<srv>.json` */
export const customFileName = (srv) => `banners_custom_${srv}.json`;

/** `YYYY-MM-DD` → 天序号（只用于算日期差；格式不对给 null） */
const dayNumber = (d) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(d ?? ''));
  if (!m) return null;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86_400_000;
};

/** 六星名字集合的稳定键（排序后拼串）—— **只给 `single` 的判等用**（见 `isSameBanner`） */
export const sixKeyOf = (banner) => [...new Set(
  (banner?.upOperators || [])
    .filter((o) => (o?.rarity ?? 0) === 6)
    .map((o) => String(o?.scCharName ?? '').trim())
    .filter(Boolean),
)].sort().join('|');

/**
 * 两个卡池是不是「同一场」：**寻访类型相同 + 开始日相差 ≤ `NEAR_DAYS` 天**
 * （`single` 还要求**六星干员集合一致**）。
 *
 * ⚠️ 2026-12-18 用户改的口径：**不看卡池名**；除 `single` 外的类型也**不比干员集合** ——
 *    名字是人手打的（写错很常见）；干员可能只填了一部分（复刻池漏填五星）。
 *    `single` 例外：同一周里可能同时有两条单六寻访（首发 / 复刻），只靠日期区分不开，
 *    所以六星必须对上才算同一场。
 * ⚠️ `single` 的六星集合为空（或对方为空）时**不判相同** —— 空集合会「等于任何空集合」，
 *    那会把没填干员的单六自设误删。
 * ⚠️ 类型不同一律不判相同：其他寻访（`banners_oth_*` 的 `collab` / `newyear`）不在
 *    自定义白名单里，天然不会被这一条挡住。
 */
export const isSameBanner = (a, b) => {
  if (!a?.type || a.type !== b?.type) return false;
  const da = dayNumber(a?.startDate);
  const db = dayNumber(b?.startDate);
  if (da === null || db === null) return false;
  if (Math.abs(da - db) > NEAR_DAYS) return false;
  if (a.type !== 'single') return true;
  const ka = sixKeyOf(a);
  return Boolean(ka) && ka === sixKeyOf(b);
};

/** `list` 里有没有卡池把 `banner` 覆盖掉（返回命中的那一条，没有则 null） */
export const coveredBy = (banner, list) =>
  (Array.isArray(list) ? list : []).find((b) => isSameBanner(banner, b)) || null;

/** 读一份 JSON；不存在 / 坏了都返回 null（下游按「没有」处理，不能因此中断整轮） */
export async function readJSON(file) {
  try {
    return JSON.parse(await fs.readFile(file, 'utf8'));
  } catch {
    return null;
  }
}

/** 读现有自定义卡池文件 → `{ exists, generatedAt, banners }`（容忍缺文件 / 老格式裸字典） */
export async function readCustom(dir, srv) {
  const raw = await readJSON(path.join(dir, customFileName(srv)));
  if (!raw || typeof raw !== 'object') return { exists: false, generatedAt: null, banners: {} };
  const banners = (raw.banners && typeof raw.banners === 'object') ? raw.banners : raw;
  return { exists: true, generatedAt: raw.generatedAt ?? null, banners };
}

/**
 * 读某服的**正式数据**（主表 + 中坚 + 其他寻访）→ 数组。
 * ⚠️ 中坚 / 其他寻访在**单独文件**里，且带 `{ generatedAt, banners }` 包装；
 *    只比主表的话，自设的中坚池永远撞不上已公布的中坚池（与站点同一个坑）。
 */
export async function loadOfficial(dir, srv) {
  const out = [];
  const push = (raw) => {
    if (!raw || typeof raw !== 'object') return;
    const map = raw.banners && typeof raw.banners === 'object' ? raw.banners : raw;
    for (const [id, b] of Object.entries(map)) out.push({ id, ...b });
  };
  push(await readJSON(path.join(dir, `banners_${srv}.json`)));
  push(await readJSON(path.join(dir, `banners_cla_${srv}.json`)));
  push(await readJSON(path.join(dir, `banners_oth_${srv}.json`)));
  return out;
}

/**
 * 把 `banners`（id → 卡池）按开始日排一下再返回新对象 —— 落盘顺序稳定，diff 好看。
 */
export const sortBannerMap = (banners) => {
  const out = {};
  const list = Object.entries(banners || {})
    .sort(([ia, a], [ib, b]) => String(a.startDate).localeCompare(String(b.startDate)) || ia.localeCompare(ib));
  for (const [id, b] of list) out[id] = b;
  return out;
};
