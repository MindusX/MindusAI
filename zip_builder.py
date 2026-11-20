"""
zip_builder.py
==============
L'IA peut créer une archive ZIP à la demande : « donne-moi tout ça dans un zip », « zip du projet »,
« envoie-moi les fichiers en .zip », « package this as a zip ».

D'où viennent les fichiers (dans cet ordre) :
  1. le projet / site généré dans CETTE conversation (fichiers enregistrés par la Forge) ;
  2. les blocs de code ```langage:chemin des derniers messages de l'assistant ;
  3. sinon, le modèle écrit les fichiers demandés dans le format ```langage:chemin, puis le SYSTÈME les empaquète.

Sécurité : chemins nettoyés (pas de « .. », pas de chemin absolu, pas de .git ni de .env), 300 fichiers et 15 Mo maximum,
archive stockée sous un jeton aléatoire lié à l'utilisateur, supprimée après 24 h. Le téléchargement passe par
/api/chat/zip/<jeton> (connexion obligatoire, uniquement pour son propriétaire).
"""

import glob
import io
import logging
import os
import re
import secrets
import tempfile
import time
import zipfile
from typing import Any, Dict, Generator, List, Optional, Tuple

logger = logging.getLogger(__name__)

ZIP_DIR = os.environ.get('CHAT_ZIP_DIR') or os.path.join(tempfile.gettempdir(), 'mindus_chat_zips')
TTL_SECONDS = 24 * 3600
MAX_FILES = 300
MAX_TOTAL_BYTES = 15 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,48}$")

# ------------------------------------------------------------------
# Détection de la demande
# ------------------------------------------------------------------
_ZIP_WORD = re.compile(r"(?i)(\.zip\b|\bzip(?:p[ée]?|per|s)?\b|\btar\.gz\b|\bt[ée]l[ée]charg\w*\s+(?:le\s+|tout|les\s+)?(?:projet|fichiers|code))")
# « archive » / « compresser » seuls sont ambigus (une archive de vin...) : il faut un verbe de demande
_WEAK_ZIP_WORD = re.compile(r"(?i)\b(archive|archiv\w*|compress\w*)\b")
_REQUEST_VERB = re.compile(
    r"(?i)\b(donne\w*|envoie\w*|fais|fabrique\w*|pr[ée]pare\w*|g[ée]n[èeé]r\w*|cr[ée]\w*|mets?|je\s+veux|j['’]aimerais|peux|peut|pouvez|"
    r"give|send|make|create|generate|i\s+(?:want|need)|package|bundle|t[ée]l[ée]charge\w*|download|put|pack)\b")
_HOW_TO = re.compile(
    r"(?i)^\s*(?:comment|pourquoi|c['’]est quoi|qu['’]est[- ]ce|quelle?s?|quels?|explique\w*|how (?:do|can|to|does)|why|what(?:'s| is| are)|which|explain|c[óo]mo)\b")
# Question TECHNIQUE sur les archives (décompresser, lire un zip, protéger par mot de passe...) : pas une demande d'archive
_CODE_TOPIC = re.compile(
    r"(?i)\b(zipfile|unzip|d[ée]compress\w*|decompress\w*|extract\w*|extraire|ouvrir|lire|read|mot\s+de\s+passe|password|"
    r"biblioth[èe]que|library|module|commande|command)\b")
_NEW_CONTENT = re.compile(r"(?i)\b(cr[ée]\w*|g[ée]n[èeé]r\w*|fais|fabrique\w*|[ée]cris|create|generate|make|write|build|haz|crea|genera)\b")

_FNAME_RX = re.compile(r"(?i)(?:appel\w*|nomm\w*|name[sd]?|called|nombre)\s+[«\"'`]?([A-Za-z0-9][A-Za-z0-9._ -]{1,40}?)[»\"'`]?(?:\s*\.zip)?(?=[\s.,;!?]|$)")


def wants_zip(prompt: str) -> bool:
    """Vrai si l'utilisateur DEMANDE une archive. Une question de programmation sur les zips (« comment décompresser un zip
    en Python ? ») n'en est pas une."""
    text = (prompt or '').strip()
    if not text or len(text) > 500:
        return False
    if not _ZIP_WORD.search(text) and not (_WEAK_ZIP_WORD.search(text) and _REQUEST_VERB.search(text)
                                           and re.search(r"(?i)\b(projets?|sites?|fichiers?|code|files?|project|app|application|tout|all|everything)\b", text)):
        return False
    if '```' in text:
        return False
    if _HOW_TO.search(text) and not re.search(r"(?i)\b(tu|vous|you)\b", text):
        return False
    if _CODE_TOPIC.search(text) and not _REQUEST_VERB.search(text):
        return False
    return True


# ------------------------------------------------------------------
# Textes (langues du chat)
# ------------------------------------------------------------------
_TXT = {
    'fr': {
        'step': "Création de l'archive ZIP",
        'ready': "Votre archive **{name}** est prête : {n} fichier(s), {size}. Cliquez sur le bouton pour la télécharger. "
                 "Le lien reste valable 24 heures.",
        'none': "Je n'ai trouvé aucun fichier à mettre dans un ZIP. Dites-moi ce que l'archive doit contenir "
                "(par exemple « un zip du site de mon restaurant avec index.html et style.css »).",
        'skipped': "Fichiers ignorés par sécurité : {names}.",
        'toobig': "Le contenu dépasse la limite d'une archive ({mb} Mo). Demandez une version plus petite ou plusieurs archives.",
    },
    'en': {
        'step': "Creating the ZIP archive",
        'ready': "Your archive **{name}** is ready: {n} file(s), {size}. Click the button to download it. The link stays valid for 24 hours.",
        'none': "I couldn't find any file to put in a ZIP. Tell me what the archive should contain "
                "(for example “a zip of my restaurant website with index.html and style.css”).",
        'skipped': "Files skipped for safety: {names}.",
        'toobig': "The content is over the limit for one archive ({mb} MB). Ask for a smaller version or several archives.",
    },
    'es': {
        'step': "Creando el archivo ZIP",
        'ready': "Tu archivo **{name}** está listo: {n} archivo(s), {size}. Pulsa el botón para descargarlo. El enlace es válido 24 horas.",
        'none': "No encontré ningún archivo para meter en un ZIP. Dime qué debe contener el archivo.",
        'skipped': "Archivos omitidos por seguridad: {names}.",
        'toobig': "El contenido supera el límite de un archivo ({mb} MB). Pide una versión más pequeña o varios archivos.",
    },
}


def _t(lang: str, key: str, **kw) -> str:
    table = _TXT.get(lang) or _TXT['en']
    try:
        return (table.get(key) or _TXT['en'][key]).format(**kw)
    except Exception:
        return _TXT['en'][key]


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


# ------------------------------------------------------------------
# Fichiers : nettoyage et extraction
# ------------------------------------------------------------------
_SECRET_NAME = re.compile(r"(?i)(^|/)(\.env(\.(local|production|prod|development))?|id_rsa|id_ed25519|.*\.pem|.*\.key)$")


def clean_path(path: str) -> Optional[str]:
    p = (path or '').strip().strip('`"\'').replace('\\', '/')
    p = re.sub(r"^(\./)+", '', p).lstrip('/')
    if not p or len(p) > 200 or '\x00' in p or re.match(r"^[A-Za-z]:", p):
        return None
    parts = [x for x in p.split('/') if x not in ('', '.')]
    if not parts or any(x == '..' for x in parts):
        return None
    if parts[0] in ('.git', 'node_modules', '__pycache__'):
        return None
    return '/'.join(parts)


_BLOCK_RX = re.compile(r"```([A-Za-z0-9_+#.-]*)(?::([^\n`]+))?[ \t]*\n(.*?)```", re.S)
_COMMENT_NAME = re.compile(r"^\s*(?:#|//|/\*|<!--|--|;)\s*(?:file(?:name)?|fichier|path|chemin)\s*:\s*([^\s*>-][^\n]*?)\s*(?:\*/|-->)?\s*$", re.I)


def extract_blocks(text: str) -> List[Tuple[str, str]]:
    """[(chemin, contenu)] des blocs ```langage:chemin (ou avec un commentaire « # file: chemin » en première ligne)."""
    out: List[Tuple[str, str]] = []
    for m in _BLOCK_RX.finditer(text or ''):
        lang, path, body = m.group(1), (m.group(2) or '').strip(), m.group(3)
        if not path:
            first = body.split('\n', 1)[0]
            cm = _COMMENT_NAME.match(first)
            if cm:
                path = cm.group(1).strip()
        cp = clean_path(path) if path else None
        if cp and '.' in cp.split('/')[-1] or (cp and cp.split('/')[-1] in ('Dockerfile', 'Makefile', 'Procfile')):
            out.append((cp, body.rstrip('\n') + '\n'))
    return out


def files_from_history(history: Optional[List[Dict[str, str]]], limit: int = 8) -> Dict[str, str]:
    files: Dict[str, str] = {}
    msgs = [h for h in (history or []) if h.get('role') == 'assistant' and h.get('content')][-limit:]
    for h in msgs:                                   # les plus récents écrasent les plus anciens
        for path, body in extract_blocks(h['content']):
            files[path] = body
    return files


def files_from_project(app, user_id: int, last_site: Optional[Dict[str, Any]]) -> Tuple[Dict[str, str], str]:
    """Fichiers du dernier projet généré dans la conversation (enregistrés par la Forge) + son nom."""
    if not last_site or not last_site.get('task_id'):
        return {}, ''
    try:
        import forge_jobs
        loaded = forge_jobs.load(int(last_site['task_id']))
    except Exception as e:
        logger.warning(f"[Zip] projet illisible: {e}")
        return {}, ''
    if not loaded or int(loaded.get('user_id') or 0) != int(user_id):
        return {}, ''
    files: Dict[str, str] = {}
    for f in (loaded.get('files') or []):
        if isinstance(f, dict) and isinstance(f.get('content'), str):
            cp = clean_path(f.get('path') or f.get('name') or '')
            if cp:
                files[cp] = f['content']
    return files, (loaded.get('project_name') or '')


def _slug(text: str, fallback: str = 'mindus-project') -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", '-', (text or '').strip()).strip('-._')
    return (s[:48] or fallback)


def _name_from_prompt(prompt: str) -> str:
    m = _FNAME_RX.search(prompt or '')
    return _slug(m.group(1)) if m else ''


# ------------------------------------------------------------------
# Génération des fichiers par le modèle (dernier recours)
# ------------------------------------------------------------------
_GEN_SYSTEM = (
    "Tu produis les fichiers d'une archive ZIP demandée par l'utilisateur. Réponds UNIQUEMENT avec des blocs de code, un bloc "
    "par fichier, ouverts ainsi : ```langage:chemin/relatif.ext (exemples : ```html:index.html  ```python:app.py  ```json:package.json). "
    "Chaque fichier est COMPLET (jamais « ... » ni « le reste inchangé »). Aucun texte hors des blocs. "
    "N'inclus aucun secret réel (clés, mots de passe) : utilise des valeurs d'exemple dans un fichier .env.example. "
    "Le projet doit être PRÊT À L'EMPLOI : point d'entrée clair, fichier de dépendances (requirements.txt, package.json...) si nécessaire, et un README.md court qui explique comment l'installer et le lancer. Maximum 15 fichiers, chacun concis. Écris dans la langue de l'utilisateur pour les commentaires et le README."
)


def generate_files(engine, model_id: Optional[str], prompt: str, history: Optional[List[Dict[str, str]]]) -> Dict[str, str]:
    msgs: List[Dict[str, str]] = [{'role': 'system', 'content': _GEN_SYSTEM}]
    for h in (history or [])[-6:]:
        role = 'assistant' if h.get('role') == 'assistant' else 'user'
        msgs.append({'role': role, 'content': (h.get('content') or '')[:6000]})
    msgs.append({'role': 'user', 'content': prompt})
    try:
        raw = engine._call_api(msgs, model_id=engine._resolve_model_id(model_id), temperature=0.4,
                               max_tokens=8192, use_system_prompt=False) or ''
    except Exception as e:
        logger.warning(f"[Zip] génération impossible: {e}")
        return {}
    raw = re.sub(r"(?is)<think>.*?(?:</think>|$)", '', raw)
    return {p: b for p, b in extract_blocks(raw)}


# ------------------------------------------------------------------
# Archive
# ------------------------------------------------------------------
def _cleanup() -> None:
    try:
        now = time.time()
        for f in glob.glob(os.path.join(ZIP_DIR, '*.zip')):
            if now - os.path.getmtime(f) > TTL_SECONDS:
                os.remove(f)
    except Exception as e:
        logger.debug(f"[Zip] nettoyage: {e}")


def build_archive(user_id: int, files: Dict[str, str], name: str) -> Dict[str, Any]:
    """Écrit l'archive sur disque. Retourne {'token','name','size','count','files','skipped'} ou {'error': 'toobig'|'empty'}."""
    kept: Dict[str, str] = {}
    skipped: List[str] = []
    total = 0
    for path, content in files.items():
        cp = clean_path(path)
        if not cp or _SECRET_NAME.search(cp):
            skipped.append(path)
            continue
        data = content if isinstance(content, str) else str(content)
        size = len(data.encode('utf-8', 'ignore'))
        if size > MAX_FILE_BYTES:
            skipped.append(cp)
            continue
        total += size
        if total > MAX_TOTAL_BYTES:
            return {'error': 'toobig', 'mb': MAX_TOTAL_BYTES // (1024 * 1024)}
        kept[cp] = data
        if len(kept) >= MAX_FILES:
            break
    if not kept:
        return {'error': 'empty', 'skipped': skipped}

    # un seul dossier racine : on le garde ; sinon on range tout dans <nom>/ pour un dézippage propre
    roots = {p.split('/')[0] for p in kept if '/' in p}
    flat_roots = [p for p in kept if '/' not in p]
    folder = _slug(name)
    use_folder = bool(flat_roots) or len(roots) != 1

    os.makedirs(ZIP_DIR, exist_ok=True)
    _cleanup()
    token = secrets.token_hex(16)          # 32 caractères [0-9a-f] : jamais de « _ » ni « - » qui casseraient le nom de fichier
    filename = f"u{int(user_id)}_{token}__{folder}.zip"
    path_on_disk = os.path.join(ZIP_DIR, filename)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(kept):
            arc = f"{folder}/{p}" if use_folder else p
            info = zipfile.ZipInfo(arc, date_time=time.localtime()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, kept[p])
    data = buf.getvalue()
    tmp = path_on_disk + '.part'
    with open(tmp, 'wb') as fh:
        fh.write(data)
    os.replace(tmp, path_on_disk)
    return {'token': token, 'name': f"{folder}.zip", 'size': len(data), 'count': len(kept),
            'files': sorted(kept)[:60], 'skipped': skipped}


def locate(user_id: int, token: str) -> Optional[Tuple[str, str]]:
    """(chemin disque, nom de téléchargement) si l'archive existe et appartient à cet utilisateur."""
    if not token or not TOKEN_RE.match(token):
        return None
    try:
        hits = glob.glob(os.path.join(ZIP_DIR, f"u{int(user_id)}_{token}__*.zip"))
    except Exception:
        return None
    if not hits:
        return None
    path = hits[0]
    name = os.path.basename(path).split('__', 1)[-1]
    if time.time() - os.path.getmtime(path) > TTL_SECONDS:
        return None
    return path, name


# ------------------------------------------------------------------
# Point d'entrée appelé par l'agent
# ------------------------------------------------------------------
def run_zip_request(app, user_id: int, prompt: str, history: Optional[List[Dict[str, str]]], lang: str,
                    engine, model_id: Optional[str], last_site: Optional[Dict[str, Any]] = None
                    ) -> Generator[Dict[str, Any], None, None]:
    """Événements du flux : étape « Création de l'archive », carte de téléchargement, puis un court message."""
    lang = lang if lang in _TXT else 'en'
    label = _t(lang, 'step')
    yield {'type': 'step', 'id': 'zip', 'label': label, 'state': 'running'}

    files: Dict[str, str] = {}
    name = _name_from_prompt(prompt)
    wants_new = bool(_NEW_CONTENT.search(prompt or '')) and not re.search(
        r"(?i)\b(le|ce|mon|ton|ce\s+projet|ce\s+site|tout|tous|ça|ca|this|the|that|it|all|everything|el|este|todo)\b", prompt or '')

    if not wants_new:
        proj, proj_name = files_from_project(app, user_id, last_site)
        if proj:
            files, name = proj, (name or _slug(proj_name))
    if not files:
        files = files_from_history(history)
    if not files:
        files = generate_files(engine, model_id, prompt, history)

    result = build_archive(user_id, files, name or 'mindus-project') if files else {'error': 'empty'}

    if result.get('error') == 'toobig':
        yield {'type': 'step', 'id': 'zip', 'label': label, 'state': 'error'}
        yield {'type': 'text', 'text': _t(lang, 'toobig', mb=result.get('mb', 15))}
        return
    if result.get('error'):
        yield {'type': 'step', 'id': 'zip', 'label': label, 'state': 'error'}
        yield {'type': 'text', 'text': _t(lang, 'none')}
        return

    file_info = {'name': result['name'], 'url': f"/api/chat/zip/{result['token']}", 'size': result['size'],
                 'size_label': human_size(result['size']), 'count': result['count'], 'files': result['files']}
    yield {'type': 'step', 'id': 'zip', 'label': label, 'state': 'done',
           'detail': f"{result['count']} · {file_info['size_label']}"}
    yield {'type': 'download', 'file': file_info}
    msg = _t(lang, 'ready', name=result['name'], n=result['count'], size=file_info['size_label'])
    if result.get('skipped'):
        msg += "\n\n" + _t(lang, 'skipped', names=', '.join(result['skipped'][:6]))
    yield {'type': 'text', 'text': msg}
