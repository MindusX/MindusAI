"""
Tests de LOGIQUE de la migration Neon -> Supabase (neon_to_supabase.py).

Lancer :  python -m unittest tests.test_neon_to_supabase -v      (depuis la racine du projet)

Ces tests utilisent de FAUSSES connexions (aucun PostgreSQL, aucun réseau, ni psycopg2, ni SQLAlchemy requis).
Ils vérifient : lecture des URL (mot de passe avec « / »), choix de la base, migration unique, repli sur Neon,
verrous anti-répétition, génération du SQL. Ils NE remplacent PAS un essai réel : utiliser d'abord
NEON_TO_SUPABASE_DRY_RUN=1 sur Render (voir LISEZMOI-MIGRATION-SUPABASE.md).
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import neon_to_supabase as n2s  # noqa: E402

NEON = ('postgresql://neondb_owner:npg_secret@ep-x-pooler.c-9.us-east-2.aws.neon.tech/neondb'
        '?sslmode=require&channel_binding=require')
SUPA_ENC = 'postgresql://postgres.abcd:Pass%2F%2Fword@aws-1-us-east-2.pooler.supabase.com:5432/postgres'
SUPA_RAW = 'postgresql://postgres.abcd:Pass//word@aws-1-us-east-2.pooler.supabase.com:5432/postgres'


# ------------------------------------------------------------------ fausses connexions
class FakeCursor:
    def __init__(self, conn):
        self.conn, self._row = conn, None

    def execute(self, sql, params=None):
        s = ' '.join(str(sql).split())
        self.conn.log.append(s)
        self._row = None
        if 'to_regclass' in s:
            self._row = ('public.x',) if self.conn.has_table else (None,)
        elif s.startswith('SELECT value FROM'):
            self._row = (json.dumps({'status': 'done'}),) if self.conn.marker_done else None
        elif 'pg_try_advisory_lock' in s:
            self._row = (self.conn.lock_ok,)

    def fetchone(self):
        return self._row


class FakeConn:
    def __init__(self, marker_done=False, has_table=None, lock_ok=True):
        self.marker_done = marker_done
        self.has_table = marker_done if has_table is None else has_table
        self.lock_ok = lock_ok
        self.autocommit = False
        self.log = []
        self.closed = False
        self.rolled_back = False

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True

    def rollback(self):
        self.rolled_back = True


class Env:
    """Isole l'environnement et le drapeau de tentative pour chaque test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            mock.patch.object(n2s, '_FLAG_PATH', os.path.join(self.tmp, 'flag')),
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(n2s.time, 'sleep', lambda *_: None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def env(self, **kw):
        os.environ.update(kw)


# ------------------------------------------------------------------ URL
class TestUrl(unittest.TestCase):
    def test_encoded_password(self):
        p = n2s.parse_db_url(SUPA_ENC)
        self.assertEqual(p['password'], 'Pass//word')
        self.assertEqual(p['user'], 'postgres.abcd')
        self.assertEqual((p['host'], p['port'], p['dbname']), ('aws-1-us-east-2.pooler.supabase.com', 5432, 'postgres'))

    def test_raw_password_with_slashes_is_tolerated(self):
        self.assertEqual(n2s.parse_db_url(SUPA_RAW)['password'], 'Pass//word')

    def test_build_url_encodes_password(self):
        out = n2s.build_url(n2s.parse_db_url(SUPA_RAW))
        self.assertIn('Pass%2F%2Fword@', out)
        self.assertEqual(n2s.parse_db_url(out)['password'], 'Pass//word')

    def test_quotes_and_postgres_scheme(self):
        p = n2s.parse_db_url('"postgres://u:p@h.example.com/db?sslmode=required"')
        self.assertEqual((p['user'], p['host'], p['dbname']), ('u', 'h.example.com', 'db'))

    def test_unreadable(self):
        self.assertIsNone(n2s.parse_db_url('mysql://u:p@h/db'))
        self.assertIsNone(n2s.parse_db_url(''))
        self.assertIsNone(n2s.parse_db_url('pas une url'))

    def test_normalize_supabase_removes_prisma_options_and_forces_session_port(self):
        p = n2s.parse_db_url('postgresql://u:p@x.pooler.supabase.com:6543/postgres?pgbouncer=true&schema=public')
        q, notes = n2s.normalize_supabase(p)
        self.assertEqual(q['port'], 5432)
        self.assertNotIn('pgbouncer', q['query'])
        self.assertEqual(q['query']['sslmode'], 'require')
        self.assertEqual(len(notes), 3)
        self.assertNotIn('pgbouncer', n2s.build_url(q))

    def test_neon_sslmode_required_fixed(self):
        p = n2s.normalize_neon(n2s.parse_db_url('postgresql://u:p@h/db?sslmode=required'))
        self.assertEqual(p['query']['sslmode'], 'require')

    def test_describe_url_never_shows_password(self):
        for url in (SUPA_ENC, NEON):
            d = n2s.describe_url(url)
            self.assertNotIn('Pass', d)
            self.assertNotIn('npg_secret', d)

    def test_redact(self):
        p = n2s.parse_db_url(SUPA_ENC)
        self.assertNotIn('Pass//word', n2s._redact('erreur Pass//word et Pass%2F%2Fword', p))


# ------------------------------------------------------------------ SQL
class TestDdl(unittest.TestCase):
    def col(self, **kw):
        base = {'name': 'c', 'type': 'integer', 'notnull': False, 'default': None, 'identity': '', 'generated': ''}
        base.update(kw)
        return base

    def test_serial(self):
        c = self.col(name='id', notnull=True, default="nextval('users_id_seq'::regclass)")
        self.assertEqual(n2s.column_ddl(c), '"id" serial')
        c = self.col(name='id', type='bigint', notnull=True, default="nextval('t_id_seq'::regclass)")
        self.assertEqual(n2s.column_ddl(c), '"id" bigserial')

    def test_identity(self):
        self.assertEqual(n2s.column_ddl(self.col(name='id', identity='d')), '"id" integer GENERATED BY DEFAULT AS IDENTITY')
        self.assertEqual(n2s.column_ddl(self.col(name='id', identity='a')), '"id" integer GENERATED ALWAYS AS IDENTITY')

    def test_plain_default_notnull(self):
        c = self.col(name='created_at', type='timestamp without time zone', notnull=True, default='now()')
        self.assertEqual(n2s.column_ddl(c), '"created_at" timestamp without time zone DEFAULT now() NOT NULL')
        c = self.col(name='name', type='character varying(80)', default="'x'::character varying")
        self.assertEqual(n2s.column_ddl(c), '"name" character varying(80) DEFAULT \'x\'::character varying')

    def test_generated_column(self):
        c = self.col(name='total', generated='s', default='(a + b)')
        self.assertEqual(n2s.column_ddl(c), '"total" integer GENERATED ALWAYS AS ((a + b)) STORED')

    def test_quoting(self):
        self.assertEqual(n2s.qi('a"b'), '"a""b"')
        self.assertEqual(n2s.ql("l'été"), "'l''été'")

    def test_index_if_not_exists(self):
        self.assertEqual(n2s._if_not_exists('CREATE INDEX i ON public.t USING btree (a)'),
                         'CREATE INDEX IF NOT EXISTS i ON public.t USING btree (a)')
        self.assertEqual(n2s._if_not_exists('CREATE UNIQUE INDEX i ON public.t USING btree (a)'),
                         'CREATE UNIQUE INDEX IF NOT EXISTS i ON public.t USING btree (a)')

    def test_plan_order_and_content(self):
        inv = {
            'enums': [{'name': 'st', 'labels': ['a', "b'c"]}],
            'tables': [
                {'name': 'users', 'columns': [
                    self.col(name='id', notnull=True, default="nextval('users_id_seq'::regclass)"),
                    self.col(name='email', type='character varying(255)', notnull=True)],
                 'constraints': [{'name': 'users_pkey', 'type': 'p', 'def': 'PRIMARY KEY (id)'},
                                 {'name': 'users_email_key', 'type': 'u', 'def': 'UNIQUE (email)'}],
                 'indexes': ['CREATE INDEX idx_users_email ON public.users USING btree (email)']},
                {'name': 'orders', 'columns': [
                    self.col(name='id', notnull=True, default="nextval('orders_id_seq'::regclass)"),
                    self.col(name='user_id', notnull=False, default="nextval('x_seq'::regclass)")],
                 'constraints': [{'name': 'orders_user_fk', 'type': 'f',
                                  'def': 'FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE'}],
                 'indexes': []},
            ],
        }
        plan = n2s.plan_ddl(inv)
        self.assertEqual(plan['enums'], ["CREATE TYPE public.\"st\" AS ENUM ('a', 'b''c')"])
        self.assertEqual(len(plan['tables']), 2)
        self.assertIn('"id" serial', plan['tables'][0])
        self.assertEqual(len(plan['constraints']), 2)
        self.assertEqual(len(plan['foreign_keys']), 1)       # les clés étrangères viennent APRÈS les données
        self.assertTrue(plan['foreign_keys'][0].startswith('ALTER TABLE ONLY public."orders" ADD CONSTRAINT "orders_user_fk"'))
        self.assertIn('IF NOT EXISTS', plan['indexes'][0])
        self.assertEqual(plan['fixups'], ['ALTER TABLE public."orders" ALTER COLUMN "user_id" DROP NOT NULL'])


# ------------------------------------------------------------------ décisions
class TestEnsureMigrated(Env, unittest.TestCase):
    def run_ensure(self, tgt, copy=None, neon_ok=True):
        copy = copy or mock.Mock(return_value={'dry_run': False, 'tables': 3, 'rows': 10, 'seconds': 1.0})
        with mock.patch.object(n2s, 'connect', return_value=tgt), \
                mock.patch.object(n2s, '_run_copy', copy), \
                mock.patch.object(n2s, '_mark_neon_retired') as retire:
            res = n2s.ensure_migrated(log=lambda m: None)
        return res, copy, retire

    def test_without_supabase_variable_nothing_changes(self):
        self.env(DATABASE_URL=NEON)
        self.assertEqual(n2s.ensure_migrated()['state'], 'disabled')
        url, prov = n2s.resolve_database_url(log=lambda m: None)
        self.assertEqual((url, prov), (NEON, 'DATABASE_URL'))

    def test_first_start_runs_the_copy_once(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        tgt = FakeConn(marker_done=False)
        res, copy, retire = self.run_ensure(tgt)
        self.assertEqual(res['state'], 'done')
        copy.assert_called_once()
        retire.assert_called_once()
        self.assertTrue(tgt.closed)
        self.assertTrue(any('pg_try_advisory_lock' in q for q in tgt.log))
        self.assertTrue(any('pg_advisory_unlock' in q for q in tgt.log))

    def test_restart_after_migration_copies_nothing(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        res, copy, retire = self.run_ensure(FakeConn(marker_done=True))
        self.assertEqual(res['state'], 'done')
        copy.assert_not_called()
        retire.assert_not_called()

    def test_resolve_returns_supabase_after_success(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_RAW)
        with mock.patch.object(n2s, 'connect', return_value=FakeConn(marker_done=True)):
            url, prov = n2s.resolve_database_url(log=lambda m: None)
        self.assertEqual(prov, 'supabase')
        self.assertIn('supabase.com:5432/postgres', url)
        self.assertIn('Pass%2F%2Fword', url)            # mot de passe encodé pour SQLAlchemy
        self.assertNotIn('neon.tech', url)

    def test_failure_falls_back_to_neon_and_does_not_retry_in_same_boot(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        copy = mock.Mock(side_effect=n2s.MigrationError('Nombre de lignes différent'))
        tgt = FakeConn()
        res, copy, retire = self.run_ensure(tgt, copy)
        self.assertEqual(res['state'], 'failed')
        self.assertTrue(tgt.rolled_back)
        retire.assert_not_called()
        # deuxième worker du même démarrage : pas de nouvelle tentative
        res2, copy2, _ = self.run_ensure(FakeConn(), mock.Mock())
        self.assertEqual(res2['state'], 'failed')
        copy2.assert_not_called()
        with mock.patch.object(n2s, 'connect', return_value=FakeConn()):
            url, prov = n2s.resolve_database_url(log=lambda m: None)
        self.assertEqual(url, NEON)
        self.assertTrue(prov.startswith('DATABASE_URL'))

    def test_error_message_never_contains_password(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        seen = []
        copy = mock.Mock(side_effect=RuntimeError('boom Pass//word npg_secret'))
        with mock.patch.object(n2s, 'connect', return_value=FakeConn()), mock.patch.object(n2s, '_run_copy', copy):
            n2s.ensure_migrated(log=seen.append)
        text = ' '.join(seen)
        self.assertNotIn('Pass//word', text)
        self.assertNotIn('npg_secret', text)

    def test_cron_service_never_migrates(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC, RENDER_SERVICE_TYPE='cron')
        res, copy, _ = self.run_ensure(FakeConn(marker_done=False))
        self.assertEqual(res['state'], 'pending')
        copy.assert_not_called()

    def test_cron_follows_marker_once_done(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC, RENDER_SERVICE_TYPE='cron')
        res, copy, _ = self.run_ensure(FakeConn(marker_done=True))
        self.assertEqual(res['state'], 'done')
        copy.assert_not_called()

    def test_dry_run_stays_on_neon(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC, NEON_TO_SUPABASE_DRY_RUN='1')
        copy = mock.Mock(return_value={'dry_run': True, 'tables': 3, 'rows': 10})
        res, copy, retire = self.run_ensure(FakeConn(), copy)
        self.assertEqual(res['state'], 'dry_run')
        self.assertTrue(copy.call_args[0][3])            # dry_run=True transmis
        retire.assert_not_called()
        with mock.patch.object(n2s, 'connect', return_value=FakeConn()):
            self.assertEqual(n2s.resolve_database_url(log=lambda m: None)[0], NEON)

    def test_lock_busy_gives_failed_not_exception(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        with mock.patch.object(n2s, 'LOCK_WAIT_SECONDS', 0):
            res, copy, _ = self.run_ensure(FakeConn(lock_ok=False))
        self.assertEqual(res['state'], 'failed')
        copy.assert_not_called()

    def test_supabase_down_before_migration_uses_neon(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        with mock.patch.object(n2s, 'connect', side_effect=OSError('timeout')), \
                mock.patch.object(n2s, '_neon_retired', return_value=False):
            self.assertEqual(n2s.ensure_migrated(log=lambda m: None)['state'], 'failed')

    def test_supabase_down_after_migration_does_not_fall_back_to_stale_neon(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC)
        with mock.patch.object(n2s, 'connect', side_effect=OSError('timeout')), \
                mock.patch.object(n2s, '_neon_retired', return_value=True):
            url, prov = n2s.resolve_database_url(log=lambda m: None)
        self.assertEqual(prov, 'supabase')
        self.assertIn('supabase.com', url)

    def test_database_url_already_supabase(self):
        self.env(DATABASE_URL=SUPA_ENC, SUPABASE_DATABASE_URL=SUPA_ENC)
        self.assertEqual(n2s.ensure_migrated()['state'], 'same')
        self.assertEqual(n2s.resolve_database_url(log=lambda m: None), (SUPA_ENC, 'supabase'))

    def test_no_neon_variable_means_fresh_supabase_install(self):
        self.env(SUPABASE_DATABASE_URL=SUPA_ENC)
        res, copy, _ = self.run_ensure(FakeConn(marker_done=False))
        self.assertEqual(res['state'], 'no_source')
        copy.assert_not_called()

    def test_disabled_switch_returns_to_neon(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL=SUPA_ENC, NEON_TO_SUPABASE_DISABLED='1')
        self.assertEqual(n2s.resolve_database_url(log=lambda m: None), (NEON, 'DATABASE_URL'))

    def test_unreadable_supabase_url(self):
        self.env(DATABASE_URL=NEON, SUPABASE_DATABASE_URL='n importe quoi')
        self.assertEqual(n2s.resolve_database_url(log=lambda m: None)[0], NEON)


# ------------------------------------------------------------------ déroulé complet de la copie (sources/cibles simulées)
class ScriptedCursor:
    """Répond aux requêtes du catalogue comme le ferait PostgreSQL (jeu de données minimal : users + orders)."""

    def __init__(self, role, store):
        self.role, self.store, self._rows, self.log = role, store, [], store.setdefault(role, [])

    def execute(self, sql, params=None):
        s = ' '.join(str(sql).split())
        if params is not None:
            s_check = s.replace('%s', 'X')
            assert '%' not in s_check, 'pourcentage non échappé : ' + s
        self.log.append((s, params))
        r = []
        if self.role == 'src':
            if 'FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = \'public\' AND c.relkind = \'r\' AND NOT c.relispartition' in s:
                r = [(1, 'users'), (2, 'orders')]
            elif 'FROM pg_attribute' in s:
                r = {1: [('id', 'integer', True, "nextval('users_id_seq'::regclass)", '', ''),
                         ('email', 'character varying(255)', True, None, '', '')],
                     2: [('id', 'integer', True, "nextval('orders_id_seq'::regclass)", '', ''),
                         ('user_id', 'integer', True, None, '', ''),
                         ('data', 'bytea', False, None, '', '')]}[params[0]]
            elif 'pg_get_indexdef' in s:
                r = [('CREATE INDEX idx_orders_user ON public.orders USING btree (user_id)',)] if params[0] == 2 else []
            elif 'pg_get_constraintdef' in s:
                r = {1: [('users_pkey', 'p', 'PRIMARY KEY (id)')],
                     2: [('orders_pkey', 'p', 'PRIMARY KEY (id)'),
                         ('orders_user_id_fkey', 'f', 'FOREIGN KEY (user_id) REFERENCES users(id)')]}[params[0]]
            elif 'pg_enum' in s or 'FROM pg_extension' in s:
                r = []
            elif 'information_schema.views' in s or 'pg_trigger' in s:
                r = [(0,)]
            elif 'pg_get_serial_sequence' in s:
                r = [('public.%s_id_seq' % params[0].split('.')[1].strip('"'),)]
            elif s.startswith('SELECT last_value'):
                r = [(41, True)]
            elif s.startswith('SELECT count(*)'):
                r = [(2,)]
        else:
            if 'AND c.relkind = \'r\'' in s and 'relname FROM pg_class' in s:
                r = [('users',)] if self.store.get('existing_users') else []
            elif s.startswith('SELECT EXISTS'):
                r = [(self.store.get('users_rows', False),)]
            elif 'pg_get_serial_sequence' in s:
                r = [('public.%s_id_seq' % params[0].split('.')[1].strip('"'),)]
            elif 'rolbypassrls' in s:
                r = [(self.store.get('bypass', True),)]
            elif s.startswith('SELECT count(*)'):
                r = [(self.store.get('target_count', 2),)]
        self._rows = list(r)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def copy_expert(self, sql, f):
        self.log.append((' '.join(sql.split()), None))
        if self.role == 'src':
            f.write(b'1\tx\n')
        else:
            self.store['copied'] = self.store.get('copied', 0) + len(f.read())


class ScriptedConn:
    def __init__(self, role, store):
        self.role, self.store, self.autocommit = role, store, False
        self.committed = self.rolled_back = False

    def set_session(self, **kw):
        self.store['session'] = kw

    def cursor(self):
        return ScriptedCursor(self.role, self.store)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        pass


class TestRunCopy(unittest.TestCase):
    def go(self, dry=False, overwrite=False, **store):
        self.store = dict(store)
        src, tgt = ScriptedConn('src', self.store), ScriptedConn('tgt', self.store)
        neon = n2s.parse_db_url(NEON)
        with mock.patch.object(n2s, 'connect', return_value=src):
            try:
                res = n2s._run_copy(neon, tgt, lambda m: None, dry, overwrite)
            except Exception as e:  # noqa: BLE001
                res = e
        return res, src, tgt

    def sql(self, role):
        return [q for q, _ in self.store[role]]

    def test_full_flow_commits_with_snapshot_and_right_order(self):
        res, src, tgt = self.go()
        self.assertEqual(res['tables'], 2)
        self.assertEqual(res['rows'], 4)
        self.assertTrue(tgt.committed)
        self.assertEqual(self.store['session'], {'isolation_level': 'REPEATABLE READ', 'readonly': True, 'autocommit': False})
        t = self.sql('tgt')
        i_create = next(i for i, q in enumerate(t) if q.startswith('CREATE TABLE public."users"'))
        i_copy = next(i for i, q in enumerate(t) if q.startswith('COPY public."users"'))
        i_fk = next(i for i, q in enumerate(t) if 'FOREIGN KEY' in q)
        i_idx = next(i for i, q in enumerate(t) if q.startswith('CREATE INDEX IF NOT EXISTS'))
        i_seq = next(i for i, q in enumerate(t) if q.startswith('SELECT setval'))
        i_marker = next(i for i, q in enumerate(t) if q.startswith('INSERT INTO public._mindus_migration'))
        self.assertTrue(i_create < i_copy < i_idx < i_fk < i_seq < i_marker)
        self.assertEqual(sum(1 for q in t if q.startswith('ALTER TABLE public.') and 'ENABLE ROW LEVEL SECURITY' in q), 3)
        # le compteur de Neon (41) est reporté tel quel
        setvals = [p for q, p in self.store['tgt'] if q.startswith('SELECT setval')]
        self.assertTrue(all(p[1] == 41 and p[2] is True for p in setvals))
        self.assertGreater(self.store['copied'], 0)
        # BYTEA / binaires : la colonne figure bien dans le COPY
        self.assertTrue(any('COPY public."orders" ("id", "user_id", "data")' in q for q in t))

    def test_dry_run_rolls_back(self):
        res, src, tgt = self.go(dry=True)
        self.assertTrue(res['dry_run'])
        self.assertTrue(tgt.rolled_back)
        self.assertFalse(tgt.committed)

    def test_row_count_mismatch_aborts_before_commit(self):
        res, src, tgt = self.go(target_count=1)
        self.assertIsInstance(res, n2s.MigrationError)
        self.assertIn('Nombre de lignes différent', str(res))
        self.assertFalse(tgt.committed)

    def test_refuses_to_overwrite_non_empty_target(self):
        res, src, tgt = self.go(existing_users=True, users_rows=True)
        self.assertIsInstance(res, n2s.MigrationError)
        self.assertIn('rien n\'est écrasé', str(res))
        self.assertFalse(tgt.committed)

    def test_overwrite_flag_and_empty_existing_tables(self):
        res, src, tgt = self.go(existing_users=True, users_rows=True, overwrite=True)
        self.assertTrue(tgt.committed)
        self.assertTrue(any(q.startswith('DROP TABLE public."users" CASCADE') for q in self.sql('tgt')))
        res, src, tgt = self.go(existing_users=True, users_rows=False)
        self.assertTrue(tgt.committed)

    def test_rls_skipped_when_role_cannot_bypass(self):
        res, src, tgt = self.go(bypass=False)
        self.assertTrue(tgt.committed)
        self.assertFalse(any('ENABLE ROW LEVEL SECURITY' in q for q in self.sql('tgt')))


class TestMain(Env, unittest.TestCase):
    def test_main_never_fails_the_boot(self):
        with mock.patch.object(n2s, 'ensure_migrated', side_effect=RuntimeError('x')):
            self.assertEqual(n2s.main(), 0)


if __name__ == '__main__':
    unittest.main()
