"""
token_crypto.py — Chiffrement au repos de tous les jetons des utilisateurs.

- Algorithme : Fernet (AES + HMAC), bibliothèque `cryptography`.
- Clé : TOKEN_ENCRYPTION_KEY (recommandé), sinon dérivée de SECRET_KEY.
  Au déchiffrement, les deux sont essayées : ajouter TOKEN_ENCRYPTION_KEY plus tard ne déconnecte personne.
- Une valeur chiffrée commence par « enc:v1: ». Une valeur sans ce préfixe est une ancienne valeur en clair :
  elle est lue telle quelle, puis chiffrée au démarrage par encrypt_existing_tokens().
- Sans TOKEN_ENCRYPTION_KEY ni SECRET_KEY définie dans l'environnement, rien n'est chiffré (une clé provisoire
  rendrait les jetons illisibles au redémarrage) et un avertissement est écrit dans les journaux.

Aucun jeton, chiffré ou non, n'est jamais écrit dans les journaux.
"""
import base64
import hashlib
import logging
import os

logger = logging.getLogger(__name__)

PREFIX = 'enc:v1:'
_DOMAIN = '|token-at-rest-v1'
_INSECURE_DEFAULT = 'dev-key-change-in-production'

# (table, colonne) — tous les jetons stockés par l'ORM
TOKEN_COLUMNS = (
    ('users', 'access_token'),
    ('users', 'refresh_token'),
    ('user_personal_tokens', 'token'),
    ('user_plugin_connections', 'access_token'),
    ('user_plugin_connections', 'refresh_token'),
    ('user_plugin_connections', 'api_key'),
    ('tranzak_payments', 'client_secret'),
)


def _env(name):
    return os.environ.get(name, '').strip()


def _derive(value, domain):
    return base64.urlsafe_b64encode(hashlib.sha256(f'{value}{domain}'.encode()).digest())


def master_secrets():
    """Secrets fournis par l'environnement, le préféré en premier."""
    found = [_env('TOKEN_ENCRYPTION_KEY')]
    if _env('SECRET_KEY') != _INSECURE_DEFAULT:
        found.append(_env('SECRET_KEY'))
    return [s for s in found if s]


def is_configured():
    return bool(master_secrets())


def _fernet():
    from cryptography.fernet import Fernet, MultiFernet
    secrets = master_secrets()
    if not secrets:
        return None
    return MultiFernet([Fernet(_derive(s, _DOMAIN)) for s in secrets])


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def seal(value):
    """Chiffre une valeur. Vide, None ou déjà chiffrée : inchangée."""
    if not value or is_encrypted(value):
        return value
    f = _fernet()
    if f is None:
        logger.warning('token_crypto: aucune clé stable (TOKEN_ENCRYPTION_KEY / SECRET_KEY) : jeton NON chiffré')
        return value
    return PREFIX + f.encrypt(str(value).encode()).decode()


def unseal(value):
    """Déchiffre. Ancienne valeur en clair : inchangée. Illisible (clé changée) : '' -> reconnexion nécessaire."""
    if not is_encrypted(value):
        return value
    f = _fernet()
    if f is not None:
        try:
            return f.decrypt(value[len(PREFIX):].encode()).decode()
        except Exception:
            pass
    logger.warning('token_crypto: jeton illisible (clé de chiffrement modifiée ?) — reconnexion nécessaire')
    return ''


def encrypt_existing(execute, columns=TOKEN_COLUMNS):
    """
    Chiffre les jetons encore en clair. `execute(sql, params)` exécute une requête et renvoie les lignes.
    Idempotent. La mise à jour n'a lieu que si la valeur n'a pas changé entre la lecture et l'écriture.
    """
    done = {}
    if not is_configured():
        logger.warning('token_crypto: chiffrement des jetons existants IGNORÉ — définis TOKEN_ENCRYPTION_KEY')
        return done
    for table, column in columns:            # noms fixes ci-dessus, jamais issus d'une saisie
        rows = execute(
            f"SELECT id, {column} FROM {table} "
            f"WHERE {column} IS NOT NULL AND {column} <> '' AND {column} NOT LIKE :enc", {'enc': PREFIX + '%'})
        for row_id, value in rows:
            execute(f'UPDATE {table} SET {column} = :new WHERE id = :id AND {column} = :old',
                    {'new': seal(value), 'id': row_id, 'old': value})
        if rows:
            done[f'{table}.{column}'] = len(rows)
    return done


def encrypt_existing_tokens(db):
    """Appelée au démarrage. Une transaction par colonne ; une table absente n'empêche pas les autres."""
    from sqlalchemy import inspect, text
    total = {}
    tables = set(inspect(db.engine).get_table_names())
    for table, column in TOKEN_COLUMNS:
        if table not in tables:
            continue
        try:
            with db.engine.begin() as conn:
                def execute(sql, params, _conn=conn):
                    result = _conn.execute(text(sql), params)
                    return result.fetchall() if result.returns_rows else []
                total.update(encrypt_existing(execute, ((table, column),)))
        except Exception as error:
            logger.error('token_crypto: chiffrement de %s.%s impossible (%s)', table, column, type(error).__name__)
    return total


class SealedSessionSerializer:
    """
    Le cookie de session Flask est signé mais LISIBLE. Cette enveloppe chiffre le jeton Git qu'il contient.
    Le code continue de lire session['access_token'] en clair côté serveur.
    """
    KEYS = ('access_token',)

    def __init__(self, inner):
        self.inner = inner

    def dumps(self, value, **kwargs):
        data = dict(value)
        for key in self.KEYS:
            if data.get(key):
                data[key] = seal(data[key])
        return self.inner.dumps(data, **kwargs)

    def loads(self, value, **kwargs):
        data = self.inner.loads(value, **kwargs)
        for key in self.KEYS:
            if data.get(key):
                data[key] = unseal(data[key])
        return data


def protect_session_cookie(app):
    interface = app.session_interface
    if not isinstance(interface.serializer, SealedSessionSerializer):
        interface.serializer = SealedSessionSerializer(interface.serializer)
