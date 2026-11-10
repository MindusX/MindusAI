"""
site_kit.py
===========
Kit de design « pro » injecté PAR LE SYSTÈME dans chaque site statique généré.

Pourquoi : l'IA écrit parfois un CSS pauvre (boutons non stylés, héros géant qui déborde, liens bruts).
Le kit fournit une base visuelle solide (kit.css) et les comportements usuels (kit.js : menu burger,
apparition au défilement, FAQ, formulaires simulés...) et ajoute des garde-fous anti-débordement.
Les styles propres au site (style.css, chargé APRÈS le kit) gardent la priorité pour les couleurs et la marque.

API :
    apply_kit(files) -> (files, notes)   # idempotent ; ne touche qu'aux sites ayant un index.html
    KIT_PATHS                            # chemins des fichiers du kit (à exclure du contexte de réparation)
    KIT_CLASS_REFERENCE                  # mémo des classes, inséré dans les prompts de génération
"""
import re

KIT_CSS_PATH = 'kit.css'
KIT_JS_PATH = 'kit.js'
KIT_PATHS = (KIT_CSS_PATH, KIT_JS_PATH)

KIT_CSS = r"""/* MindusHub kit — base professionnelle. Personnalisez via :root dans style.css (chargé après). */
:root{--primary:#2563eb;--primary-dark:#1d4ed8;--accent:#f59e0b;--bg:#ffffff;--bg-alt:#f4f6fb;--text:#1e293b;--muted:#64748b;--dark:#0f172a;--radius:14px;--shadow:0 8px 30px rgba(15,23,42,.08);--font:"Inter",system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;--font-title:var(--font)}
*,*::before,*::after{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;font-family:var(--font);color:var(--text);background:var(--bg);line-height:1.65;overflow-x:hidden}
img,video,svg,canvas,iframe{max-width:100%;height:auto}
img{display:block;object-fit:cover}
h1,h2,h3,h4{font-family:var(--font-title);line-height:1.2;margin:0 0 .6em;color:inherit}
h1{font-size:clamp(2.1rem,5vw,3.6rem);font-weight:800}
h2{font-size:clamp(1.6rem,3.4vw,2.4rem);font-weight:700}
h3{font-size:1.2rem;font-weight:700}
p{margin:0 0 1em}
a{color:var(--primary);text-decoration:none}
a:hover{text-decoration:underline}
section[id]{scroll-margin-top:84px}
.container{width:100%;max-width:1140px;margin:0 auto;padding:0 20px}
.section{padding:clamp(56px,8vw,96px) 0}
.section-alt{background:var(--bg-alt)}
.section-dark{background:var(--dark);color:#e2e8f0}
.section-head{text-align:center;max-width:680px;margin:0 auto 44px}
.section-head p{color:var(--muted)}
.eyebrow{display:inline-block;font-size:.8rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--primary);margin-bottom:10px}
.grid{display:grid;gap:24px;grid-template-columns:repeat(auto-fit,minmax(250px,1fr))}
.grid-2{grid-template-columns:repeat(auto-fit,minmax(320px,1fr));align-items:center;gap:40px}
.grid-3{grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
.grid-4{grid-template-columns:repeat(auto-fit,minmax(210px,1fr))}
.card{background:#fff;border-radius:var(--radius);box-shadow:var(--shadow);padding:26px;border:1px solid rgba(15,23,42,.06);transition:transform .2s,box-shadow .2s;overflow:hidden}
.card:hover{transform:translateY(-4px);box-shadow:0 14px 40px rgba(15,23,42,.14)}
.card img{width:calc(100% + 52px);margin:-26px -26px 18px;aspect-ratio:16/10;object-fit:cover}
.card .price{font-weight:800;color:var(--primary);font-size:1.15rem}
.icon{display:inline-grid;place-items:center;width:56px;height:56px;border-radius:16px;background:color-mix(in srgb,var(--primary) 12%,#fff);color:var(--primary);font-size:1.5rem;margin-bottom:14px}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:46px;padding:12px 26px;border-radius:999px;font-weight:700;font-size:1rem;border:2px solid transparent;cursor:pointer;text-decoration:none;transition:transform .15s,background .2s,box-shadow .2s,color .2s;font-family:inherit}
.btn:hover{transform:translateY(-2px);text-decoration:none}
.btn:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.btn-primary{background:var(--primary);color:#fff;box-shadow:0 6px 18px color-mix(in srgb,var(--primary) 35%,transparent)}
.btn-primary:hover{background:var(--primary-dark)}
.btn-outline{background:transparent;color:var(--primary);border-color:var(--primary)}
.btn-outline:hover{background:var(--primary);color:#fff}
.btn-light{background:#fff;color:var(--dark)}
.hero .btn-outline{color:#fff;border-color:rgba(255,255,255,.8)}
.hero .btn-outline:hover{background:#fff;color:var(--dark)}
.badge{display:inline-block;padding:4px 12px;border-radius:999px;background:color-mix(in srgb,var(--accent) 18%,#fff);color:#92400e;font-size:.78rem;font-weight:700}
/* En-tête */
.site-header{position:sticky;top:0;z-index:50;background:rgba(255,255,255,.92);backdrop-filter:blur(10px);box-shadow:0 1px 0 rgba(15,23,42,.08)}
.nav{display:flex;align-items:center;justify-content:space-between;gap:20px;min-height:68px}
.logo{display:flex;align-items:center;gap:10px;font-weight:800;font-size:1.25rem;color:var(--dark);text-decoration:none}
.logo:hover{text-decoration:none}
.nav-links{display:flex;align-items:center;gap:6px;list-style:none;margin:0;padding:0}
.nav-links a{display:block;padding:10px 14px;border-radius:10px;color:var(--text);font-weight:600;font-size:.96rem}
.nav-links a:hover,.nav-links a.active{background:var(--bg-alt);color:var(--primary);text-decoration:none}
.nav-links a.btn{color:#fff;padding:10px 22px;margin-left:6px}
.nav-links a.btn:hover{background:var(--primary-dark);color:#fff}
.burger{display:none;width:46px;height:46px;border:0;background:transparent;font-size:1.7rem;cursor:pointer;color:var(--dark);border-radius:10px}
.burger:focus-visible{outline:3px solid var(--accent)}
@media(max-width:820px){
 .burger{display:block}
 .nav-links{position:absolute;left:0;right:0;top:100%;flex-direction:column;align-items:stretch;gap:0;background:#fff;padding:10px 20px 18px;box-shadow:0 18px 30px rgba(15,23,42,.15);display:none}
 .nav-links.open{display:flex}
 .nav-links a{padding:14px 10px;border-bottom:1px solid rgba(15,23,42,.06)}
 .nav-links a.btn{margin:12px 0 0;text-align:center}
}
/* Héros */
.hero{position:relative;display:flex;align-items:center;min-height:clamp(420px,78vh,760px);color:#fff;background:linear-gradient(135deg,var(--dark),var(--primary));background-size:cover;background-position:center;overflow:hidden;isolation:isolate}
.hero::before{content:"";position:absolute;inset:0;background:linear-gradient(180deg,rgba(15,23,42,.55),rgba(15,23,42,.72));z-index:-1}
.hero-img{position:absolute;inset:0;width:100%;height:100%;max-width:100%;object-fit:cover;z-index:-2}
.hero-content{max-width:720px;padding:72px 0}
.hero p{font-size:clamp(1.05rem,2vw,1.3rem);color:#e2e8f0;max-width:60ch}
.hero-actions{display:flex;flex-wrap:wrap;gap:14px;margin-top:28px}
.page-hero{min-height:clamp(260px,40vh,420px)}
.page-hero .hero-content{padding:56px 0}
/* Chiffres, étapes, témoignages, tarifs, FAQ, CTA */
.stats{display:grid;gap:20px;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));text-align:center}
.stat strong{display:block;font-size:clamp(2rem,4vw,2.8rem);font-weight:800;color:var(--primary);line-height:1.1}
.stat span{color:var(--muted);font-weight:600}
.steps{counter-reset:step;display:grid;gap:24px;grid-template-columns:repeat(auto-fit,minmax(230px,1fr))}
.step{position:relative;padding:26px;background:#fff;border-radius:var(--radius);box-shadow:var(--shadow)}
.step::before{counter-increment:step;content:counter(step);display:grid;place-items:center;width:40px;height:40px;border-radius:50%;background:var(--primary);color:#fff;font-weight:800;margin-bottom:12px}
.testimonial{background:#fff;border-radius:var(--radius);padding:26px;box-shadow:var(--shadow)}
.testimonial blockquote{margin:0 0 16px;font-style:italic}
.testimonial .who{display:flex;align-items:center;gap:12px;font-weight:700}
.testimonial .who img{width:46px;height:46px;border-radius:50%}
.stars{color:var(--accent);letter-spacing:2px;margin-bottom:8px}
.price-card{text-align:center}
.price-card.featured{border:2px solid var(--primary);transform:scale(1.03)}
.price-card ul{list-style:none;padding:0;margin:18px 0;text-align:left}
.price-card li{padding:7px 0 7px 26px;position:relative}
.price-card li::before{content:"✓";position:absolute;left:0;color:var(--primary);font-weight:800}
.faq details{background:#fff;border-radius:12px;box-shadow:var(--shadow);padding:18px 22px;margin-bottom:12px}
.faq summary{cursor:pointer;font-weight:700;list-style:none;display:flex;justify-content:space-between;gap:16px}
.faq summary::after{content:"+";font-size:1.4rem;color:var(--primary);line-height:1}
.faq details[open] summary::after{content:"−"}
.faq details p{margin:12px 0 0;color:var(--muted)}
.cta-band{background:linear-gradient(135deg,var(--primary),var(--primary-dark));color:#fff;text-align:center;border-radius:calc(var(--radius) + 6px);padding:clamp(36px,6vw,64px) 24px}
.cta-band p{color:#e0e7ff;max-width:56ch;margin:0 auto 22px}
.list-check{list-style:none;padding:0;margin:0 0 1em}
.list-check li{padding:6px 0 6px 28px;position:relative}
.list-check li::before{content:"✓";position:absolute;left:0;color:var(--primary);font-weight:800}
.media{border-radius:var(--radius);overflow:hidden;box-shadow:var(--shadow)}
.media img{width:100%;aspect-ratio:4/3;object-fit:cover}
.gallery{display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}
.gallery img{width:100%;aspect-ratio:4/3;border-radius:12px;transition:transform .25s}
.gallery img:hover{transform:scale(1.03)}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse}
th,td{padding:12px 14px;text-align:left;border-bottom:1px solid rgba(15,23,42,.08)}
/* Formulaires professionnels */
form{display:grid;gap:18px}
.form-card{background:#fff;border-radius:calc(var(--radius) + 4px);box-shadow:var(--shadow);padding:clamp(22px,4vw,40px);border:1px solid rgba(15,23,42,.06)}
.form-card h3{margin-bottom:4px}
.form-card .form-sub{color:var(--muted);margin-bottom:6px}
.form-grid{display:grid;gap:18px;grid-template-columns:repeat(auto-fit,minmax(230px,1fr))}
.field{display:flex;flex-direction:column;gap:6px;min-width:0}
.field.full{grid-column:1/-1}
label{font-weight:600;font-size:.92rem;display:block;margin:0}
label .req{color:#dc2626;margin-left:2px}
input:not([type=checkbox]):not([type=radio]),select,textarea{width:100%;padding:13px 15px;border:1.5px solid #cbd5e1;border-radius:12px;font:inherit;font-size:1rem;background:#fff;color:var(--text);transition:border-color .2s,box-shadow .2s}
input::placeholder,textarea::placeholder{color:#94a3b8}
input:hover,select:hover,textarea:hover{border-color:#94a3b8}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--primary);box-shadow:0 0 0 4px color-mix(in srgb,var(--primary) 18%,transparent)}
select{appearance:none;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 16 16' fill='%2364748b'%3E%3Cpath d='M1.6 5.4l6.4 6.4 6.4-6.4-1.2-1.2L8 9.4 2.8 4.2z'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 14px center;padding-right:40px}
textarea{min-height:130px;resize:vertical}
.hint{font-size:.82rem;color:var(--muted)}
.field-error{display:none;font-size:.84rem;color:#dc2626;font-weight:600}
.field.invalid input,.field.invalid select,.field.invalid textarea{border-color:#dc2626;box-shadow:0 0 0 4px rgba(220,38,38,.12)}
.field.invalid .field-error{display:block}
.check{display:flex;align-items:flex-start;gap:10px;font-weight:500;font-size:.92rem;cursor:pointer}
.check input{width:20px;height:20px;margin-top:2px;accent-color:var(--primary);flex:none}
.btn.loading{pointer-events:none;opacity:.85}
.btn.loading::after{content:"";width:16px;height:16px;border-radius:50%;border:2px solid currentColor;border-right-color:transparent;animation:kitspin .7s linear infinite}
@keyframes kitspin{to{transform:rotate(360deg)}}
.form-ok{display:none;padding:14px 16px;border-radius:12px;background:#dcfce7;color:#166534;font-weight:600;align-items:center;gap:10px}
.form-ok.show{display:flex}
.hp{position:absolute;left:-9999px;width:1px;height:1px;opacity:0}
.newsletter{display:flex;gap:10px;flex-wrap:wrap}
.newsletter .field{flex:1 1 220px}
.bi{line-height:1;vertical-align:-.125em}
.icon .bi{font-size:1.5rem}
/* Pied de page */
.site-footer{background:var(--dark);color:#cbd5e1;padding:64px 0 0}
.site-footer a{color:#cbd5e1}
.site-footer a:hover{color:#fff}
.footer-grid{display:grid;gap:36px;grid-template-columns:repeat(auto-fit,minmax(200px,1fr))}
.site-footer h4{color:#fff;font-size:1rem;margin-bottom:14px}
.site-footer ul{list-style:none;padding:0;margin:0}
.site-footer li{margin-bottom:8px}
.copyright{margin-top:44px;padding:20px 0;border-top:1px solid rgba(255,255,255,.12);text-align:center;font-size:.9rem;color:#94a3b8}
/* Apparition au défilement (activée seulement si kit.js tourne) */
.js .reveal{opacity:0;transform:translateY(22px);transition:opacity .6s ease,transform .6s ease}
.js .reveal.in{opacity:1;transform:none}
@media(prefers-reduced-motion:reduce){.js .reveal{opacity:1;transform:none;transition:none}html{scroll-behavior:auto}}
"""

KIT_JS = r"""/* MindusHub kit.js — menu burger, apparition au défilement, formulaires simulés, année du copyright. */
(function(){
  'use strict';
  document.documentElement.classList.add('js');
  var ready=function(fn){document.readyState!=='loading'?fn():document.addEventListener('DOMContentLoaded',fn);};
  ready(function(){
    var burger=document.querySelector('.burger'),links=document.querySelector('.nav-links');
    if(burger&&links){
      var nb=burger.cloneNode(true);burger.parentNode.replaceChild(nb,burger);burger=nb; /* retire un éventuel autre gestionnaire (évite le double basculement) */
      var set=function(open){links.classList.toggle('open',open);burger.setAttribute('aria-expanded',open?'true':'false');burger.textContent=open?'✕':'☰';};
      burger.setAttribute('aria-expanded','false');
      burger.addEventListener('click',function(){set(!links.classList.contains('open'));});
      links.addEventListener('click',function(e){if(e.target.closest('a'))set(false);});
      window.addEventListener('resize',function(){if(window.innerWidth>820)set(false);});
    }
    var page=(location.pathname.split('/').pop()||'index.html');
    document.querySelectorAll('.nav-links a[href]').forEach(function(a){
      var h=a.getAttribute('href');if(h===page||(page===''&&h==='index.html'))a.classList.add('active');
    });
    var items=document.querySelectorAll('.reveal');
    if('IntersectionObserver' in window){
      var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target);}});},{threshold:.12});
      items.forEach(function(el){io.observe(el);});
      setTimeout(function(){items.forEach(function(el){el.classList.add('in');});},2500);
    }else{items.forEach(function(el){el.classList.add('in');});}
    document.querySelectorAll('[data-year],.year').forEach(function(el){el.textContent=new Date().getFullYear();});
    // Formulaires pros : validation en direct, bouton « chargement », confirmation. Aucun serveur : envoi simulé + copie locale.
    var msgs={req:'Ce champ est obligatoire.',email:'Entrez une adresse e-mail valide.',tel:'Entrez un num\u00e9ro de t\u00e9l\u00e9phone valide.',min:'Trop court (minimum {n} caract\u00e8res).',check:'Veuillez cocher cette case.'};
    var wrap=function(el){var f=el.closest('.field');if(!f){f=el.parentNode;}return f;};
    var check=function(el){
      var v=(el.value||'').trim(),m='';
      if(el.type==='checkbox'||el.type==='radio'){if(el.required&&el.type==='checkbox'&&!el.checked)m=msgs.check;}
      else if(el.required&&!v)m=msgs.req;
      else if(v&&el.type==='email'&&!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v))m=msgs.email;
      else if(v&&el.type==='tel'&&!/^[+()\d\s.-]{6,20}$/.test(v))m=msgs.tel;
      else if(v&&el.minLength>0&&v.length<el.minLength)m=msgs.min.replace('{n}',el.minLength);
      var w=wrap(el),er=w.querySelector('.field-error');
      if(!er&&m){er=document.createElement('div');er.className='field-error';er.setAttribute('role','alert');w.appendChild(er);}
      if(er)er.textContent=m;
      w.classList&&w.classList.toggle('invalid',!!m);el.setAttribute('aria-invalid',m?'true':'false');
      return !m;
    };
    document.querySelectorAll('form').forEach(function(f){
      if(f.getAttribute('action')&&f.getAttribute('action')!=='#')return;
      f.setAttribute('novalidate','');
      f.querySelectorAll('input,select,textarea').forEach(function(el){
        el.addEventListener('blur',function(){if(el.value||el.required)check(el);});
        el.addEventListener('input',function(){if(wrap(el).classList&&wrap(el).classList.contains('invalid'))check(el);});
      });
      f.addEventListener('submit',function(e){
        e.preventDefault();
        var hp=f.querySelector('.hp input');if(hp&&hp.value)return;
        var okAll=true,first=null;
        f.querySelectorAll('input,select,textarea').forEach(function(el){if(el.closest('.hp'))return;if(!check(el)){okAll=false;if(!first)first=el;}});
        if(!okAll){first&&first.focus();return;}
        var data={};new FormData(f).forEach(function(v,k){data[k]=v;});
        var btn=f.querySelector('button[type=submit],button:not([type]),input[type=submit]');
        if(btn){btn.classList.add('loading');btn.disabled=true;}
        setTimeout(function(){
          try{var key='mindus_form_'+(f.id||'contact');var all=JSON.parse(localStorage.getItem(key)||'[]');all.push(data);localStorage.setItem(key,JSON.stringify(all));}catch(_){}
          var ok=f.querySelector('.form-ok');
          if(!ok){ok=document.createElement('div');ok.className='form-ok';ok.setAttribute('role','status');f.appendChild(ok);}
          ok.innerHTML='<i class="bi bi-check-circle-fill"></i><span></span>';
          ok.lastChild.textContent=f.getAttribute('data-success')||'Merci ! Votre message a bien \u00e9t\u00e9 envoy\u00e9. Nous vous r\u00e9pondrons rapidement.';
          ok.classList.add('show');f.reset();
          if(btn){btn.classList.remove('loading');btn.disabled=false;}
          ok.scrollIntoView({behavior:'smooth',block:'nearest'});
        },700);
      });
    });
  });
})();
"""

# Garde-fou final (inline, APRÈS tous les styles du site) : rien ne doit jamais dépasser de l'écran.
_SAFE_STYLE = ('<style id="mindus-safe">html,body{max-width:100%;overflow-x:hidden}'
               'img,video,svg,canvas,iframe,table{max-width:100%}img{height:auto}'
               '.hero-img,img.hero-img,.hero img{max-width:100%;width:100%;height:100%;object-fit:cover}'
               'pre,code{white-space:pre-wrap;word-break:break-word}</style>')

KIT_CLASS_REFERENCE = """
### KIT DE DESIGN DÉJÀ FOURNI (NE PAS LE RÉÉCRIRE — utilise ses classes)
Le système ajoute automatiquement `kit.css` + `kit.js` à chaque page (liens <link>/<script> injectés, tu n'as PAS à les écrire).
Ton propre `style.css` ne contient QUE : le bloc :root (couleurs/polices de la marque) et les retouches spécifiques au site.
Redéfinis dans `:root` de style.css : --primary, --primary-dark, --accent, --dark, --bg-alt, --text, --font, --font-title.

Classes disponibles (exemple de page complète ci-dessous) :
- Mise en page : .container, .section, .section-alt, .section-dark, .section-head (titre+intro centrés), .eyebrow (petit sur-titre), .grid .grid-2 .grid-3 .grid-4, .media (image arrondie), .gallery
- En-tête : header.site-header > .container.nav > a.logo + button.burger(aria-label="Menu") + ul.nav-links (le dernier <a> peut avoir class="btn btn-primary")
- Héros : section.hero > img.hero-img (photo de fond) + .container > .hero-content (h1, p, .hero-actions avec .btn.btn-primary + .btn.btn-outline) ; pages secondaires : section.hero.page-hero
- Contenu : .card (image, h3, p, .price), .icon (pictogramme : <span class="icon"><i class="bi bi-shield-check"></i></span>), .stats > .stat > strong+span, .steps > .step, .testimonial (.stars, blockquote, .who), .price-card (.featured), .faq > details > summary + p, .cta-band, .list-check, .badge
- Boutons : .btn .btn-primary | .btn-outline | .btn-light
- ICÔNES : le système charge Bootstrap Icons en ligne. Utilise UNIQUEMENT <i class="bi bi-NOM"></i> (ex. bi-shield-check, bi-geo-alt, bi-telephone, bi-envelope, bi-clock, bi-star-fill, bi-cup-hot, bi-laptop, bi-graph-up-arrow, bi-people, bi-heart-pulse, bi-camera, bi-cart, bi-house, bi-lightning-charge, bi-facebook, bi-instagram, bi-linkedin, bi-whatsapp). JAMAIS d'emoji comme icône, jamais de pictogramme dessiné à la main.
- FORMULAIRE PRO (kit.js valide en direct, affiche erreurs, bouton de chargement, confirmation ; aucun serveur) :
  <div class="form-card"><h3>Titre</h3><p class="form-sub">Sous-titre</p>
  <form id="contact" data-success="Merci ! Nous vous répondons sous 24 h."><div class="form-grid">
   <div class="field"><label for="nom">Nom complet <span class="req">*</span></label><input id="nom" name="nom" required minlength="2" autocomplete="name" placeholder="Marie Dupont"></div>
   <div class="field"><label for="email">E-mail <span class="req">*</span></label><input id="email" name="email" type="email" required autocomplete="email" placeholder="marie@exemple.com"></div>
   <div class="field"><label for="tel">Téléphone</label><input id="tel" name="tel" type="tel" autocomplete="tel"></div>
   <div class="field"><label for="sujet">Sujet</label><select id="sujet" name="sujet"><option value="">Choisir…</option><option>Information</option></select></div>
   <div class="field full"><label for="msg">Message <span class="req">*</span></label><textarea id="msg" name="msg" required minlength="10"></textarea><span class="hint">Nous ne partageons jamais vos données.</span></div>
   <div class="field full"><label class="check"><input type="checkbox" required> J'accepte d'être recontacté(e)</label></div></div>
   <div class="hp"><input name="website" tabindex="-1" autocomplete="off"></div>
   <button class="btn btn-primary" type="submit"><i class="bi bi-send"></i> Envoyer</button></form></div>
  Adapte les champs au besoin : réservation (date, heure, nombre de personnes), devis (service, budget), inscription (nom, e-mail, mot de passe), newsletter (.newsletter avec un .field + .btn).
- Pied de page : footer.site-footer > .container > .footer-grid (colonnes avec h4 + ul) + .copyright (utilise <span class="year"></span> pour l'année)
- Animation : ajoute class="reveal" sur les cartes/blocs à faire apparaître au défilement.

Squelette d'une page (à reprendre pour CHAQUE page, en changeant le contenu de <main>) :
<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Page — Marque</title><meta name="description" content="…"><link rel="stylesheet" href="style.css"></head><body>
<header class="site-header"><div class="container nav"><a class="logo" href="index.html"><i class="bi bi-cup-hot"></i> Marque</a>
 <button class="burger" aria-label="Menu">☰</button>
 <ul class="nav-links"><li><a href="index.html">Accueil</a></li><li><a href="menu.html">Menu</a></li><li><a href="contact.html" class="btn btn-primary">Réserver</a></li></ul></div></header>
<main>
 <section class="hero"><img class="hero-img" src="URL_PHOTO" alt="…" width="1600" height="900"><div class="container"><div class="hero-content"><span class="eyebrow" style="color:#fff">Sur-titre</span><h1>Titre</h1><p>Sous-titre</p><div class="hero-actions"><a class="btn btn-primary" href="menu.html">Découvrir</a><a class="btn btn-outline" href="contact.html">Contact</a></div></div></div></section>
 <section class="section"><div class="container"><div class="section-head"><span class="eyebrow">Sur-titre</span><h2>Titre</h2><p>Intro</p></div><div class="grid grid-3"><article class="card reveal"><img src="URL" alt="…" width="600" height="400"><h3>Titre</h3><p>Texte</p></article>…</div></div></section>
 … (au total 6 sections dans <main> : voir la liste des 6 sections ci-dessous)
</main>
<footer class="site-footer"><div class="container"><div class="footer-grid"><div><h4>Marque</h4><p>…</p></div><div><h4>Liens</h4><ul><li><a href="index.html">Accueil</a></li></ul></div><div><h4>Contact</h4><p>…</p></div></div><div class="copyright">© <span class="year"></span> Marque. Tous droits réservés.</div></div></footer>
</body></html>
(Ne mets PAS de <script> ni de <link kit.css> : ils sont injectés automatiquement.)
"""


ICONS_CSS_URL = 'https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/bootstrap-icons.min.css'
FONTS_URL = 'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap'

# Emoji -> icône professionnelle Bootstrap Icons (chargée en ligne). Seulement dans les pictogrammes (.icon, .logo, .btn...).
_EMOJI_ICONS = {
    '🧭': 'compass', '⚙️': 'gear', '⚙': 'gear', '🛡️': 'shield-check', '🛡': 'shield-check', '🔒': 'lock', '🔐': 'shield-lock',
    '🔑': 'key', '💻': 'laptop', '🖥️': 'pc-display', '📱': 'phone', '📞': 'telephone', '☎️': 'telephone', '✉️': 'envelope', '📧': 'envelope',
    '📍': 'geo-alt', '🕒': 'clock', '⏰': 'clock', '📅': 'calendar-event', '🍽️': 'cup-hot', '🍽': 'cup-hot', '🍴': 'cup-hot', '🍕': 'egg-fried',
    '🍷': 'cup-straw', '☕': 'cup-hot', '🐟': 'water', '🦐': 'water', '🌴': 'sun', '☀️': 'sun', '🌊': 'water', '🏖️': 'umbrella',
    '⭐': 'star-fill', '🌟': 'stars', '✨': 'stars', '❤️': 'heart-fill', '💡': 'lightbulb', '🚀': 'rocket-takeoff', '🎯': 'bullseye',
    '📈': 'graph-up-arrow', '📊': 'bar-chart', '💰': 'cash-stack', '💳': 'credit-card', '🛒': 'cart', '🎓': 'mortarboard', '📚': 'book',
    '🏆': 'trophy', '👥': 'people', '👤': 'person', '🤝': 'people', '🔧': 'tools', '🛠️': 'tools', '🏠': 'house', '🏨': 'building',
    '🏢': 'building', '🚗': 'car-front', '✈️': 'airplane', '🌍': 'globe2', '🌐': 'globe', '📷': 'camera', '🎨': 'palette', '🎵': 'music-note-beamed',
    '💪': 'lightning-charge', '🧘': 'flower1', '💇': 'scissors', '💅': 'stars', '🩺': 'heart-pulse', '🦷': 'emoji-smile', '⚖️': 'bank',
    '✅': 'check-circle-fill', '✔️': 'check-lg', '🔍': 'search', '🔔': 'bell', '⚡': 'lightning-charge-fill', '🔥': 'fire', '🌱': 'tree',
    '📝': 'pencil-square', '📄': 'file-text', '🎁': 'gift', '🧪': 'bug', '🕵️': 'incognito', '🔬': 'search', '☁️': 'cloud', '🗂️': 'folder',
}
_ICON_BOX = re.compile(r'(?is)(<(?:span|div|i|p)\b[^>]*class=["\'][^"\']*\bicon\b[^"\']*["\'][^>]*>)\s*([^<>\s]{1,4})\s*(</(?:span|div|i|p)>)')
_LOGO_BOX = re.compile(r'(?is)(<a\b[^>]*class=["\'][^"\']*\blogo\b[^"\']*["\'][^>]*>)\s*([^\w<>\s]{1,4})(\s*)')


def _bi(name: str) -> str:
    return f'<i class="bi bi-{name}" aria-hidden="true"></i>'


def _swap_emoji_icons(html: str) -> str:
    """Remplace les emoji statiques des pictogrammes par de vraies icônes vectorielles en ligne."""
    def box(m):
        sym = m.group(2)
        if re.match(r'^[\w&;#-]+$', sym):
            return m.group(0)
        return m.group(1) + _bi(_EMOJI_ICONS.get(sym, _EMOJI_ICONS.get(sym.rstrip('\ufe0f'), 'stars'))) + m.group(3)
    def logo(m):
        sym = m.group(2)
        return m.group(1) + _bi(_EMOJI_ICONS.get(sym, _EMOJI_ICONS.get(sym.rstrip('\ufe0f'), 'stars'))) + ' ' if sym else m.group(0)
    html = _ICON_BOX.sub(box, html)
    html = _LOGO_BOX.sub(logo, html)
    return html


def _is_text(f):
    return isinstance(f, dict) and isinstance(f.get('content'), str)


def _inject_page(html: str, multi_css: bool = True) -> str:
    """Ajoute kit.css (AVANT les autres feuilles), kit.js, le garde-fou et la classe 'js' ; idempotent."""
    out = _swap_emoji_icons(html)
    if ICONS_CSS_URL not in out:
        extra = (f'<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
                 f'<link rel="stylesheet" href="{FONTS_URL}"><link rel="stylesheet" href="{ICONS_CSS_URL}">')
        if re.search(r'(?i)</head>', out):
            out = re.sub(r'(?i)</head>', extra + '\n</head>', out, count=1)
        else:
            out = extra + '\n' + out
    if KIT_CSS_PATH not in out:
        link = f'<link rel="stylesheet" href="{KIT_CSS_PATH}">'
        m = re.search(r'(?is)<link[^>]+rel=["\']stylesheet["\'][^>]*>|<style\b', out)
        if m:
            out = out[:m.start()] + link + '\n' + out[m.start():]
        elif re.search(r'(?i)</head>', out):
            out = re.sub(r'(?i)</head>', link + '\n</head>', out, count=1)
        else:
            out = link + '\n' + out
    if 'id="mindus-safe"' not in out:
        if re.search(r'(?i)</head>', out):
            out = re.sub(r'(?i)</head>', _SAFE_STYLE + '\n</head>', out, count=1)
        else:
            out = out + '\n' + _SAFE_STYLE
    if KIT_JS_PATH not in out:
        tag = f'<script src="{KIT_JS_PATH}"></script>'
        if re.search(r'(?i)</body>', out):
            # avant </body> : le script du site (s'il existe) tourne aussi après le DOM
            out = re.sub(r'(?i)</body>', tag + '\n</body>', out, count=1)
        else:
            out = out + '\n' + tag
    return out


def apply_kit(files: list) -> tuple:
    """Injecte le kit dans les pages HTML d'un site statique. Retourne (files, notes). Idempotent."""
    notes = []
    try:
        if not isinstance(files, list) or not any(_is_text(f) and f.get('path') == 'index.html' for f in files):
            return files, notes
        new, changed = [], 0
        for f in files:
            if _is_text(f) and f.get('path', '').lower().endswith('.html'):
                content = _inject_page(f['content'])
                if content != f['content']:
                    f = dict(f, content=content)
                    changed += 1
            new.append(f)
        have = {f.get('path') for f in new if isinstance(f, dict)}
        if KIT_CSS_PATH not in have:
            new.append({'path': KIT_CSS_PATH, 'content': KIT_CSS})
        if KIT_JS_PATH not in have:
            new.append({'path': KIT_JS_PATH, 'content': KIT_JS})
        if changed:
            notes.append(f'Design kit applied to {changed} page(s)')
        return new, notes
    except Exception:
        return files, notes
