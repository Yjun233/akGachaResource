/**
 * 一次性迁移 / 重算 operators.json 里的「中坚日期」字段（2026-10-04 建；2026-12-20 口径拆分）。
 *
 * 2026-12-20 的改动（用户要求）：
 *   · 新增 `scExcludeDate` / `enExcludeDate` / `tcExcludeDate` = **离开【标准寻访】/【限定寻访】的日期**
 *   · `scClassicDate` / `enClassicDate` / `tcClassicDate` 改为 **进入【中坚寻访】的日期**
 *   · 迁移规则：新的 `*ExcludeDate` = 改前的 `*ClassicDate`；`*ClassicDate` 换成入池日
 *       - 国服：PRTS「寻访规则」第 11 节「收录时间」（入池）+ 第 5 节「移出时间」（移出）
 *       - 国际服 / 繁中服：`lib/mid-batches.mjs` 的批次表（每段同时记 exclude / enter）
 *
 * ⚠️ **CI 不需要它** —— 三个抓取脚本已改成同一套判定，日常更新会自己算出同样的值。
 *   这个脚本只用于「本地先把数据纠正过来」和「将来再切口径时的一次性迁移」。
 *
 * 用法：node scripts/recalc-classic-dates.mjs [--write] [--offline]
 *        不加 --write 只打印改动（默认行为，不碰文件）
 *        --offline   跳过国服（不联网抓 PRTS），只重算国际服 / 繁中服
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { makeMidBatchResolver } from './lib/mid-batches.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FILE = path.join(__dirname, '..', 'data', 'operators.json');

const write = process.argv.includes('--write');
const offline = process.argv.includes('--offline');
const ops = JSON.parse(await fs.readFile(FILE, 'utf8'));

/** 按字段收集改动明细 */
const changed = {};
const set = (op, field, next) => {
  /* 先建列：值一直是 null 的干员（从没进中坚）否则会**缺这个字段**，站点侧校验会红 */
  if (!(field in op)) op[field] = null;
  const before = op[field] ?? null;
  if (before === next) return;
  op[field] = next;
  (changed[field] ||= []).push(`${op.scName} ${before || '—'} → ${next || '—'}`);
};

// ---- 国际服 / 繁中服：批次表里每段同时有 exclude / enter
for (const server of ['en', 'tc']) {
  const of = makeMidBatchResolver(server);
  for (const op of Object.values(ops)) {
    const mid = of(op);
    set(op, `${server}ExcludeDate`, mid?.exclude ?? null);
    set(op, `${server}ClassicDate`, mid?.enter ?? null);
  }
}

// ---- 国服：PRTS「寻访规则」第 5 节移出时间 / 第 11 节收录时间
if (!offline) {
  const wikitextOf = async (section) => {
    const qs = new URLSearchParams({
      action: 'parse', page: '寻访规则', prop: 'wikitext', section: String(section),
      format: 'json', formatversion: '2',
    });
    const res = await fetch(`https://prts.wiki/api.php?${qs}`);
    if (!res.ok) throw new Error(`PRTS 请求失败：${res.status}`);
    return (await res.json()).parse.wikitext;
  };
  const [s5, s11] = await Promise.all([wikitextOf(5), wikitextOf(11)]);

  /* 两节表格结构相同：每批一个 `{|` 块，含「移出时间：YYYY-MM-DD」或「收录时间：YYYY-MM-DD」，
     后跟 ★5/★6 名单（`!★★★★★★` 换行后 `|名字 / 名字`）。 */
  const parse = (wikitext, label) => {
    const map = new Map();
    const dateRe = new RegExp(`${label}：?\\s*([\\d-]+)`);
    for (const block of wikitext.split(/\{\|/).filter((b) => b.includes(label))) {
      const date = dateRe.exec(block)?.[1];
      if (!date) continue;
      for (const m of block.matchAll(/[\u2605]{5,6}\s*\n\|([^\n]+)/g)) {
        for (const name of m[1].split('/').map((s) => s.trim())) {
          if (name) map.set(name, date);
        }
      }
    }
    return map;
  };
  const excludeMap = parse(s5, '移出时间');
  const enterMap = parse(s11, '收录时间');
  for (const op of Object.values(ops)) {
    set(op, 'scExcludeDate', excludeMap.get(op.scName) ?? null);
    set(op, 'scClassicDate', enterMap.get(op.scName) ?? null);
  }
}

for (const [field, list] of Object.entries(changed)) {
  console.log(`· ${field}：${list.length} 个变化`);
  for (const x of list.slice(0, 12)) console.log(`    ${x}`);
  if (list.length > 12) console.log(`    …… 另有 ${list.length - 12} 个`);
}

if (!write) {
  console.log('\n（--dry：未写盘）');
} else {
  /* 字段顺序对齐 fetch-data.mjs 的对象字面量 —— 否则下一轮真实抓取会把整个文件重排一次 */
  const ORDER = ['scName', 'enName', 'jpName', 'tcName', 'charId', 'rarity',
    'scReleaseDate', 'enReleaseDate', 'tcReleaseDate', 'obtainMethod', 'isLimited',
    'scExcludeDate', 'scClassicDate', 'enExcludeDate', 'enClassicDate',
    'tcExcludeDate', 'tcClassicDate', 'alter', 'power', 'profession', 'actLine'];
  const ordered = {};
  for (const [charId, op] of Object.entries(ops)) {
    const o = {};
    for (const k of ORDER) if (k in op) o[k] = op[k];
    for (const k of Object.keys(op)) if (!(k in o)) o[k] = op[k];
    ordered[charId] = o;
  }
  await fs.writeFile(FILE, `${JSON.stringify(ordered, null, 2)}\n`, 'utf8');
  console.log(`\n✓ 已写回 ${path.relative(process.cwd(), FILE)}`);
}