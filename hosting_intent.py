"""
hosting_intent.py
=================
Lit le texte de l'utilisateur et décide s'il demande AUSSI la mise en ligne.

  « génère un site vitrine »                   -> False (génération + dépôt Git seulement)
  « génère un site vitrine et héberge-le »     -> True  (génération + dépôt Git + mise en ligne)
  « génère un site, sans l'héberger »          -> False
  « génère un site et déploie-le sur Vercel »  -> True  (et detect_provider() renvoie « vercel »)

Règle de prudence : en cas de doute on NE met PAS en ligne. Un oubli se rattrape
d'un clic ; un site public créé par erreur, non.
"""

import re

try:
    from site_design_rules import PRO_SITE_STRUCTURE
except ImportError:      # module absent : on garde le comportement précédent
    PRO_SITE_STRUCTURE = ""

# Verbes / expressions qui demandent clairement une mise en ligne.
_POSITIVE = re.compile(
    r"""(?ix)
    \b(
        h[ée]berg(?:e|er|ez|ée?s?)(?:-\w+)?            # héberge(-le), héberger, hébergé
      | (?:avec|et|puis)\s+h[ée]bergement              # « avec hébergement » (pas « société d'hébergement »)
      | met(?:s|t\w*)?(?:-\w+)?\s+(?:\S+\s+){0,3}?en\s+ligne   # mets-le en ligne, mettre le projet en ligne
      | mise\s+en\s+ligne
      | en\s+ligne\s+(?:imm[ée]diatement|directement|tout\s+de\s+suite)
      | d[ée]ploi\w*                                   # déploie, déployer, déploiement
      | d[ée]ploy\w*
      | rends?-?(?:le|la)?\s*(?:accessible|public)\b
      | host(?:ing|ed|s)?
      | deploy(?:ed|ing|s|ment)?
      | go\s+live
      | put\s+(?:it\s+|this\s+|the\s+\w+\s+)?(?:online|live)
      | make\s+(?:it\s+|this\s+)?(?:live|public|online)
    )\b
    """
)

# Négation juste avant ou juste après le verbe.
_NEG_BEFORE = re.compile(
    r"(?i)(\bsans\b|\bne\b|\bn'|\bpas\b|\bjamais\b|\binutile\b|\bplus besoin\b|"
    r"\bwithout\b|\bnot\b|\bdon'?t\b|\bno\b|\bnever\b|\bdo not\b)"
)
_NEG_AFTER = re.compile(r"(?i)^\W{0,3}(?:[a-zéèê']{1,6}\W+){0,2}(pas|plus|jamais|not|never)\b")

# Un fournisseur NON pris en charge est nommé juste après : on ne met pas en ligne chez nous.
# (Render, Vercel, Netlify et Cloudflare Pages sont pris en charge : voir detect_provider.)
_OTHER_TARGET = re.compile(
    r"(?i)^[^.\n]{0,40}\b(github\s+pages|gitlab\s+pages|railway|fly\.io|"
    r"firebase|heroku|surge)\b"
)

# Fournisseurs d'hébergement pris en charge, tels qu'on les écrit dans une phrase.
_PROVIDER_WORDS = (
    ('tiiny', re.compile(r"(?i)\btiiny(?:\s*host)?\b|\btiny\s*pages?\b|\btinypages?\b|\btiiny\.site\b")),
    ('vercel', re.compile(r"(?i)\bvercel\b")),
    ('netlify', re.compile(r"(?i)\bnetlify\b")),
    ('cloudflare', re.compile(r"(?i)\bcloudflare(?:\s+pages)?\b|\bpages\.dev\b")),
    ('render', re.compile(r"(?i)\brender(?:\.com)?\b(?=[^.\n]{0,30}\b(?:host|deploy|h[ée]berg|d[ée]ploi|site|static)|\s*$)|"
                          r"(?:sur|on|chez|to|via|with|avec)\s+render\b")),
)


def detect_provider(text: str):
    """Fournisseur d'hébergement nommé dans la demande (« vercel », « netlify », « cloudflare », « render »), ou None."""
    if not text or not isinstance(text, str):
        return None
    t = text[:4000]
    best, pos = None, None
    for slug, rx in _PROVIDER_WORDS:
        m = rx.search(t)
        if m and (pos is None or m.start() < pos):
            best, pos = slug, m.start()
    return best


def detect_hosting_intent(text: str) -> bool:
    """True si le texte demande de mettre le projet en ligne (affirmatif, sans autre cible)."""
    if not text or not isinstance(text, str):
        return False
    text = text[:4000]

    for m in _POSITIVE.finditer(text):
        start, end = m.start(), m.end()
        before = text[max(0, start - 30):start]
        after = text[end:end + 40]

        if _NEG_BEFORE.search(before):
            continue
        if _NEG_AFTER.search(after):
            continue
        if _OTHER_TARGET.search(after):
            continue
        return True
    return False


# Consigne ajoutée au contexte de génération quand on sait que le projet sera hébergé.
HOSTING_GENERATION_HINT = (
    "\n\n[Contexte hébergement] Ce projet sera mis en ligne automatiquement en tant que site "
    "STATIQUE. Règles obligatoires : le fichier d'entrée doit avoir EXACTEMENT le chemin "
    "\"index.html\" (à la racine, jamais dans un sous-dossier) ; CSS et JS en fichiers relatifs "
    "(ex. \"style.css\", \"script.js\") ; aucun framework, aucun package.json, aucune étape de build, "
    "aucune dépendance serveur ; images via URL ou SVG inline. Donne aussi un nom de projet court (balise <<<PROJECT: ...>>>) "
    "en minuscules avec tirets (ex. \"restaurant-le-gourmet\"). Chaque fichier appelé par une page HTML "
    "doit être ÉCRIT dans ta réponse, avec exactement le chemin utilisé dans le lien."
)


# Règles injectées DANS le prompt de génération (avant la demande) quand le site doit être hébergé.
# Elles remplacent la « structure de projet recommandée » du prompt Forge générique.
# (Le FORMAT de réponse — blocs <<<FILE: chemin>>> — est donné par le prompt système forge_engine.FORGE_SITE_SYSTEM_PROMPT.)
STATIC_SITE_RULES = (
    "## RÈGLES PRIORITAIRES — SITE WEB STATIQUE À HÉBERGER\n"
    "Ces règles REMPLACENT toute autre consigne de structure (modulaire, framework, backend, tests) :\n"
    "- Génère un site STATIQUE : HTML + CSS + JavaScript uniquement.\n"
    "- Le fichier d'entrée a EXACTEMENT le chemin \"index.html\", à la RACINE (jamais dans un sous-dossier, jamais sous un autre nom) : il est TOUJOURS écrit, en premier.\n"
    "- CHEMINS : sans « ./ » ni « / » au début, en minuscules, sans espace (style.css, script.js, menu.html). "
    "Le chemin écrit dans <<<FILE: ...>>> doit être IDENTIQUE à celui du lien href/src qui appelle ce fichier.\n"
    "- NOMBRE DE PAGES selon la demande : si l'utilisateur demande « une page » / une landing page → index.html seul (sections avec ancres). "
    "Pour un site, une plateforme, un restaurant, une entreprise, une école, une boutique, un portfolio... → SITE MULTI-PAGES : "
    "index.html (accueil) + 3 à 6 autres pages .html à la racine (ex. menu.html, galerie.html, apropos.html, contact.html), "
    "UN SEUL style.css et UN SEUL script.js partagés, le MÊME en-tête/menu et le MÊME pied de page sur toutes les pages, "
    "le menu pointe vers les pages (href=\"menu.html\"), la page active est mise en évidence. 12 fichiers maximum.\n"
    "- Chaque fichier appelé par une page (<link>, <script>, <a href=\"page.html\">) doit être ÉCRIT dans ta réponse. "
    "Aucun lien vers un fichier ou une page qui n'existe pas.\n"
    "- Ordre d'écriture : index.html d'abord, puis style.css, puis script.js, puis les autres pages.\n"
    "- INTERDIT : Flask, Django, Node, React/Vue, package.json, requirements.txt, Dockerfile, étape de build, backend.\n"
    "- Fonctions dynamiques demandées (comptes, connexion, tableau de bord, progression, quiz, cours, panier, paiement, "
    "contact) : SIMULE-les 100 % dans le navigateur (localStorage, données d'exemple dans le JavaScript, quiz interactifs, "
    "liens mailto: ou boutons de démonstration). Aucun appel à un backend.\n"
    "- IMAGES (OBLIGATOIRE) : au moins 5 images <img> au total dans le site (héros, cartes, galerie...), chargées EN LIGNE. "
    "Tu n'écris JAMAIS de fichier image local (.jpg, .png...) et tu n'inventes JAMAIS d'adresse. La SEULE source autorisée est : "
    "https://picsum.photos/seed/MOT/LARGEUR/HAUTEUR  — MOT = un mot-clé en minuscules sans espace, DIFFÉRENT pour chaque image "
    "(ex. https://picsum.photos/seed/plat1/800/600, https://picsum.photos/seed/salle2/1200/700). "
    "Chaque <img> a : alt descriptif, width et height, loading=\"lazy\", et le CSS met object-fit:cover. "
    "Les logos et icônes restent en SVG inline.\n"
    "- Nom du projet (balise <<<PROJECT: ...>>>) : court, minuscules et tirets (ex. restaurant-le-gourmet).\n"
    "- Le site doit être complet, soigné, responsive, avec du vrai contenu (pas de lorem ipsum).\n"
    "- Qualité attendue : accessibilité (alt, label, aria, contraste), référencement (title, meta description, Open Graph), "
    "favicon en SVG intégré, animations discrètes, formulaires validés en JavaScript (message de confirmation, aucun envoi "
    "vers un serveur inexistant).\n"
    "- Reste efficace : CSS compact (variables CSS, aucune répétition), pages concises, pour que la réponse ne soit jamais coupée.\n"
    + PRO_SITE_STRUCTURE
)
