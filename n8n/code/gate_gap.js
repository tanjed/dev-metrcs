// n8n Code node: rework rows whose root PR got an L0 (rubber-stamp) review = review/QA gate gap.
function gateGap(reworkRows, grades) {
  const hasL0 = new Set(grades.filter(g => (g.comments || []).some(c => c.tier === 'L0')).map(g => String(g.pr_key)));
  return reworkRows
    .filter(r => r.root_pr_key != null && hasL0.has(String(r.root_pr_key)))
    .map(r => ({ pr_key: r.pr_key, root_pr_key: r.root_pr_key, note: 'root PR had L0 comment(s)' }));
}
if (typeof module !== 'undefined') module.exports = { gateGap };
