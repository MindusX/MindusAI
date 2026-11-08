"""
truth_guard.py
==============
Le SYSTÈME dit la vérité, pas le modèle.

Problème corrigé : le modèle écrivait lui-même « ✅ Vercel, URL publique : https://mon-site.vercel.app, Fichiers
déployés : 13 » alors que rien n'avait été déployé (ou avec une autre adresse). Désormais :

  1. render_deploy_report()  -> le compte rendu d'un déploiement est écrit par le système, à partir du résultat RÉEL
                                de l'outil (URL, plateforme, nombre de fichiers, erreur exacte).
  2. TruthGuard              -> filtre tout texte du modèle : une adresse d'hébergement, un « ✅ déployé » ou un
                                « URL publique » qui n'est pas prouvé par un résultat réel est supprimé.
                                Les blocs de code ne sont jamais touchés.
  3. strip_tool_text()       -> enlève les appels d'outils que le modèle a écrits en texte au lieu de les exécuter.

Fonctions pures (testables sans base de données). Seule real_urls_for_user() lit la base.
"""

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Set

logger = logging.getLogger(__name__)

# ------------------------------------------------------------
# Adresses d'hébergement : une adresse de ces domaines n'est affichée que si elle est PROUVÉE.
# ------------------------------------------------------------
_HOST_DOMAINS = (
    r"vercel\.app|netlify\.app|onrender\.com|pages\.dev|workers\.dev|github\.io|"
    r"herokuapp\.com|railway\.app|fly\.dev|web\.app|firebaseapp\.com|surge\.sh|"
    r"ondigitalocean\.app|amplifyapp\.com|azurewebsites\.net|run\.app"
)
_HOST_URL = re.compile(r"(?i)\bhttps?://(?:[a-z0-9-]+\.)*(?:" + _HOST_DOMAINS + r")(?:[/?#][^\s)\]>\"'*]*)?")
# Adresses « exemple » : jamais une vraie adresse de site.
_PLACEHOLDER_URL = re.compile(
    r"(?i)\bhttps?://(?:[a-z0-9-]+\.)*(?:example\.(?:com|org|net)|exemple\.(?:com|fr)|votre-?site|mon-?site|your-?site|"
    r"my-?site|monsite|yoursite|site-?name|nom-?du-?site|domain\.com|domaine\.com)(?:[/?#][^\s)\]>\"'*]*)?")

# Lignes qui AFFIRMENT un déploiement / une mise en ligne.
_CLAIM_LINE = re.compile(
    r"(?ix)("
    r"url\s+publique|public\s+url|live\s+url|lien\s+(?:public|du\s+site)|"
    r"fichiers?\s+d[ée]ploy[ée]s?|files?\s+deployed|deployed\s+files|"
    r"^\W*dashboard\s*[:：]|^\W*tableau\s+de\s+bord\s*[:：]|"
    r"d[ée]ploiement\s+(?:en\s+cours|termin[ée]|r[ée]ussi|effectu[ée])|deployment\s+(?:in\s+progress|complete|successful|done)|"
    r"(?:site|projet|application|app)\s+(?:est\s+)?(?:d[ée]ploy[ée]|mis\s+en\s+ligne|en\s+ligne|publi[ée])|"
    r"(?:your|the)\s+(?:site|project|app)\s+(?:is|has\s+been)\s+(?:deployed|live|online|published)|"
    r"(?:vercel|netlify|render|cloudflare(?:\s+pages)?|railway|fly\.io|heroku|firebase|surge|github\s+pages)\s*[:：]\s*(?:✅|✔|ok)|"
    r"✅\s*(?:vercel|netlify|render|cloudflare|railway|fly|heroku|firebase|surge|github\s+pages)|"
    r"vous\s+pouvez\s+(?:maintenant\s+)?(?:tester|visiter|voir)\s+(?:votre|le)\s+(?:site|application)|"
    r"you\s+can\s+now\s+(?:visit|test|view)\s+your"
    r")")

# Appels d'outils écrits en texte au lieu d'être exécutés.
_TOOL_NAMES = (r"deploy_website|list_connected_platforms|prepare_deployment|get_platform_status|"
               r"suggest_platform_connection|list_available_platforms")
_TOOL_TEXT_LINE = re.compile(r"(?i)^\W*(?:(?:" + _TOOL_NAMES + r")\s*[\(\{\[:]|\{?\s*\"(?:name|tool|function)\"\s*:\s*\"(?:" + _TOOL_NAMES + r")\")")
_TOOL_TEXT_ANY = re.compile(r"(?is)(?:<\|tool_call_start\|>.*?(?:<\|tool_call_end\|>|$)|<function=.*?(?:</function>|$))")

_NOTICE = {
    'fr': "ℹ️ Aucun site n'a été mis en ligne par cette réponse. Pour publier : bouton « Héberger » de la carte, ou dites « héberge-le ».",
    'en': "ℹ️ No site was put online by this reply. To publish: use the “Host” button on the card, or say “host it”.",
    'es': "ℹ️ Esta respuesta no publicó ningún sitio. Para publicar: botón «Alojar» de la tarjeta, o di «alójalo».",
}

URL_RE = re.compile(r"(?i)\bhttps?://[^\s)\]>\"'*]+")


def _norm(u: str) -> str:
    return (u or '').strip().rstrip('.,;:!?)').rstrip('/').lower()


def extract_urls(text: str) -> Set[str]:
    return {_norm(m.group(0)) for m in URL_RE.finditer(text or '')}


# ============================================================
# 1. FILTRE DE TEXTE
# ============================================================
class TruthGuard:
    """
    Filtre ligne par ligne (compatible streaming : on ne relâche que les lignes terminées).
      allowed : adresses prouvées (URL de l'utilisateur, sites réellement hébergés, résultat d'un outil)
      deployed: True si un déploiement RÉEL a eu lieu pendant cette réponse (les affirmations ne sont alors pas retirées)
    """

    def __init__(self, allowed: Optional[Iterable[str]] = None, deployed: bool = False, lang: str = 'fr',
                 add_notice: bool = True):
        self.allowed: Set[str] = {_norm(u) for u in (allowed or []) if u}
        self.deployed = deployed
        self.lang = lang if lang in _NOTICE else 'en'
        self.add_notice = add_notice
        self._buf = ''
        self._in_code = False
        self.removed_claims = 0
        self.removed_urls = 0
        self._notice_sent = False

    # ---- une ligne complète ----
    def _line(self, line: str) -> Optional[str]:
        stripped = line.strip()
        if stripped.startswith('```'):
            self._in_code = not self._in_code
            return line
        if self._in_code:
            return line                                    # le code n'est jamais modifié
        if _TOOL_TEXT_LINE.search(stripped):               # appel d'outil écrit en texte : jamais affiché
            self.removed_claims += 1
            return None
        text = line
        had_fake_url = False
        for rx in (_HOST_URL, _PLACEHOLDER_URL):
            for m in list(rx.finditer(text)):
                url = _norm(m.group(0))
                if rx is _HOST_URL and url in self.allowed:
                    continue
                had_fake_url = True
                text = text.replace(m.group(0), '')
        if had_fake_url:
            self.removed_urls += 1
            # il ne reste qu'une étiquette (« 🔗 URL publique : ») : la ligne entière disparaît
            leftover = re.sub(r"[\W_]+", ' ', re.sub(r"(?i)url|lien|link|dashboard|site|publique|public|live", ' ', text)).strip()
            if len(leftover) < 4 or _CLAIM_LINE.search(text):
                return None
        if not self.deployed and _CLAIM_LINE.search(text):
            self.removed_claims += 1
            return None
        return text

    def _emit(self, lines: List[str]) -> str:
        out = []
        for ln in lines:
            res = self._line(ln)
            if res is not None:
                out.append(res)
        return '\n'.join(out)

    # ---- streaming ----
    def feed(self, chunk: str) -> str:
        """Retourne le texte sûr des lignes terminées ; la ligne en cours est gardée jusqu'à son retour à la ligne."""
        self._buf += chunk or ''
        if '\n' not in self._buf:
            return ''
        *done, self._buf = self._buf.split('\n')
        res = self._emit(done)
        return (res + '\n') if (res or done) and res != '' else ''

    def flush(self) -> str:
        rest, self._buf = self._buf, ''
        res = self._emit([rest]) if rest else ''
        if self.add_notice and not self.deployed and (self.removed_claims or self.removed_urls) and not self._notice_sent:
            self._notice_sent = True
            res = (res + '\n\n' if res else '') + _NOTICE[self.lang]
        return res

    # ---- texte complet ----
    def clean(self, text: str) -> str:
        self._buf, self._in_code = '', False
        body = self._emit((text or '').split('\n'))
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        if self.add_notice and not self.deployed and (self.removed_claims or self.removed_urls):
            body = (body + '\n\n' if body else '') + _NOTICE[self.lang]
        return body


_JSON_TOOL_START = re.compile(r'\{\s*"(?:name|tool|function)"\s*:\s*"(?:' + _TOOL_NAMES + r')"', re.I)


def _strip_json_tool_calls(text: str) -> str:
    """Retire les appels d'outils écrits en JSON, même sur plusieurs lignes : {"name": "x", "arguments": {...}}."""
    import json as _json
    out, pos = [], 0
    for m in _JSON_TOOL_START.finditer(text or ''):
        if m.start() < pos:
            continue
        try:
            _, end = _json.JSONDecoder().raw_decode(text[m.start():])
        except Exception:
            end = len(text) - m.start()          # JSON coupé (flux interrompu) : tout le reste est du JSON d'outil
        out.append(text[pos:m.start()])
        pos = m.start() + end
    out.append((text or '')[pos:])
    return ''.join(out)


def strip_tool_text(text: str) -> str:
    """Enlève les appels d'outils écrits en texte (<function=...>, <|tool_call_start|>, nom_outil{...})."""
    out = _TOOL_TEXT_ANY.sub('', text or '')
    out = _strip_json_tool_calls(out)
    kept, in_code = [], False
    for ln in out.split('\n'):
        if ln.strip().startswith('```'):
            in_code = not in_code
        if not in_code and _TOOL_TEXT_LINE.search(ln.strip()):
            continue
        kept.append(ln)
    return re.sub(r"\n{3,}", "\n\n", '\n'.join(kept)).strip()


# ============================================================
# 2. COMPTE RENDU DE DÉPLOIEMENT ÉCRIT PAR LE SYSTÈME
# ============================================================
_R = {
    'fr': {'ok': "✅ **{platform}** : site déployé", 'url': "🔗 Adresse : {url}", 'dash': "🖥️ Tableau de bord : {url}",
           'files': "📄 Fichiers déployés : {n}", 'note': "ℹ️ {note}", 'fail': "❌ Le déploiement sur **{platform}** a échoué.",
           'err': "Raison : {error}", 'act': "👉 {label} : {url}", 'none': "❌ Le déploiement n'a pas pu être lancé.",
           'unknown_platform': "la plateforme"},
    'en': {'ok': "✅ **{platform}**: site deployed", 'url': "🔗 Address: {url}", 'dash': "🖥️ Dashboard: {url}",
           'files': "📄 Files deployed: {n}", 'note': "ℹ️ {note}", 'fail': "❌ Deployment on **{platform}** failed.",
           'err': "Reason: {error}", 'act': "👉 {label}: {url}", 'none': "❌ The deployment could not be started.",
           'unknown_platform': "the platform"},
    'es': {'ok': "✅ **{platform}**: sitio desplegado", 'url': "🔗 Dirección: {url}", 'dash': "🖥️ Panel: {url}",
           'files': "📄 Archivos desplegados: {n}", 'note': "ℹ️ {note}", 'fail': "❌ El despliegue en **{platform}** falló.",
           'err': "Motivo: {error}", 'act': "👉 {label}: {url}", 'none': "❌ No se pudo iniciar el despliegue.",
           'unknown_platform': "la plataforma"},
}


def render_deploy_report(history_calls: List[Dict[str, Any]], lang: str = 'fr') -> Optional[Dict[str, Any]]:
    """
    Compte rendu du DERNIER appel réel à deploy_website. None si aucun déploiement n'a été tenté.
      {'text': str, 'urls': [adresses prouvées], 'success': bool}
    N'utilise que le résultat de l'outil : jamais ce que le modèle a écrit.
    """
    r = _R.get(lang, _R['en'])
    for call in reversed(history_calls or []):
        if call.get('name') != 'deploy_website':
            continue
        res = call.get('result') or {}
        data = res.get('data') or {}
        platform = (data.get('platform_display_name') or str(res.get('platform') or '').capitalize()
                    or (call.get('args') or {}).get('platform') or r['unknown_platform'])
        if res.get('success'):
            url = (data.get('url') or '').strip()
            if not url:                                           # succès sans adresse : on ne l'invente pas
                return {'text': r['ok'].format(platform=platform), 'urls': [], 'success': True}
            lines = [r['ok'].format(platform=platform), r['url'].format(url=url)]
            if data.get('dashboard_url'):
                lines.append(r['dash'].format(url=data['dashboard_url']))
            n = data.get('files_count') or call.get('files_count')
            if n:
                lines.append(r['files'].format(n=n))
            if data.get('note'):
                lines.append(r['note'].format(note=str(data['note']).strip()))
            urls = [url] + ([data['dashboard_url']] if data.get('dashboard_url') else []) + \
                   ([data['deployment_url']] if data.get('deployment_url') else [])
            return {'text': '\n'.join(lines), 'urls': urls, 'success': True}
        lines = [r['fail'].format(platform=platform)]
        err = re.sub(r'\s+', ' ', str(res.get('error') or '')).strip()[:400]
        if err:
            lines.append(r['err'].format(error=err))
        if res.get('action_url'):
            lines.append(r['act'].format(label=res.get('action_label') or 'Open', url=res['action_url']))
        return {'text': '\n'.join(lines), 'urls': [], 'success': False}
    return None


# ============================================================
# 3. ADRESSES PROUVÉES
# ============================================================
def real_urls_for_user(user_id: int, extra_text: str = '') -> Set[str]:
    """Adresses que le modèle a le droit de citer : celles de l'utilisateur dans son message + ses sites réellement hébergés."""
    urls: Set[str] = extract_urls(extra_text)
    try:
        from models_hosting import HostedSite
        for s in HostedSite.query.filter_by(user_id=int(user_id)).order_by(HostedSite.id.desc()).limit(60).all():
            if s.public_url:
                urls.add(_norm(s.public_url))
    except Exception as e:
        logger.debug(f"[TruthGuard] sites hébergés illisibles: {e}")
    return urls
