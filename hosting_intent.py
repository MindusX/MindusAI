"""
hosting_intent.py
=================
Lit le texte de l'utilisateur et décide s'il demande AUSSI la mise en ligne.

  « génère un site vitrine »                   -> False (génération + dépôt Git seulement)
  « génère un site vitrine et héberge-le »     -> True  (génération + dépôt Git + mise en ligne)
  « génère un site, sans l'héberger »          -> False
  « génère un site et déploie-le sur Vercel »  -> False (autre fournisseur nommé : géré ailleurs)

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

# Un AUTRE fournisseur est nommé juste après : ce n'est pas notre hébergement Render.
_OTHER_TARGET = re.compile(
    r"(?i)^[^.\n]{0,40}\b(github\s+pages|gitlab\s+pages|vercel|netlify|cloudflare|railway|fly\.io|"
    r"firebase|heroku|surge)\b"
)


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
    "aucune dépendance serveur ; images via URL ou SVG inline. Donne aussi un \"project_name\" court "
    "en minuscules avec tirets (ex. \"restaurant-le-gourmet\")."
)


# Règles injectées DANS le prompt de génération (avant la demande) quand le site doit être hébergé.
# Elles remplacent la « structure de projet recommandée » du prompt Forge générique.
STATIC_SITE_RULES = (
    "## RÈGLES PRIORITAIRES — SITE WEB STATIQUE À HÉBERGER\n"
    "Ces règles REMPLACENT toute autre consigne de structure (modulaire, framework, backend, tests) :\n"
    "- Génère un site STATIQUE : HTML + CSS + JavaScript uniquement.\n"
    "- Le fichier d'entrée a EXACTEMENT le chemin \"index.html\", à la RACINE (jamais dans un sous-dossier).\n"
    "- CSS et JS dans des fichiers relatifs à la racine (ex. \"style.css\", \"script.js\") ou intégrés dans index.html.\n"
    "- INTERDIT : Flask, Django, Node, React/Vue, package.json, requirements.txt, Dockerfile, étape de build, backend.\n"
    "- Images : URL absolues ou SVG inline (aucun fichier binaire).\n"
    "- \"project_name\" : court, minuscules et tirets (ex. \"restaurant-le-gourmet\").\n"
    "- Le site doit être complet, soigné, responsive, avec du vrai contenu (pas de lorem ipsum).\n"
    "- Reste CONCIS : 3 fichiers maximum (index.html, style.css, script.js), CSS compact et sans répétition, "
    "environ 350 lignes de code au total, pour que la réponse ne soit jamais coupée.\n"
    + PRO_SITE_STRUCTURE
)
