/**
 * 国际服 / 繁中服的「中坚干员转入批次」（硬编码，2026-10-04；2026-12-20 增加移出日）。
 *
 * ⚠️ 为什么硬编码：wiki.gg 与繁中服资料页都**没有**「该干员何时转入中坚寻访」这个字段
 *   （国服有 —— PRTS「寻访规则」页的移出批次 + 收录批次，见 fetch-data.mjs 的 fetchClassicDates）。
 *   以前 en / tc 是拿「该干员第一次出现在中坚寻访卡池」倒推的：那是**轮换 UP** 的日期而不是
 *   转入日期（实测差 3~9 个月，如傀影国际服 2024-03-26 vs 真实 2023-10-13），没轮到更是 null。
 *
 * 每个批次段记**两个**日期（用户 2026-12-20 给的记录）：
 *   · `exclude` = **离开【标准寻访】/【限定寻访】的日期** → `enExcludeDate` / `tcExcludeDate`
 *   · `enter`   = **进入【中坚寻访】的日期** → `enClassicDate` / `tcClassicDate`
 *   两者**不同**（移出后过一段时间才入池）：国际服 11-22 → 12-17，繁中 10-20 → 11-12。
 *   ⚠️ 2026-12-20 之前只有一个「移出日」，并且被错当成 `*ClassicDate` 用 —— 所以老数据里
 *      `*ClassicDate` 的值就是现在的 `*ExcludeDate`。
 *
 * 判定口径（用户 2026-10-04 给的）：
 * 1. **按该服自己的实装日落段**（各服上线顺序不同，所以每服各写一份 `releaseKey`）；
 *    区间**闭**，相邻段用「上批 to = 下批 from」表示 —— 同一天实装的干员归**前一批**
 *    （`find` 先命中先返回）。
 * 2. `overrides` **先判**，它有两种用法：
 *    - 给日期 = 「这段被漏掉、过几天才补上」（国际服「1.5 批」，用户记录其入池日与第 1 批同为 2023-10-24）；
 *    - 两个日期都 null = 「这段虽然落在某个批次区间里，但**至今仍未转入中坚**」
 *      （国际服 2023-01-13 同日实装的**鸿雪与晓歌**：落在第 4 批区间内，但国服 / 国际服都还没把
 *      她们放进中坚寻访）。
 * 3. 限定干员（`isLimited`）→ null：中坚寻访池不含限定干员；该服尚未实装 → null。
 * 4. 落在最后一段之后 → null（国际服 = en 实装晚于 2023-03-14；第 5 批还没开放）。
 * 5. 批次日期**允许是未来**（国际服第 4 批 2026-10-09 移出 / 2026-10-20 入池），照写。
 *
 * ⚠️ 这里**只有日期**。当初记的是「某段干员」（开服-傀影 / 温蒂-帕拉斯…），边界日期敲定后
 *   就不再记干员名了 —— 段内具体是谁由 `dryRun` 打印出来核对，别写死在这里。
 */
export const MID_BATCHES = {
  en: {
    releaseKey: 'enReleaseDate',
    /* 特例段（先于 batches 判定）：
       ① 首批没放这段、14 天后才补上（含两个双五寻访的五星）—— 用户记录其入池日与第 1 批相同；
       ② 2023-01-13 同日实装的两位（鸿雪、晓歌）—— 落在第 4 批区间内，但至今**未转入中坚**。 */
    overrides: [
      { from: '2020-09-29', to: '2020-11-26', exclude: '2023-10-27', enter: '2023-10-24' },
      { from: '2023-01-13', to: '2023-01-13', exclude: null, enter: null },
    ],
    batches: [
      { from: null, to: '2020-12-10', exclude: '2023-10-13', enter: '2023-10-24' },
      { from: '2020-12-10', to: '2021-12-29', exclude: '2024-11-22', enter: '2024-12-17' },
      { from: '2021-12-29', to: '2022-06-30', exclude: '2025-12-05', enter: '2025-12-16' },
      { from: '2022-06-30', to: '2023-03-14', exclude: '2026-10-09', enter: '2026-10-20' },
    ],
  },
  tc: {
    releaseKey: 'tcReleaseDate',
    /* 繁中首批就全放进去了，没有特例段 */
    overrides: [],
    batches: [
      { from: null, to: '2021-05-13', exclude: '2024-02-13', enter: '2024-02-22' },
      { from: '2021-05-13', to: '2022-01-11', exclude: '2025-02-11', enter: '2025-02-20' },
      { from: '2022-01-11', to: '2022-09-29', exclude: '2025-11-18', enter: '2025-12-11' },
      /* 第 4 批（用户 2026-10-19 告知：2026-10-20 移出；2026-12-20 记录：2026-11-12 入池）。
         段内 = 繁中实装日 2022-10-27 ~ 2023-04-13 那 14 位：夜半 / 老鲤 / 夏栎 / 澄闪 / 菲亚梅塔 /
         风丸 / 号角 / 洛洛 / 掠风 / 艾丽妮 / 濯尘芙蓉 / 黑键 / 多萝西 / 承曦格雷伊 ——
         与国服 `scExcludeDate = 2026-03-26` 那批同人（入池 2026-04-16）。
         ⚠️ 上界 `2023-04-13` 是**该批末位**（多萝西 / 承曦格雷伊）的实装日；第 5 批的 `from` 要用它，
            批次表里暂时没有第 5 段 → 之后实装的（但书 2023-05-16 起）照旧判 null（还没轮到）。 */
      { from: '2022-09-29', to: '2023-04-13', exclude: '2026-10-20', enter: '2026-11-12' },
    ],
  },
};

/** 干员是否落在这段区间里（闭区间；`from` 为 null 表示不设下界） */
const inSegment = (rel, seg) => (!seg.from || rel >= seg.from) && rel <= seg.to;

/**
 * 造一个「干员 → { exclude, enter }」的判定函数。
 * @param {'en'|'tc'} server
 * @returns {(op: object|null) => { exclude: string|null, enter: string|null } | null}
 */
export function makeMidBatchResolver(server) {
  const cfg = MID_BATCHES[server];
  if (!cfg) return () => null;
  return (op) => {
    if (!op || op.isLimited) return null;
    const rel = op[cfg.releaseKey];
    if (!rel) return null;                                  // 该服还没实装
    const seg = cfg.overrides.find((s) => inSegment(rel, s))
      || cfg.batches.find((s) => inSegment(rel, s));
    return seg ? { exclude: seg.exclude, enter: seg.enter } : null;
  };
}

/**
 * 核对用：把判定结果按批次汇总（**不改数据**），供脚本打印给作者过目。
 *
 * ⚠️ 名单按**该服实装日**排序（不是按名字）—— 批次表本来就是按上线顺序切段的，
 *   一眼就能看出「这段的首尾干员对不对」。`outside`（还没到批次的干员）与 `limited`
 *   （按规则置 null 的限定干员）**必须分开列**，否则看不出到底漏了谁。
 * @param {'en'|'tc'} server
 * @param {object} operators charId → 干员（含 isLimited / 各服实装日）
 */
export function dryRun(server, operators) {
  const cfg = MID_BATCHES[server];
  const of = makeMidBatchResolver(server);
  const rows = Object.values(operators).map((op) => ({ op, mid: of(op), rel: op[cfg.releaseKey] }));
  const segs = [
    ...cfg.overrides.map((s) => ({ ...s, kind: 'override' })),
    ...cfg.batches.map((s) => ({ ...s, kind: 'batch' })),
  ];
  const groups = segs.map((s) => {
    /* ⚠️ 两个日期都 null 的特例段（显式声明「这段至今未转入中坚」，如国际服鸿雪）**单独算**：
       它没有日期可匹配 —— 按 `r.mid?.enter === s.enter` 匹配会把**所有** null 干员（含限定干员）
       误算进这一段。所以改成按「段内 + 非限定 + 值符合预期」筛。 */
    const hit = rows.filter((r) => r.rel && !r.op.isLimited && inSegment(r.rel, s)
      && (s.enter ? r.mid?.enter === s.enter : !r.mid?.enter))
      .sort((a, b) => (a.rel < b.rel ? -1 : 1));
    return {
      ...s,
      pending: !s.enter,
      count: hit.length,
      first: hit[0] ? `${hit[0].op.scName}(${hit[0].rel})` : '—',
      last: hit.length ? `${hit[hit.length - 1].op.scName}(${hit[hit.length - 1].rel})` : '—',
      names: hit.map((r) => r.op.scName),
    };
  });
  /* 段外 = 该服已实装、非限定、但没落进任何一段（还没轮到批次） */
  const outside = rows.filter((r) => r.rel && !r.mid && !r.op.isLimited)
    .map((r) => r.op.scName).sort();
  /* 限定干员：按规则一律 null（中坚寻访池不含它们） */
  const limited = rows.filter((r) => r.rel && r.op.isLimited)
    .map((r) => r.op.scName).sort();
  return { groups, outside, limited };
}