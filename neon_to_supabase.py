# -*- coding: utf-8 -*-
"""
neon_to_supabase.py — Migration automatique Neon -> Supabase, au démarrage de Render, UNE SEULE FOIS.

Principe
--------
* Variables Render :
    DATABASE_URL            = base actuelle (Neon)  -> SOURCE, jamais modifiée (lecture seule)
    SUPABASE_DATABASE_URL   = base Supabase         -> DESTINATION (session pooler, port 5432)
* Au démarrage, `resolve_database_url()` (appelée par app.py) décide quelle base Mindus Forge utilise :
    - SUPABASE_DATABASE_URL absente            -> comportement d'avant (DATABASE_URL).
    - marqueur « migration terminée » présent
      dans Supabase                            -> Supabase, sans rien copier (cas de tous les redémarrages suivants).
    - marqueur absent                          -> copie complète Neon -> Supabase, puis Supabase.
    - échec de la copie                        -> l'application continue sur Neon (rien n'est cassé),
                                                  nouvelle tentative au prochain démarrage.
* La copie est ATOMIQUE : tout se passe dans une seule transaction côté Supabase. Si le processus est tué
  ou si une erreur survient, rien n'est enregistré dans Supabase. Le marqueur « terminé » est écrit dans la
  même transaction que les données : il n'existe donc jamais de migration « à moitié faite ».
* La lecture de Neon se fait dans UNE transaction REPEATABLE READ en lecture seule : instantané cohérent.
* Un verrou PostgreSQL (advisory lock) côté Supabase empêche deux processus (les 2 workers gunicorn)
  de migrer en même temps.
* Après la copie : comptage des lignes table par table (Neon = Supabase, sinon annulation), recalage des
  compteurs d'identifiants (séquences), activation de la sécurité RLS sur toutes les tables.

Sécurité de la bascule
----------------------
* Après une migration réussie, un petit marqueur est aussi écrit dans Neon (table _mindus_migrated). Si
  Supabase est temporairement injoignable au démarrage, l'application ne retombe PAS sur Neon (ses données
  seraient périmées) : elle attend Supabase.
* NEON_TO_SUPABASE_DRY_RUN=1  : répète toute la migration puis ANNULE (rien n'est écrit) et reste sur Neon.
* NEON_TO_SUPABASE_DISABLED=1 : ignore tout et utilise DATABASE_URL (retour d'urgence à Neon, données d'avant migration).
* NEON_TO_SUPABASE_OVERWRITE=1: autorise à écraser des tables Supabase qui contiennent déjà des lignes
  (refusé par défaut pour ne jamais détruire des données par erreur).

Exécution : `python neon_to_supabase.py` (lancé par le Dockerfile avant gunicorn) ; le module est aussi appelé
par app.py au cas où le Dockerfile ne serait pas utilisé. Les deux sont sans danger : la seconde exécution
trouve le marqueur et ne fait rien.
"""
import json
import logging
import os
import re
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, unquote, urlencode

logger = logging.getLogger('neon_to_supabase')

MARKER_TABLE = '_mindus_migration'        # dans Supabase : preuve que la migration est terminée
MARKER_KEY = 'neon_to_supabase'
RETIRED_TABLE = '_mindus_migrated'        # dans Neon : « cette base est remplacée par Supabase »
LOCK_KEY = 6204117                        # numéro du verrou (arbitraire, propre à cette migration)
LOCK_WAIT_SECONDS = 100                   # attente max du verrou (gunicorn tue un worker après 120 s)
FLAG_MAX_AGE = 1800                       # secondes : durée de validité du drapeau « tentative déjà faite »
_FLAG_PATH = os.path.join(tempfile.gettempdir(), 'mindus_neon_to_supabase.flag')

# Paramètres de connexion reconnus par libpq : tout le reste (pgbouncer=true, schema=..., etc. – options Prisma)
# ferait échouer psycopg2 et est donc retiré.
_LIBPQ_KEYS = {
    'sslmode', 'sslrootcert', 'sslcert', 'sslkey', 'channel_binding', 'connect_timeout', 'application_name',
    'options', 'keepalives', 'keepalives_idle', 'keepalives_interval', 'keepalives_count', 'target_session_attrs',
    'gssencmode',
}
_SKIP_EXTENSIONS = {'plpgsql', 'neon', 'neon_utils', 'pg_stat_statements', 'pg_session_jwt'}


class MigrationError(Exception):
    """Erreur attendue (message lisible pour les logs Render)."""


# =====================================================================================================
# Journal
# =====================================================================================================
def _say(msg, log=None):
    line = '[neon→supabase] %s' % msg
    try:
        if log:
            log(line)
        else:
            print(line, flush=True)
    except Exception:
        print(line, flush=True)
    logger.info(line)


# =====================================================================================================
# Lecture / normalisation des URL (sans dépendance : ni SQLAlchemy ni psycopg2 pour ces fonctions)
# =====================================================================================================
# Tolérant : accepte un mot de passe « brut » contenant / @ ou encodé (%2F). Le mot de passe est tout ce qui
# se trouve entre le premier « : » après l'utilisateur et le dernier « @ » avant l'hôte.
_URL_RE = re.compile(
    r'^(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*)://'
    r'(?P<user>[^:@/]*)'
    r'(?::(?P<password>[^?]*))?@'
    r'(?P<host>[^@/:?#]+)'
    r'(?::(?P<port>\d+))?'
    r'(?:/(?P<db>[^?#]*))?'
    r'(?:\?(?P<query>.*))?$',
    re.S,
)


def parse_db_url(url):
    """URL PostgreSQL -> dict(user, password, host, port, dbname, query) ou None si illisible."""
    if not url:
        return None
    s = str(url).strip().strip('"').strip("'")
    m = _URL_RE.match(s)
    if not m or not m.group('scheme').lower().startswith('postgres'):
        return None
    query = dict(parse_qsl(m.group('query') or '', keep_blank_values=True))
    return {
        'user': unquote(m.group('user') or ''),
        'password': unquote(m.group('password') or ''),
        'host': m.group('host'),
        'port': int(m.group('port') or 5432),
        'dbname': unquote(m.group('db') or '') or 'postgres',
        'query': query,
    }


def build_url(p):
    """dict -> URL postgresql:// avec mot de passe correctement encodé (/ devient %2F, etc.)."""
    q = {k: v for k, v in p['query'].items() if k in _LIBPQ_KEYS}
    auth = quote(p['user'], safe='')
    if p['password']:
        auth += ':' + quote(p['password'], safe='')
    url = 'postgresql://%s@%s:%d/%s' % (auth, p['host'], p['port'], quote(p['dbname'], safe=''))
    if q:
        url += '?' + urlencode(q)
    return url


def describe_url(url_or_params):
    """Texte sans secret pour les logs : utilisateur@hôte:port/base."""
    p = url_or_params if isinstance(url_or_params, dict) else parse_db_url(url_or_params)
    if not p:
        return '(URL illisible)'
    return '%s@%s:%d/%s' % (p['user'] or '?', p['host'], p['port'], p['dbname'])


def is_supabase_host(host):
    return 'supabase' in (host or '').lower()


def normalize_supabase(p):
    """Rend l'URL Supabase utilisable : retire les options Prisma, force le session pooler (5432), SSL."""
    notes = []
    q = dict(p['query'])
    for k in list(q):
        if k not in _LIBPQ_KEYS:
            notes.append("option « %s » retirée de l'URL Supabase (non reconnue par PostgreSQL)." % k)
            del q[k]
    port = p['port']
    if port == 6543:
        port = 5432
        notes.append('port 6543 (transaction pooler) remplacé par 5432 (session pooler) : '
                     "les verrous du superviseur exigent une session stable.")
    q.setdefault('sslmode', 'require')
    out = dict(p)
    out['port'] = port
    out['query'] = q
    return out, notes


def normalize_neon(p):
    q = dict(p['query'])
    if q.get('sslmode') == 'required':
        q['sslmode'] = 'require'
    out = dict(p)
    out['query'] = q
    return out


def _same_db(a, b):
    return (a['host'].lower(), a['dbname'], a['user']) == (b['host'].lower(), b['dbname'], b['user'])


def _redact(text, *plist):
    text = str(text)
    for p in plist:
        if p and p.get('password'):
            text = text.replace(p['password'], '***').replace(quote(p['password'], safe=''), '***')
    return text


# =====================================================================================================
# Connexions
# =====================================================================================================
def connect(p, app_name='mindus-forge'):
    import psycopg2  # import tardif : le module reste importable sans psycopg2 (tests, outils)
    kw = {k: v for k, v in p['query'].items() if k in _LIBPQ_KEYS}
    kw.setdefault('connect_timeout', 15)
    kw.setdefault('application_name', app_name)
    kw.setdefault('keepalives', 1)
    kw.setdefault('keepalives_idle', 30)
    kw.setdefault('keepalives_interval', 10)
    kw.setdefault('keepalives_count', 5)
    return psycopg2.connect(host=p['host'], port=p['port'], user=p['user'], password=p['password'],
                            dbname=p['dbname'], **kw)


def _connect_retry(p, app_name, tries=3, pause=3):
    last = None
    for i in range(tries):
        try:
            return connect(p, app_name)
        except Exception as e:  # noqa: BLE001
            last = e
            if i < tries - 1:
                time.sleep(pause)
    raise last


# =====================================================================================================
# Outils SQL
# =====================================================================================================
def qi(name):
    """Identifiant PostgreSQL entre guillemets."""
    return '"' + str(name).replace('"', '""') + '"'


def ql(value):
    """Littéral texte PostgreSQL."""
    return "'" + str(value).replace("'", "''") + "'"


_SERIAL_RE = re.compile(r"^nextval\('.+'::regclass\)$", re.S)
_SERIAL_TYPES = {'smallint': 'smallserial', 'integer': 'serial', 'bigint': 'bigserial'}


def is_serial(col):
    return (bool(col.get('default')) and bool(_SERIAL_RE.match(col['default']))
            and col['type'] in _SERIAL_TYPES and col.get('identity') not in ('a', 'd'))


def is_sequence_column(col):
    return col.get('identity') in ('a', 'd') or is_serial(col)


def column_ddl(col):
    """Définition d'une colonne, identique à la source."""
    name, typ = qi(col['name']), col['type']
    if col.get('identity') in ('a', 'd'):
        mode = 'ALWAYS' if col['identity'] == 'a' else 'BY DEFAULT'
        return '%s %s GENERATED %s AS IDENTITY' % (name, typ, mode)
    if col.get('generated') == 's' and col.get('default'):
        return '%s %s GENERATED ALWAYS AS (%s) STORED' % (name, typ, col['default'])
    if is_serial(col):
        return '%s %s' % (name, _SERIAL_TYPES[typ])
    parts = [name, typ]
    if col.get('default'):
        parts.append('DEFAULT ' + col['default'])
    if col.get('notnull'):
        parts.append('NOT NULL')
    return ' '.join(parts)


def _if_not_exists(index_def):
    return re.sub(r'^CREATE (UNIQUE )?INDEX ', lambda m: 'CREATE %sINDEX IF NOT EXISTS ' % (m.group(1) or ''),
                  index_def, count=1)


def plan_ddl(inv):
    """Inventaire du schéma Neon -> instructions SQL à exécuter sur Supabase, dans le bon ordre."""
    plan = {'enums': [], 'tables': [], 'constraints': [], 'indexes': [], 'foreign_keys': [], 'fixups': []}
    for e in inv.get('enums', []):
        plan['enums'].append('CREATE TYPE public.%s AS ENUM (%s)' % (qi(e['name']), ', '.join(ql(x) for x in e['labels'])))
    for t in inv['tables']:
        tname = 'public.' + qi(t['name'])
        cols = ',\n  '.join(column_ddl(c) for c in t['columns'])
        plan['tables'].append('CREATE TABLE %s (\n  %s\n)' % (tname, cols))
        for c in t['columns']:
            if is_serial(c) and not c.get('notnull'):
                plan['fixups'].append('ALTER TABLE %s ALTER COLUMN %s DROP NOT NULL' % (tname, qi(c['name'])))
        for k in t.get('constraints', []):
            stmt = 'ALTER TABLE ONLY %s ADD CONSTRAINT %s %s' % (tname, qi(k['name']), k['def'])
            (plan['foreign_keys'] if k['type'] == 'f' else plan['constraints']).append(stmt)
        for d in t.get('indexes', []):
            plan['indexes'].append(_if_not_exists(d))
    return plan


# =====================================================================================================
# Lecture du schéma de la source (catalogue PostgreSQL)
# =====================================================================================================
def read_schema(cur):
    cur.execute(
        """
        SELECT c.oid, c.relname
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relispartition
          AND c.relname NOT IN (%s, %s)
          AND NOT EXISTS (SELECT 1 FROM pg_depend d
                          WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
        ORDER BY c.relname
        """,
        (MARKER_TABLE, RETIRED_TABLE),
    )
    tables = [{'oid': r[0], 'name': r[1], 'columns': [], 'constraints': [], 'indexes': []} for r in cur.fetchall()]
    for t in tables:
        cur.execute(
            """
            SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                   pg_get_expr(d.adbin, d.adrelid), a.attidentity::text, a.attgenerated::text
            FROM pg_attribute a
            LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY a.attnum
            """,
            (t['oid'],),
        )
        for name, typ, notnull, default, ident, gen in cur.fetchall():
            t['columns'].append({'name': name, 'type': typ, 'notnull': bool(notnull), 'default': default,
                                 'identity': (ident or '').strip(), 'generated': (gen or '').strip()})
        cur.execute(
            """
            SELECT conname, contype::text, pg_get_constraintdef(oid)
            FROM pg_constraint
            WHERE conrelid = %s AND contype IN ('p', 'u', 'c', 'x', 'f')
            ORDER BY CASE contype WHEN 'p' THEN 0 WHEN 'u' THEN 1 WHEN 'c' THEN 2 WHEN 'x' THEN 3 ELSE 4 END, conname
            """,
            (t['oid'],),
        )
        t['constraints'] = [{'name': r[0], 'type': r[1], 'def': r[2]} for r in cur.fetchall()]
        cur.execute(
            """
            SELECT pg_get_indexdef(i.indexrelid)
            FROM pg_index i
            WHERE i.indrelid = %s AND NOT i.indisprimary
              AND NOT EXISTS (SELECT 1 FROM pg_constraint k
                              WHERE k.conindid = i.indexrelid AND k.conrelid = i.indrelid
                                AND k.contype IN ('p', 'u', 'x'))
            ORDER BY 1
            """,
            (t['oid'],),
        )
        t['indexes'] = [r[0] for r in cur.fetchall()]
    cur.execute(
        """
        SELECT t.typname, array_agg(e.enumlabel::text ORDER BY e.enumsortorder)
        FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname = 'public' GROUP BY t.typname ORDER BY 1
        """
    )
    enums = [{'name': r[0], 'labels': list(r[1])} for r in cur.fetchall()]
    cur.execute("SELECT extname FROM pg_extension ORDER BY 1")
    extensions = [r[0] for r in cur.fetchall() if r[0] not in _SKIP_EXTENSIONS]
    warnings = []
    cur.execute("SELECT count(*) FROM information_schema.views WHERE table_schema = 'public'")
    if cur.fetchone()[0]:
        warnings.append('la base Neon contient des vues : elles ne sont pas copiées (Mindus Forge n\'en crée pas).')
    cur.execute(
        """
        SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND NOT t.tgisinternal
        """
    )
    if cur.fetchone()[0]:
        warnings.append('la base Neon contient des déclencheurs (triggers) : ils ne sont pas copiés.')
    return {'tables': tables, 'enums': enums, 'extensions': extensions, 'warnings': warnings}


# =====================================================================================================
# Marqueurs et drapeau
# =====================================================================================================
def _marker_done(conn):
    """Contenu du marqueur Supabase si la migration est terminée, sinon None."""
    cur = conn.cursor()
    cur.execute('SELECT to_regclass(%s)', ('public.' + MARKER_TABLE,))
    row = cur.fetchone()
    if not row or row[0] is None:
        return None
    cur.execute('SELECT value FROM public.%s WHERE key = %%s' % MARKER_TABLE, (MARKER_KEY,))
    row = cur.fetchone()
    if not row:
        return None
    try:
        data = json.loads(row[0])
    except Exception:  # noqa: BLE001
        data = {}
    return data if data.get('status') == 'done' else None


def _neon_retired(neon_p):
    """Neon porte-t-elle le marqueur « remplacée par Supabase » ? (best effort)"""
    try:
        conn = connect(neon_p, 'mindus-migration-check')
    except Exception:  # noqa: BLE001
        return False
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute('SELECT to_regclass(%s)', ('public.' + RETIRED_TABLE,))
        row = cur.fetchone()
        return bool(row and row[0] is not None)
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _mark_neon_retired(neon_p, sup_p, log=None):
    try:
        conn = connect(neon_p, 'mindus-migration-retire')
        try:
            conn.autocommit = True
            cur = conn.cursor()
            cur.execute('CREATE TABLE IF NOT EXISTS public.%s (key text PRIMARY KEY, value text NOT NULL, '
                        'updated_at timestamptz NOT NULL DEFAULT now())' % RETIRED_TABLE)
            payload = json.dumps({'migrated_to': sup_p['host'], 'at': datetime.now(timezone.utc).isoformat()})
            cur.execute('INSERT INTO public.%s (key, value) VALUES (%%s, %%s) '
                        'ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()' % RETIRED_TABLE,
                        (MARKER_KEY, payload))
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        _say("avertissement : marqueur « Neon remplacée » non écrit (%s). Sans gravité." % _redact(e, neon_p), log)


def _read_flag():
    try:
        if time.time() - os.path.getmtime(_FLAG_PATH) > FLAG_MAX_AGE:
            return None
        with open(_FLAG_PATH, 'r') as f:
            return f.read().strip() or None
    except OSError:
        return None


def _write_flag(value):
    try:
        with open(_FLAG_PATH, 'w') as f:
            f.write(value)
    except OSError:
        pass


def _may_migrate():
    """Seuls les services web lancent la copie : un Cron ou un Worker Render se contente de suivre le marqueur."""
    t = (os.environ.get('RENDER_SERVICE_TYPE') or '').strip().lower()
    return t not in ('cron', 'cron_job', 'worker', 'background_worker')


def _flag_on(name):
    return (os.environ.get(name) or '').strip().lower() in ('1', 'true', 'yes', 'oui')


def _acquire_lock(conn):
    cur = conn.cursor()
    deadline = time.time() + LOCK_WAIT_SECONDS
    while True:
        cur.execute('SELECT pg_try_advisory_lock(%s)', (LOCK_KEY,))
        if cur.fetchone()[0]:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(2)


# =====================================================================================================
# La copie
# =====================================================================================================
def _prepare_target(tc, inv, overwrite, log):
    tc.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
               "WHERE n.nspname = 'public' AND c.relkind = 'r'")
    existing = {r[0] for r in tc.fetchall()}
    clash = [t['name'] for t in inv['tables'] if t['name'] in existing]
    non_empty = []
    for name in clash:
        tc.execute('SELECT EXISTS (SELECT 1 FROM public.%s LIMIT 1)' % qi(name))
        if tc.fetchone()[0]:
            non_empty.append(name)
    if non_empty and not overwrite:
        raise MigrationError(
            "Supabase contient déjà des données dans %d table(s) (%s…) et aucun marqueur de migration. "
            "Par sécurité rien n'est écrasé. Videz ces tables ou définissez NEON_TO_SUPABASE_OVERWRITE=1."
            % (len(non_empty), ', '.join(non_empty[:5])))
    for name in clash:
        tc.execute('DROP TABLE public.%s CASCADE' % qi(name))
    for e in inv.get('enums', []):
        tc.execute('DROP TYPE IF EXISTS public.%s' % qi(e['name']))
    if clash:
        _say('%d table(s) vides déjà présentes dans Supabase : recréées.' % len(clash), log)


def _copy_table(sc, tc, table):
    cols = [c['name'] for c in table['columns'] if c.get('generated') != 's']
    if not cols:
        return
    collist = ', '.join(qi(c) for c in cols)
    ref = 'public.%s (%s)' % (qi(table['name']), collist)
    with tempfile.TemporaryFile() as f:          # fichier temporaire sur disque : pas de limite de mémoire
        sc.copy_expert('COPY %s TO STDOUT' % ref, f)
        f.seek(0)
        tc.copy_expert('COPY %s FROM STDIN' % ref, f)


def _sync_sequences(sc, tc, inv):
    """Recale chaque compteur d'identifiant de Supabase sur celui de Neon (sinon : clés dupliquées)."""
    n = 0
    for t in inv['tables']:
        for c in t['columns']:
            if not is_sequence_column(c):
                continue
            ref = 'public.' + qi(t['name'])
            sc.execute('SELECT pg_get_serial_sequence(%s, %s)', (ref, c['name']))
            src_seq = sc.fetchone()[0]
            tc.execute('SELECT pg_get_serial_sequence(%s, %s)', (ref, c['name']))
            dst_seq = tc.fetchone()[0]
            if not dst_seq:
                continue
            if src_seq:
                sc.execute('SELECT last_value, is_called FROM %s' % src_seq)
                last_value, is_called = sc.fetchone()
                tc.execute('SELECT setval(%s::regclass, %s, %s)', (dst_seq, last_value, bool(is_called)))
            else:   # séquence non rattachée à la colonne : on se cale sur le plus grand identifiant
                tc.execute('SELECT setval(%%s::regclass, COALESCE((SELECT MAX(%s) FROM %s), 1), '
                           '(SELECT MAX(%s) FROM %s) IS NOT NULL)' % (qi(c['name']), ref, qi(c['name']), ref),
                           (dst_seq,))
            n += 1
    return n


def _enable_rls(tc, names, log):
    tc.execute('SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user')
    row = tc.fetchone()
    if not row or not row[0]:
        _say("RLS non activée : le rôle de connexion ne contourne pas RLS (l'application serait bloquée).", log)
        return 0
    for name in names:
        tc.execute('ALTER TABLE public.%s ENABLE ROW LEVEL SECURITY' % qi(name))
    return len(names)


def _run_copy(neon_p, tgt, log, dry_run, overwrite):
    started = time.time()
    src = connect(neon_p, 'mindus-migration-source')
    try:
        src.set_session(isolation_level='REPEATABLE READ', readonly=True, autocommit=False)
        sc = src.cursor()
        sc.execute('SET LOCAL statement_timeout = 0')
        inv = read_schema(sc)
        for w in inv['warnings']:
            _say('ATTENTION : ' + w, log)
        if not inv['tables']:
            raise MigrationError('La base Neon ne contient aucune table : rien à migrer (vérifiez DATABASE_URL).')
        names = [t['name'] for t in inv['tables']]
        _say('Neon : %d tables à copier.' % len(names), log)
        plan = plan_ddl(inv)

        tgt.autocommit = False
        tc = tgt.cursor()
        tc.execute('SET LOCAL statement_timeout = 0')
        tc.execute('SET LOCAL idle_in_transaction_session_timeout = 0')
        tc.execute('SET LOCAL search_path = public, extensions')
        _prepare_target(tc, inv, overwrite, log)

        for ext in inv['extensions']:
            tc.execute('SAVEPOINT mindus_ext')
            try:
                tc.execute('CREATE EXTENSION IF NOT EXISTS %s' % qi(ext))
                tc.execute('RELEASE SAVEPOINT mindus_ext')
            except Exception as e:  # noqa: BLE001
                tc.execute('ROLLBACK TO SAVEPOINT mindus_ext')
                _say("extension « %s » non installée dans Supabase (%s)." % (ext, str(e).strip().splitlines()[0]), log)

        for stmt in plan['enums'] + plan['tables']:
            tc.execute(stmt)
        _say('Structure des tables créée dans Supabase.', log)

        for t in inv['tables']:
            _copy_table(sc, tc, t)
        _say('Données copiées.', log)

        for stmt in plan['constraints'] + plan['indexes'] + plan['foreign_keys'] + plan['fixups']:
            tc.execute(stmt)
        _say('Clés, contraintes et index créés.', log)

        n_seq = _sync_sequences(sc, tc, inv)
        _say('%d compteur(s) d\'identifiants recalé(s).' % n_seq, log)

        counts, mismatches = {}, []
        for name in names:
            q = 'SELECT count(*) FROM public.%s' % qi(name)
            sc.execute(q)
            a = sc.fetchone()[0]
            tc.execute(q)
            b = tc.fetchone()[0]
            counts[name] = a
            if a != b:
                mismatches.append('%s (Neon %d / Supabase %d)' % (name, a, b))
        if mismatches:
            raise MigrationError('Nombre de lignes différent : ' + ', '.join(mismatches))
        total = sum(counts.values())
        _say('Vérification OK : %d tables, %d lignes identiques des deux côtés.' % (len(names), total), log)

        payload = json.dumps({
            'status': 'done', 'finished_at': datetime.now(timezone.utc).isoformat(),
            'source_host': neon_p['host'], 'tables': len(names), 'rows': total,
            'seconds': round(time.time() - started, 1), 'counts': counts,
        })
        tc.execute('CREATE TABLE IF NOT EXISTS public.%s (key text PRIMARY KEY, value text NOT NULL, '
                   'updated_at timestamptz NOT NULL DEFAULT now())' % MARKER_TABLE)
        tc.execute('INSERT INTO public.%s (key, value) VALUES (%%s, %%s) '
                   'ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()' % MARKER_TABLE,
                   (MARKER_KEY, payload))
        n_rls = _enable_rls(tc, names + [MARKER_TABLE], log)
        if n_rls:
            _say('Sécurité RLS activée sur %d tables.' % n_rls, log)

        if dry_run:
            tgt.rollback()
            _say('SIMULATION terminée : tout a été annulé, Supabase est resté vide.', log)
            return {'dry_run': True, 'tables': len(names), 'rows': total}
        tgt.commit()
        return {'dry_run': False, 'tables': len(names), 'rows': total, 'seconds': round(time.time() - started, 1)}
    finally:
        try:
            src.rollback()
        except Exception:  # noqa: BLE001
            pass
        try:
            src.close()
        except Exception:  # noqa: BLE001
            pass


# =====================================================================================================
# Point d'entrée de la migration
# =====================================================================================================
def ensure_migrated(log=None):
    """
    Garantit (une seule fois) que les données de Neon sont dans Supabase.
    Retourne {'state': ...} avec state parmi :
      disabled | same | done | done_unreachable | no_source | pending | dry_run | failed
    Ne lève jamais d'exception.
    """
    env = os.environ
    try:
        if _flag_on('NEON_TO_SUPABASE_DISABLED'):
            return {'state': 'disabled'}
        sup_raw = (env.get('SUPABASE_DATABASE_URL') or '').strip()
        if not sup_raw:
            return {'state': 'disabled'}
        sup = parse_db_url(sup_raw)
        if not sup:
            _say("SUPABASE_DATABASE_URL est illisible (attendu : postgresql://utilisateur:motdepasse@hôte:5432/postgres, "
                 "avec le mot de passe encodé : / devient %2F).", log)
            return {'state': 'failed', 'error': 'url illisible'}
        sup, notes = normalize_supabase(sup)
        for n in notes:
            _say(n, log)
        neon_p = parse_db_url(env.get('DATABASE_URL') or '')
        if neon_p:
            neon_p = normalize_neon(neon_p)
        if neon_p and _same_db(neon_p, sup):
            return {'state': 'same'}

        try:
            tgt = _connect_retry(sup, 'mindus-migration-target')
        except Exception as e:  # noqa: BLE001
            _say('Supabase injoignable : %s' % _redact(e, sup), log)
            if neon_p and _neon_retired(neon_p):
                _say("Neon est marquée « remplacée par Supabase » : on N'utilise PAS Neon (données périmées). "
                     'Supabase doit répondre pour que le site fonctionne.', log)
                return {'state': 'done_unreachable'}
            return {'state': 'failed', 'error': 'supabase injoignable'}

        try:
            tgt.autocommit = True
            done = _marker_done(tgt)
            if done:
                return {'state': 'done', 'info': done}
            if neon_p is None:
                _say('DATABASE_URL (Neon) absente et Supabase sans marqueur : installation neuve sur Supabase.', log)
                return {'state': 'no_source'}
            if not _may_migrate():
                _say('Ce service (cron/worker) ne lance pas la migration : en attente du service web.', log)
                return {'state': 'pending'}
            flag = _read_flag()
            if flag in ('failed', 'dry_run'):
                return {'state': flag, 'error': 'tentative déjà faite pendant ce démarrage'}

            _say('Migration Neon -> Supabase non faite : démarrage (%s -> %s).' % (describe_url(neon_p), describe_url(sup)), log)
            if not _acquire_lock(tgt):
                raise MigrationError('verrou de migration occupé depuis plus de %d s' % LOCK_WAIT_SECONDS)
            try:
                done = _marker_done(tgt)          # un autre processus a peut-être terminé pendant l'attente
                if done:
                    return {'state': 'done', 'info': done}
                flag = _read_flag()
                if flag in ('failed', 'dry_run'):
                    return {'state': flag, 'error': 'tentative déjà faite pendant ce démarrage'}
                dry = _flag_on('NEON_TO_SUPABASE_DRY_RUN')
                res = _run_copy(neon_p, tgt, log, dry, _flag_on('NEON_TO_SUPABASE_OVERWRITE'))
                tgt.autocommit = True
                if res['dry_run']:
                    _write_flag('dry_run')
                    return {'state': 'dry_run', 'info': res}
                _mark_neon_retired(neon_p, sup, log)
                _say('MIGRATION TERMINÉE : %(tables)d tables, %(rows)d lignes en %(seconds)s s. '
                     'Mindus Forge utilise maintenant Supabase.' % res, log)
                return {'state': 'done', 'info': res}
            finally:
                try:
                    tgt.autocommit = True
                    tgt.cursor().execute('SELECT pg_advisory_unlock(%s)', (LOCK_KEY,))
                except Exception:  # noqa: BLE001
                    pass
        except Exception as e:  # noqa: BLE001
            msg = _redact(e, sup, neon_p)
            _say("ÉCHEC de la migration (rien n'a été enregistré dans Supabase) : %s" % msg, log)
            logger.error(_redact(traceback.format_exc(), sup, neon_p))
            try:
                tgt.rollback()
            except Exception:  # noqa: BLE001
                pass
            _write_flag('failed')
            return {'state': 'failed', 'error': msg}
        finally:
            try:
                tgt.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        _say('Erreur inattendue : %s' % e, log)
        return {'state': 'failed', 'error': str(e)}


def resolve_database_url(log=None):
    """
    Appelée par app.py. Retourne (url, fournisseur).
    Sans SUPABASE_DATABASE_URL : (DATABASE_URL telle quelle, 'DATABASE_URL') — comportement d'origine.
    """
    legacy = (os.environ.get('DATABASE_URL') or '').strip() or None
    info = ensure_migrated(log)
    state = info.get('state')
    if state in ('done', 'done_unreachable', 'no_source'):
        sup, _ = normalize_supabase(parse_db_url(os.environ['SUPABASE_DATABASE_URL']))
        return build_url(sup), 'supabase'
    if state == 'same':
        return legacy, 'supabase'
    if state == 'disabled':
        return legacy, 'DATABASE_URL'
    _say("Mindus Forge reste sur la base d'origine (DATABASE_URL) : état de la migration = %s." % state, log)
    return legacy, 'DATABASE_URL (migration : %s)' % state


# =====================================================================================================
# RLS : à rappeler à chaque démarrage (l'application crée parfois de nouvelles tables)
# =====================================================================================================
def harden_rls(database_url, log=None):
    """Active RLS sur les tables Supabase qui ne l'ont pas encore (ferme l'API REST publique de Supabase)."""
    p = parse_db_url(database_url)
    if not p or not is_supabase_host(p['host']):
        return 0
    conn = connect(p, 'mindus-forge-rls')
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute('SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user')
        row = cur.fetchone()
        if not row or not row[0]:
            return 0
        cur.execute(
            """
            SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity
              AND NOT EXISTS (SELECT 1 FROM pg_depend d
                              WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
            """
        )
        todo = [r[0] for r in cur.fetchall()]
        for name in todo:
            cur.execute('ALTER TABLE public.%s ENABLE ROW LEVEL SECURITY' % qi(name))
        if todo:
            _say('RLS activée sur %d table(s) : %s' % (len(todo), ', '.join(todo[:8])), log)
        return len(todo)
    finally:
        conn.close()


def main():
    try:
        info = ensure_migrated()
        _say('Résultat : %s' % info.get('state'))
    except Exception:  # noqa: BLE001
        print(traceback.format_exc(), flush=True)
    return 0            # ne bloque JAMAIS le démarrage du serveur


if __name__ == '__main__':
    sys.exit(main())
