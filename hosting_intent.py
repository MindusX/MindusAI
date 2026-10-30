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
    "statique. S'il s'agit d'un site web, fournis un fichier index.html à la racine, avec "
    "CSS/JS en fichiers relatifs, sans dépendance serveur."
)
