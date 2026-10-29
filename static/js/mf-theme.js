/* ============================================================
   MINDUS — THÈME SOMBRE / CLAIR + MENU DE LA CARTE PROFIL
   Chargé sur toutes les pages accessibles après connexion.

   - Thème : défaut sombre ; localStorage ('mindus_theme') ;
     synchronisé dans la base (PUT /api/user/ui-theme) pour l'utilisateur connecté.
   - Menu : un clic sur la carte profil de la barre latérale ouvre une petite carte
     (Mode sombre/clair · Voir le profil · Télécharger l'application).
   - API publique : window.MFTheme.get() / set('dark'|'light') / toggle()
     + événement window 'mindus:themechange' ({detail:{theme}}).
   ============================================================ */
(function () {
  'use strict';
  if (window.MFTheme) return;

  var KEY = 'mindus_theme', PEND = 'mindus_theme_pending', API = '/api/user/ui-theme';
  var root = document.documentElement;
  var boot = window.__MF_THEME_BOOT || { logged: false, server: '' };
  var L = window.MF_I18N || {};
  var animTimer = null;

  function txt(k, fallback) { return (L && L[k]) || fallback; }
  function ok(v) { return v === 'dark' || v === 'light'; }
  function current() { return root.getAttribute('data-theme') === 'light' ? 'light' : 'dark'; }
  function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }
  function lsDel(k) { try { localStorage.removeItem(k); } catch (e) {} }

  /* ---------------- Thème ---------------- */
  function paint(t) {
    root.setAttribute('data-theme', t);
    root.style.colorScheme = t;
    /* certaines pages (Mindus Forge) utilisent aussi la classe .dark */
    root.classList.toggle('dark', t === 'dark');
    var metas = document.querySelectorAll('meta[name="theme-color"]');
    for (var i = 0; i < metas.length; i++) metas[i].setAttribute('content', t === 'light' ? '#f4f7f3' : '#0a0a0a');
    refreshMenus();
    try { window.dispatchEvent(new CustomEvent('mindus:themechange', { detail: { theme: t } })); } catch (e) {}
  }

  /* Enregistre dans la base (si connecté). En cas d'échec réseau : choix « en attente », renvoyé au prochain chargement. */
  function push(t) {
    if (!boot.logged) return;
    try {
      fetch(API, {
        method: 'PUT', credentials: 'same-origin', keepalive: true,
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify({ theme: t })
      }).then(function (r) {
        if (r.ok) { if (lsGet(PEND) === t) lsDel(PEND); }
        else if (r.status === 401) { boot.logged = false; lsDel(PEND); }
        else { lsSet(PEND, t); }
      }).catch(function () { lsSet(PEND, t); });
    } catch (e) { lsSet(PEND, t); }
  }

  function setTheme(t, animate) {
    if (!ok(t)) return;
    if (animate !== false) {
      root.classList.add('mf-theme-anim');
      clearTimeout(animTimer);
      animTimer = setTimeout(function () { root.classList.remove('mf-theme-anim'); }, 380);
    }
    paint(t);
    lsSet(KEY, t);
    if (boot.logged) { lsSet(PEND, t); push(t); }
  }
  function toggle() { setTheme(current() === 'dark' ? 'light' : 'dark'); }

  /* ---------------- Menu de la carte profil ---------------- */
  var ICON = {
    sun: '<svg class="mf-pm-ic ic-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>',
    moon: '<svg class="mf-pm-ic ic-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>',
    user: '<svg class="mf-pm-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
    download: '<svg class="mf-pm-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg>',
    settings: '<svg class="mf-pm-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>'
  };

  var openCard = null;
  var menus = [];
  var standalone = (window.matchMedia && matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;

  function themeLabel() { return current() === 'light' ? txt('light', 'Light mode') : txt('dark', 'Dark mode'); }

  function refreshMenus() {
    var next = current() === 'dark' ? txt('toLight', 'Switch to light mode') : txt('toDark', 'Switch to dark mode');
    for (var i = 0; i < menus.length; i++) {
      var m = menus[i];
      if (m.label) m.label.textContent = themeLabel();
      if (m.themeBtn) {
        m.themeBtn.setAttribute('aria-checked', current() === 'light' ? 'true' : 'false');
        m.themeBtn.setAttribute('title', next);
      }
    }
  }

  function closeMenu() {
    if (!openCard) return;
    openCard.classList.remove('mf-pm-open');
    openCard.setAttribute('aria-expanded', 'false');
    openCard = null;
  }
  function openMenu(card) {
    if (openCard && openCard !== card) closeMenu();
    card.classList.add('mf-pm-open');
    card.setAttribute('aria-expanded', 'true');
    openCard = card;
  }

  function el(tag, cls, html) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (html != null) n.innerHTML = html;
    return n;
  }

  function buildMenu(card) {
    if (!card || card.__mfPm) return;
    card.__mfPm = true;
    card.classList.add('mf-pm-card');
    card.setAttribute('role', 'button');
    if (!card.hasAttribute('tabindex')) card.setAttribute('tabindex', '0');
    card.setAttribute('aria-haspopup', 'menu');
    card.setAttribute('aria-expanded', 'false');
    if (!card.hasAttribute('aria-label')) card.setAttribute('aria-label', txt('account', 'Account menu'));

    var cs = window.getComputedStyle(card);
    if (cs.position === 'static') card.style.position = 'relative';

    var menu = el('div', 'mf-pm notranslate');
    menu.setAttribute('translate', 'no');
    menu.setAttribute('role', 'menu');
    if (card.getAttribute('data-mf-pm-dir') === 'up') menu.classList.add('mf-pm--up');

    /* 1) Mode sombre / clair */
    var themeBtn = el('button', 'mf-pm-item mf-pm-theme',
      ICON.sun + ICON.moon + '<span class="mf-pm-label"></span><span class="mf-pm-switch" aria-hidden="true"></span>');
    themeBtn.type = 'button';
    themeBtn.setAttribute('role', 'menuitemcheckbox');
    themeBtn.addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); toggle(); });
    menu.appendChild(themeBtn);

    menu.appendChild(el('div', 'mf-pm-sep'));

    /* 2) Voir le profil */
    var prof = el('a', 'mf-pm-item', ICON.user + '<span class="mf-pm-label"></span>');
    prof.href = '/profile';
    prof.setAttribute('role', 'menuitem');
    prof.querySelector('.mf-pm-label').textContent = txt('viewProfile', 'View profile');
    menu.appendChild(prof);

    /* 2 bis) action propre à la page (ex. Mindus Forge : réglages du profil) */
    if (card.getAttribute('data-mf-pm-extra') === 'settings') {
      var ex = el('button', 'mf-pm-item', ICON.settings + '<span class="mf-pm-label"></span>');
      ex.type = 'button';
      ex.setAttribute('role', 'menuitem');
      ex.querySelector('.mf-pm-label').textContent = txt('settings', 'Profile settings');
      ex.addEventListener('click', function (e) {
        e.preventDefault(); e.stopPropagation(); closeMenu();
        try { window.dispatchEvent(new CustomEvent('mindus:profile-settings')); } catch (err) {}
      });
      menu.appendChild(ex);
    }

    /* 3) Télécharger l'application (masqué si l'app est déjà installée) */
    if (!standalone) {
      var dl = el('a', 'mf-pm-item mf-pm-download', ICON.download + '<span class="mf-pm-label"></span>');
      dl.href = '/download';
      dl.setAttribute('role', 'menuitem');
      dl.querySelector('.mf-pm-label').textContent = txt('download', 'Download the app');
      menu.appendChild(dl);
    }

    card.appendChild(menu);
    card.appendChild(el('span', 'mf-pm-chevron', ICON.chevron));

    menus.push({ card: card, menu: menu, themeBtn: themeBtn, label: themeBtn.querySelector('.mf-pm-label') });

    /* clic / clavier sur la carte */
    card.addEventListener('click', function (e) {
      if (menu.contains(e.target)) return;                              /* clic dans le menu : géré par ses boutons */
      if (e.target.closest && e.target.closest('.lang-switch-mini')) return;   /* le sélecteur de langue garde son comportement */
      e.preventDefault();
      if (card.classList.contains('mf-pm-open')) closeMenu(); else openMenu(card);
    });
    card.addEventListener('keydown', function (e) {
      if (e.target !== card) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        if (card.classList.contains('mf-pm-open')) closeMenu(); else openMenu(card);
      } else if (e.key === 'Escape') { closeMenu(); }
    });
    menu.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { closeMenu(); card.focus(); }
    });
    refreshMenus();
  }

  function scan() {
    var cards = document.querySelectorAll('.sidebar-user, [data-mf-pm-card]');
    for (var i = 0; i < cards.length; i++) buildMenu(cards[i]);
  }

  document.addEventListener('click', function (e) {
    if (!openCard) return;
    if (openCard.contains(e.target)) return;
    closeMenu();
  }, true);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeMenu(); });
  /* le sélecteur de langue ouvre sa propre carte : on ferme le menu pour ne pas empiler deux cartes */
  document.addEventListener('click', function (e) {
    if (openCard && e.target.closest && e.target.closest('.lang-switch-mini') && openCard.contains(e.target)) closeMenu();
  });

  /* ---------------- Init ---------------- */
  window.MFTheme = { get: current, set: setTheme, toggle: toggle };
  paint(current());

  if (boot.logged) {
    var pend = lsGet(PEND), local = lsGet(KEY);
    if (ok(pend)) push(pend);                                   /* un choix n'avait pas pu être enregistré */
    else if (!ok(boot.server) && ok(local)) push(local);        /* 1re connexion : on envoie le choix local vers la base */
  }

  /* autres onglets / retour via le cache arrière-avant */
  window.addEventListener('storage', function (e) {
    if (e.key === KEY && ok(e.newValue) && e.newValue !== current()) paint(e.newValue);
  });
  window.addEventListener('pageshow', function (e) {
    if (!e.persisted) return;
    var v = lsGet(KEY);
    if (ok(v) && v !== current()) paint(v);
  });

  function init() {
    scan();
    try {
      var mo = new MutationObserver(function () { scan(); });
      mo.observe(document.body, { childList: true, subtree: true });
      /* on s'arrête d'observer après 15 s : les cartes sont rendues bien avant */
      setTimeout(function () { try { mo.disconnect(); } catch (e) {} }, 15000);
    } catch (e) {}
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
