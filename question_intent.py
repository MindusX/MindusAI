"""
question_intent.py
==================
Une QUESTION n'est pas une commande de code.

Avant : « Est-ce que je peux me coder une application ? » faisait écrire du code dans la conversation, parce que la
consigne du chat impose un bloc de code pour tout contenu de fichier et que rien ne distinguait « peut-on le faire ? »
de « fais-le ».

Deux niveaux, tous deux décidés par le SYSTÈME avant que le modèle écrive :

1. possibility_question()  — « puis-je / est-ce possible de / can I … coder, créer, construire une application ? »
   Réponse OUI/NON en langage naturel, AUCUN code, AUCUNE génération, et une seule question de suite
   (« Voulez-vous que je la crée maintenant ? »). Un « oui » ensuite lance la création (règle de confirmation de
   intent_router). Les ordres polis AVEC sujet (« peux-tu créer un site pour mon restaurant ? ») restent des ordres.

2. question_style()  — toute autre question d'information (« comment… », « pourquoi… », « c'est quoi… ») sans demande
   explicite de code : on répond d'abord en prose, le code n'apparaît que s'il est indispensable et court.
   Ce niveau ne coupe rien (recherche web, outils) : il ne fait qu'ajouter une consigne de style.
"""

import re
from typing import Any, Dict, List, Optional

# « je / on / il est possible » : l'utilisateur demande si une chose est POSSIBLE (pour lui), il ne l'ordonne pas
_POSS_OPENER = re.compile(r"""(?ix)
    est[-\s]?ce\s+qu(?:e|['’])\s*(?:je|j['’]|on|l['’]?\s*on|ça|ca|c['’]est)\s*(?:peux|peut|pourrais|pourrait|puis|est\s+possible|serait\s+possible)?
  | \bpuis[-\s]?je\b | \bpourrais[-\s]?je\b | \bpeut[-\s]?on\b | \bpourrait[-\s]?on\b | \bpeux[-\s]?je\b
  | \b(?:je|j['’])\s*(?:peux|pourrais)\b
  | est[-\s]?(?:il|ce)\s+possible | c['’]est\s+possible | (?:il\s+est\s+)?possible\s+de
  | y\s+a[-\s]?t[-\s]?il\s+(?:un\s+)?moyen | existe[-\s]?t[-\s]?il\s+(?:un\s+)?moyen
  | \bcan\s+i\b | \bcould\s+i\b | \bmay\s+i\b | \bam\s+i\s+able | \bis\s+it\s+possible | \bis\s+there\s+a\s+way | \bcan\s+we\b
  | \bpuedo\b | \bse\s+puede\b | \bes\s+posible\b | \bposso\b | [ée]\s+poss[íi]vel | \bkann\s+ich\b | \bist\s+es\s+m[öo]glich\b
""")

_BUILD_VERB = re.compile(r"""(?ix)\b(
    cod\w* | programm\w* | d[ée]velopp\w* | cr[ée]\w* | fai(?:re|s) | construi\w* | r[ée]alis\w* | g[ée]n[èe]r\w* | [ée]cri\w* |
    build\w* | creat\w* | mak\w* | writ\w* | develop\w* | generat\w* | code | program | crear | hacer | escribir | desarroll\w* |
    criar | fazer | erstell\w* | bauen | entwickl\w* | utili[sz]\w* | use
)\b""")

_BUILD_OBJECT = re.compile(r"""(?ix)\b(
    application\w* | applis? | apps? | site\w* | sites? | projets? | projects? | jeux? | games? | logiciels? | softwares? |
    bots? | programmes? | programs? | apis? | plateformes? | platforms? | outils? | tools? | saas | extensions? | scripts? |
    proyectos? | aplicaci[óo]n(?:es)? | sitios? | aplicativos? | anwendung | webseite
)\b""")

# ordre explicite de produire du code / un fichier : on ne bride rien
_WANTS_CODE = re.compile(r"""(?ix)(
    \b(?:[ée]cris|[ée]crire|donne|donnez|montre|montrez|fournis|fournir|g[ée]n[èe]re|g[ée]n[ée]rer|affiche|envoie|envoyez)[-\s]*(?:moi|nous|le|la|les|un|une|ce|cette)?\b[^.?!]{0,40}?
        \b(?:code|script|fichier|fonction|classe|exemple|snippet|programme|requ[êe]te|commande)\b
  | \b(?:write|give|show|generate|provide|send)\b[^.?!]{0,40}?\b(?:code|script|file|function|class|example|snippet|program|query|command)\b
  | \b(?:le|the)\s+code\b | \bcode\s+(?:complet|source|entier|full|source)\b | ```
)""")

_QUESTION_OPENER = re.compile(r"""(?ix)^\W*(
    comment | pourquoi | c['’]est\s+quoi | qu['’]est[-\s]ce | quelle?s? | quels? | combien | quand | o[ùu]\s | lequel | laquelle |
    est[-\s]ce | qui\s | pourquoi |
    how\b | why\b | what\b | which\b | when\b | where\b | who\b | is\b | are\b | does\b | do\b | should\b | would\b |
    c[óo]mo | por\s+qu[ée] | qu[ée]\s | cu[áa]l | cu[áa]ndo | d[óo]nde | wie\b | warum\b | was\b
)""")

# demande d'AGIR (créer, héberger...) : jamais traitée comme une simple question de style
_ORDER_INSIDE = re.compile(r"(?i)\b(h[ée]berge\w*|d[ée]ploie\w*|mets?\s+en\s+ligne|publie\w*|host\s+it|deploy\s+it|put\s+it\s+online)\b")

# « peux-tu coder… ? », « can you write… ? » : demande POLIE adressée à l'IA = un ordre, pas une question
_POLITE_ORDER = re.compile(r"""(?ix)(
    \b(?:peux|peut|pouvez|pourrais|pourriez|veux|voudrais|voulez)[-\s]*(?:tu|vous)\b | \b(?:tu|vous)\s+(?:peux|pouvez|pourrais|pourriez)\b |
    \b(?:can|could|would|will)\s+(?:you|u)\b | \bplease\b | \bs['’]il\s+(?:te|vous)\s+pla[iî]t\b | \bstp\b | \bsvp\b |
    \bpuedes\b | \bpodr[ií]as\b | \bkannst\s+du\b | \bpode\b
)""")

POSSIBILITY_STEER = (
    "[CONSIGNE SYSTÈME — ne la mentionne pas] L'utilisateur demande si une chose est POSSIBLE (par exemple s'il peut coder "
    "ou créer une application avec toi). C'est une QUESTION, pas une commande. Réponds NORMALEMENT, dans sa langue, en 3 à 7 "
    "lignes de texte simple : commence par la réponse (oui / non / ça dépend), puis explique en deux ou trois phrases comment "
    "cela se passe sur la plateforme (la plateforme génère le projet, crée le dépôt Git et peut le mettre en ligne ; il peut "
    "aussi demander des modifications ensuite). N'écris AUCUN bloc de code, AUCUN nom de fichier, AUCUNE arborescence, ne "
    "génère rien et ne lance rien. Termine par UNE seule question de suite, par exemple : « Voulez-vous que je la crée "
    "maintenant ? Dites-moi ce qu'elle doit faire. »"
)

QUESTION_STYLE = (
    "[STYLE — ne le mentionne pas] Le dernier message est une QUESTION, pas une demande de code. Réponds d'abord en langage "
    "naturel, directement (2 à 8 lignes). N'écris un bloc de code que si la réponse en a vraiment besoin, et alors court "
    "(une commande ou un exemple de moins de 12 lignes). Ne génère pas de projet ni de fichiers complets. Si une suite utile "
    "existe (créer ou coder quelque chose), propose-la en UNE phrase à la fin."
)


def possibility_question(prompt: str, history: Optional[List[Dict[str, str]]] = None,
                         last_site: Optional[Dict[str, Any]] = None,
                         attachments: Optional[list] = None) -> Optional[Dict[str, Any]]:
    """« Puis-je me coder une application ? » -> réponse normale, rien n'est généré. None si ce n'est pas ce cas."""
    text = (prompt or '').strip()
    if not text or len(text) > 240 or attachments or '```' in text:
        return None
    if not _POSS_OPENER.search(text):
        return None
    if not (_BUILD_VERB.search(text) and _BUILD_OBJECT.search(text)):
        return None
    if _ORDER_INSIDE.search(text):
        return None
    # « puis-je modifier mon site ? » alors qu'un site existe : la plateforme gère la modification, on ne coupe pas
    if last_site and re.search(r"(?i)\b(modifi\w+|mettre\s+[àa]\s+jour|update|edit|chang\w+)\b", text):
        return None
    return {'kind': None, 'static': True, 'reason': 'possibility_question', 'steer': POSSIBILITY_STEER}


def question_style(prompt: str, attachments: Optional[list] = None) -> str:
    """Consigne de style pour une question d'information sans demande de code ('' si ce n'est pas une question)."""
    text = (prompt or '').strip()
    if not text or len(text) > 320 or attachments or '```' in text:
        return ''
    if not (text.endswith('?') or text.endswith('？') or _QUESTION_OPENER.search(text)):
        return ''
    if _WANTS_CODE.search(text) or _ORDER_INSIDE.search(text) or _POLITE_ORDER.search(text):
        return ''
    return QUESTION_STYLE
