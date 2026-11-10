"""
Images des sites statiques générés : garanties SANS appel à l'IA.

Problème traité : l'IA écrit des chemins d'images locaux qui n'existent pas (elle ne peut pas écrire de .jpg), ou invente
des adresses d'images qui répondent 404. Résultat : « une image est cassée » et le site entier échouait.

Ce module répare le site APRÈS l'écriture par l'IA :
  1. toute image locale absente du projet, ou toute adresse d'image externe non fiable, est remplacée par une photo
     https://picsum.photos/seed/<mot>/<largeur>/<hauteur> (adresse stable : même mot = même photo) ;
  2. chaque <img> reçoit un secours (onerror -> image SVG intégrée) : même si le réseau du visiteur bloque la photo,
     aucune icône « image cassée » n'apparaît ;
  3. un site contient au minimum MIN_IMAGES images (une galerie est ajoutée à index.html s'il en manque).
Aucune exception n'est levée : en cas de problème le site est rendu tel quel.
"""
import logging
import posixpath
import re
from urllib.parse import urlparse, unquote

logger = logging.getLogger(__name__)

MIN_IMAGES = 5
PICSUM = 'https://picsum.photos/seed/{seed}/{w}/{h}'
TRUSTED_HOSTS = ('picsum.photos',)
IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif', '.svg', '.bmp', '.ico')
RASTER_EXT = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif', '.bmp')
# Hébergeurs d'images que l'IA invente souvent : adresses non vérifiables -> remplacées.
_UNRELIABLE = re.compile(r"(?i)unsplash|pexels|pixabay|placeholder|placehold|dummyimage|loremflickr|lorempixel|"
                         r"placekitten|placeimg|imgur|via\.placeholder|fakeimg|example\.com|yoursite|your-?image")

# Image de secours intégrée (aucun réseau) : dégradé neutre + pictogramme.
_FALLBACK = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 800 600'%3E"
             "%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0' stop-color='%23475569'/%3E"
             "%3Cstop offset='1' stop-color='%231e293b'/%3E%3C/linearGradient%3E%3C/defs%3E"
             "%3Crect width='800' height='600' fill='url(%23g)'/%3E%3Cpath d='M250 400l90-120 70 90 50-60 90 90z' "
             "fill='%23ffffff' fill-opacity='.35'/%3E%3Ccircle cx='520' cy='230' r='38' fill='%23ffffff' fill-opacity='.35'/%3E%3C/svg%3E")
_FALLBACK = _FALLBACK.replace("'", "%27")
_ONERROR = "this.onerror=null;this.src=\"" + _FALLBACK + "\""

_GALLERY_TITLE = {'fr': 'Galerie', 'es': 'Galería', 'en': 'Gallery', 'pt': 'Galeria', 'de': 'Galerie', 'it': 'Galleria'}
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I | re.S)
_ATTR = r"""(?:\s+{name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))"""
_CSS_URL = re.compile(r"""url\(\s*(['"]?)([^)'"]+)\1\s*\)""", re.I)


def _is_text(f: dict) -> bool:
    return f.get('encoding') != 'base64' and isinstance(f.get('content'), str)


def _attr(tag: str, name: str):
    m = re.search(_ATTR.format(name=re.escape(name)), tag, re.I)
    if not m:
        return None
    return next((g for g in m.groups() if g is not None), '')


def _slug(text: str, default: str = 'photo') -> str:
    t = re.sub(r'[^a-z0-9]+', '-', (text or '').lower().encode('ascii', 'ignore').decode()).strip('-')
    return (t or default)[:24]


def _size(tag: str, dw: int = 800, dh: int = 600):
    def num(v):
        try:
            n = int(float(re.sub(r'[^0-9.]', '', v or '')))
            return n if 40 <= n <= 2400 else None
        except Exception:
            return None
    w, h = num(_attr(tag, 'width')), num(_attr(tag, 'height'))
    if w and not h:
        h = int(w * 0.75)
    if h and not w:
        w = int(h * 1.33)
    return (w or dw), (h or dh)


def _host(url: str) -> str:
    try:
        return (urlparse(url if not url.startswith('//') else 'https:' + url).hostname or '').lower()
    except Exception:
        return ''


def _local_exists(path_ref: str, base_dir: str, paths: set) -> bool:
    ref = unquote(path_ref.split('#')[0].split('?')[0]).strip()
    if not ref:
        return False
    target = posixpath.normpath(ref.lstrip('/') if ref.startswith('/') else posixpath.join(base_dir, ref))
    return target in paths


def _good_src(src: str, base_dir: str, paths: set) -> bool:
    """True si l'adresse de l'image est fiable et peut rester telle quelle."""
    s = (src or '').strip()
    if not s:
        return False
    if s.startswith('data:'):
        return True
    if re.match(r'^(https?:)?//', s):
        return _host(s) in TRUSTED_HOSTS
    if s.startswith(('{', '<', '$', '#', 'javascript:')) or '{{' in s:
        return True                                   # gabarit / valeur dynamique : on n'y touche pas
    return _local_exists(s, base_dir, paths)


class _Seeds:
    def __init__(self):
        self.n = 0

    def url(self, hint: str, w: int, h: int) -> str:
        self.n += 1
        return PICSUM.format(seed=f'{_slug(hint)}-{self.n}', w=w, h=h)


def _fix_img_tag(tag: str, base_dir: str, paths: set, seeds: _Seeds, stats: dict) -> str:
    src = _attr(tag, 'src')
    if src is None:
        return tag                                    # <img> sans src (chargé par JavaScript) : inchangé
    new = tag
    if not _good_src(src, base_dir, paths):
        w, h = _size(tag)
        alt = _attr(tag, 'alt') or posixpath.splitext(posixpath.basename(src.split('?')[0]))[0]
        url = seeds.url(alt, w, h)
        new = re.sub(_ATTR.format(name='src'), f' src="{url}"', new, count=1, flags=re.I)
        new = re.sub(_ATTR.format(name='srcset'), '', new, flags=re.I)
        stats['replaced'] += 1
    if _attr(new, 'onerror') is None:
        new = re.sub(r'\s*/?>$', lambda m: f' onerror=\'{_ONERROR}\'' + m.group(0).lstrip(), new, count=1)
        stats['guarded'] += 1
    if _attr(new, 'alt') is None:
        new = re.sub(r'\s*/?>$', lambda m: ' alt="Image"' + m.group(0).lstrip(), new, count=1)
    if _attr(new, 'loading') is None and 'hero' not in (_attr(new, 'class') or '').lower():
        new = re.sub(r'\s*/?>$', lambda m: ' loading="lazy"' + m.group(0).lstrip(), new, count=1)
    return new


def _fix_css(css: str, base_dir: str, paths: set, seeds: _Seeds, stats: dict) -> str:
    def repl(m):
        ref = m.group(2).strip()
        low = ref.lower().split('?')[0]
        if ref.startswith(('data:', '#')) or low.endswith(('.woff', '.woff2', '.ttf', '.otf', '.eot', '.cur')):
            return m.group(0)
        external = bool(re.match(r'^(https?:)?//', ref))
        is_img = low.endswith(IMG_EXT) or bool(_UNRELIABLE.search(ref))
        if external:
            if _host(ref) in TRUSTED_HOSTS or not is_img:
                return m.group(0)
        else:
            if not low.endswith(IMG_EXT) or _local_exists(ref, base_dir, paths):
                return m.group(0)
        stats['replaced'] += 1
        return f"url('{seeds.url(posixpath.basename(low) or 'fond', 1600, 900)}')"
    return _CSS_URL.sub(repl, css)


def _count_images(files: list) -> int:
    n = 0
    for f in files:
        if not _is_text(f):
            continue
        p = f['path'].lower()
        if p.endswith(('.html', '.htm')):
            n += len(re.findall(r'<img\b[^>]*\bsrc\s*=', f['content'], re.I))
            n += len(re.findall(r"url\(\s*['\"]?https://picsum\.photos", f['content'], re.I))
        elif p.endswith('.css'):
            n += len(re.findall(r"url\(\s*['\"]?https://picsum\.photos", f['content'], re.I))
    return n


def _gallery(lang: str, count: int, seeds: _Seeds, theme: str) -> str:
    title = _GALLERY_TITLE.get((lang or 'fr')[:2].lower(), 'Gallery')
    imgs = []
    for k in range(count):
        url = seeds.url(f'{theme}-galerie', 800, 600)
        imgs.append(f'<img src="{url}" alt="{title} {k + 1}" width="800" height="600" loading="lazy" '
                    f'style="width:100%;height:auto;aspect-ratio:4/3;object-fit:cover;border-radius:12px;display:block;" '
                    f'onerror=\'{_ONERROR}\'>')
    return (f'\n<section class="mindus-gallery" aria-label="{title}" style="max-width:1100px;margin:0 auto;padding:56px 20px;">'
            f'<h2 style="text-align:center;margin:0 0 24px;">{title}</h2>'
            f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px;">'
            + ''.join(imgs) + '</div></section>\n')


def ensure_images(files: list, known_paths=None, min_images: int = MIN_IMAGES) -> tuple:
    """Retourne (fichiers, notes). Ne lève jamais d'exception ; min_images=0 = ne pas ajouter de galerie (modification)."""
    try:
        files = [dict(f) for f in files or []]
        paths = {f['path'] for f in files} | set(known_paths or ())
        stats = {'replaced': 0, 'guarded': 0}
        seeds = _Seeds()
        for f in files:
            if not _is_text(f):
                continue
            p = f['path']
            low = p.lower()
            base_dir = posixpath.dirname(p)
            if low.endswith(('.html', '.htm')):
                c = _IMG_TAG.sub(lambda m: _fix_img_tag(m.group(0), base_dir, paths, seeds, stats), f['content'])
                c = re.sub(r'(?is)(<style\b[^>]*>)(.*?)(</style>)',
                           lambda m: m.group(1) + _fix_css(m.group(2), base_dir, paths, seeds, stats) + m.group(3), c)
                c = re.sub(r'''(?i)(style\s*=\s*")([^"]*)(")''',
                           lambda m: m.group(1) + _fix_css(m.group(2), base_dir, paths, seeds, stats) + m.group(3), c)
                f['content'] = c
            elif low.endswith('.css'):
                f['content'] = _fix_css(f['content'], base_dir, paths, seeds, stats)
        notes = []
        if stats['replaced']:
            notes.append(f"Replaced {stats['replaced']} unreliable image(s) by photos from picsum.photos")
        have = _count_images(files)
        if min_images and have < min_images:
            idx = next((f for f in files if f['path'] == 'index.html' and _is_text(f)), None)
            if idx is not None:
                lang = (re.search(r'(?i)<html[^>]*\blang\s*=\s*["\']?([a-z]{2})', idx['content']) or [None, 'fr'])[1]
                title = re.search(r'(?is)<title[^>]*>(.*?)</title>', idx['content'])
                theme = _slug(title.group(1) if title else 'site', 'site')
                block = _gallery(lang, min_images - have, seeds, theme)
                c = idx['content']
                m = re.search(r'(?i)<footer\b', c) or re.search(r'(?i)</body>', c)
                idx['content'] = (c[:m.start()] + block + c[m.start():]) if m else c + block
                notes.append(f'Added a gallery with {min_images - have} image(s) (minimum {min_images} images per site)')
        return files, notes
    except Exception as e:                                # ne jamais casser la génération
        logger.warning(f'site_images: ignoré ({e})')
        return list(files or []), []
