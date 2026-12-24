const { stateConfig, DUE_DATE_FIELD } = require('./map');

function loadConfig(env) {
  const need = (k) => { if (!env[k]) throw new Error(`${k} is not set`); return env[k]; };
  const csv = (s) => String(s || '').split(',').map((x) => x.trim()).filter(Boolean);
  const repos = csv(env.AZURE_DEVOPS_REPOS).map((r) => r.toLowerCase());
  return {
    org: need('AZURE_DEVOPS_ORG'),
    pat: need('AZURE_DEVOPS_PAT'),
    projects: (() => { const p = csv(need('AZURE_DEVOPS_PROJECTS')); if (!p.length) throw new Error('AZURE_DEVOPS_PROJECTS is empty'); return p; })(),
    repos: repos.length ? repos : null,
    ticketTypes: (csv(env.TICKET_TYPES).length ? csv(env.TICKET_TYPES) : ['User Story', 'Bug', 'Task', 'Product Backlog Item', 'Issue']),
    lookbackDays: Number(env.LOOKBACK_DAYS || 45),
    concurrency: Number(env.SYNC_CONCURRENCY || 4),
    dueDateField: String(env.DUE_DATE_FIELD || '').trim() || DUE_DATE_FIELD,
    states: stateConfig(env),
  };
}

module.exports = { loadConfig };
