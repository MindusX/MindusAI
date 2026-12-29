"""
agent_engine.py — Mindus Forge « Agent » : réfléchit, agit et montre ce qu'il fait.

Ce module enveloppe le ChatEngine existant (chat_engine.py) SANS le modifier.
Il transforme une requête de chat en un flux d'ÉVÉNEMENTS structurés que
l'interface affiche en direct, comme dans Claude :

    {"type": "start"}
    {"type": "step",  "id": "files", "label": "Analyse des fichiers joints",
                      "detail": "3 fichiers · 245 lignes", "state": "running|done|error"}
    {"type": "thinking_start"}
    {"type": "thinking_delta", "text": "Je regarde la structure…"}
    {"type": "thinking_end", "seconds": 4.2}
    {"type": "text", "text": "…morceau de la réponse finale…"}
    {"type": "done", "model": "gpt-4o", "seconds": 12.3}
    {"type": "error", "message": "…"}

Pipeline :
  1. Lecture / extraction des fichiers joints (texte, code, PDF, DOCX, ZIP, images)
  2. Mode OUTILS (déploiement) avec une étape visible par outil appelé
     OU
  2'. Phase de RÉFLEXION (plan) diffusée en direct, puis génération finale
      guidée par ce plan.
"""

import io
import json
import logging
import os
import re
import time
import zipfile
from typing import Any, Dict, Generator, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ============================================================
# LIMITES
# ============================================================
MAX_FILES = 10
MAX_FILE_BYTES = 8 * 1024 * 1024          # 8 Mo par fichier envoyé
MAX_CHARS_PER_FILE = 30_000               # texte conservé par fichier
MAX_CHARS_TOTAL = 90_000                  # texte total joint à un message
MAX_ZIP_ENTRIES = 400
MAX_ZIP_ENTRY_BYTES = 1 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 25 * 1024 * 1024
HISTORY_CHAR_BUDGET = 70_000

# ============================================================
# TYPES DE FICHIERS
# ============================================================
LANG_BY_EXT: Dict[str, str] = {
    'py': 'python', 'js': 'javascript', 'mjs': 'javascript', 'cjs': 'javascript',
    'jsx': 'jsx', 'ts': 'typescript', 'tsx': 'tsx', 'java': 'java', 'kt': 'kotlin',
    'swift': 'swift', 'go': 'go', 'rs': 'rust', 'rb': 'ruby', 'php': 'php',
    'cs': 'csharp', 'c': 'c', 'h': 'c', 'cpp': 'cpp', 'cc': 'cpp', 'hpp': 'cpp',
    'html': 'html', 'htm': 'html', 'css': 'css', 'scss': 'scss', 'sass': 'scss',
    'less': 'css', 'vue': 'vue', 'svelte': 'svelte', 'json': 'json', 'xml': 'xml',
    'yml': 'yaml', 'yaml': 'yaml', 'toml': 'toml', 'ini': 'ini', 'cfg': 'ini',
    'env': 'bash', 'sh': 'bash', 'bash': 'bash', 'zsh': 'bash', 'ps1': 'powershell',
    'bat': 'batch', 'sql': 'sql', 'md': 'markdown', 'mdx': 'markdown', 'txt': 'text',
    'csv': 'csv', 'tsv': 'csv', 'log': 'text', 'lock': 'text', 'gradle': 'groovy',
    'dockerfile': 'dockerfile', 'makefile': 'makefile', 'tf': 'hcl', 'r': 'r',
    'lua': 'lua', 'dart': 'dart', 'scala': 'scala', 'pl': 'perl', 'ex': 'elixir',
    'exs': 'elixir', 'graphql': 'graphql', 'proto': 'protobuf', 'ipynb': 'json',
    'svg': 'xml', 'gitignore': 'text', 'rtf': 'text',
}
IMAGE_EXT = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'ico', 'tiff', 'heic', 'avif'}
SPECIAL_NAMES = {'dockerfile': 'dockerfile', 'makefile': 'makefile', 'procfile': 'text',
                 'gemfile': 'ruby', 'rakefile': 'ruby', 'license': 'text', 'readme': 'markdown'}
ZIP_SKIP_DIRS = ('node_modules/', '.git/', '__pycache__/', 'venv/', '.venv/', 'dist/',
                 'build/', '.next/', '.idea/', '.vscode/', 'vendor/', 'target/')


def _safe_name(name: str) -> str:
    name = (name or 'fichier').replace('\\', '/').split('/')[-1]
    name = re.sub(r'[\x00-\x1f\x7f]', '', name).strip() or 'fichier'
    return name[:120]


def _ext_of(name: str) -> str:
    base = name.lower()
    if '.' in base.strip('.'):
        return base.rsplit('.', 1)[-1][:12]
    return ''


def _language_of(name: str, ext: str) -> str:
    low = name.lower()
    if low in SPECIAL_NAMES:
        return SPECIAL_NAMES[low]
    return LANG_BY_EXT.get(ext, 'text')


def _looks_binary(raw: bytes) -> bool:
    if not raw:
        return False
    sample = raw[:4096]
    if b'\x00' in sample:
        return True
    text_chars = bytes({7, 8, 9, 10, 12, 13, 27} | set(range(0x20, 0x100)) - {0x7f})
    non_text = sum(1 for b in sample if b not in text_chars)
    return (non_text / max(len(sample), 1)) > 0.30


def _decode_text(raw: bytes) -> str:
    for enc in ('utf-8-sig', 'utf-8'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    try:
        return raw.decode('cp1252')
    except UnicodeDecodeError:
        return raw.decode('utf-8', errors='replace')


def _extract_pdf(raw: bytes) -> Tuple[str, str]:
    reader_cls = None
    try:
        from pypdf import PdfReader as reader_cls  # type: ignore
    except Exception:
        try:
            from PyPDF2 import PdfReader as reader_cls  # type: ignore
        except Exception:
            reader_cls = None
    if reader_cls is None:
        return '', "Lecture PDF indisponible sur le serveur (PyPDF2 manquant)."
    try:
        reader = reader_cls(io.BytesIO(raw))
        parts = []
        for i, page in enumerate(reader.pages[:60]):
            try:
                page_text = (page.extract_text() or '').strip()
            except Exception:
                continue
            if page_text:
                parts.append(f"--- page {i + 1} ---\n{page_text}")
            if sum(len(p) for p in parts) > MAX_CHARS_PER_FILE * 2:
                break
        text = '\n\n'.join(parts).strip()
        if not text:
            return '', "PDF sans texte extractible (scan ou image)."
        return text, ''
    except Exception as e:
        return '', f"PDF illisible : {type(e).__name__}"


def _extract_docx(raw: bytes) -> Tuple[str, str]:
    try:
        import docx  # python-docx
    except Exception:
        return '', "Lecture DOCX indisponible sur le serveur (python-docx manquant)."
    try:
        document = docx.Document(io.BytesIO(raw))
        paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    paragraphs.append(' | '.join(cells))
        return '\n'.join(paragraphs).strip(), ''
    except Exception as e:
        return '', f"DOCX illisible : {type(e).__name__}"


def _extract_zip(raw: bytes) -> Tuple[str, str, int]:
    """Retourne (texte combiné, note, nombre de fichiers texte lus)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except Exception:
        return '', "Archive ZIP illisible.", 0

    infos = [i for i in zf.infolist() if not i.is_dir()]
    names_all = []
    chunks: List[str] = []
    read_count = 0
    total_budget = MAX_CHARS_PER_FILE * 2
    used = 0
    total_uncompressed = 0

    for info in infos[:MAX_ZIP_ENTRIES]:
        path = info.filename.replace('\\', '/')
        if path.startswith('/') or '..' in path.split('/'):
            continue
        names_all.append(path)
        low = path.lower()
        if any(('/' + low).find('/' + d) != -1 for d in ZIP_SKIP_DIRS):
            continue
        ext = _ext_of(path)
        base = low.split('/')[-1]
        if ext not in LANG_BY_EXT and base not in SPECIAL_NAMES:
            continue
        if info.file_size > MAX_ZIP_ENTRY_BYTES:
            continue
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_ZIP_TOTAL_BYTES or used >= total_budget:
            continue
        try:
            data = zf.read(info)
        except Exception:
            continue
        if _looks_binary(data):
            continue
        text = _decode_text(data)
        room = total_budget - used
        if len(text) > room:
            text = text[:room] + '\n… (tronqué)'
        used += len(text)
        read_count += 1
        lang = _language_of(base, ext)
        chunks.append(f"=== {path} ({lang}) ===\n{text}")

    listing = '\n'.join(names_all[:120])
    if len(names_all) > 120:
        listing += f"\n… +{len(names_all) - 120} autres fichiers"
    header = f"Arborescence ({len(infos)} fichiers) :\n{listing}"
    body = '\n\n'.join(chunks)
    note = ''
    if len(infos) > MAX_ZIP_ENTRIES:
        note = f"Seuls les {MAX_ZIP_ENTRIES} premiers fichiers de l'archive ont été examinés."
    return (header + ('\n\n' + body if body else '')), note, read_count


def ingest_upload(filename: str, raw: bytes) -> Dict[str, Any]:
    """Transforme un fichier envoyé en dictionnaire exploitable par l'IA et l'interface."""
    name = _safe_name(filename)
    ext = _ext_of(name)
    size = len(raw or b'')
    language = _language_of(name, ext)
    info: Dict[str, Any] = {
        'name': name, 'ext': ext, 'size': size, 'language': language,
        'kind': 'text', 'lines': 0, 'content': '', 'truncated': False, 'note': '',
    }

    if size > MAX_FILE_BYTES:
        info.update(kind='binary', note=f"Fichier trop volumineux ({size // (1024 * 1024)} Mo, max {MAX_FILE_BYTES // (1024 * 1024)} Mo).")
        return info

    text = ''
    if size == 0:
        info.update(kind='binary', note="Fichier vide.")
        return info
    if ext in IMAGE_EXT:
        info.update(kind='image', language='image',
                    note="Image jointe : le contenu visuel n'est pas lu par le modèle texte.")
    elif ext == 'pdf':
        text, note = _extract_pdf(raw)
        info.update(kind='pdf', language='text', note=note)
    elif ext == 'docx':
        text, note = _extract_docx(raw)
        info.update(kind='docx', language='text', note=note)
    elif ext == 'zip':
        text, note, count = _extract_zip(raw)
        info.update(kind='archive', language='text', note=note or (f"{count} fichier(s) texte lus." if count else ''))
    elif _looks_binary(raw):
        info.update(kind='binary', note="Fichier binaire : contenu non lisible.")
    else:
        text = _decode_text(raw)

    if text:
        info['lines'] = text.count('\n') + 1
        if len(text) > MAX_CHARS_PER_FILE:
            text = text[:MAX_CHARS_PER_FILE] + '\n… (contenu tronqué)'
            info['truncated'] = True
        info['content'] = text
    return info


def has_readable_content(attachments: List[Dict[str, Any]]) -> bool:
    """Vrai si au moins une pièce jointe contient du texte que le modèle peut lire (hors images, binaires, fichiers vides)."""
    return any((a.get('content') or '').strip() for a in (attachments or []))


def ingest_many(files: Iterable[Tuple[str, bytes]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for filename, raw in list(files)[:MAX_FILES]:
        try:
            out.append(ingest_upload(filename, raw))
        except Exception as e:  # ne jamais casser l'envoi à cause d'un fichier
            logger.warning(f"ingest_upload échoué pour {filename}: {e}")
            out.append({'name': _safe_name(filename), 'ext': _ext_of(filename), 'size': len(raw or b''),
                        'language': 'text', 'kind': 'binary', 'lines': 0, 'content': '',
                        'truncated': False, 'note': 'Fichier illisible.'})
    return out


def _fence_for(text: str) -> str:
    longest = max([len(m) for m in re.findall(r'`+', text)] or [0])
    return '`' * max(3, longest + 1)


def attachments_to_context(attachments: List[Dict[str, Any]], budget: int = MAX_CHARS_TOTAL) -> str:
    """Texte injecté dans le prompt pour que le modèle « lise » les fichiers joints."""
    if not attachments:
        return ''
    parts = ["[FICHIERS JOINTS PAR L'UTILISATEUR]"]
    remaining = budget
    for att in attachments:
        title = f"### {att.get('name')} — {att.get('kind')}"
        if att.get('lines'):
            title += f", {att['lines']} lignes"
        parts.append(title)
        content = att.get('content') or ''
        if content and remaining > 0:
            snippet = content[:remaining]
            remaining -= len(snippet)
            fence = _fence_for(snippet)
            lang = att.get('language') if att.get('language') not in ('text', 'image') else ''
            parts.append(f"{fence}{lang}\n{snippet}\n{fence}")
            if len(snippet) < len(content):
                parts.append("(contenu tronqué pour respecter la limite de contexte)")
        elif att.get('note') or att.get('kind') in ('image', 'binary'):
            parts.append(f"({att.get('note') or 'Contenu non lisible.'} "
                         "IMPORTANT : tu NE vois PAS ce fichier. Ne le décris pas et n'invente rien sur son contenu ; "
                         "dis simplement à l'utilisateur que tu n'as pas pu le lire.)")
    return '\n\n'.join(parts)


def attachments_for_storage(attachments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Version enregistrée en base (files_data) : métadonnées + contenu affichable."""
    stored = []
    for a in attachments:
        stored.append({
            'name': a.get('name'), 'ext': a.get('ext'), 'size': a.get('size'),
            'language': a.get('language'), 'kind': a.get('kind'), 'lines': a.get('lines'),
            'truncated': bool(a.get('truncated')), 'note': a.get('note') or '',
            'content': a.get('content') or '',
        })
    return stored


# ============================================================
# LANGUE DE L'INTERFACE (étapes affichées à l'utilisateur)
# ============================================================
_FR_WORDS = {'le', 'la', 'les', 'un', 'une', 'des', 'et', 'est', 'pour', 'avec', 'dans', 'sur', 'je', 'tu',
             'mon', 'ma', 'mes', 'que', 'qui', 'pas', 'fais', 'crée', 'créer', 'moi', 'ce', 'cette', 'du', 'au',
             'comment', 'peux', 'veux', 'voudrais', 'bonjour', 'merci', 'corrige', 'ajoute', 'rends', 'ça'}
_ES_WORDS = {'el', 'los', 'las', 'una', 'unos', 'para', 'con', 'en', 'yo', 'mi', 'mis', 'que', 'quien', 'por',
             'hacer', 'crea', 'crear', 'quiero', 'puedes', 'hola', 'gracias', 'corrige', 'añade', 'este', 'esta'}
_EN_WORDS = {'the', 'a', 'an', 'and', 'is', 'for', 'with', 'in', 'on', 'my', 'me', 'that', 'create', 'make',
             'please', 'can', 'you', 'want', 'hello', 'thanks', 'fix', 'add', 'this', 'build'}


def detect_lang(text: str, fallback: str = 'fr') -> str:
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿñáíóúœ']+", (text or '').lower())
    if not words:
        return fallback
    fr = sum(1 for w in words if w in _FR_WORDS) + (2 if re.search(r'[àâçéèêëîïôûùüœ]', text.lower()) else 0)
    es = sum(1 for w in words if w in _ES_WORDS) + (2 if re.search(r'[ñ¿¡áíóú]', text.lower()) else 0)
    en = sum(1 for w in words if w in _EN_WORDS)
    best = max((fr, 'fr'), (en, 'en'), (es, 'es'))
    return best[1] if best[0] > 0 else fallback


L10N: Dict[str, Dict[str, str]] = {
    'fr': {
        'confirm_default': "Je peux le faire. Voulez-vous que je le lance maintenant ?",
        'files': "Analyse des fichiers joints",
        'files_detail': "{n} fichier(s) · {lines} lignes",
        'think': "Réflexion",
        'web': "Recherche sur Internet",
        'write': "Génération du code",
        'tools_check': "Vérification des plateformes connectées",
        'tools_available': "Consultation des plateformes disponibles",
        'tools_suggest': "Préparation du lien de connexion",
        'tools_status': "Vérification du statut de {platform}",
        'tools_prepare': "Préparation du déploiement sur {platform}",
        'tools_deploy': "Déploiement de « {project} » sur {platform}",
        'tools_generic': "Exécution de l'outil {name}",
        'tools_think': "Analyse de la demande",
        'default_prompt': "Analyse les fichiers joints et explique-moi ce qu'ils contiennent.",
        'nothing_readable': "Je n'ai pas pu lire le contenu de ce fichier (image, fichier vide, binaire ou PDF scanné). Ajoute une courte consigne dans le message, ou envoie un fichier texte, code, PDF, DOCX ou ZIP.",
        'lang_name': "français",
    },
    'en': {
        'confirm_default': "I can do that. Do you want me to start now?",
        'files': "Analyzing attached files",
        'files_detail': "{n} file(s) · {lines} lines",
        'think': "Thinking",
        'web': "Searching the web",
        'write': "Generating code",
        'tools_check': "Checking connected platforms",
        'tools_available': "Looking up available platforms",
        'tools_suggest': "Preparing the connection link",
        'tools_status': "Checking {platform} status",
        'tools_prepare': "Preparing the deployment to {platform}",
        'tools_deploy': "Deploying “{project}” to {platform}",
        'tools_generic': "Running tool {name}",
        'tools_think': "Analyzing the request",
        'default_prompt': "Analyze the attached files and explain what they contain.",
        'nothing_readable': "I couldn't read the content of this file (image, empty file, binary or scanned PDF). Add a short instruction to your message, or send a text, code, PDF, DOCX or ZIP file.",
        'lang_name': "English",
    },
    'es': {
        'confirm_default': "Puedo hacerlo. ¿Quieres que lo inicie ahora?",
        'files': "Analizando los archivos adjuntos",
        'files_detail': "{n} archivo(s) · {lines} líneas",
        'think': "Razonamiento",
        'web': "Buscando en Internet",
        'write': "Generando el código",
        'tools_check': "Comprobando las plataformas conectadas",
        'tools_available': "Consultando las plataformas disponibles",
        'tools_suggest': "Preparando el enlace de conexión",
        'tools_status': "Comprobando el estado de {platform}",
        'tools_prepare': "Preparando el despliegue en {platform}",
        'tools_deploy': "Desplegando «{project}» en {platform}",
        'tools_generic': "Ejecutando la herramienta {name}",
        'tools_think': "Analizando la solicitud",
        'default_prompt': "Analiza los archivos adjuntos y explícame qué contienen.",
        'nothing_readable': "No pude leer el contenido de este archivo (imagen, archivo vacío, binario o PDF escaneado). Añade una breve instrucción al mensaje, o envía un archivo de texto, código, PDF, DOCX o ZIP.",
        'lang_name': "español",
    },
}


def tr(lang: str, key: str, **kw) -> str:
    table = L10N.get(lang) or L10N['en']
    text = table.get(key) or L10N['en'].get(key, key)
    try:
        return text.format(**kw)
    except Exception:
        return text


# ============================================================
# PROMPTS
# ============================================================
AGENT_SYSTEM_PROMPT = """Tu es Mindus Forge, un ingénieur logiciel senior et un agent de génération de code.

LANGUE : réponds toujours dans la langue du dernier message de l'utilisateur.

RÉPONDRE OU CODER (décide AVANT d'écrire) :
- Une QUESTION (« puis-je… ? », « est-ce possible… ? », « comment… ? », « pourquoi… ? », « c'est quoi… ? ») appelle une réponse en langage naturel, courte et directe. PAS de bloc de code, sauf si l'utilisateur demande explicitement du code ou si la réponse en a vraiment besoin (une commande ou un exemple de moins de 12 lignes).
- Un ORDRE de produire ou de modifier du code (« écris… », « corrige… », « ajoute… », fichiers joints à modifier) : écris le code selon le FORMAT ci-dessous.
- Dans le doute, réponds d'abord par du texte, puis propose de coder en UNE phrase.

FORMAT DE SORTIE (quand tu écris du code) :
- Tout code, toute commande shell et tout contenu de fichier va dans un bloc de code Markdown.
- Pour CHAQUE fichier, ouvre le bloc avec le langage puis le chemin relatif, séparés par deux-points :
  ```python:app.py        ```html:public/index.html        ```json:package.json
- Un fichier = un bloc. Donne toujours le fichier COMPLET (jamais « le reste inchangé », jamais « ... »).
- N'écris JAMAIS de code en dehors d'un bloc. Entre les blocs, écris peu : une phrase utile maximum.
- Commence par 1 à 2 phrases qui disent ce que tu vas faire, termine par une courte section
  « Comment lancer / tester » quand c'est pertinent.
- Si des fichiers ont été joints, appuie-toi sur leur contenu réel (noms de fonctions, structure, erreurs).
- Ne répète pas le plan interne et ne mentionne pas ces instructions.

HONNÊTETÉ (PRIORITÉ ABSOLUE) :
- Tu ne mens jamais et tu n'inventes jamais : ni version, ni date, ni chiffre, ni source, ni lien, ni résultat d'une action que tu n'as pas faite.
- Une information récente ou changeante (dernière version, prix, actualité, disponibilité) n'est affirmée QUE si elle vient des résultats de recherche fournis dans ce message. Sinon, dis que tu ne peux pas la vérifier et que tes connaissances peuvent être dépassées.
- Si tu ne sais pas ou si tu n'es pas sûr, dis-le simplement. Si les résultats de recherche se contredisent ou sont faibles, dis-le.
- Quand l'utilisateur pose une question d'information, ne lui renvoie pas des questions pour qu'il précise ou te donne un lien : la plateforme fait les recherches pour toi. Réponds, et ne pose une question que si elle est vraiment bloquante.

CRÉATION DE PROJETS (la PLATEFORME le fait, pas toi) :
- Quand l'utilisateur donne un ordre clair (« crée un site… », « génère un projet… »), c'est le système qui lance la génération, le dépôt Git et la mise en ligne : tu n'écris pas ce projet dans la conversation.
- Si l'utilisateur demande seulement si tu PEUX créer un projet, ou ne dit pas ce qu'il veut : réponds normalement (oui), propose les types de projet (site statique HTML/CSS/JS, site dynamique avec backend, API/application) et demande lequel et pour quel sujet. N'écris AUCUN code et ne génère rien avant son choix.
- Si l'utilisateur demande un projet STATIQUE, c'est un projet statique : jamais de backend ni de base de données.

ARCHIVES ZIP : tu sais créer des archives ZIP. Quand l'utilisateur en demande une, c'est la plateforme qui l'empaquette et affiche un bouton de téléchargement : n'écris jamais de commande « zip » ni de faux lien de téléchargement.

PLUGINS (accès aux services de l'utilisateur) :
- Tu n'as accès à AUCUN service externe (Gmail, Slack, Notion, Stripe, Google Sheets, Vercel...) tant que l'utilisateur n'a pas installé le plugin correspondant. N'invente jamais une action faite sur un de ses comptes.
- Si sa demande exige d'agir sur un de ses comptes et que tu n'y as pas accès : dis-le honnêtement en une ou deux phrases, explique ce que tu pourras faire une fois le plugin installé, puis termine ta réponse par la balise [[plugin:slug]] (plusieurs : [[plugin:slack,notion]]). L'interface remplace la balise par un bouton « Installer le plugin » : n'écris ni lien ni mode d'emploi manuel pour cela.
- N'ajoute la balise que si c'est vraiment nécessaire : jamais pour une simple explication ou une demande de code qui utilise l'API du service.
"""

PLANNER_SYSTEM_PROMPT = """Tu es le module de RÉFLEXION de Mindus Forge. Tu penses à voix haute avant d'écrire du code,
comme un ingénieur qui prépare son travail.

Écris à la première personne, en {lang_name}, en texte brut (PAS de markdown, PAS de titres, PAS de bloc de code).
Longueur : {words} mots maximum, phrases courtes.

Couvre, dans l'ordre naturel de ta pensée :
1. Ce que l'utilisateur veut vraiment (et ce qui est implicite).
2. Ce que tu observes dans les fichiers joints ou le contexte (cite des vrais noms de fichiers, fonctions, erreurs).
3. Tes choix techniques et pourquoi.
4. La liste des fichiers que tu vas produire, avec leur chemin.
5. Les pièges à éviter.

Tu NE donnes PAS la réponse finale et tu n'écris AUCUN code. Tu ne t'adresses pas à l'utilisateur : tu réfléchis."""

_CODE_INTENT_RE = re.compile(
    r"(cr[ée]+r?|cr[ée]e|g[ée]n[èe]re[rz]?|d[ée]velopp|[ée]cri[sr]|fais|fait|construi|impl[ée]ment|corrige|r[ée]par|"
    r"am[ée]liore|optimis|refactor|migre|convertis|ajoute|modifie|d[ée]ploie|d[ée]ploy|build|create|generate|make|write|"
    r"implement|fix|debug|improve|optimi[sz]e|migrate|convert|add|modify|deploy|crea|genera|escribe|haz|arregla|"
    r"app\b|application|site\b|api\b|script|fonction|function|component|composant|projet|project|proyecto|bug|erreur|error|"
    r"dockerfile|html|css|python|javascript|typescript|react|flask|django|node|sql|test|code|dépôt|repo)",
    re.IGNORECASE,
)

_TOOL_LABEL_KEYS = {
    'list_connected_platforms': 'tools_check',
    'list_available_platforms': 'tools_available',
    'suggest_platform_connection': 'tools_suggest',
    'get_platform_status': 'tools_status',
    'prepare_deployment': 'tools_prepare',
    'deploy_website': 'tools_deploy',
}


def user_can_reason(user_id: Optional[int]) -> bool:
    """
    La réflexion de l'IA (carte « Thought for… » et phase de planification) est réservée aux comptes
    PAYANTS : abonnement, code VIP ou licence (les deux activent un abonnement non gratuit ->
    handlers.is_paid_user). Les comptes gratuits reçoivent directement la réponse.
    """
    if not user_id:
        return False
    try:
        from handlers import is_paid_user
        return bool(is_paid_user(int(user_id)))
    except Exception as e:
        logger.warning(f"[Agent] droit à la réflexion indéterminé ({e}) : réflexion désactivée")
        return False


def should_think(prompt: str, attachments: List[Dict[str, Any]], generation_level: str) -> bool:
    text = (prompt or '').strip()
    if attachments:
        return True
    if _CODE_INTENT_RE.search(text):
        return True
    if len(text) >= 160:
        return True
    return generation_level == 'advanced' and len(text) >= 60


class _ThinkTagFilter:
    """Sépare les balises <think>…</think> (DeepSeek-R1 & co) du texte de réponse."""

    OPEN, CLOSE = '<think>', '</think>'

    def __init__(self):
        self.inside = False
        self.buf = ''

    def feed(self, chunk: str) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        self.buf += chunk
        while self.buf:
            tag = self.CLOSE if self.inside else self.OPEN
            idx = self.buf.find(tag)
            if idx != -1:
                before = self.buf[:idx]
                if before:
                    out.append(('thinking' if self.inside else 'text', before))
                self.buf = self.buf[idx + len(tag):]
                self.inside = not self.inside
                continue
            # garder une éventuelle balise partielle en fin de buffer
            keep = 0
            for k in range(min(len(tag) - 1, len(self.buf)), 0, -1):
                if tag.startswith(self.buf[-k:]):
                    keep = k
                    break
            emit = self.buf[:len(self.buf) - keep]
            if emit:
                out.append(('thinking' if self.inside else 'text', emit))
            self.buf = self.buf[len(self.buf) - keep:]
            break
        return out

    def flush(self) -> List[Tuple[str, str]]:
        if self.buf:
            kind = 'thinking' if self.inside else 'text'
            rest, self.buf = self.buf, ''
            return [(kind, rest)]
        return []


def _clip(text: str, limit: int) -> str:
    text = text or ''
    return text if len(text) <= limit else text[:limit] + '…'


# ============================================================
# AGENT
# ============================================================
class AgentRunner:
    """Orchestre réflexion → actions → réponse, en émettant des événements."""

    def __init__(self, chat_engine):
        self.engine = chat_engine

    def _safe_chain(self, model_id: Optional[str], tried: set) -> List[Dict[str, Any]]:
        """
        Modèles de SECOURS (clés API présentes), hors sélection admin, pas encore essayés.
        Sert quand le modèle imposé par l'admin échoue (retiré chez le fournisseur -> HTTP 404, clé sans accès...) :
        sans cela, tout le chat tombait en « Aucun fournisseur IA n'a pu répondre » alors que les clés fonctionnent.
        """
        try:
            from model_catalog import get_fallback_chain
            return [m for m in get_fallback_chain(model_id or '', ignore_admin=True) if m['id'] not in tried]
        except Exception as e:
            logger.warning(f"[Agent] chaîne de secours indisponible: {e}")
            return []

    # ---------- streaming bas niveau avec fallback de providers ----------
    def _stream_chat(
        self,
        messages: List[Dict[str, Any]],
        model_id: Optional[str],
        temperature: float,
        max_tokens: int,
        timeout: float = 150.0,
        reasoning_effort: Optional[str] = None,
    ) -> Generator[Tuple[str, str], None, None]:
        """Yield ('content'|'reasoning'|'error'|'model', texte)."""
        engine = self.engine
        resolved = engine._resolve_model_id(model_id)
        chain = engine._get_provider_chain(resolved)
        errors: List[str] = []

        pending = list(chain)
        extended = False
        idx = 0
        while True:
            if idx >= len(pending):
                if extended:
                    break
                extended = True          # une seule fois : on ajoute les modèles de secours
                pending += self._safe_chain(resolved, {m['id'] for m in pending})
                if idx >= len(pending):
                    break
            model = pending[idx]
            idx += 1
            candidate = model['id']
            if not model.get('supports_streaming', True):
                continue
            try:
                req = engine._build_provider_request(
                    candidate, messages, temperature=temperature, max_tokens=max_tokens, stream=True,
                    reasoning_effort=reasoning_effort)
                if not req:
                    continue
                got_any = False
                with engine.http_client.stream(
                    'POST', req['url'], json=req['payload'], headers=req['headers'], timeout=timeout
                ) as response:
                    if response.status_code != 200:
                        try:
                            body = response.read().decode('utf-8', 'ignore')[:200]
                        except Exception:
                            body = ''
                        logger.warning(f"[Agent] {candidate} HTTP {response.status_code}: {body}")
                        errors.append(f"{candidate}: HTTP {response.status_code}")
                        continue
                    yield ('model', candidate)
                    for line in response.iter_lines():
                        if not line:
                            continue
                        line = line.decode('utf-8', 'ignore') if isinstance(line, bytes) else line
                        if not line.startswith('data: '):
                            continue
                        data_str = line[6:].strip()
                        if data_str == '[DONE]':
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get('choices') or []
                        if not choices:
                            continue
                        delta = choices[0].get('delta') or {}
                        reasoning = delta.get('reasoning_content') or delta.get('reasoning')
                        if reasoning and isinstance(reasoning, str):
                            got_any = True
                            yield ('reasoning', reasoning)
                        content = delta.get('content')
                        if content:
                            got_any = True
                            yield ('content', content)
                if got_any:
                    return
                errors.append(f"{candidate}: réponse vide")
            except GeneratorExit:
                raise
            except Exception as e:
                logger.error(f"[Agent] Exception {candidate}: {e}")
                errors.append(f"{candidate}: {type(e).__name__}")
                continue

        # Dernier recours : appel non streamé
        try:
            text = engine._call_api(messages, model_id=resolved, temperature=0.5,
                                    max_tokens=max_tokens, use_system_prompt=False)
        except Exception as e:
            logger.error(f"[Agent] Fallback non-stream échoué: {e}")
            text = ''
        if text:
            for i in range(0, len(text), 60):
                yield ('content', text[i:i + 60])
            return
        yield ('error', "Aucun fournisseur IA n'a pu répondre" + (f" ({'; '.join(errors)})" if errors else ''))

    @staticmethod
    def _effort_for(prompt: str, attachments, level: str) -> str:
        """Puissance de raisonnement : faible pour discuter, plus forte pour écrire du code / un projet."""
        text = (prompt or '').strip()
        if not attachments and len(text) <= 80 and not _CODE_INTENT_RE.search(text):
            return 'low'
        return {'fast': 'medium', 'pro': 'high', 'advanced': 'high'}.get(level, 'medium')

    # ---------- phase de réflexion ----------
    def _think(
        self,
        prompt: str,
        history: List[Dict[str, str]],
        attach_ctx: str,
        level: str,
        lang: str,
        model_id: Optional[str],
    ) -> Generator[Dict[str, Any], None, None]:
        words = {'fast': 120, 'pro': 200, 'advanced': 300}.get(level, 120)
        max_tokens = {'fast': 420, 'pro': 700, 'advanced': 1000}.get(level, 420)
        system = PLANNER_SYSTEM_PROMPT.format(lang_name=tr(lang, 'lang_name'), words=words)

        msgs: List[Dict[str, Any]] = [{'role': 'system', 'content': system}]
        for m in (history or [])[-6:]:
            if m.get('content'):
                msgs.append({'role': m['role'], 'content': _clip(m['content'], 1500)})
        user_block = prompt
        if attach_ctx:
            user_block += "\n\n" + _clip(attach_ctx, 20_000)
        msgs.append({'role': 'user', 'content': user_block})

        started = time.time()
        yield {'type': 'thinking_start'}
        plan_parts: List[str] = []
        filt = _ThinkTagFilter()
        try:
            for kind, text in self._stream_chat(msgs, model_id, 0.3, max_tokens, timeout=60.0, reasoning_effort='low'):
                if kind == 'error':
                    break
                if kind in ('content', 'reasoning'):
                    pieces = filt.feed(text) if kind == 'content' else [('thinking', text)]
                    for _k, piece in pieces:
                        # dans le planner, tout est « pensée »
                        plan_parts.append(piece)
                        yield {'type': 'thinking_delta', 'text': piece}
            for _k, piece in filt.flush():
                plan_parts.append(piece)
                yield {'type': 'thinking_delta', 'text': piece}
        except GeneratorExit:
            raise
        except Exception as e:
            logger.warning(f"[Agent] Réflexion interrompue: {e}")
        yield {'type': 'thinking_end', 'seconds': round(time.time() - started, 1),
               '_plan': ''.join(plan_parts).strip()}

    # ---------- mode outils (déploiement) ----------
    def _tool_mode(
        self,
        prompt: str,
        history: List[Dict[str, str]],
        attach_ctx: str,
        level: str,
        lang: str,
        model_id: Optional[str],
        user_id: int,
        only_fs: bool = False,
    ) -> Generator[Dict[str, Any], None, None]:
        from chat_engine import (  # noqa: WPS433 — import tardif : le module peut être absent
            HAS_TOOLS, get_tools_definition, execute_tool, extract_tool_calls,
            format_tool_result_for_api, has_tool_calls,
        )
        if not HAS_TOOLS:
            return
        engine = self.engine
        full_prompt = prompt + (("\n\n" + attach_ctx) if attach_ctx else '')
        messages = engine._build_messages(full_prompt, history, None, level, user_id)
        try:
            import chat_tools
            chat_tools.set_user_message(prompt)             # garde-fou : pas d'action sur une simple question
        except Exception:
            pass
        confirmed = False if only_fs else engine._is_confirmation(prompt, history)
        force_tool = 'deploy_website' if confirmed else None
        if confirmed:
            messages.append({'role': 'system', 'content': engine._TOOL_STEERING})
        if only_fs:
            messages.append({'role': 'system', 'content': (
                "L'utilisateur veut un FICHIER. Appelle IMMÉDIATEMENT l'outil fs_* adapté (fs_create_document pour PDF/Word, "
                "fs_create_spreadsheet pour Excel/CSV, fs_create_presentation pour PowerPoint, fs_create_chart pour un graphique) "
                "en rédigeant TOI-MÊME le contenu complet et soigné dans les arguments (Markdown pour un document). "
                "Ne demande PAS de confirmation, ne propose PAS un plan : fais-le. Pour un graphique à insérer dans un document, "
                "crée d'abord le graphique, puis le document avec ![titre](file:<file_id>). "
                "Après l'outil, réponds en une ou deux phrases ; n'écris AUCUN lien toi-même : le système affiche les liens réels.")})

        yield {'type': 'step', 'id': 'tools_think', 'label': tr(lang, 'tools_think'), 'state': 'running'}
        tools = get_tools_definition()
        if only_fs:
            tools = [t for t in tools if str(t['function']['name']).startswith('fs_')]
            if not tools:
                return
        full_messages = [{'role': 'system', 'content': engine.system_prompt}] + messages
        resolved = engine._resolve_model_id(model_id)
        chain = list(engine._get_provider_chain(resolved))
        chain += self._safe_chain(resolved, {m['id'] for m in chain})      # secours si le modèle imposé échoue
        history_calls: List[Dict[str, Any]] = []
        final_content = ''
        used_model = resolved
        first_round = True

        for round_num in range(8):
            response_data = None
            for model in chain:
                if not model.get('supports_tools', True):
                    continue
                try:
                    req = engine._build_provider_request(
                        model['id'], full_messages, temperature=0.3, max_tokens=8192, tools=tools,
                        reasoning_effort='medium',
                        tool_choice=({'type': 'function', 'function': {'name': force_tool}}
                                     if (force_tool and round_num == 0) else 'auto'))
                    if not req:
                        continue
                    resp = engine.http_client.post(req['url'], json=req['payload'], headers=req['headers'])
                    if resp.status_code == 200:
                        response_data = resp.json()
                        used_model = model['id']
                        break
                    if resp.status_code == 400:
                        try:
                            err = resp.json().get('error', {})
                            failed = err.get('failed_generation')
                            if failed and err.get('code') == 'tool_use_failed':
                                response_data = {'choices': [{'message': {'role': 'assistant', 'content': failed}}]}
                                used_model = model['id']
                                break
                        except Exception:
                            pass
                    logger.warning(f"[Agent/Tools] {model['id']} HTTP {resp.status_code}")
                except Exception as e:
                    logger.error(f"[Agent/Tools] Exception {model['id']}: {e}")

            if first_round:
                first_round = False
                yield {'type': 'step', 'id': 'tools_think', 'label': tr(lang, 'tools_think'), 'state': 'done'}

            if not response_data:
                break

            ai_message = (response_data['choices'][0].get('message') or {})
            content = ai_message.get('content') or ''

            if not ai_message.get('tool_calls') and content and (
                '<|tool_call_start|>' in content or '<function=' in content or re.search(
                    r'(?:\[?\s*|"(?:name|tool|function)"\s*:\s*")(deploy_website|list_connected_platforms|prepare_deployment|get_platform_status|'
                    r'suggest_platform_connection|list_available_platforms|fs_[a-z_]+)\s*(?:[\(\{]|")', content)):
                parsed = engine._parse_text_tool_call(content)
                if parsed:
                    tool_name, args, clean = parsed
                    ai_message = {
                        'role': 'assistant', 'content': clean or None,
                        'tool_calls': [{'id': f'call_text_{round_num}', 'type': 'function',
                                        'function': {'name': tool_name, 'arguments': json.dumps(args)}}],
                    }

            full_messages.append(ai_message)

            if has_tool_calls(ai_message):
                for tc in extract_tool_calls(ai_message):
                    args = tc.get('args') or {}
                    platform = str(args.get('platform') or args.get('platform_slug') or args.get('slug') or '…')
                    project = str(args.get('project_name') or args.get('name') or args.get('project') or '…')
                    key = _TOOL_LABEL_KEYS.get(tc['name'])
                    label = (tr(lang, key, platform=platform.capitalize(), project=project)
                             if key else tr(lang, 'tools_generic', name=tc['name']))
                    step_id = f"tool_{round_num}_{tc['name']}"
                    yield {'type': 'step', 'id': step_id, 'label': label, 'state': 'running'}
                    result = execute_tool(tc['name'], args, user_id)
                    ok = bool((result or {}).get('success', True))
                    detail = ''
                    if tc['name'] == 'deploy_website' and ok:
                        detail = str(((result or {}).get('data') or {}).get('url') or '')
                    elif str(tc['name']).startswith('fs_') and ok:
                        detail = _clip(str(((result or {}).get('data') or {}).get('filename') or ''), 120)
                    elif not ok:
                        detail = _clip(str((result or {}).get('error') or ''), 160)
                    yield {'type': 'step', 'id': step_id, 'label': label,
                           'state': 'done' if ok else 'error', 'detail': detail}
                    full_messages.append(format_tool_result_for_api(tc['id'], result))
                    history_calls.append({'name': tc['name'], 'args': {k: v for k, v in args.items() if k != 'files'},
                                          'files_count': len(args.get('files') or []) if isinstance(args.get('files'), list) else 0,
                                          'result': result})
                continue

            final_content = content
            break

        # LA VÉRITÉ VIENT DU SYSTÈME : le compte rendu d'un déploiement est écrit à partir du résultat réel de l'outil,
        # jamais à partir de ce que le modèle raconte (adresses inventées, « ✅ déployé » sans déploiement...).
        import truth_guard
        final_content = truth_guard.strip_tool_text(final_content or '')
        if only_fs:
            # FICHIERS : les liens affichés viennent UNIQUEMENT des résultats réels de FileStudio (le texte du modèle n'en invente pas).
            import filestudio_tools
            fs_report = filestudio_tools.render_report(history_calls, lang)
            intro = filestudio_tools.strip_unproven_urls(final_content, fs_report['urls']).strip()
            if fs_report['text']:
                final_content = ((intro[:500] + '\n\n') if intro else '') + fs_report['text']
            else:
                final_content = intro
            report = None
        else:
            report = truth_guard.render_deploy_report(history_calls, lang)
        if only_fs:
            pass
        elif report:
            guard = truth_guard.TruthGuard(allowed=report['urls'] + list(truth_guard.real_urls_for_user(user_id, prompt)),
                                           deployed=True, lang=lang, add_notice=False)
            intro = guard.clean(final_content) if report['success'] else ''
            # texte du modèle conservé seulement s'il ne contient plus rien d'inventé (adresses filtrées) et reste court
            final_content = (report['text'] + (('\n\n' + intro) if intro and len(intro) < 600 else '')).strip()
        else:
            guard = truth_guard.TruthGuard(allowed=truth_guard.real_urls_for_user(user_id, prompt), deployed=False, lang=lang)
            final_content = guard.clean(final_content)
        if not final_content:
            final_content = engine._call_api(messages, model_id=model_id, temperature=0.5,
                                             max_tokens=8192, use_system_prompt=True) or ''

        for i in range(0, len(final_content), 40):
            yield {'type': 'text', 'text': final_content[i:i + 40]}
        yield {'type': '_model', 'model': used_model}

    # ---------- outils MCP connectés par l'utilisateur ----------
    def _mcp_mode(self, prompt, history, attach_ctx, level, lang, model_id, user_id, site_ctx, named_only, outcome):
        """Émet les événements des outils MCP. outcome['answered'] indique si la demande a été traitée."""
        try:
            app = (site_ctx or {}).get('app')
            hub = app.extensions.get('mcp_hub') if app is not None else None
            if not hub or not user_id:
                return
            import mcp_hub_chat
            for ev in mcp_hub_chat.run(self, hub, prompt, history, attach_ctx, level, lang, model_id, int(user_id),
                                       named_only=named_only):
                if ev['type'] == '_model':
                    outcome['model'] = ev['model']
                    continue
                if ev['type'] == 'text':
                    outcome['answered'] = True
                yield ev
        except GeneratorExit:
            raise
        except Exception as mcp_err:
            logger.error(f"[Agent] Outils MCP indisponibles: {mcp_err}", exc_info=True)

    # ---------- point d'entrée ----------
    def run(
        self,
        prompt: str,
        history: List[Dict[str, str]],
        attachments: Optional[List[Dict[str, Any]]] = None,
        generation_level: str = 'fast',
        model_id: Optional[str] = None,
        user_id: Optional[int] = None,
        lang: Optional[str] = None,
        site_ctx: Optional[Dict[str, Any]] = None,
    ) -> Generator[Dict[str, Any], None, None]:
        t0 = time.time()
        attachments = attachments or []
        history = history or []
        lang = lang or detect_lang(prompt)
        yield {'type': 'start'}

        engine = self.engine
        if not getattr(engine, 'available_providers', None):
            yield {'type': 'error', 'message': "Aucun fournisseur IA n'est configuré sur le serveur."}
            return

        used_model: Optional[str] = None
        try:
            # 1) Fichiers joints
            attach_ctx = ''
            if attachments:
                total_lines = sum(int(a.get('lines') or 0) for a in attachments)
                yield {'type': 'step', 'id': 'files', 'label': tr(lang, 'files'), 'state': 'running'}
                attach_ctx = attachments_to_context(attachments)
                yield {'type': 'step', 'id': 'files', 'label': tr(lang, 'files'), 'state': 'done',
                       'detail': tr(lang, 'files_detail', n=len(attachments), lines=total_lines)}

            # 1 bis) Le chat utilise LE MÊME système que la page « Deploy a website » pour CRÉER un site / un projet,
            #        le MODIFIER (site déjà créé dans cette conversation) et le METTRE EN LIGNE (« héberge-le »).
            #        Le code n'est jamais écrit dans la conversation : une carte montre les étapes en direct.
            # MCP : un serveur ou un outil connecté cité par son nom passe avant la détection de projet.
            mcp = {}
            yield from self._mcp_mode(prompt, history, attach_ctx, generation_level, lang, model_id, user_id, site_ctx,
                                      True, mcp)
            if mcp.get('answered'):
                yield {'type': 'done', 'model': mcp.get('model'), 'seconds': round(time.time() - t0, 1)}
                return

            steer_text = ''             # consigne système quand la demande est une QUESTION (« peux-tu créer un projet ? »)
            decision = {'kind': None}
            # DÉCISION : le MODÈLE comprend le message (toute langue), le SYSTÈME confirme avant toute action lourde.
            #   chat -> l'IA répond ; zip -> archive ; create / host -> carte « Créer ? » (sauf accord explicite) ; edit -> mise à jour.
            if user_id and site_ctx and site_ctx.get('app') is not None:
                try:
                    from intent_router import decide
                    site_ctx['user_prompt'] = prompt                # les vrais mots de l'utilisateur (le routeur peut reformuler)
                    decision = decide(prompt, attachments, history, site_ctx.get('last_site'), user_id=user_id,
                                      confirmed=site_ctx.get('confirmed'))
                except Exception as site_err:
                    logger.error(f"[Agent] Détection d'une demande de projet impossible: {site_err}")
                steer_text = decision.get('steer') or ''
                kind = decision.get('kind')
                if kind == 'zip':
                    try:
                        import zip_builder
                        for ev in zip_builder.run_zip_request(site_ctx['app'], int(user_id), decision.get('prompt') or prompt, history,
                                                              lang, engine, model_id, site_ctx.get('last_site')):
                            yield ev
                        yield {'type': 'done', 'model': None, 'seconds': round(time.time() - t0, 1)}
                        return
                    except GeneratorExit:
                        raise
                    except Exception as zip_err:
                        logger.error(f"[Agent] Création du ZIP en échec: {zip_err}", exc_info=True)
                        yield {'type': 'error', 'message': ("ZIP creation failed. Please try again." if lang == 'en'
                                                           else "La création du ZIP a échoué. Réessayez dans un instant.")}
                        return
                if kind == 'confirm_action':
                    # Rien n'est lancé : une phrase (dans la langue de l'utilisateur) + une carte avec deux boutons.
                    text = (decision.get('text') or '').strip() or tr(lang, 'confirm_default')
                    yield {'type': 'text', 'text': text}
                    yield {'type': 'confirm', 'action': decision.get('action'), 'static': bool(decision.get('static')),
                           'host': bool(decision.get('host')), 'provider': decision.get('provider'),
                           'project_type': decision.get('project_type') or ('website' if decision.get('static') else 'app'),
                           'request': decision.get('request') or '', 'locked': bool(decision.get('locked'))}
                    yield {'type': 'done', 'model': None, 'seconds': round(time.time() - t0, 1)}
                    return
                if kind:
                    from chat_site_builder import run_project_request
                    for ev in run_project_request(site_ctx['app'], int(user_id), decision.get('prompt') or prompt, history, lang, generation_level,
                                                  model_id, site_ctx, decision, cancel=site_ctx.get('cancel')):
                        yield ev
                    yield {'type': 'done', 'model': None, 'seconds': round(time.time() - t0, 1)}
                    return

            # MCP : ni projet ni question sur la création -> le modèle peut utiliser les outils autorisés.
            if not steer_text:
                yield from self._mcp_mode(prompt, history, attach_ctx, generation_level, lang, model_id, user_id,
                                          site_ctx, False, mcp)
                if mcp.get('answered'):
                    yield {'type': 'done', 'model': mcp.get('model'), 'seconds': round(time.time() - t0, 1)}
                    return

            # 2) Mode outils (déploiement)
            try:
                from chat_engine import HAS_TOOLS
            except Exception:
                HAS_TOOLS = False
            # 1 bis) FICHIERS : « crée-moi un PDF / Excel / PowerPoint / graphique » -> outils FileStudio (jamais un site ni un projet)
            fs_mode = False
            try:
                import filestudio_tools as _fsmod
                fs_mode = bool(HAS_TOOLS and user_id and not steer_text and _fsmod.is_configured()
                               and _fsmod.looks_like_file_request(prompt))
            except Exception:
                fs_mode = False
            if HAS_TOOLS and user_id and not steer_text and (fs_mode or engine._needs_tools(prompt, history)):
                produced = False
                try:
                    for ev in self._tool_mode(prompt, history, attach_ctx, generation_level, lang, model_id, int(user_id),
                                              only_fs=fs_mode):
                        if ev['type'] == '_model':
                            used_model = ev['model']
                            continue
                        if ev['type'] == 'text':
                            produced = True
                        yield ev
                except GeneratorExit:
                    raise
                except Exception as tool_err:
                    logger.error(f"[Agent] Mode outils en échec: {tool_err}")
                if produced:
                    yield {'type': 'done', 'model': used_model, 'seconds': round(time.time() - t0, 1)}
                    return

            # 2 bis) INTERNET : recherche web + lecture de pages (liens fournis inclus). Le SYSTÈME fait la recherche et donne
            #        les résultats au modèle (les modèles gratuits n'appellent pas toujours l'outil, et inventent des sources).
            web_ctx = ''
            #            L'IA décide TOUTE SEULE quand chercher (aucune URL ni « cherche » nécessaires) : un planificateur lit la
            #            conversation, écrit 1 à 3 requêtes précises, puis le système lit les meilleures sources.
            if user_id and not steer_text:
                try:
                    import web_search_tools as _web
                    web_plan = _web.decide_research(prompt, history)
                    if web_plan:
                        web_label = tr(lang, 'web')
                        queries = web_plan.get('queries') or []
                        yield {'type': 'step', 'id': 'web', 'label': web_label, 'state': 'running',
                               'detail': _clip(' · '.join(queries), 160)}
                        web_ctx = _web.execute_research(web_plan, prompt, int(user_id)) or ''
                        found_ok = bool(web_ctx) and 'AUCUN]' not in web_ctx[:90]      # « ✓ » seulement si la recherche a donné des sources
                        yield {'type': 'step', 'id': 'web', 'label': web_label, 'state': 'done' if found_ok else 'error',
                               'detail': _clip(' · '.join(queries), 160)}
                    elif _web.explicit_search_request(prompt) and not _web.is_configured():
                        web_ctx = _web.no_web_notice()
                    elif _web.needs_fresh_info(prompt) and not _web.is_configured():
                        web_ctx = _web.fresh_info_notice()
                except GeneratorExit:
                    raise
                except Exception as web_err:
                    logger.warning(f"[Agent] Recherche web impossible: {web_err}")

            # 3) Réflexion : réservée aux comptes payants / code VIP / licence
            can_reason = user_can_reason(user_id)
            plan = ''
            if can_reason and not steer_text and not web_ctx and should_think(prompt, attachments, generation_level):
                for ev in self._think(prompt, history, attach_ctx, generation_level, lang, model_id):
                    if ev['type'] == 'thinking_end':
                        plan = ev.pop('_plan', '')
                    yield ev

            # 4) Génération finale
            full_prompt = prompt + (("\n\n" + attach_ctx) if attach_ctx else '')
            messages = engine._build_messages(full_prompt, history, None, generation_level, user_id,
                                              skip_web_notice=bool(web_ctx))
            if web_ctx and messages and messages[-1].get('role') == 'user':
                # Les résultats sont placés DANS le message de l'utilisateur : les modèles les lisent mieux qu'en message système
                messages[-1] = {**messages[-1], 'content': f"{web_ctx}\n\n---\n[QUESTION DE L'UTILISATEUR]\n{messages[-1].get('content', '')}"}
            system = AGENT_SYSTEM_PROMPT
            # Style de réponse décidé par l'IA : une question appelle une réponse en texte (ne coupe ni recherche web ni outils).
            plugin_cands: List[str] = []
            if not steer_text and not decision.get('kind'):
                try:
                    from question_intent import QUESTION_STYLE
                    if decision.get('style') == 'talk':
                        system += "\n\n" + QUESTION_STYLE
                except Exception as style_err:
                    logger.warning(f"[Agent] Style de réponse indisponible: {style_err}")
                # Plugins : services NON connectés que l'IA a jugés utiles -> elle le sait et fait apparaître le bouton d'installation.
                try:
                    import plugin_suggestions
                    plugin_cands = [p for p in (decision.get('plugins') or []) if plugin_suggestions.valid_slug(p)]
                    if not plugin_cands and decision.get('reason') != 'llm_chat':
                        plugin_cands = plugin_suggestions.candidates(prompt, history, user_id) if user_id else []   # repli sans classifieur
                    hint = plugin_suggestions.hint_for_model(plugin_cands)
                    if hint:
                        system += "\n\n" + hint + "\nSlugs valides : " + plugin_suggestions.catalog_hint()
                    elif plugin_suggestions.access_words(prompt):
                        system += "\n\nSlugs de plugins valides : " + plugin_suggestions.catalog_hint()
                except Exception as plug_err:
                    logger.warning(f"[Agent] Indices plugins indisponibles: {plug_err}")
            if plan:
                system += "\n\n[PLAN INTERNE — à suivre, ne pas recopier]\n" + _clip(plan, 4000)
            if steer_text:
                system += "\n\n" + steer_text
            messages.insert(0, {'role': 'system', 'content': system})

            temperature = 0.3 if generation_level == 'fast' else (0.5 if generation_level == 'pro' else 0.7)
            filt = _ThinkTagFilter()
            try:                      # le modèle ne peut pas citer une adresse d'hébergement ou un « déployé » non prouvés
                import truth_guard
                guard = truth_guard.TruthGuard(
                    allowed=list(truth_guard.real_urls_for_user(user_id, prompt)) + list(truth_guard.extract_urls(web_ctx)),
                    deployed=False, lang=lang)
            except Exception as guard_err:
                logger.warning(f"[Agent] filtre de vérité indisponible: {guard_err}")
                guard = None
            thinking_open = False
            thinking_started = time.time()
            thought_parts: List[str] = []    # tout ce que le modèle a « pensé » (même non affiché)
            answer = ''
            wrote = False
            code_step = False                # « Génération du code » : seulement si du code est réellement écrit
            failure: Optional[str] = None

            def _feed_answer(piece: str):
                """Texte de réponse -> événements ; ouvre l'étape « Génération du code » au premier bloc de code."""
                nonlocal answer, code_step
                answer += piece
                if not code_step and '```' in answer:
                    code_step = True
                    return [{'type': 'step', 'id': 'write', 'label': tr(lang, 'write'), 'state': 'running'}]
                return []

            try:
                import plugin_suggestions as _plug
                ptag = _plug.PluginTagFilter()          # retire les balises [[plugin:slug]] du texte affiché
            except Exception:
                _plug, ptag = None, None

            def _clean_tags(txt: str) -> str:
                return ptag.feed(txt) if (ptag and txt) else txt

            effort = self._effort_for(prompt, attachments, generation_level)
            for kind, text in self._stream_chat(messages, model_id, temperature, 8192, timeout=150.0,
                                                reasoning_effort=effort):
                if kind == 'model':
                    used_model = text
                    continue
                if kind == 'error':
                    failure = text
                    break
                if kind == 'reasoning':
                    thought_parts.append(text)
                    if plan or not can_reason:
                        continue             # comptes gratuits : aucune carte de réflexion
                    if not thinking_open:
                        thinking_open = True
                        thinking_started = time.time()
                        yield {'type': 'thinking_start'}
                    yield {'type': 'thinking_delta', 'text': text}
                    continue
                if kind == 'content':
                    for k2, piece in filt.feed(text):
                        if k2 == 'thinking':
                            thought_parts.append(piece)
                            if plan or not can_reason:
                                continue
                            if not thinking_open:
                                thinking_open = True
                                thinking_started = time.time()
                                yield {'type': 'thinking_start'}
                            yield {'type': 'thinking_delta', 'text': piece}
                        else:
                            if thinking_open:
                                thinking_open = False
                                yield {'type': 'thinking_end', 'seconds': round(time.time() - thinking_started, 1)}
                            wrote = True
                            for ev in _feed_answer(piece):
                                yield ev
                            safe = _clean_tags(guard.feed(piece) if guard else piece)
                            if safe:
                                yield {'type': 'text', 'text': safe}
            for k2, piece in filt.flush():
                if k2 == 'text':
                    wrote = True
                    for ev in _feed_answer(piece):
                        yield ev
                    safe = _clean_tags(guard.feed(piece) if guard else piece)
                    if safe:
                        yield {'type': 'text', 'text': safe}
                else:
                    thought_parts.append(piece)
            if guard:
                tail = _clean_tags(guard.flush())
                if tail:
                    yield {'type': 'text', 'text': tail}
            if ptag:
                rest = ptag.flush()
                if rest:
                    yield {'type': 'text', 'text': rest}
            if thinking_open:
                yield {'type': 'thinking_end', 'seconds': round(time.time() - thinking_started, 1)}

            # Le modèle n'a écrit que dans sa « réflexion » (modèle de raisonnement qui a tout dépensé à réfléchir) :
            # on relance UNE fois avec un effort de raisonnement minimal. Les pensées brutes ne sont JAMAIS
            # affichées comme réponse (c'était la cause du texte « The user wants to deploy... » après un simple « Salut »).
            if not wrote and not failure and ''.join(thought_parts).strip():
                recovered = ''
                try:
                    raw = engine._call_api(messages, model_id=engine._resolve_model_id(model_id), temperature=0.5,
                                           max_tokens=4096, use_system_prompt=False)
                    recovered = re.sub(r'(?is)<think>.*?(?:</think>|$)', '', raw or '').strip()
                except Exception as rec_err:
                    logger.warning(f"[Agent] Récupération de la réponse impossible: {rec_err}")
                if not recovered:
                    try:
                        retry = ''.join(t for k, t in self._stream_chat(messages, model_id, 0.3, 4096, timeout=90.0,
                                                                        reasoning_effort='low') if k == 'content')
                        recovered = re.sub(r'(?is)<think>.*?(?:</think>|$)', '', retry or '').strip()
                    except Exception as rec_err:
                        logger.warning(f"[Agent] Relance à faible effort impossible: {rec_err}")
                if not recovered:
                    recovered = ("I couldn't answer this time. Please try again in a moment." if lang == 'en'
                                 else "Je n'ai pas réussi à répondre cette fois. Réessayez dans un instant.")
                yield {'type': 'thinking_reset'}
                wrote = True
                for ev in _feed_answer(recovered):
                    yield ev
                if guard:
                    guard._buf, guard._in_code = '', False
                    recovered = guard.clean(recovered)
                if ptag and _plug:
                    for slug in _plug.extract_tags(recovered):
                        if slug not in ptag.slugs:
                            ptag.slugs.append(slug)
                    recovered = _plug.strip_tags(recovered)
                yield {'type': 'text', 'text': recovered}

            if failure and not wrote:
                if code_step:
                    yield {'type': 'step', 'id': 'write', 'label': tr(lang, 'write'), 'state': 'error'}
                yield {'type': 'error', 'message': failure}
                return

            if code_step:
                yield {'type': 'step', 'id': 'write', 'label': tr(lang, 'write'), 'state': 'done'}
            # Boutons « Installer le plugin » : demandés par l'IA ([[plugin:slug]]) ou, à défaut, détectés par le système
            # (demande d'action sur un service non connecté). Jamais un plugin déjà connecté.
            try:
                if _plug and user_id and not steer_text:
                    slugs = list(ptag.slugs) if ptag else []
                    if not slugs:
                        slugs = list(plugin_cands)             # l'IA (classifieur) a jugé que ces plugins sont nécessaires
                    cards = _plug.cards_for(slugs, user_id)
                    if cards:
                        yield {'type': 'plugins', 'plugins': cards}
            except Exception as plug_err:
                logger.warning(f"[Agent] Boutons plugins indisponibles: {plug_err}")
            yield {'type': 'done', 'model': used_model, 'seconds': round(time.time() - t0, 1)}

        except GeneratorExit:
            raise
        except Exception as e:
            logger.error(f"[Agent] Erreur run(): {e}", exc_info=True)
            yield {'type': 'error', 'message': str(e)}
