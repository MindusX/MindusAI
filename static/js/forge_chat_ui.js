/*!
 * forge_chat_ui.js — Interface du chat Mindus Forge (objet global `ForgeChat`)
 *
 * Ce fichier est chargé par templates/mindus_forge.html (<script src="/static/js/forge_chat_ui.js">).
 * Sans lui, `ForgeChat` n'existe pas : le flux de l'IA est bien reçu par le serveur mais
 * la page ne peut ni le lire ni l'afficher (bulle de réponse vide).
 *
 * API utilisée par mindus_forge.html :
 *   ForgeChat.readNdjson(response, onEvent)      lit le flux NDJSON de /api/gemini/chat/agent/stream
 *   ForgeChat.codeBlocks(markdown)               blocs de code (même INCOMPLETS pendant le streaming)
 *   ForgeChat.renderAssistantHtml(md, opts)      HTML sûr : texte Markdown + cartes fichier cliquables
 *   ForgeChat.fileMeta(name, lang)               {lang, pretty, badge, color}
 *   ForgeChat.formatSize(bytes) / extOf(name) / cmMode(lang)
 *
 * Dépendances OPTIONNELLES (chargées par la page) : marked, DOMPurify.
 * Si elles sont absentes (CDN bloqué), un rendu minimal et sûr prend le relais :
 * la réponse de l'IA s'affiche TOUJOURS.
 */
(function (global) {
  'use strict';

  // ------------------------------------------------------------------
  // Outils
  // ------------------------------------------------------------------
  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function extOf(name) {
    var base = String(name || '').split(/[\\/]/).pop();
    var i = base.lastIndexOf('.');
    if (i <= 0 || i === base.length - 1) return '';
    return base.slice(i + 1).toLowerCase();
  }

  function formatSize(bytes) {
    var n = Number(bytes) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10240 ? 1 : 0).replace(/\.0$/, '') + ' KB';
    return (n / (1024 * 1024)).toFixed(1).replace(/\.0$/, '') + ' MB';
  }

  // ------------------------------------------------------------------
  // Langages / types de fichiers
  // ------------------------------------------------------------------
  var ALIASES = {
    py: 'python', python3: 'python', js: 'javascript', node: 'javascript', mjs: 'javascript', cjs: 'javascript',
    ts: 'typescript', sh: 'shell', bash: 'shell', zsh: 'shell', shell: 'shell', console: 'shell',
    terminal: 'shell', cmd: 'shell', powershell: 'shell', ps1: 'shell', yml: 'yaml', md: 'markdown',
    htm: 'html', vue: 'html', svelte: 'html', 'c++': 'cpp', cc: 'cpp', cxx: 'cpp', hpp: 'cpp',
    'c#': 'csharp', cs: 'csharp', golang: 'go', rs: 'rust', rb: 'ruby', kt: 'kotlin', jsonc: 'json',
    json5: 'json', text: 'text', txt: 'text', plain: 'text', plaintext: 'text', docker: 'dockerfile',
    postgres: 'sql', postgresql: 'sql', mysql: 'sql', sqlite: 'sql', scss: 'css', sass: 'css', less: 'css',
    h: 'c', svg: 'xml', toml: 'ini', env: 'ini', conf: 'ini', cfg: 'ini', jinja: 'html', jinja2: 'html'
  };

  // lang canonique -> infos d'affichage
  var LANGS = {
    python:     { pretty: 'Python',      badge: 'PY',   color: '#3776ab', ext: 'py',   cm: 'python' },
    javascript: { pretty: 'JavaScript',  badge: 'JS',   color: '#c9a30c', ext: 'js',   cm: 'javascript' },
    jsx:        { pretty: 'React JSX',   badge: 'JSX',  color: '#0e9ec2', ext: 'jsx',  cm: 'javascript' },
    typescript: { pretty: 'TypeScript',  badge: 'TS',   color: '#3178c6', ext: 'ts',   cm: { name: 'javascript', typescript: true } },
    tsx:        { pretty: 'React TSX',   badge: 'TSX',  color: '#3178c6', ext: 'tsx',  cm: { name: 'javascript', typescript: true } },
    json:       { pretty: 'JSON',        badge: 'JSON', color: '#7c7c85', ext: 'json', cm: { name: 'javascript', json: true } },
    html:       { pretty: 'HTML',        badge: 'HTML', color: '#e34f26', ext: 'html', cm: 'htmlmixed' },
    css:        { pretty: 'CSS',         badge: 'CSS',  color: '#2965f1', ext: 'css',  cm: 'css' },
    xml:        { pretty: 'XML',         badge: 'XML',  color: '#8a5cf6', ext: 'xml',  cm: 'xml' },
    shell:      { pretty: 'Shell',       badge: 'SH',   color: '#3f9b3f', ext: 'sh',   cm: 'shell' },
    yaml:       { pretty: 'YAML',        badge: 'YML',  color: '#cb171e', ext: 'yml',  cm: 'yaml' },
    markdown:   { pretty: 'Markdown',    badge: 'MD',   color: '#4b5563', ext: 'md',   cm: 'markdown' },
    sql:        { pretty: 'SQL',         badge: 'SQL',  color: '#d9822b', ext: 'sql',  cm: 'text/x-sql' },
    php:        { pretty: 'PHP',         badge: 'PHP',  color: '#777bb4', ext: 'php',  cm: 'php' },
    java:       { pretty: 'Java',        badge: 'JAVA', color: '#e76f00', ext: 'java', cm: 'text/x-java' },
    kotlin:     { pretty: 'Kotlin',      badge: 'KT',   color: '#7f52ff', ext: 'kt',   cm: 'text/x-kotlin' },
    c:          { pretty: 'C',           badge: 'C',    color: '#5c6bc0', ext: 'c',    cm: 'text/x-csrc' },
    cpp:        { pretty: 'C++',         badge: 'C++',  color: '#00599c', ext: 'cpp',  cm: 'text/x-c++src' },
    csharp:     { pretty: 'C#',          badge: 'C#',   color: '#68217a', ext: 'cs',   cm: 'text/x-csharp' },
    go:         { pretty: 'Go',          badge: 'GO',   color: '#00a7c7', ext: 'go',   cm: null },
    rust:       { pretty: 'Rust',        badge: 'RS',   color: '#b7410e', ext: 'rs',   cm: null },
    ruby:       { pretty: 'Ruby',        badge: 'RB',   color: '#cc342d', ext: 'rb',   cm: null },
    swift:      { pretty: 'Swift',       badge: 'SWF',  color: '#f05138', ext: 'swift', cm: null },
    dart:       { pretty: 'Dart',        badge: 'DART', color: '#0175c2', ext: 'dart', cm: null },
    dockerfile: { pretty: 'Dockerfile',  badge: 'DKR',  color: '#2496ed', ext: 'Dockerfile', cm: 'shell' },
    ini:        { pretty: 'Config',      badge: 'CFG',  color: '#6b7280', ext: 'ini',  cm: null },
    text:       { pretty: 'Text',        badge: 'TXT',  color: '#6b7280', ext: 'txt',  cm: null },
    // fichiers non-code (pièces jointes de l'utilisateur)
    pdf:        { pretty: 'PDF',         badge: 'PDF',  color: '#e5252a', ext: 'pdf',  cm: null },
    docx:       { pretty: 'Word',        badge: 'DOC',  color: '#2b579a', ext: 'docx', cm: null },
    archive:    { pretty: 'Archive',     badge: 'ZIP',  color: '#8b6f47', ext: 'zip',  cm: null },
    image:      { pretty: 'Image',       badge: 'IMG',  color: '#a855f7', ext: 'png',  cm: null }
  };

  // extension -> lang canonique (quand elle diffère de l'alias direct)
  var EXT_TO_LANG = {
    py: 'python', pyw: 'python', js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'jsx',
    ts: 'typescript', tsx: 'tsx', json: 'json', jsonc: 'json', html: 'html', htm: 'html', vue: 'html',
    svelte: 'html', jinja: 'html', css: 'css', scss: 'css', sass: 'css', less: 'css', xml: 'xml', svg: 'xml',
    sh: 'shell', bash: 'shell', zsh: 'shell', ps1: 'shell', bat: 'shell', yml: 'yaml', yaml: 'yaml',
    md: 'markdown', markdown: 'markdown', sql: 'sql', php: 'php', java: 'java', kt: 'kotlin', c: 'c', h: 'c',
    cpp: 'cpp', cc: 'cpp', cxx: 'cpp', hpp: 'cpp', cs: 'csharp', go: 'go', rs: 'rust', rb: 'ruby',
    swift: 'swift', dart: 'dart', ini: 'ini', toml: 'ini', env: 'ini', conf: 'ini', cfg: 'ini',
    txt: 'text', log: 'text', csv: 'text', pdf: 'pdf', docx: 'docx', doc: 'docx', zip: 'archive',
    tar: 'archive', gz: 'archive', rar: 'archive', png: 'image', jpg: 'image', jpeg: 'image',
    gif: 'image', webp: 'image', bmp: 'image', ico: 'image'
  };

  function canonLang(lang) {
    var l = String(lang || '').trim().toLowerCase();
    if (!l) return '';
    if (LANGS[l]) return l;
    if (ALIASES[l]) return ALIASES[l];
    if (EXT_TO_LANG[l]) return EXT_TO_LANG[l];
    return l;
  }

  function fileMeta(name, lang) {
    var base = String(name || '').split(/[\\/]/).pop();
    var fromName = '';
    if (/^dockerfile$/i.test(base)) fromName = 'dockerfile';
    else fromName = EXT_TO_LANG[extOf(base)] || '';

    var key = canonLang(lang);
    // un lang explicite fiable gagne ; sinon on déduit du nom de fichier
    var canonical = (key && LANGS[key]) ? key : (fromName || key || 'text');
    var info = LANGS[canonical];
    if (!info) {
      var up = (canonical || 'FILE').toUpperCase();
      return { lang: canonical || 'text', pretty: canonical ? (canonical.charAt(0).toUpperCase() + canonical.slice(1)) : 'File',
               badge: up.slice(0, 4), color: '#6b7280' };
    }
    return { lang: canonical, pretty: info.pretty, badge: info.badge, color: info.color };
  }

  function cmMode(lang) {
    var info = LANGS[canonLang(lang)];
    return info ? info.cm : null;
  }

  // ------------------------------------------------------------------
  // Analyse Markdown : blocs de code (complets ou en cours d'écriture)
  // ------------------------------------------------------------------
  var OPEN_RE = /^ {0,3}(`{3,}|~{3,})(.*)$/;
  var NAME_LINE_RE = /^\s*(?:#{1,6}\s*)?(?:\*\*|__|`)?\s*(?:file(?:name)?|fichier|archivo|chemin|path)?\s*:?\s*(?:\*\*|__|`)?\s*([\w@.\-\/\\]+\.[A-Za-z0-9]{1,8})\s*(?:\*\*|__|`)?\s*:?\s*$/i;

  function parseInfo(info) {
    var out = { lang: '', name: '' };
    var s = String(info || '').trim();
    if (!s) return out;

    var kv = /(?:^|\s)(?:title|filename|file|path)\s*=\s*["']?([^"'\s]+)["']?/i.exec(s);
    if (kv) { out.name = kv[1]; s = s.replace(kv[0], ' ').trim(); }

    var first = s.split(/\s+/)[0] || '';
    var rest = s.slice(first.length).trim();

    if (first.indexOf(':') > 0 || first.charAt(0) === ':') {
      // python:app.py  /  :app.py
      var i = first.indexOf(':');
      out.lang = first.slice(0, i);
      if (!out.name) out.name = first.slice(i + 1) + (rest ? ' ' + rest : '');
      out.name = out.name.trim();
    } else if (/\.[A-Za-z0-9]{1,8}$/.test(first) && !LANGS[first.toLowerCase()] && !ALIASES[first.toLowerCase()]) {
      // ```app.py
      if (!out.name) out.name = first;
    } else {
      out.lang = first;
      if (!out.name && rest) {
        var tok = rest.split(/\s+/)[0];
        if (/[\/.]/.test(tok)) out.name = tok;     // ```python app.py
      }
    }
    out.name = out.name.replace(/^["'`]|["'`]$/g, '').trim();
    return out;
  }

  function parse(content) {
    var src = String(content == null ? '' : content).replace(/\r\n?/g, '\n');
    var lines = src.split('\n');
    var blocks = [];
    var parts = [];     // chaînes de texte ou { block: index }
    var buf = [];
    var i = 0;

    function flush() {
      if (buf.length) { parts.push(buf.join('\n')); buf = []; }
    }

    while (i < lines.length) {
      var m = OPEN_RE.exec(lines[i]);
      // une « fence » ``` ne peut pas contenir de backtick dans sa ligne d'info (ex. ```code``` en ligne)
      if (!m || (m[1].charAt(0) === '`' && m[2].indexOf('`') !== -1)) {
        buf.push(lines[i]); i++; continue;
      }

      var fenceChar = m[1].charAt(0);
      var fenceLen = m[1].length;
      var info = parseInfo(m[2]);

      // nom donné sur la ligne juste avant le bloc (« **app.py** », « Fichier : app.py »)
      if (!info.name) {
        var k = buf.length - 1, skipped = 0;
        while (k >= 0 && !buf[k].trim() && skipped < 2) { k--; skipped++; }
        if (k >= 0) {
          var nm = NAME_LINE_RE.exec(buf[k]);
          if (nm) { info.name = nm[1]; buf.splice(k, buf.length - k); }
        }
      }

      // recherche de la fermeture
      var closeRe = new RegExp('^ {0,3}\\' + fenceChar + '{' + fenceLen + ',}\\s*$');
      var j = i + 1, closed = false;
      while (j < lines.length) {
        if (closeRe.test(lines[j])) { closed = true; break; }
        j++;
      }
      var codeLines = lines.slice(i + 1, closed ? j : lines.length);

      // pendant le streaming : « `` » ou « ` » tapé à moitié à la fin ne fait pas partie du code
      if (!closed && codeLines.length && /^ {0,3}[`~]{1,2}$/.test(codeLines[codeLines.length - 1])) codeLines.pop();

      var code = codeLines.join('\n');
      var lang = canonLang(info.lang);
      var meta = fileMeta(info.name, lang);
      var idx = blocks.length;
      var name = info.name;
      if (!name) {
        var def = LANGS[meta.lang] ? LANGS[meta.lang].ext : 'txt';
        name = (def === 'Dockerfile') ? 'Dockerfile' : ('snippet-' + (idx + 1) + '.' + def);
      }

      flush();
      parts.push({ block: idx });
      blocks.push({
        index: idx,
        name: name,
        lang: meta.lang,
        code: code,
        lines: code.length ? code.split('\n').length : 0,
        complete: closed
      });

      i = closed ? j + 1 : lines.length;
    }
    flush();
    return { blocks: blocks, parts: parts };
  }

  function codeBlocks(content) {
    try { return parse(content).blocks; } catch (e) { return []; }
  }

  // ------------------------------------------------------------------
  // Libellés (langue de l'interface)
  // ------------------------------------------------------------------
  var LABELS = {
    fr: { lines: 'lignes', writing: 'Écriture', open: 'Ouvrir' },
    es: { lines: 'líneas', writing: 'Escribiendo', open: 'Abrir' },
    en: { lines: 'lines', writing: 'Writing', open: 'Open' }
  };
  var customLabels = null;

  function labels(opts) {
    if (opts && opts.labels) return Object.assign({}, LABELS.en, opts.labels);
    if (customLabels) return Object.assign({}, LABELS.en, customLabels);
    var l = 'en';
    try { l = ((document.documentElement.lang || navigator.language || 'en') + '').slice(0, 2).toLowerCase(); } catch (e) {}
    return LABELS[l] || LABELS.en;
  }

  // ------------------------------------------------------------------
  // Rendu : Markdown -> HTML sûr, blocs de code -> cartes
  // ------------------------------------------------------------------
  var ARROW_SVG = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 17 17 7M8 7h9v9"/></svg>';

  function cardHtml(block, L) {
    var meta = fileMeta(block.name, block.lang);
    var writing = !block.complete;
    var sub = meta.pretty + (block.lines ? ' · ' + block.lines + ' ' + L.lines : '');
    var action = writing
      ? '<span class="fc-spinner"></span><span class="fc-action-text">' + escapeHtml(L.writing) + '</span>'
      : ARROW_SVG;
    return '<button type="button" class="fc-card' + (writing ? ' is-writing' : '') + '" data-fc-open="' + block.index +
      '" aria-label="' + escapeHtml(block.name) + '">' +
      '<span class="fc-badge" style="--fc-color:' + escapeHtml(meta.color) + '"><span>' + escapeHtml(meta.badge) + '</span></span>' +
      '<span class="fc-meta"><span class="fc-name">' + escapeHtml(block.name) + '</span>' +
      '<span class="fc-sub">' + escapeHtml(sub) + '</span></span>' +
      '<span class="fc-action">' + action + '</span></button>';
  }

  // --- rendu minimal (utilisé seulement si marked ou DOMPurify manquent) ---
  function inlineMd(s) {
    var t = escapeHtml(s);
    t = t.replace(/`([^`\n]+)`/g, '<code>$1</code>');
    t = t.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    t = t.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
      '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    return t;
  }

  function miniMarkdown(text) {
    var out = [], list = null, para = [];
    function endPara() { if (para.length) { out.push('<p>' + para.join('<br>') + '</p>'); para = []; } }
    function endList() { if (list) { out.push('</' + list + '>'); list = null; } }
    String(text).split('\n').forEach(function (raw) {
      var line = raw.replace(/\s+$/, '');
      var h = /^(#{1,6})\s+(.*)$/.exec(line);
      var ul = /^\s*[-*+]\s+(.*)$/.exec(line);
      var ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
      if (!line.trim()) { endPara(); endList(); return; }
      if (h) { endPara(); endList(); out.push('<h' + h[1].length + '>' + inlineMd(h[2]) + '</h' + h[1].length + '>'); return; }
      if (/^\s*([-*_])\1{2,}\s*$/.test(line)) { endPara(); endList(); out.push('<hr>'); return; }
      if (ul || ol) {
        endPara();
        var tag = ul ? 'ul' : 'ol';
        if (list !== tag) { endList(); out.push('<' + tag + '>'); list = tag; }
        out.push('<li>' + inlineMd((ul || ol)[1]) + '</li>');
        return;
      }
      endList();
      para.push(inlineMd(line));
    });
    endPara(); endList();
    return out.join('');
  }

  var purifyHooked = false;
  function hookPurify(DP) {
    if (purifyHooked || !DP || !DP.addHook) return;
    purifyHooked = true;
    DP.addHook('afterSanitizeAttributes', function (node) {
      if (node.tagName === 'A') {
        node.setAttribute('target', '_blank');
        node.setAttribute('rel', 'noopener noreferrer');
      }
    });
  }

  function markdownToSafeHtml(text) {
    var M = global.marked;
    var DP = global.DOMPurify;
    if (M && DP && typeof DP.sanitize === 'function') {
      try {
        hookPurify(DP);
        var opts = { gfm: true, breaks: true };
        var raw = (typeof M.parse === 'function') ? M.parse(text, opts) : (typeof M === 'function' ? M(text, opts) : null);
        if (typeof raw === 'string') return DP.sanitize(raw);
      } catch (e) { /* on retombe sur le rendu minimal */ }
    }
    return miniMarkdown(text);
  }

  function renderAssistantHtml(content, opts) {
    try {
      var L = labels(opts);
      var parsed = parse(content);
      var text = parsed.parts.map(function (p) {
        return (typeof p === 'string') ? p : ('\n\nFCBLOCK' + p.block + 'END\n\n');
      }).join('\n');

      var html = markdownToSafeHtml(text);
      html = html.replace(/<p>\s*FCBLOCK(\d+)END\s*<\/p>|FCBLOCK(\d+)END/g, function (all, a, b) {
        var block = parsed.blocks[parseInt(a != null ? a : b, 10)];
        return block ? cardHtml(block, L) : '';
      });
      return html;
    } catch (err) {
      // JAMAIS de bulle vide : au pire, on affiche le texte brut
      try { console.error('[ForgeChat] rendu impossible:', err); } catch (e) {}
      return '<p style="white-space:pre-wrap">' + escapeHtml(content) + '</p>';
    }
  }

  // ------------------------------------------------------------------
  // Liens cliquables dans un texte brut (message de l'utilisateur) : HTML sûr, liens en bleu (classe chat-link)
  // ------------------------------------------------------------------
  function linkifyText(text) {
    var esc = escapeHtml(String(text == null ? '' : text));
    return esc.replace(/\b((?:https?:\/\/|www\.)[^\s<]+)/gi, function (m) {
      var url = m, tail = '';
      var t = /(?:[.,:!?)\]'»]|&quot;|&#39;|&#x27;)+$/.exec(url);   // ponctuation de fin de phrase : hors du lien
      if (t) { tail = t[0]; url = url.slice(0, url.length - tail.length); }
      if (!url) return m;
      var href = /^www\./i.test(url) ? 'https://' + url : url;
      return '<a href="' + href + '" target="_blank" rel="noopener noreferrer" class="chat-link">' + url + '</a>' + tail;
    });
  }

  // ------------------------------------------------------------------
  // Copie dans le presse-papiers (fonctionne aussi en HTTP / anciens navigateurs mobiles)
  // ------------------------------------------------------------------
  function legacyCopy(text) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, ta.value.length);
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return !!ok;
    } catch (e) { return false; }
  }

  function copyText(text) {
    text = String(text == null ? '' : text);
    var nav = global.navigator;
    if (nav && nav.clipboard && nav.clipboard.writeText && global.isSecureContext) {
      return nav.clipboard.writeText(text).then(function () { return true; }, function () { return legacyCopy(text); });
    }
    return Promise.resolve(legacyCopy(text));
  }

  // ------------------------------------------------------------------
  // Flux NDJSON (une ligne JSON par événement)
  // ------------------------------------------------------------------
  function dispatchLine(line, onEvent) {
    var s = line.trim();
    if (!s) return;
    var ev;
    try { ev = JSON.parse(s); } catch (e) { return; }   // ligne tronquée ou invalide : ignorée
    if (ev && typeof ev === 'object') onEvent(ev);
  }

  async function readNdjson(response, onEvent) {
    if (typeof onEvent !== 'function') onEvent = function () {};

    // Navigateurs sans streaming : on lit tout puis on rejoue les événements
    if (!response.body || typeof response.body.getReader !== 'function') {
      var all = await response.text();
      all.split('\n').forEach(function (l) { dispatchLine(l, onEvent); });
      return;
    }

    var reader = response.body.getReader();
    var decoder = new TextDecoder('utf-8');
    var buffer = '';
    for (;;) {
      var chunk = await reader.read();
      if (chunk.done) break;
      buffer += decoder.decode(chunk.value, { stream: true });
      var nl;
      while ((nl = buffer.indexOf('\n')) >= 0) {
        var line = buffer.slice(0, nl);
        buffer = buffer.slice(nl + 1);
        dispatchLine(line, onEvent);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatchLine(buffer, onEvent);
  }

  // ------------------------------------------------------------------
  // Export
  // ------------------------------------------------------------------
  global.ForgeChat = {
    version: '1.1.0',
    readNdjson: readNdjson,
    codeBlocks: codeBlocks,
    renderAssistantHtml: renderAssistantHtml,
    linkifyText: linkifyText,
    copyText: copyText,
    fileMeta: fileMeta,
    formatSize: formatSize,
    extOf: extOf,
    cmMode: cmMode,
    escapeHtml: escapeHtml,
    setLabels: function (obj) { customLabels = obj || null; }
  };
})(typeof window !== 'undefined' ? window : globalThis);
