/* Onglet « Universal MCP Hub » du dashboard admin. Données de tiers : toujours via textContent. */
(function () {
  'use strict';
  const { h, api, debounce, when, AVAILABILITY, VERIFICATION } = window.MCP;
  const $ = (id) => document.getElementById(id);
  const base = '/admin/mcp/api';
  let page = 1, items = [];
  const FIELDS = [['name'], ['description', 'area'], ['category'], ['provider'], ['docs_url'], ['endpoint'], ['icon_url'],
    ['integration_type', ['mcp-remote', 'mcp-local', 'api']], ['auth', ['none', 'oauth', 'api_key', 'unknown']],
    ['availability', ['connectable', 'needs_adapter', 'api_only', 'unavailable']]];
  const STYLE = { ok: 'status-active', bad: 'status-inactive', warn: 'status-pending', info: 'status-generating', '': 'status-archived' };

  const badge = ([label, kind]) => h('span', { class: `status-badge ${STYLE[kind]}` }, label);
  const say = (text, bad) => window.showToast(text, !!bad);
  const run = async (el, work) => {
    if (el) el.disabled = true;
    try { await work(); } catch (e) { say(e.message, true); } finally { if (el) el.disabled = false; }
  };
  const button = (label, click, kind = 'btn-outline') => h('button', { type: 'button', class: `${kind} text-sm`, onclick: (e) => run(e.currentTarget, click) }, label);
  const close = () => $('mcpEditor').classList.remove('show');

  function edit(item) {
    const inputs = FIELDS.map(([key, kind]) => {
      const value = item ? item[key] : '';
      const props = { name: key, class: 'form-input', id: `mcp-field-${key}` };
      const input = Array.isArray(kind) ? h('select', props, kind.map((o) => h('option', { value: o, selected: value === o }, o)))
        : kind === 'area' ? h('textarea', { ...props, rows: 3 }, value) : h('input', { ...props, value });
      return h('div', {}, h('label', { class: 'block text-sm font-medium text-gray-300 mb-1', for: props.id }, key.replace('_', ' ')), input);
    });
    $('mcpForm').replaceChildren(
      h('h3', { class: 'text-lg font-semibold text-white' }, item ? `Edit ${item.name}` : 'New listing'), ...inputs,
      h('div', { class: 'flex gap-2' },
        h('button', { type: 'submit', class: 'flex-1 btn-primary justify-center' }, 'Save'),
        h('button', { type: 'button', class: 'flex-1 btn-outline justify-center', onclick: close }, 'Cancel')));
    $('mcpForm').onsubmit = (e) => {
      e.preventDefault();
      run(e.submitter, async () => {
        const data = Object.fromEntries(new FormData($('mcpForm')));
        await api(item ? `${base}/plugins/${item.id}` : `${base}/plugins`, item ? 'PATCH' : 'POST', data);
        close(); say('Saved.'); await load();
      });
    };
    $('mcpEditor').classList.add('show');
  }

  function row(p) {
    return h('tr', {},
      h('td', {}, h('div', { class: 'font-medium text-white' }, p.name), h('div', { class: 'text-xs text-gray-500' }, `${p.provider || '—'} · ${p.source}`),
        p.endpoint ? h('div', { class: 'text-xs text-gray-500 font-mono break-all' }, p.endpoint) : null),
      h('td', { class: 'text-gray-400' }, p.category),
      h('td', {}, badge(AVAILABILITY[p.availability])),
      h('td', {}, badge(VERIFICATION[p.verification]), p.enabled ? null : h('div', { class: 'mt-1' }, badge(['Disabled', 'bad']))),
      h('td', {}, h('div', { class: 'flex flex-wrap gap-2' },
        button('Edit', async () => edit(p)),
        p.endpoint ? button('Test', async () => {
          const result = await api(`${base}/plugins/${p.id}/test`, 'POST');
          say(`${p.name}: ${result.detail}`, !result.ok); await load();
        }) : null,
        button(p.enabled ? 'Disable' : 'Enable', async () => { await api(`${base}/plugins/${p.id}`, 'PATCH', { enabled: !p.enabled }); await load(); }),
        button('Delete', async () => {
          if (!confirm(`Remove ${p.name} from the public catalog? User accounts and data are kept.`)) return;
          await api(`${base}/plugins/${p.id}`, 'DELETE'); await load();
        }, 'btn-danger'))));
  }

  const empty = (cols, text) => h('tr', {}, h('td', { colspan: cols, class: 'text-center py-4 text-gray-500' }, text));

  async function load() {
    try {
      const query = new URLSearchParams({ q: $('mcpSearch').value, availability: $('mcpAvailability').value, page, per_page: 20 });
      const [data, summary] = await Promise.all([api(`${base}/plugins?${query}`), api(`${base}/stats`)]);
      items = data.items;
      const pages = Math.max(1, Math.ceil(data.total / data.per_page));
      $('mcpCount').textContent = `${data.total} listing(s) · page ${data.page} / ${pages}`;
      $('mcpPrev').disabled = page <= 1;
      $('mcpNext').disabled = page >= pages;
      $('mcpRows').replaceChildren(...(items.length ? items.map(row) : [empty(5, 'No listing.')]));
      const s = summary.stats;
      $('mcpStats').replaceChildren(...[['total', 'Total MCPs'], ['active', 'Active'], ['inactive', 'Inactive'], ['connectable', 'With remote endpoint'], ['verified', 'Verified'], ['failed', 'Failed tests'], ['pending', 'Pending verification'], ['connections', 'User connections'], ['failed_connections', 'Failed connections']]
        .map(([k, label]) => h('div', { class: 'stat-card p-4' }, h('p', { class: 'text-xs text-gray-500' }, label), h('h3', { class: 'text-2xl font-bold text-white' }, s[k] ?? 0))));
      $('mcpUsed').replaceChildren(...((s.most_used || []).length ? s.most_used.map((u) => badge([`${u.name} · ${u.calls}`, 'info'])) : [h('span', { class: 'text-sm text-gray-500' }, 'No connection yet.')]));
      $('mcpAudit').replaceChildren(...(summary.audit.length ? summary.audit.map((a) => h('tr', {},
        h('td', { class: 'text-gray-400' }, when(a.created_at)), h('td', {}, `#${a.admin_id}`), h('td', {}, a.action), h('td', { class: 'text-gray-400 break-all' }, `${a.target} ${a.detail}`)))
        : [empty(4, 'Empty.')]));
    } catch (error) {
      $('mcpRows').replaceChildren(empty(5, error.message));
      say(error.message, true);
    }
  }

  const restart = () => { page = 1; load(); };
  $('mcpSearch').addEventListener('input', debounce(restart));
  $('mcpAvailability').addEventListener('change', restart);
  $('mcpPrev').addEventListener('click', () => { page -= 1; load(); });
  $('mcpNext').addEventListener('click', () => { page += 1; load(); });
  $('mcpNew').addEventListener('click', () => edit(null));
  $('mcpEditor').addEventListener('click', (e) => { if (e.target === $('mcpEditor')) close(); });
  $('mcpTestAll').addEventListener('click', (e) => run(e.currentTarget, async () => {
    const targets = items.filter((p) => p.endpoint);
    let done = 0;
    for (const p of targets) {
      $('mcpCount').textContent = `Testing ${++done} / ${targets.length}: ${p.name}…`;
      await api(`${base}/plugins/${p.id}/test`, 'POST').catch(() => null);
    }
    say(`${targets.length} endpoint(s) tested.`); await load();
  }));
  $('mcpAdd').addEventListener('submit', (e) => {
    e.preventDefault();
    run(e.submitter, async () => {
      const data = await api(`${base}/plugins`, 'POST', { endpoint: $('mcpEndpoint').value.trim(), name: $('mcpName').value.trim() || undefined });
      $('mcpAdd').reset(); say(data.test ? data.test.detail : 'Added.', data.test && !data.test.ok); await load();
    });
  });

  window.McpAdmin = { load };
})();
