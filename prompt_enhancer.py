"""
prompt_enhancer.py
==================
Avant de générer, le SYSTÈME transforme la demande de l'utilisateur en cahier des charges professionnel, structuré,
puis ce cahier des charges est donné au modèle qui écrit le code.

  « crée un site pour mon restaurant »
        -> Objectif, public, pages et sections, contenu crédible (jamais de lorem ipsum), design (palette, typographies),
           comportements, contraintes techniques, règles de vérité (aucune URL / téléphone / avis inventés),
           critères d'acceptation.

Deux niveaux, toujours disponibles :
  1. enhance_with_ai()  : un modèle rapide rédige le cahier des charges (limite de temps stricte).
  2. enhance_with_rules(): gabarit déterministe (aucun appel réseau) si le modèle est lent, indisponible ou incohérent.
La demande ORIGINALE de l'utilisateur reste toujours dans le cahier des charges : rien n'est perdu ni transformé en autre chose.
"""

import logging
import re
import threading
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

AI_TIMEOUT_S = 25
MAX_SPEC_CHARS = 6000

# ------------------------------------------------------------
# Types de sites : sections et ton par défaut
# ------------------------------------------------------------
_TYPES = [
    ('restaurant', r"(?i)\b(restaurant|bistro|pizzeria|brasserie|caf[ée]|boulangerie|p[âa]tisserie|traiteur|bar\b|food)\b",
     ["Hero plein écran avec accroche et bouton de réservation", "Menu par catégories avec prix", "Spécialités / plat du jour",
      "Galerie photos", "Histoire et équipe", "Avis clients (formulés comme exemples, sans noms réels)", "Horaires et accès", "Contact / réservation"],
     "chaleureux, appétissant", ["#1f3d2b", "#c8a15a", "#faf7f2"], ("Playfair Display", "Inter")),
    ('portfolio', r"(?i)\b(portfolio|cv|freelance|photographe|designer|artiste|d[ée]veloppeur|vid[ée]aste)\b",
     ["Hero avec nom, métier et accroche", "Projets en grille avec filtres", "Détail d'un projet", "Compétences", "Parcours",
      "Témoignages (exemples)", "Contact"], "moderne, minimal, confiant", ["#111827", "#6366f1", "#f9fafb"], ("Space Grotesk", "Inter")),
    ('boutique', r"(?i)\b(boutique|e-?commerce|vente|shop|store|produits?|catalogue|mode|v[êe]tements?)\b",
     ["Hero avec offre", "Catégories", "Grille de produits (prix, bouton ajouter)", "Panier fonctionnel côté navigateur",
      "Avantages (livraison, retours, paiement)", "Avis (exemples)", "FAQ", "Contact"], "clair, rassurant, orienté conversion",
     ["#0f172a", "#f59e0b", "#ffffff"], ("Poppins", "Inter")),
    ('saas', r"(?i)\b(saas|application|plateforme|dashboard|logiciel|startup|outil|vpn|api|crm|erp)\b",
     ["Hero avec proposition de valeur et appel à l'action", "Fonctionnalités clés", "Comment ça marche (3 étapes)", "Tarifs en 3 offres",
      "Preuves sociales (exemples)", "FAQ", "Appel à l'action final", "Pied de page complet"], "technique, net, digne de confiance",
     ["#0b1220", "#22c55e", "#f8fafc"], ("Inter", "JetBrains Mono")),
    ('association', r"(?i)\b(association|ong|fondation|[ée]glise|mosqu[ée]e|communaut[ée]|club|[ée]cole|universit[ée]|formation)\b",
     ["Hero avec mission", "Nos actions", "Événements à venir", "Comment aider / s'inscrire", "Équipe", "Actualités", "Contact"],
     "humain, engagé, accessible", ["#0f4c5c", "#e36414", "#fdf6ec"], ("Merriweather", "Inter")),
    ('blog', r"(?i)\b(blog|magazine|actualit[ée]s?|journal|articles?)\b",
     ["En-tête et navigation par catégories", "Article à la une", "Liste d'articles", "Page article lisible", "À propos de l'auteur",
      "Inscription newsletter", "Pied de page"], "éditorial, lisible", ["#1c1917", "#b45309", "#fafaf9"], ("Source Serif 4", "Inter")),
    ('vitrine', r"(?i)\b(.*)",   # défaut : site vitrine d'entreprise / service
     ["Hero avec accroche et appel à l'action", "Services", "Pourquoi nous choisir", "Réalisations", "Témoignages (exemples)", "FAQ",
      "Contact avec formulaire"], "professionnel, sobre, rassurant", ["#0f172a", "#2563eb", "#f8fafc"], ("Poppins", "Inter")),
]

_COLOR_WORDS = re.compile(
    r"(?i)\b(vert|green|bleu|blue|rouge|red|noir|black|blanc|white|orange|violet|purple|rose|pink|jaune|yellow|dor[ée]|gold|gris|gray|grey|turquoise|marron|brown)\b")

_LANG_NAME = {'fr': 'français', 'en': 'anglais', 'es': 'espagnol'}


def detect_type(prompt: str) -> Dict[str, Any]:
    for key, rx, sections, tone, palette, fonts in _TYPES:
        if re.search(rx, prompt or ''):
            return {'key': key, 'sections': sections, 'tone': tone, 'palette': palette, 'fonts': fonts}
    return {}


# ------------------------------------------------------------
# Niveau 2 : gabarit déterministe
# ------------------------------------------------------------
_CAP_TEXT = {
    'database': "Données persistantes (base de données) avec modèles clairs et migrations simples",
    'auth': "Inscription, connexion, déconnexion, mots de passe hachés, sessions sécurisées",
    'admin': "Tableau de bord d'administration : cartes de chiffres, tableaux triables, formulaires de création / modification",
    'payments': "Paiement en ligne (clé secrète uniquement côté serveur, via variable d'environnement)",
    'email': "Envoi d'e-mails transactionnels (confirmation, notification) via le service connecté",
    'sms': "Envoi de messages / SMS via le service connecté",
    'storage': "Envoi et stockage de fichiers / images avec validation de type et de taille",
    'ai': "Fonction d'intelligence artificielle via une clé API en variable d'environnement",
    'calendar': "Prise de rendez-vous / calendrier avec créneaux et confirmation",
    'realtime': "Mises à jour en temps réel",
    'analytics': "Suivi statistique respectueux de la vie privée",
    'backend': "API / backend structuré",
}


def enhance_with_rules(prompt: str, mode: str = 'static', needs: Optional[List[str]] = None, lang: str = 'fr',
                       connected_hint: str = '') -> str:
    """Cahier des charges sans appel réseau. Toujours valide, toujours rapide."""
    needs = needs or []
    t = detect_type(prompt) or {'key': 'vitrine', 'sections': _TYPES[-1][2], 'tone': _TYPES[-1][3],
                                'palette': _TYPES[-1][4], 'fonts': _TYPES[-1][5]}
    user_colors = sorted({m.group(1).lower() for m in _COLOR_WORDS.finditer(prompt or '')})
    palette = (f"Couleurs demandées par l'utilisateur : {', '.join(user_colors)} (à respecter strictement ; ajoute des neutres)."
               if user_colors else f"Palette proposée : {', '.join(t['palette'])} (fond, accent, texte).")
    lang_name = _LANG_NAME.get(lang, 'la langue de la demande')

    lines = [
        "CAHIER DES CHARGES (rédigé par le système à partir de la demande ; à suivre point par point)",
        "",
        "## 1. Demande de l'utilisateur (prioritaire, jamais contredite)",
        (prompt or '').strip()[:1500],
        "",
        f"## 2. Objectif et public\nType de projet : {t['key']}. Ton : {t['tone']}. "
        f"Langue des textes du site : {lang_name}. Public : visiteurs sur téléphone en majorité.",
        "",
        "## 3. Pages et sections (dans cet ordre, toutes complètes)",
    ]
    lines += [f"- {s}" for s in t['sections']]
    lines += [
        "",
        "## 4. Contenu",
        "- Textes réalistes, précis et adaptés au sujet ; AUCUN lorem ipsum ; titres accrocheurs ; appels à l'action clairs.",
        "- Chiffres, prix et noms : plausibles et marqués comme exemples modifiables dans un commentaire, jamais présentés comme des faits vérifiés.",
        "",
        "## 5. Design",
        f"- {palette}",
        f"- Typographies : {t['fonts'][0]} (titres) + {t['fonts'][1]} (texte), avec repli système.",
        "- Mobile d'abord, grille fluide, espacements généreux, contrastes AA, états survol / focus visibles, animations légères.",
        "- Images : dégradés, formes CSS ou SVG intégrés ; aucune image distante cassée.",
    ]
    if mode == 'project' or any(c in needs for c in _CAP_TEXT if c != 'backend'):
        lines += ["", "## 6. Fonctionnalités serveur"]
        for c in needs:
            if c in _CAP_TEXT:
                lines.append(f"- {_CAP_TEXT[c]}")
        lines += ["- Validation des entrées côté serveur, messages d'erreur clairs, aucune clé en dur : os.environ / .env.example.",
                  "- README court : installation, variables d'environnement, lancement."]
        if connected_hint:
            lines.append(f"- Services déjà connectés par l'utilisateur : {connected_hint}.")
    else:
        lines += ["", "## 6. Technique", "- Site statique : index.html à la racine, CSS et JS séparés, aucun framework ni build.",
                  "- Formulaires : validation JavaScript et message de confirmation ; action configurable (aucun service inventé)."]
    lines += [
        "",
        "## 7. Règles de vérité (obligatoires)",
        "- N'invente JAMAIS d'URL réelle, de numéro de téléphone, d'adresse e-mail ou de réseau social : utilise « # » ou des valeurs neutres clairement factices.",
        "- N'écris aucune phrase affirmant que le site est déployé ou en ligne : le système s'en occupe.",
        "- Chaque lien interne, chaque ancre et chaque fichier référencé doit exister.",
        "",
        "## 8. Critères d'acceptation",
        "- Le projet s'ouvre sans erreur ; tous les boutons et liens fonctionnent ; rendu correct de 360 px à 1440 px ;",
        "  aucune section vide ; code propre et commenté là où c'est utile.",
    ]
    return '\n'.join(lines)[:MAX_SPEC_CHARS]


# ------------------------------------------------------------
# Niveau 1 : rédaction par un modèle rapide
# ------------------------------------------------------------
_AI_SYSTEM = (
    "Tu es un architecte produit senior. Tu transformes une demande brève en CAHIER DES CHARGES professionnel, "
    "précis et directement exploitable par un développeur. Tu ne codes pas.\n"
    "Réponds en Markdown, en {lang_name}, 450 mots maximum, avec EXACTEMENT ces sections :\n"
    "## Objectif et public\n## Pages et sections (liste ordonnée, détaillée)\n## Contenu (textes réalistes, jamais de lorem ipsum)\n"
    "## Design (palette en hexadécimal, 2 typographies, ambiance, responsive)\n## Fonctionnalités\n"
    "## Technique (statique ou backend, fichiers attendus)\n## Critères d'acceptation\n"
    "Règles : respecte à la lettre ce que l'utilisateur a demandé (noms, couleurs, langue, fonctionnalités) ; complète intelligemment "
    "ce qui manque ; n'invente jamais d'URL, de téléphone, d'e-mail ni de statistiques présentées comme réelles ; "
    "n'écris jamais que le site est déployé."
)


def _valid_spec(text: str, prompt: str) -> bool:
    if not text or len(text) < 350 or len(text) > MAX_SPEC_CHARS * 2:
        return False
    if text.count('##') < 4:
        return False
    return not re.search(r"(?i)(je ne peux pas|i can'?t|as an ai|en tant qu['’]ia)", text[:300])


def enhance_with_ai(prompt: str, mode: str, needs: List[str], lang: str, ask: Callable[[List[Dict[str, str]]], str],
                    connected_hint: str = '', timeout_s: float = AI_TIMEOUT_S) -> Optional[str]:
    """`ask(messages) -> texte` ; abandonné après timeout_s secondes (le thread est laissé de côté)."""
    user = (f"Demande de l'utilisateur :\n{(prompt or '').strip()[:1500]}\n\n"
            f"Type de livrable décidé par le système : {'projet avec backend' if mode == 'project' else 'site statique'}.\n"
            f"Besoins détectés : {', '.join(needs) if needs else 'aucun besoin serveur'}.\n"
            f"Services connectés : {connected_hint or 'aucun'}.")
    messages = [{'role': 'system', 'content': _AI_SYSTEM.format(lang_name=_LANG_NAME.get(lang, 'la langue de la demande'))},
                {'role': 'user', 'content': user}]
    box: Dict[str, str] = {}

    def run():
        try:
            box['text'] = (ask(messages) or '').strip()
        except Exception as e:
            logger.warning(f"[Enhancer] modèle indisponible: {e}")

    th = threading.Thread(target=run, daemon=True, name='prompt-enhancer')
    th.start()
    th.join(timeout_s)
    text = box.get('text', '')
    text = re.sub(r"(?is)<think>.*?(?:</think>|$)", '', text).strip()
    if text.startswith('```'):
        text = re.sub(r"^```[a-z]*\n|\n```$", '', text).strip()
    return text if _valid_spec(text, prompt) else None


def build_spec(prompt: str, mode: str = 'static', needs: Optional[List[str]] = None, lang: str = 'fr',
               ask: Optional[Callable[[List[Dict[str, str]]], str]] = None, connected_hint: str = '') -> Dict[str, str]:
    """
    Retourne {'spec': cahier des charges final, 'source': 'ai' | 'rules'}.
    Le texte final contient toujours la demande d'origine + les règles de vérité (ajoutées aussi à la version IA).
    """
    needs = needs or []
    spec = None
    if ask is not None:
        spec = enhance_with_ai(prompt, mode, needs, lang, ask, connected_hint)
    if spec:
        rules = enhance_with_rules(prompt, mode, needs, lang, connected_hint)
        truth = rules[rules.index("## 7. Règles de vérité"):]
        full = ("CAHIER DES CHARGES (rédigé par le système à partir de la demande ; à suivre point par point)\n\n"
                "## Demande de l'utilisateur (prioritaire, jamais contredite)\n" + (prompt or '').strip()[:1500] + "\n\n" + spec + "\n\n" + truth)
        return {'spec': full[:MAX_SPEC_CHARS * 2], 'source': 'ai'}
    return {'spec': enhance_with_rules(prompt, mode, needs, lang, connected_hint), 'source': 'rules'}
