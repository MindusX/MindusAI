/* Outils communs aux pages du Hub MCP. Le contenu venant de tiers passe toujours par textContent. */
(function () {
  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === false || value === null || value === undefined) continue;
      if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (key === 'class') node.className = value;
      else node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }
  async function api(url, method = 'GET', body) {
    const options = { method, credentials: 'same-origin', headers: { Accept: 'application/json' } };
    if (method !== 'GET') {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body || {});
    }
    const response = await fetch(url, options);
    const data = await response.json().catch(() => null);
    if (!data) throw new Error(response.redirected ? 'Your session expired. Reload the page and sign in.' : `HTTP ${response.status}`);
    if (!data.success) throw new Error(data.error || `HTTP ${response.status}`);
    return data.data;
  }
  const safeUrl = (url) => (/^https:\/\//i.test(url || '') ? url : null);
  function logo(item) {
    const box = h('div', { class: 'logo', 'aria-hidden': 'true' }, (item.name || '?').slice(0, 1).toUpperCase());
    if (safeUrl(item.icon_url)) {
      const img = h('img', { src: item.icon_url, alt: '', referrerpolicy: 'no-referrer' });
      img.addEventListener('load', () => box.replaceChildren(img));
    }
    return box;
  }
  const AVAILABILITY = { connectable: ['Remote endpoint', 'info'], needs_adapter: ['Awaiting adapter', 'warn'], api_only: ['API only', 'warn'], unavailable: ['Unavailable', 'bad'] };
  const VERIFICATION = { verified: ['Verified', 'ok'], listed: ['Listed, not verified', ''], failed: ['Last test failed', 'bad'] };
  const AUTH = { none: 'No authentication', oauth: 'OAuth', api_key: 'API key', unknown: 'Authentication unknown' };
  const tag = (pair) => h('span', { class: `tag ${pair[1]}` }, pair[0]);
  const debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  const when = (seconds) => (seconds ? new Date(seconds * 1000).toLocaleString() : '—');
  window.MCP = { h, api, safeUrl, logo, tag, AVAILABILITY, VERIFICATION, AUTH, debounce, when };
})();
