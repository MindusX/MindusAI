/* Comportements de la barre du haut publique (_public_nav.html) : identiques aux autres pages publiques. */
(function () {
  'use strict';
  var nav = document.getElementById('mainNav');
  if (nav) window.addEventListener('scroll', function () { nav.classList.toggle('scrolled', window.scrollY > 10); });

  var timer = null;
  document.querySelectorAll('.mega-menu-wrapper').forEach(function (wrapper) {
    var menu = document.querySelector('[data-menu-content="' + wrapper.getAttribute('data-menu') + '"]');
    if (!menu) return;
    wrapper.addEventListener('mouseenter', function () {
      clearTimeout(timer);
      document.querySelectorAll('.mega-menu.open').forEach(function (m) { if (m !== menu) m.classList.remove('open'); });
      menu.classList.add('open');
    });
    wrapper.addEventListener('mouseleave', function () {
      clearTimeout(timer);
      timer = setTimeout(function () { menu.classList.remove('open'); }, 200);
    });
  });

  // 20 languages: [code, native name]. The backend maps each code to the matching DeepL code.
  var LANGS = [
    ['en', 'English'], ['es', 'Español'], ['fr', 'Français'], ['de', 'Deutsch'],
    ['pt', 'Português'], ['it', 'Italiano'], ['nl', 'Nederlands'], ['pl', 'Polski'],
    ['ru', 'Русский'], ['uk', 'Українська'], ['tr', 'Türkçe'], ['ja', '日本語'],
    ['ko', '한국어'], ['zh', '中文 (简体)'], ['id', 'Bahasa Indonesia'], ['ar', 'العربية'],
    ['sv', 'Svenska'], ['ro', 'Română'], ['cs', 'Čeština'], ['el', 'Ελληνικά']
  ];
  var ENDPOINT = '/api/translate/set-language';
  var current = (document.documentElement.getAttribute('lang') || 'en').toLowerCase().split('-')[0];
  var CHECK = '<svg class="lang-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';
  var switches = Array.prototype.slice.call(document.querySelectorAll('.lang-switch'));

  function esc(s) {
    return s.replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function options(sw) { return Array.prototype.slice.call(sw.querySelectorAll('.lang-option')); }

  function openCard(sw) {
    switches.forEach(function (other) { if (other !== sw) closeCard(other, false); });
    sw.classList.add('open');
    sw.querySelector('.lang-btn').setAttribute('aria-expanded', 'true');
    var selected = sw.querySelector('.lang-option[aria-selected="true"]') || options(sw)[0];
    if (selected) {
      selected.scrollIntoView({ block: 'nearest' });
      selected.focus({ preventScroll: true });
    }
  }

  function closeCard(sw, returnFocus) {
    if (!sw.classList.contains('open')) return;
    sw.classList.remove('open');
    var btn = sw.querySelector('.lang-btn');
    btn.setAttribute('aria-expanded', 'false');
    if (returnFocus) btn.focus();
  }

  function choose(code, sw) {
    if (!code) return;
    if (code === current) { closeCard(sw, true); return; }
    var status = sw.querySelector('.lang-status');
    status.hidden = true;
    sw.classList.add('is-busy');
    fetch(ENDPOINT, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ language: code })
    }).then(function (res) {
      if (!res.ok) throw new Error('HTTP ' + res.status);
      window.location.reload();
    }).catch(function () {
      sw.classList.remove('is-busy');
      status.textContent = 'Could not change the language. Try again.';
      status.hidden = false;
    });
  }

  switches.forEach(function (sw) {
    var btn = sw.querySelector('.lang-btn');
    var card = sw.querySelector('.lang-card');

    card.innerHTML =
      '<p class="lang-status" role="status" aria-live="polite" hidden></p>' +
      '<div role="listbox" aria-label="Language">' +
      LANGS.map(function (l) {
        return '<button type="button" role="option" class="lang-option" data-lang="' + l[0] +
               '" lang="' + l[0] + '" aria-selected="' + (l[0] === current) + '">' +
               '<span>' + esc(l[1]) + '</span>' + CHECK + '</button>';
      }).join('') +
      '</div>';

    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      if (sw.classList.contains('open')) closeCard(sw, false); else openCard(sw);
    });

    card.addEventListener('click', function (e) {
      var opt = e.target.closest('.lang-option');
      if (opt) choose(opt.getAttribute('data-lang'), sw);
    });

    sw.addEventListener('keydown', function (e) {
      var isOpen = sw.classList.contains('open');
      if (e.key === 'Escape' && isOpen) { e.preventDefault(); closeCard(sw, true); return; }
      if (e.key === 'ArrowDown' && !isOpen && document.activeElement === btn) { e.preventDefault(); openCard(sw); return; }
      if (!isOpen) return;
      var opts = options(sw);
      var i = opts.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') { e.preventDefault(); opts[Math.min(i + 1, opts.length - 1)].focus(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); opts[Math.max(i - 1, 0)].focus(); }
      else if (e.key === 'Home') { e.preventDefault(); opts[0].focus(); }
      else if (e.key === 'End') { e.preventDefault(); opts[opts.length - 1].focus(); }
      else if (e.key === 'Tab') { closeCard(sw, false); }
    });
  });

  document.addEventListener('click', function (e) {
    switches.forEach(function (sw) { if (!sw.contains(e.target)) closeCard(sw, false); });
  });
  if (window.lucide) window.lucide.createIcons();
})();
