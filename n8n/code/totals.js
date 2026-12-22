// n8n Code node: per-developer grade totals. Paste the function + the last call line into a Code node.
const WEIGHTS = { L0: 0, L1: 1, L2: 2, L3: 3, L4: 5 }; // config/review_rubric.yaml
function totals(grades, threads, minGraded = 3, weights = WEIGHTS) {
  const tierOf = new Map();
  for (const g of grades) for (const c of g.comments || []) tierOf.set(String(c.id), c.tier);
  const out = {};
  for (const t of threads) for (const c of t.comments || []) {
    if (!c.in_window) continue;
    const d = (out[c.reviewer] ??= { tiers: { L0: 0, L1: 0, L2: 0, L3: 0, L4: 0, UNCLASSIFIED: 0 } });
    const tier = tierOf.get(String(c.id));
    d.tiers[tier in weights ? tier : 'UNCLASSIFIED']++;
  }
  for (const d of Object.values(out)) {
    d.graded = Object.keys(weights).reduce((s, k) => s + d.tiers[k], 0);
    d.low_sample = d.graded < minGraded;
    const sum = Object.keys(weights).reduce((s, k) => s + d.tiers[k] * weights[k], 0);
    d.weighted_index = d.low_sample ? null : Math.round((sum / d.graded) * 100) / 100;
  }
  return out;
}
if (typeof module !== 'undefined') module.exports = { totals, WEIGHTS };
// n8n: return [{ json: totals($('Grade').all().map(i => i.json), $('Threads').all().map(i => i.json), $('Config').first().json.MIN_GRADED) }];
