(function () {
  "use strict";
  var form = document.getElementById("quote");
  if (!form) return;
  var cfg = window.STUDIO_CONFIG || {}, t = window.studioT;
  var status = document.getElementById("form-status"), button = form.querySelector("[type=submit]");
  var wa = String(cfg.whatsapp || "").replace(/\D/g, "");
  var endpoint = /^(https:\/\/|http:\/\/(localhost|127\.0\.0\.1)[:\/])/.test(cfg.formEndpoint || "") ? cfg.formEndpoint : "";
  var api = ""; try { api = endpoint ? new URL(endpoint).origin : ""; } catch (err) { api = ""; }
  var awake = false;
  /* The mail backend may be idle: wake it up as soon as the page opens, so sending is instant later. */
  function wake() { if (!api || awake) return; awake = true; try { fetch(api + "/api/forms/ping", { mode: "cors", cache: "no-store" }).catch(function () {}); } catch (err) {} }
  wake();
  form.addEventListener("focusin", function () { awake = false; wake(); }, { once: true });
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function payload() {
    var o = {};
    ["name", "email", "country", "phone", "method_pref", "service", "budget", "timeline", "description"].forEach(function (n) {
      var el = form.elements[n];
      o[n] = el.tagName === "SELECT" && el.selectedOptions.length ? el.selectedOptions[0].textContent.trim() : el.value.trim();
    });
    o.consent = form.consent.checked; o.website = ""; o.lang = (document.documentElement.lang || "en").slice(0, 2); o.page = location.pathname;
    return o;
  }
  function send(body, retry) {
    var ctl = "AbortController" in window ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 25000);
    return fetch(endpoint, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(body), signal: ctl ? ctl.signal : undefined })
      .then(function (r) {
        clearTimeout(timer);
        if (r.ok) return;
        if (r.status >= 500 && retry) return wait(3500).then(function () { return send(body, false); });
        throw new Error(r.status);
      }, function (err) {
        clearTimeout(timer);
        if (retry) return wait(3500).then(function () { return send(body, false); });
        throw err;
      });
  }

  var wanted = new URLSearchParams(location.search).get("service");
  if (wanted && form.service.querySelector('option[value="' + CSS.escape(wanted) + '"]')) form.service.value = wanted;

  function check(field) {
    var v = field.type === "checkbox" ? field.checked : field.value.trim(), key = "";
    if (field.required && !v) key = field.type === "checkbox" ? "msg.consent" : "msg.required";
    else if (field.type === "email" && v && !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v)) key = "msg.email";
    else if (field.name === "description" && v.length < 30) key = "msg.short";
    else if (field.name === "phone" && !v && form.method_pref.value === "whatsapp") key = "msg.phone";
    else if (field.name === "phone" && v && !/^\+?[\d\s().-]{7,20}$/.test(v)) key = "msg.phonebad";
    var out = document.getElementById(field.id + "-err");
    if (out) { out.dataset.key = key; out.textContent = key ? t(key) : ""; }
    field.setAttribute("aria-invalid", String(!!key));
    return !key;
  }
  var fields = Array.prototype.filter.call(form.elements, function (f) { return f.id && f.type !== "submit" && f.name !== "website"; });
  fields.forEach(function (f) {
    f.addEventListener("input", function () { if (f.getAttribute("aria-invalid") === "true") check(f); });
    f.addEventListener("change", function () { if (f.getAttribute("aria-invalid") === "true") check(f); });
  });

  var state = null;
  function render() {
    form.querySelectorAll(".err[data-key]").forEach(function (e) { e.textContent = e.dataset.key ? t(e.dataset.key) : ""; });
    status.textContent = ""; status.classList.remove("bad");
    if (!state) return;
    var p = document.createElement("p"); p.textContent = t(state.key); status.appendChild(p);
    if (state.bad) status.classList.add("bad");
    if (!state.text) return;
    var row = document.createElement("div"); row.className = "actions";
    function add(label, href, fn) {
      var el = document.createElement(href ? "a" : "button");
      el.className = "btn btn-line"; el.textContent = t(label);
      if (href) { el.href = href; if (/^https/.test(href)) { el.target = "_blank"; el.rel = "noopener"; } }
      else { el.type = "button"; el.addEventListener("click", fn); }
      row.appendChild(el);
    }
    var area = document.createElement("textarea");
    area.readOnly = true; area.value = state.text; area.setAttribute("aria-label", t("msg.yours"));
    if (cfg.email) add("msg.openmail", mailto(state.text));
    if (wa) add("msg.openwa", "https://wa.me/" + wa + "?text=" + encodeURIComponent(state.text.slice(0, 1500)));
    add("msg.copy", null, function () {
      area.select();
      if (navigator.clipboard) navigator.clipboard.writeText(state.text);
      else document.execCommand("copy");
      this.textContent = t("msg.copied");
    });
    status.appendChild(area); status.appendChild(row);
  }
  function mailto(text) {
    return "mailto:" + cfg.email + "?subject=" + encodeURIComponent("Project request: " + form.service.value) + "&body=" + encodeURIComponent(text.slice(0, 1800));
  }
  function summary() {
    return ["name", "email", "country", "phone", "method_pref", "service", "budget", "timeline", "description"].map(function (n) {
      var label = { method_pref: "preferred contact", phone: "phone / WhatsApp" }[n] || n;
      return label.charAt(0).toUpperCase() + label.slice(1) + ": " + (form.elements[n].value.trim() || "-");
    }).join("\n");
  }
  function show(s) { state = s; render(); status.focus(); }
  document.addEventListener("studio:lang", render);

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var bad = fields.filter(function (f) { return !check(f); });
    if (bad.length) { state = { key: "msg.fix", bad: true }; render(); bad[0].focus(); return; }
    if (form.website.value) return; /* spam trap */
    var text = summary();
    if (endpoint) {
      button.disabled = true; button.setAttribute("aria-busy", "true");
      send(payload(), true)
        .then(function () { form.reset(); show({ key: "msg.sent" }); })
        .catch(function () { show({ key: "msg.failed", bad: true, text: text }); })
        .then(function () { button.disabled = false; button.removeAttribute("aria-busy"); });
    } else if (cfg.email) {
      show({ key: "msg.mailto", text: text });
      window.location.href = mailto(text);
    } else if (wa) {
      show({ key: "msg.wa", text: text });
    } else {
      show({ key: "msg.noconfig", bad: true, text: text });
    }
  });
})();
