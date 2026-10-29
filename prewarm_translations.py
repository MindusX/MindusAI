#!/usr/bin/env python3
# prewarm_translations.py
"""
Préchauffe le cache de traduction (table translation_cache) pour que la première visite
d'une page dans une langue soit aussi rapide que les suivantes.

Principe
--------
1. Lit TOUS les templates avec le parseur Jinja et récupère chaque texte passé à _("...").
   (Les textes sont donc exactement ceux que _() recevra : même hash SHA-256 que le site.)
2. Ignore ce qui est déjà en cache, les textes sans lettres (copiés tels quels, 0 caractère DeepL)
   et ceux que langdetect reconnaît déjà dans la langue cible (comme le fait le site).
3. Traduit le reste par lots de 50 textes avec DeepL et l'enregistre dans translation_cache.
4. Se protège du quota : lit le quota restant (/v2/usage), garde une réserve pour le trafic réel
   et s'arrête proprement quand le budget est atteint. Relancer le script reprend où il s'est arrêté.

L'anglais est la langue source : il n'y a rien à traduire (_() renvoie le texte tel quel).

Mode automatique (Render)
-------------------------
app.py appelle start_background_prewarm(app) : au démarrage de l'application, un thread d'arrière-plan
attend 60 s (pour ne pas gêner le démarrage), puis préchauffe le cache. Un seul passage par démarrage
du conteneur, même avec plusieurs workers gunicorn. Le site n'attend jamais ce thread.
Réglages dans Render > Environment (tous optionnels) :
    PREWARM_LANGS=fr,es            langues à préchauffer (défaut fr,es) ; « off » pour désactiver
    PREWARM_MAX_CHARS=150000       plafond de caractères DeepL par démarrage (défaut : aucun)
    PREWARM_RESERVE_CHARS=40000    quota gardé pour le trafic réel (défaut 40000)
    PREWARM_DELAY_SECONDS=60       attente avant de commencer (défaut 60)

Mode manuel (shell Render ou local)
-----------------------------------
    python prewarm_translations.py --dry-run          # montre le coût, ne traduit rien
    python prewarm_translations.py                    # français + espagnol
    python prewarm_translations.py --langs fr         # une seule langue
    python prewarm_translations.py --max-chars 100000 # plafond de caractères pour ce passage
"""
import argparse
import os
import re
import sys
import tempfile
import threading
import time

HAS_LETTER = re.compile(r"[^\W\d_]", re.U)
TEMPLATE_EXT = (".html", ".htm", ".jinja", ".j2", ".txt", ".xml")
BATCH_MAX_TEXTS = 50          # limite DeepL : 50 textes par requête
BATCH_MAX_CHARS = 30000       # marge largement sous la limite de taille de requête (128 Kio)


# ----------------------------------------------------------------------------
# 1. Extraction des clés
# ----------------------------------------------------------------------------
def extract_keys(jinja_env, only=None):
    """Retourne ({texte: {templates}}, nb_appels_dynamiques, [templates illisibles])."""
    from jinja2 import nodes

    keys, dynamic, broken = {}, 0, []
    names = sorted(n for n in jinja_env.list_templates() if n.lower().endswith(TEMPLATE_EXT))
    if only:
        wanted = {o if "." in o else o + ".html" for o in only}
        names = [n for n in names if n in wanted]
    for name in names:
        try:
            source = jinja_env.loader.get_source(jinja_env, name)[0]
            tree = jinja_env.parse(source, name)
        except Exception as exc:                      # template illisible : on le signale, on continue
            broken.append((name, str(exc)[:80]))
            continue
        for call in tree.find_all(nodes.Call):
            if isinstance(call.node, nodes.Name) and call.node.name == "_" and call.args:
                arg = call.args[0]
                if isinstance(arg, nodes.Const) and isinstance(arg.value, str):
                    if arg.value.strip():
                        keys.setdefault(arg.value, set()).add(name)
                else:
                    dynamic += 1
    return keys, dynamic, broken


def ordered(keys):
    """Les textes partagés par le plus de pages d'abord (menu, boutons…), puis par page."""
    return sorted(keys, key=lambda t: (-len(keys[t]), min(keys[t]), t))


# ----------------------------------------------------------------------------
# 2. Plan par langue
# ----------------------------------------------------------------------------
def build_plan(texts, existing_hashes, lang, hash_fn, already_in_lang):
    cached = identity = same_lang = 0
    todo, copy_as_is = [], []
    for t in texts:
        if hash_fn(t) in existing_hashes:
            cached += 1
        elif not HAS_LETTER.search(t):
            copy_as_is.append(t)          # ex. « → », « 2026 » : stocké tel quel, sans appel DeepL
            identity += 1
        elif already_in_lang(t, lang):
            same_lang += 1                # le site renvoie déjà ce texte tel quel : rien à payer
        else:
            todo.append(t)
    return {
        "cached": cached, "identity": identity, "same_lang": same_lang,
        "todo": todo, "copy_as_is": copy_as_is,
        "chars": sum(len(t) for t in todo),
    }


def make_batches(texts):
    batch, size = [], 0
    for t in texts:
        if batch and (len(batch) >= BATCH_MAX_TEXTS or size + len(t) > BATCH_MAX_CHARS):
            yield batch
            batch, size = [], 0
        batch.append(t)
        size += len(t)
    if batch:
        yield batch


# ----------------------------------------------------------------------------
# 3. DeepL
# ----------------------------------------------------------------------------
class QuotaExceeded(Exception):
    pass


class DeepL:
    def __init__(self, api_key, lang_map, http=None, sleep=time.sleep):
        import requests
        self.key = api_key
        self.lang_map = lang_map
        self.http = http or requests
        self.sleep = sleep
        self.base = "https://api-free.deepl.com" if api_key.endswith(":fx") else "https://api.deepl.com"
        self.headers = {"Authorization": f"DeepL-Auth-Key {api_key}"}

    def usage(self):
        """(caractères utilisés, limite) ou None si indisponible."""
        try:
            r = self.http.get(self.base + "/v2/usage", headers=self.headers, timeout=15)
            if r.status_code == 200:
                j = r.json()
                return int(j["character_count"]), int(j["character_limit"])
        except Exception:
            pass
        return None

    def translate(self, texts, lang):
        target = self.lang_map.get(lang, lang.upper())
        data = [("text", t) for t in texts] + [("target_lang", target)]
        for attempt in range(6):
            r = self.http.post(self.base + "/v2/translate", headers=self.headers, data=data, timeout=60)
            if r.status_code == 200:
                out = [x["text"] for x in r.json()["translations"]]
                if len(out) != len(texts):
                    raise RuntimeError("DeepL a renvoyé un nombre de traductions inattendu")
                return out
            if r.status_code == 456:
                raise QuotaExceeded()
            if r.status_code in (429, 500, 502, 503, 504):
                self.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"DeepL {r.status_code}: {r.text[:200]}")
        raise RuntimeError("DeepL : trop d'échecs consécutifs (429/5xx)")


# ----------------------------------------------------------------------------
# 4. Stockage (table translation_cache)
# ----------------------------------------------------------------------------
class DbStore:
    def __init__(self, db, model):
        self.db, self.model = db, model

    def existing_hashes(self, lang):
        q = self.db.session.query(self.model.source_text_hash).filter(self.model.target_lang == lang)
        return {h for (h,) in q}

    def save(self, lang, rows):
        """rows = [(hash, texte_source, texte_traduit)] ; retourne le nombre de lignes enregistrées."""
        def mk(h, s, t):
            return self.model(source_text_hash=h, source_text=s, target_lang=lang, translated_text=t)
        try:
            self.db.session.add_all([mk(*r) for r in rows])
            self.db.session.commit()
            return len(rows)
        except Exception:
            self.db.session.rollback()
        saved = 0                                     # conflit (trafic réel en parallèle) : ligne par ligne
        for r in rows:
            try:
                self.db.session.add(mk(*r))
                self.db.session.commit()
                saved += 1
            except Exception:
                self.db.session.rollback()
        return saved


# ----------------------------------------------------------------------------
# 5. Orchestration
# ----------------------------------------------------------------------------
def prewarm(keys, langs, store, deepl, hash_fn, already_in_lang, dry_run=False,
            max_chars=None, reserve=40000, out=print):
    texts = ordered(keys)
    plans = {}
    for lang in langs:
        plans[lang] = build_plan(texts, store.existing_hashes(lang), lang, hash_fn, already_in_lang)
        p = plans[lang]
        out(f"[{lang}] déjà en cache: {p['cached']} | copiés tels quels: {p['identity']} | "
            f"déjà en {lang}: {p['same_lang']} | à traduire: {len(p['todo'])} textes ({p['chars']:,} caractères)")

    total = sum(p["chars"] for p in plans.values())
    usage = deepl.usage() if deepl else None
    budget = float("inf") if max_chars is None else max_chars
    if usage:
        used, limit = usage
        remaining = max(limit - used, 0)
        out(f"Quota DeepL : {used:,} / {limit:,} caractères utilisés, {remaining:,} restants "
            f"(réserve gardée pour le site : {reserve:,})")
        budget = min(budget, max(remaining - reserve, 0))
    else:
        out("Quota DeepL : lecture impossible (le script s'arrêtera de lui-même si DeepL refuse).")
    out(f"Coût de ce passage : {total:,} caractères" +
        ("" if budget == float("inf") else f" | budget disponible : {int(budget):,}"))

    if dry_run:
        out("Simulation (--dry-run) : rien n'a été traduit ni enregistré.")
        return {"translated": 0, "stored": 0, "left": {l: len(p["todo"]) for l, p in plans.items()}}

    stored = translated = spent = 0
    left = {}
    for lang, p in plans.items():
        if p["copy_as_is"]:
            stored += store.save(lang, [(hash_fn(t), t, t) for t in p["copy_as_is"]])
        done = 0
        try:
            for batch in make_batches(p["todo"]):
                cost = sum(len(t) for t in batch)
                if spent + cost > budget:
                    out(f"[{lang}] budget atteint, arrêt propre ({done}/{len(p['todo'])} textes faits).")
                    break
                result = deepl.translate(batch, lang)
                stored += store.save(lang, [(hash_fn(s), s, t) for s, t in zip(batch, result)])
                spent += cost
                done += len(batch)
                translated += len(batch)
                out(f"[{lang}] {done}/{len(p['todo'])} textes ({spent:,} caractères au total)")
                time.sleep(0.2)
        except QuotaExceeded:
            out(f"[{lang}] quota DeepL épuisé : arrêt propre. Relance le script après le renouvellement.")
        left[lang] = len(p["todo"]) - done
    out(f"Terminé : {translated} textes traduits, {stored} lignes enregistrées, {spent:,} caractères utilisés.")
    if any(left.values()):
        out("Il reste à traduire : " + ", ".join(f"{l}={n}" for l, n in left.items() if n)
            + " (relance le script : il reprend où il s'est arrêté).")
    return {"translated": translated, "stored": stored, "left": left}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Préchauffe le cache de traduction DeepL (fr, es par défaut).")
    ap.add_argument("--langs", default="fr,es", help="langues cibles séparées par des virgules (défaut : fr,es)")
    ap.add_argument("--dry-run", action="store_true", help="affiche le plan et le coût sans rien traduire")
    ap.add_argument("--max-chars", type=int, default=None, help="plafond de caractères DeepL pour ce passage")
    ap.add_argument("--reserve", type=int, default=40000, help="caractères de quota gardés pour le site (défaut : 40000)")
    ap.add_argument("--templates", default="", help="limiter à certains templates (ex. credits,vip)")
    return ap.parse_args(argv)


def run_with_app(app, langs, only=None, dry_run=False, max_chars=None, reserve=40000, out=print):
    """Cœur du script : à appeler pour une application Flask déjà chargée."""
    from models_core import db
    from models_translation import TranslationCache
    import translation_service as ts

    if not ts.DEEPL_API_KEY:
        out("DEEPL_API_KEY n'est pas définie : impossible de traduire.")
        return None

    detector = lambda text, lang: False
    if ts.HAS_LANGDETECT:
        from langdetect import detect, DetectorFactory, LangDetectException
        DetectorFactory.seed = 0

        def detector(text, lang):
            try:
                return detect(text) == lang
            except LangDetectException:
                return False

    with app.app_context():
        keys, dynamic, broken = extract_keys(app.jinja_env, only or None)
        out(f"{len(keys)} textes uniques trouvés dans les templates "
            f"({dynamic} appels _(variable) non extractibles, {len(broken)} templates illisibles).")
        for name, err in broken[:5]:
            out(f"  ! {name}: {err}")
        return prewarm(
            keys, langs, DbStore(db, TranslationCache), DeepL(ts.DEEPL_API_KEY, ts.DEEPL_LANG_MAP),
            ts.get_text_hash, detector, dry_run=dry_run, max_chars=max_chars, reserve=reserve, out=out,
        )


def main(argv=None):
    args = parse_args(argv)
    langs = [l.strip().lower() for l in args.langs.split(",") if l.strip()]
    if "en" in langs:
        print("« en » ignoré : l'anglais est la langue source, rien à traduire.")
        langs = [l for l in langs if l != "en"]
    if not langs:
        print("Aucune langue à traduire.")
        return 0
    from app import app                                   # démarre l'application comme `flask run`
    only = [t.strip() for t in args.templates.split(",") if t.strip()]
    result = run_with_app(app, langs, only or None, args.dry_run, args.max_chars, args.reserve)
    return 1 if result is None else 0


# ----------------------------------------------------------------------------
# 6. Démarrage automatique en arrière-plan (appelé depuis app.py)
# ----------------------------------------------------------------------------
_LOCK = os.path.join(tempfile.gettempdir(), "mf_prewarm.lock")
_DONE = os.path.join(tempfile.gettempdir(), "mf_prewarm.done")
_STALE_SECONDS = 15 * 60


def _claim_run():
    """True si CE processus doit lancer le préchauffage.
    Un seul passage par conteneur : gunicorn lance 2 workers (et les recycle via max_requests),
    chacun importe app.py ; le fichier verrou en /tmp les départage."""
    if os.path.exists(_DONE):
        return False
    try:
        os.close(os.open(_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        try:
            if time.time() - os.path.getmtime(_LOCK) > _STALE_SECONDS:   # verrou périmé : worker arrêté en route
                os.utime(_LOCK, None)
                return True
        except OSError:
            pass
        return False
    except OSError:
        return False


def _mark_done():
    try:
        open(_DONE, "w").close()
        os.remove(_LOCK)
    except OSError:
        pass


def _env_int(name, default):
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def start_background_prewarm(app):
    """Lance le préchauffage dans un thread démon. Ne bloque jamais le démarrage du site."""
    raw = os.environ.get("PREWARM_LANGS", "fr,es").strip().lower()
    if raw in ("", "off", "0", "false", "no", "none"):
        return None
    langs = [l.strip() for l in raw.split(",") if l.strip() and l.strip() != "en"]
    if not langs or not os.environ.get("DEEPL_API_KEY"):
        return None
    if not _claim_run():
        return None

    delay = _env_int("PREWARM_DELAY_SECONDS", 60)
    max_chars = _env_int("PREWARM_MAX_CHARS", 0) or None
    reserve = _env_int("PREWARM_RESERVE_CHARS", 40000)

    def log(message):
        print(f"[PREWARM] {message}", flush=True)

    def worker():
        try:
            time.sleep(delay)
            log(f"démarrage pour : {', '.join(langs)}")
            run_with_app(app, langs, max_chars=max_chars, reserve=reserve, out=log)
            _mark_done()
        except Exception as exc:                          # jamais d'impact sur le site
            log(f"erreur : {exc!r} — nouvel essai au prochain démarrage")
        finally:
            try:
                from models_core import db
                db.session.remove()
            except Exception:
                pass

    thread = threading.Thread(target=worker, name="prewarm-translations", daemon=True)
    thread.start()
    return thread


if __name__ == "__main__":
    sys.exit(main())
