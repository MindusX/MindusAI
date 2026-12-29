"""
mcp_hub_store.py — Tables du Hub MCP et accès SQL (PostgreSQL en production, SQLite pour les tests).

Mêmes conventions que migrations.py : SQL idempotent exécuté au démarrage (CREATE TABLE IF NOT EXISTS),
aucune table existante n'est modifiée ni supprimée. Les dates sont des secondes Unix (BIGINT).
"""
import json
import time

# {pk} : clé primaire auto selon la base ; {user} : référence vers users(id) (suppression en cascade sous PostgreSQL).
TABLES = {
    'mcp_categories': "id {pk}, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL",
    'mcp_plugins': """id {pk}, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'other', provider TEXT NOT NULL DEFAULT '', docs_url TEXT NOT NULL DEFAULT '',
        endpoint TEXT NOT NULL DEFAULT '', integration_type TEXT NOT NULL DEFAULT 'mcp-local',
        auth TEXT NOT NULL DEFAULT 'unknown', availability TEXT NOT NULL DEFAULT 'needs_adapter',
        verification TEXT NOT NULL DEFAULT 'listed', official INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '',
        icon_url TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, deleted INTEGER NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL, checked_at BIGINT""",
    'mcp_catalog_verifications': """id {pk}, plugin_id INTEGER NOT NULL, admin_id INTEGER, ok INTEGER NOT NULL,
        detail TEXT NOT NULL DEFAULT '', tools_count INTEGER NOT NULL DEFAULT 0, created_at BIGINT NOT NULL""",
    'mcp_servers': """id {pk}, url TEXT NOT NULL, url_hash TEXT NOT NULL UNIQUE, last_status TEXT NOT NULL DEFAULT '',
        checked_at BIGINT, created_at BIGINT NOT NULL""",
    'user_mcp_connections': """id {pk}, user_id INTEGER NOT NULL {user}, server_id INTEGER NOT NULL, plugin_id INTEGER,
        name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'pending',
        last_error TEXT NOT NULL DEFAULT '', transport TEXT NOT NULL DEFAULT 'auto', protocol_version TEXT NOT NULL DEFAULT '',
        server_info TEXT NOT NULL DEFAULT '{{}}', resources TEXT NOT NULL DEFAULT '[]', prompts TEXT NOT NULL DEFAULT '[]',
        created_at BIGINT NOT NULL, checked_at BIGINT""",
    'mcp_credentials': """id {pk}, connection_id INTEGER NOT NULL UNIQUE, user_id INTEGER NOT NULL {user},
        secret_enc TEXT NOT NULL, updated_at BIGINT NOT NULL""",
    'mcp_tools': """id {pk}, connection_id INTEGER NOT NULL, user_id INTEGER NOT NULL {user}, name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '', input_schema TEXT NOT NULL DEFAULT '{{}}',
        read_only INTEGER NOT NULL DEFAULT 0, suspicious INTEGER NOT NULL DEFAULT 0, fingerprint TEXT NOT NULL DEFAULT ''""",
    'mcp_permissions': """id {pk}, user_id INTEGER NOT NULL {user}, connection_id INTEGER NOT NULL, tool_name TEXT NOT NULL,
        mode TEXT NOT NULL, fingerprint TEXT NOT NULL DEFAULT ''""",
    'mcp_execution_logs': """id {pk}, user_id INTEGER NOT NULL {user}, connection_id INTEGER, tool_name TEXT NOT NULL,
        source TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', duration_ms INTEGER NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL""",
    'mcp_confirmations': """id TEXT PRIMARY KEY, user_id INTEGER NOT NULL {user}, connection_id INTEGER NOT NULL,
        tool_name TEXT NOT NULL, args_enc TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
        created_at BIGINT NOT NULL, expires_at BIGINT NOT NULL""",
    'mcp_audit_logs': """id {pk}, admin_id INTEGER, action TEXT NOT NULL, target TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '', created_at BIGINT NOT NULL""",
    # Connexion à des serveurs externes (OAuth) : « state » lié à l'utilisateur, à usage unique.
    'mcp_oauth_states': """state TEXT PRIMARY KEY, user_id INTEGER NOT NULL {user}, connection_id INTEGER NOT NULL,
        data_enc TEXT NOT NULL, expires_at BIGINT NOT NULL""",
    # Accès des IA externes à Mindus Forge (notre serveur d'autorisation). Codes et jetons : empreintes seulement.
    'mcp_oauth_clients': """client_id TEXT PRIMARY KEY, name TEXT NOT NULL, redirect_uris TEXT NOT NULL,
        created_at BIGINT NOT NULL""",
    'mcp_oauth_codes': """code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, user_id INTEGER NOT NULL {user},
        redirect_uri TEXT NOT NULL, scopes TEXT NOT NULL, challenge TEXT NOT NULL, resource TEXT NOT NULL DEFAULT '',
        expires_at BIGINT NOT NULL, used INTEGER NOT NULL DEFAULT 0, grant_id TEXT NOT NULL""",
    'mcp_oauth_tokens': """id {pk}, grant_id TEXT NOT NULL, client_id TEXT NOT NULL, user_id INTEGER NOT NULL {user},
        kind TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, scopes TEXT NOT NULL, expires_at BIGINT NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0, created_at BIGINT NOT NULL, last_used_at BIGINT""",
}
INDEXES = (
    ('mcp_plugins', 'category'), ('mcp_plugins', 'enabled, deleted'), ('user_mcp_connections', 'user_id'),
    ('mcp_tools', 'connection_id'), ('mcp_permissions', 'user_id, connection_id'),
    ('mcp_execution_logs', 'user_id, created_at'), ('mcp_oauth_tokens', 'user_id'), ('mcp_oauth_tokens', 'grant_id'),
)


def now():
    return int(time.time())


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def loads(text, default):
    try:
        value = json.loads(text or '')
    except (ValueError, TypeError):
        return default
    return value if isinstance(value, type(default)) else default


class SQLAlchemyRunner:
    """Exécute le SQL sur la base de l'application, hors de la session ORM (ne valide jamais le travail d'autrui)."""

    def __init__(self, app, db):
        self.app, self.db = app, db
        with app.app_context():
            self.dialect = db.engine.dialect.name

    def run(self, sql, params=None):
        from sqlalchemy import text
        with self.app.app_context():
            with self.db.engine.begin() as conn:
                result = conn.execute(text(sql), params or {})
                rows = [dict(r) for r in result.mappings().all()] if result.returns_rows else []
                return rows, result.rowcount


class Store:
    def __init__(self, runner):
        self.runner = runner

    def migrate(self):
        sqlite = self.runner.dialect == 'sqlite'
        pk = 'INTEGER PRIMARY KEY AUTOINCREMENT' if sqlite else 'SERIAL PRIMARY KEY'
        user = '' if sqlite else 'REFERENCES users(id) ON DELETE CASCADE'
        for table, columns in TABLES.items():
            self.runner.run(f'CREATE TABLE IF NOT EXISTS {table} ({columns.format(pk=pk, user=user)})')
        for n, (table, cols) in enumerate(INDEXES):
            self.runner.run(f'CREATE INDEX IF NOT EXISTS idx_mcp_{n}_{table} ON {table} ({cols})')

    def all(self, sql, **params):
        return self.runner.run(sql, params)[0]

    def one(self, sql, **params):
        rows = self.runner.run(sql, params)[0]
        return rows[0] if rows else None

    def execute(self, sql, **params):
        """Retourne le nombre de lignes modifiées."""
        return self.runner.run(sql, params)[1]

    def insert(self, table, returning='id', **values):
        cols = ', '.join(values)
        marks = ', '.join(f':{c}' for c in values)
        tail = f' RETURNING {returning}' if returning else ''
        rows = self.runner.run(f'INSERT INTO {table} ({cols}) VALUES ({marks}){tail}', values)[0]
        return rows[0][returning] if returning else None

    def update(self, table, where, **values):
        sets = ', '.join(f'{c} = :{c}' for c in values)
        cond = ' AND '.join(f'{c} = :w_{c}' for c in where)
        params = dict(values, **{f'w_{c}': v for c, v in where.items()})
        return self.runner.run(f'UPDATE {table} SET {sets} WHERE {cond}', params)[1]
