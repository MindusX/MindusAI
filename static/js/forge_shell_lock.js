/*!
 * forge_shell_lock.js — Coque d'interface FIXE pour Mindus Forge (comme l'application Claude).
 * La page elle-même ne bouge jamais (ni défilement, ni rebond, ni décalage quand le clavier s'ouvre).
 * Seules les zones prévues pour défiler (conversation, liste des discussions, fenêtres) défilent.
 */
(function (win, doc) {
  'use strict';
  if (!doc || win.__mfShellLock) return;
  win.__mfShellLock = true;

  var root = doc.documentElement;
  var vv = win.visualViewport;

  // 1) Hauteur réelle visible (clavier mobile compris) -> variable CSS --mf-vh
  function setHeight() {
    var h = vv ? vv.height : win.innerHeight;
    root.style.setProperty('--mf-vh', Math.round(h) + 'px');
  }

  // 2) Si le navigateur décale quand même la page (iOS à l'ouverture du clavier, focus d'un champ...), on la remet à 0
  function pin() {
    var se = doc.scrollingElement || root;
    if (se.scrollTop !== 0 || se.scrollLeft !== 0) win.scrollTo(0, 0);
    if (doc.body && (doc.body.scrollTop || doc.body.scrollLeft)) { doc.body.scrollTop = 0; doc.body.scrollLeft = 0; }
    if (root.scrollTop || root.scrollLeft) { root.scrollTop = 0; root.scrollLeft = 0; }
  }

  function onViewport() { setHeight(); pin(); }

  setHeight();
  win.addEventListener('resize', onViewport, { passive: true });
  win.addEventListener('orientationchange', function () { setTimeout(onViewport, 200); }, { passive: true });
  win.addEventListener('scroll', pin, { passive: true });
  doc.addEventListener('scroll', pin, { passive: true });
  if (vv) {
    vv.addEventListener('resize', onViewport, { passive: true });
    vv.addEventListener('scroll', onViewport, { passive: true });
  }
  doc.addEventListener('focusin', function () { setTimeout(pin, 0); setTimeout(pin, 250); }, true);

  // 3) Gestes tactiles : on bloque le glissement du doigt sauf dans une zone réellement défilable
  function scrollableAncestor(el) {
    while (el && el !== doc.body && el !== root && el.nodeType === 1) {
      var cs = win.getComputedStyle(el);
      var oy = cs.overflowY, ox = cs.overflowX;
      if ((oy === 'auto' || oy === 'scroll') && el.scrollHeight > el.clientHeight + 1) return el;
      if ((ox === 'auto' || ox === 'scroll') && el.scrollWidth > el.clientWidth + 1) return el;
      el = el.parentNode;
    }
    return null;
  }
  doc.addEventListener('touchmove', function (e) {
    if (e.touches && e.touches.length > 1) return;      // pincement (zoom d'accessibilité) laissé libre
    if (e.target && e.target.closest && e.target.closest('textarea,input,select,input[type=range],.cm-editor,.CodeMirror,[data-allow-touch]')) return;
    if (!scrollableAncestor(e.target)) { if (e.cancelable) e.preventDefault(); }
  }, { passive: false });

  // 4) Molette sur une zone non défilable : ne fait pas défiler la page
  doc.addEventListener('wheel', function (e) {
    if (e.ctrlKey) return;                                // zoom navigateur laissé libre
    if (!scrollableAncestor(e.target) && e.cancelable) e.preventDefault();
  }, { passive: false });
})(typeof window !== 'undefined' ? window : null, typeof document !== 'undefined' ? document : null);
