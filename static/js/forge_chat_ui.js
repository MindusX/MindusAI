/*!
 * forge_chat_ui.js — Helpers de l'interface de chat Mindus Forge
 *
 *  - parseSegments()   : découpe un message en texte Markdown + blocs de code (même si le dernier bloc est en cours d'écriture)
 *  - renderAssistantHtml(): Markdown assaini, et chaque bloc de code devient une PETITE CARTE FICHIER cliquable
 *  - fileMeta()        : extension, couleur, libellé de langage d'un fichier
 *  - readNdjson()      : lit le flux d'événements envoyé par /api/gemini/chat/agent/stream
 *
 * Aucune dépendance obligatoire. `marked` et `DOMPurify` sont utilisés s'ils sont présents.
 */
(function (root) {
  'use strict';

  // ------------------------------------------------------------------ i18n minimal
  var I18N = {
    en: { open: 'Open', writing: 'Writing…', lines: 'lines', line: 'line', file: 'File', snippet: 'snippet' },
    fr: { open: 'Ouvrir', writing: 'Écriture…', lines: 'lignes', line: 'ligne', file: 'Fichier', snippet: 'extrait' },
    es: { open: 'Abrir', writing: 'Escribiendo…', lines: 'líneas', line: 'línea', file: 'Archivo', snippet: 'fragmento' }
  };
  function lang() {
    var l = ((root.document && root.document.documentElement.lang) || 'en').slice(0, 2).toLowerCase();
    return I18N[l] ? l : 'en';
  }
  function t(key) { return (I18N[lang()] || I18N.en)[key] || I18N.en[key] || key; }

  // ------------------------------------------------------------------ langages & extensions
  var LANG_ALIAS = {
    js: 'javascript', mjs: 'javascript', cjs: 'javascript', node: 'javascript', ts: 'typescript',
    py: 'python', python3: 'python', sh: 'bash', shell: 'bash', zsh: 'bash', console: 'bash', terminal: 'bash',
    yml: 'yaml', md: 'markdown', 'c++': 'cpp', 'c#': 'csharp', cs: 'csharp', rb: 'ruby', rs: 'rust',
    golang: 'go', kt: 'kotlin', htm: 'html', docker: 'dockerfile', jsonc: 'json', ps1: 'powershell', text: 'text', txt: 'text', plaintext: 'text'
  };
  var EXT_BY_LANG = {
    python: 'py', javascript: 'js', typescript: 'ts', jsx: 'jsx', tsx: 'tsx', html: 'html', css: 'css', scss: 'scss',
    json: 'json', yaml: 'yml', bash: 'sh', sql: 'sql', markdown: 'md', java: 'java', kotlin: 'kt', go: 'go', rust: 'rs',
    ruby: 'rb', php: 'php', csharp: 'cs', cpp: 'cpp', c: 'c', swift: 'swift', xml: 'xml', toml: 'toml', ini: 'ini',
    dockerfile: 'Dockerfile', vue: 'vue', svelte: 'svelte', powershell: 'ps1', text: 'txt', makefile: 'Makefile', dart: 'dart', lua: 'lua', r: 'r'
  };
  var LANG_BY_EXT = {
    py: 'python', js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'jsx', ts: 'typescript', tsx: 'tsx',
    html: 'html', htm: 'html', css: 'css', scss: 'scss', sass: 'scss', less: 'css', json: 'json', yml: 'yaml', yaml: 'yaml',
    sh: 'bash', bash: 'bash', zsh: 'bash', sql: 'sql', md: 'markdown', mdx: 'markdown', java: 'java', kt: 'kotlin', go: 'go',
    rs: 'rust', rb: 'ruby', php: 'php', cs: 'csharp', cpp: 'cpp', cc: 'cpp', hpp: 'cpp', c: 'c', h: 'c', swift: 'swift',
    xml: 'xml', svg: 'xml', toml: 'toml', ini: 'ini', cfg: 'ini', env: 'bash', vue: 'vue', svelte: 'svelte', ps1: 'powershell',
    txt: 'text', csv: 'text', log: 'text', dart: 'dart', lua: 'lua', r: 'r', tf: 'text'
  };
  var PRETTY = {
    python: 'Python', javascript: 'JavaScript', typescript: 'TypeScript', jsx: 'JSX', tsx: 'TSX', html: 'HTML', css: 'CSS',
    scss: 'SCSS', json: 'JSON', yaml: 'YAML', bash: 'Shell', sql: 'SQL', markdown: 'Markdown', java: 'Java', kotlin: 'Kotlin',
    go: 'Go', rust: 'Rust', ruby: 'Ruby', php: 'PHP', csharp: 'C#', cpp: 'C++', c: 'C', swift: 'Swift', xml: 'XML',
    toml: 'TOML', ini: 'INI', dockerfile: 'Dockerfile', vue: 'Vue', svelte: 'Svelte', powershell: 'PowerShell', text: 'Text',
    makefile: 'Makefile', dart: 'Dart', lua: 'Lua', r: 'R', image: 'Image'
  };
  var COLORS = {
    python: '#3776ab', javascript: '#d4b106', typescript: '#3178c6', jsx: '#149eca', tsx: '#3178c6', html: '#e34f26', css: '#2965f1',
    scss: '#c6538c', json: '#8a8a8f', yaml: '#cb171e', bash: '#3fa34d', sql: '#e38c00', markdown: '#6b7280', java: '#e76f00',
    kotlin: '#7f52ff', go: '#00add8', rust: '#b7410e', ruby: '#cc342d', php: '#777bb4', csharp: '#68217a', cpp: '#00599c',
    c: '#5c6bc0', swift: '#fa7343', xml: '#e37933', toml: '#9c4221', ini: '#6b7280', dockerfile: '#2496ed', vue: '#41b883',
    svelte: '#ff3e00', powershell: '#2c5aa0', text: '#6b7280', makefile: '#6d8086', dart: '#0175c2', lua: '#2c2d72', r: '#276dc3', image: '#a855f7'
  };
  var SPECIAL_FILES = { dockerfile: 'dockerfile', makefile: 'makefile', procfile: 'text', gemfile: 'ruby', '.env': 'bash', '.gitignore': 'text', '.dockerignore': 'text', license: 'text' };

  function normLang(l) {
    l = String(l || '').trim().toLowerCase();
    return LANG_ALIAS[l] || l;
  }
  function extOf(name) {
    var base = String(name || '').split('/').pop();
    var low = base.toLowerCase();
    if (SPECIAL_FILES[low] && low.indexOf('.') <= 0) return low.replace(/^\./, '');
    var i = base.lastIndexOf('.');
    return i > 0 ? base.slice(i + 1).toLowerCase() : '';
  }
  function langOfName(name) {
    var low = String(name || '').split('/').pop().toLowerCase();
    if (SPECIAL_FILES[low]) return SPECIAL_FILES[low];
    return LANG_BY_EXT[extOf(name)] || '';
  }

  function fileMeta(name, langHint) {
    var ext = extOf(name);
    var lg = normLang(langHint) || langOfName(name) || 'text';
    var badge = (ext || (EXT_BY_LANG[lg] || lg)).replace(/^\./, '');
    badge = badge.length > 4 ? badge.slice(0, 4) : badge;
    return {
      ext: ext,
      lang: lg,
      pretty: PRETTY[lg] || (lg ? lg.charAt(0).toUpperCase() + lg.slice(1) : 'Text'),
      color: COLORS[lg] || '#6b7280',
      badge: badge.toUpperCase()
    };
  }

  function formatSize(bytes) {
    bytes = Number(bytes) || 0;
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(bytes < 10240 ? 1 : 0) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
  }

  // ------------------------------------------------------------------ détection de chemin de fichier
  var BARE_LANG_WORDS = /^(python|javascript|typescript|bash|shell|html|css|json|yaml|sql|text|markdown|java|go|rust|ruby|php|c|cpp|csharp|xml|jsx|tsx|vue|diff|console|terminal|plaintext)$/i;

  function looksLikePath(s) {
    s = String(s || '').trim();
    if (!s || s.length > 120 || /\s/.test(s) || /:\/\//.test(s)) return false;
    if (BARE_LANG_WORDS.test(s)) return false;
    if (SPECIAL_FILES[s.toLowerCase()]) return true;
    return /^[\w@.+\-\/\\]+\.[A-Za-z0-9]{1,10}$/.test(s) || /^[\w@.+\-]+\/[\w@.+\-\/]+$/.test(s);
  }

  function cleanPath(s) {
    return String(s || '').trim().replace(/^["'`]+|["'`:,]+$/g, '').replace(/^\.\//, '').replace(/\\/g, '/');
  }

  function parseInfo(info) {
    info = String(info || '').trim().replace(/^\{|\}$/g, '');
    var out = { lang: '', path: '' };
    if (!info) return out;
    var m = info.match(/(?:title|filename|file|path|name)\s*=\s*["']?([^"'\s]+)["']?/i);
    if (m && looksLikePath(cleanPath(m[1]))) out.path = cleanPath(m[1]);
    var first = info.split(/\s+/)[0];
    if (first.indexOf(':') > 0 && first.indexOf('://') < 0) {
      var parts = first.split(':');
      var maybeLang = parts[0];
      var maybePath = cleanPath(parts.slice(1).join(':'));
      if (looksLikePath(maybePath)) { out.lang = normLang(maybeLang); if (!out.path) out.path = maybePath; }
      else out.lang = normLang(maybeLang);
    } else if (looksLikePath(cleanPath(first)) && /[./]/.test(first) && !BARE_LANG_WORDS.test(first)) {
      if (!out.path) out.path = cleanPath(first);
    } else if (/^[A-Za-z0-9+#_.-]+$/.test(first)) {
      out.lang = normLang(first);
    }
    var rest = info.split(/\s+/).slice(1);
    for (var i = 0; i < rest.length && !out.path; i++) {
      var cand = cleanPath(rest[i]);
      if (looksLikePath(cand)) out.path = cand;
    }
    return out;
  }

  var PREV_LINE_PATTERNS = [
    /^\s*(?:#{1,6}\s*)?(?:[-*]\s*)?(?:📄|📁|🗂️?|File|Fichier|Archivo|Filename|Path)?\s*[:：]?\s*\*{0,2}`?([\w@.+\-\/\\]+\.[A-Za-z0-9]{1,10}|Dockerfile|Makefile|Procfile)`?\*{0,2}\s*:?\s*$/i
  ];
  function pathFromPreviousLine(line) {
    if (!line) return '';
    for (var i = 0; i < PREV_LINE_PATTERNS.length; i++) {
      var m = line.match(PREV_LINE_PATTERNS[i]);
      if (m && looksLikePath(cleanPath(m[1]))) return cleanPath(m[1]);
    }
    return '';
  }

  function pathFromFirstComment(code) {
    var first = String(code || '').split('\n', 1)[0].trim();
    var m = first.match(/^(?:#|\/\/|--|;|\/\*|<!--)\s*(?:file(?:name)?|path|fichier)?\s*[:=]?\s*([\w@.+\-\/\\]+\.[A-Za-z0-9]{1,10})\s*(?:\*\/|-->)?$/i);
    return m && looksLikePath(cleanPath(m[1])) ? cleanPath(m[1]) : '';
  }

  // ------------------------------------------------------------------ segmentation
  function parseSegments(text) {
    text = String(text || '');
    var lines = text.split('\n');
    var segs = [];
    var buf = [];
    var i = 0;
    var codeIndex = 0;

    function flushMd() {
      if (buf.length) {
        var md = buf.join('\n');
        if (md.trim().length) segs.push({ type: 'md', text: md });
        buf = [];
      }
    }

    while (i < lines.length) {
      var open = lines[i].match(/^\s{0,3}(`{3,}|~{3,})\s*(.*)$/);
      if (open && !(open[1][0] === '`' && open[2].indexOf('`') !== -1)) {
        var fence = open[1];
        var closeRe = new RegExp('^\\s{0,3}' + (fence[0] === '`' ? '`' : '~') + '{' + fence.length + ',}\\s*$');
        var body = [];
        var j = i + 1;
        var closed = false;
        while (j < lines.length) {
          if (closeRe.test(lines[j])) { closed = true; break; }
          body.push(lines[j]);
          j++;
        }
        var info = parseInfo(open[2]);
        var code = body.join('\n');
        var path = info.path;

        if (!path) {
          // dernière ligne non vide du texte qui précède
          for (var k = buf.length - 1; k >= 0; k--) {
            if (buf[k].trim() === '') continue;
            var hint = pathFromPreviousLine(buf[k]);
            if (hint) { path = hint; buf.splice(k, 1); }
            break;
          }
        }
        if (!path) path = pathFromFirstComment(code);

        var lang = info.lang || langOfName(path) || '';
        var name = path;
        var generated = false;
        if (!name) {
          generated = true;
          var ext = EXT_BY_LANG[lang] || 'txt';
          name = (lang === 'dockerfile' || lang === 'makefile') ? ext : ((lang === 'bash' ? 'commands' : 'snippet') + '.' + ext);
        }
        if (!lang) lang = langOfName(name) || 'text';

        flushMd();
        segs.push({
          type: 'code', index: codeIndex++, lang: lang, path: path, name: name, generated: generated,
          code: code, complete: closed, lines: code === '' ? 0 : code.split('\n').length
        });
        i = closed ? j + 1 : j;
        continue;
      }
      buf.push(lines[i]);
      i++;
    }
    flushMd();
    return segs;
  }

  function codeBlocks(text) {
    return parseSegments(text).filter(function (s) { return s.type === 'code'; });
  }

  // ------------------------------------------------------------------ rendu
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function mdToHtml(md) {
    var html;
    try {
      html = root.marked ? (root.marked.parse ? root.marked.parse(md, { breaks: true }) : root.marked(md, { breaks: true })) : esc(md).replace(/\n/g, '<br>');
    } catch (e) { html = esc(md).replace(/\n/g, '<br>'); }
    if (root.DOMPurify && root.DOMPurify.sanitize) {
      html = root.DOMPurify.sanitize(html, { ADD_ATTR: ['target'] });
    } else {
      // Repli minimal si DOMPurify n'est pas chargé : retire scripts et handlers inline.
      html = html.replace(/<\s*(script|style|iframe|object|embed)[\s\S]*?<\s*\/\s*\1\s*>/gi, '')
                 .replace(/\son\w+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, '')
                 .replace(/(href|src)\s*=\s*("|')\s*javascript:[^"']*\2/gi, '$1=$2#$2');
    }
    return html.replace(/<a\s/g, '<a target="_blank" rel="noopener noreferrer" ');
  }

  var ICON_ARROW = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 17 17 7M8 7h9v9"/></svg>';

  function cardHtml(seg, streaming) {
    var meta = fileMeta(seg.name, seg.lang);
    var sub = meta.pretty + ' · ' + seg.lines + ' ' + (seg.lines === 1 ? t('line') : t('lines'));
    var action = streaming
      ? '<span class="fc-action fc-writing"><span class="fc-spinner"></span><span class="fc-action-text">' + esc(t('writing')) + '</span></span>'
      : '<span class="fc-action">' + ICON_ARROW + '</span>';
    return '<button type="button" class="fc-card' + (streaming ? ' is-writing' : '') + '" data-fc-open="' + seg.index + '" aria-label="' + esc(t('open') + ' ' + seg.name) + '">' +
      '<span class="fc-badge" style="--fc-color:' + meta.color + '">' + esc(meta.badge) + '</span>' +
      '<span class="fc-meta"><span class="fc-name">' + esc(seg.name) + '</span><span class="fc-sub">' + esc(sub) + '</span></span>' +
      action + '</button>';
  }

  function renderAssistantHtml(content, opts) {
    opts = opts || {};
    var segs = parseSegments(content);
    var html = '';
    for (var i = 0; i < segs.length; i++) {
      var s = segs[i];
      if (s.type === 'md') html += mdToHtml(s.text);
      else html += cardHtml(s, !!opts.streaming && !s.complete);
    }
    if (opts.streaming) html += '<span class="streaming-cursor"></span>';
    return html;
  }

  // ------------------------------------------------------------------ flux d'événements NDJSON
  async function readNdjson(response, onEvent) {
    var reader = response.body.getReader();
    var decoder = new TextDecoder('utf-8');
    var buffer = '';
    function handle(line) {
      line = line.trim();
      if (!line) return;
      var ev;
      try { ev = JSON.parse(line); } catch (e) { return; }
      onEvent(ev);
    }
    while (true) {
      var r = await reader.read();
      if (r.done) break;
      buffer += decoder.decode(r.value, { stream: true });
      var idx;
      while ((idx = buffer.indexOf('\n')) !== -1) {
        handle(buffer.slice(0, idx));
        buffer = buffer.slice(idx + 1);
      }
    }
    buffer += decoder.decode();
    handle(buffer);
  }

  // ------------------------------------------------------------------ mode CodeMirror
  function cmMode(lang) {
    switch (normLang(lang)) {
      case 'python': return 'python';
      case 'javascript': case 'jsx': return 'javascript';
      case 'typescript': case 'tsx': return 'text/typescript';
      case 'json': return { name: 'javascript', json: true };
      case 'html': case 'vue': case 'svelte': return 'htmlmixed';
      case 'xml': return 'xml';
      case 'css': case 'scss': return 'css';
      case 'bash': case 'powershell': return 'shell';
      case 'yaml': return 'yaml';
      case 'markdown': return 'markdown';
      case 'java': return 'text/x-java';
      case 'kotlin': return 'text/x-kotlin';
      case 'csharp': return 'text/x-csharp';
      case 'cpp': return 'text/x-c++src';
      case 'c': return 'text/x-csrc';
      case 'sql': return 'text/x-sql';
      case 'php': return 'application/x-httpd-php';
      default: return null;
    }
  }

  root.ForgeChat = {
    parseSegments: parseSegments, codeBlocks: codeBlocks, renderAssistantHtml: renderAssistantHtml,
    fileMeta: fileMeta, formatSize: formatSize, readNdjson: readNdjson, cmMode: cmMode, mdToHtml: mdToHtml,
    esc: esc, t: t, extOf: extOf
  };
})(typeof window !== 'undefined' ? window : globalThis);
