"""Type de colonne SQLAlchemy : chiffré en base, en clair dans le code (voir token_crypto.py)."""
from sqlalchemy.types import Text, TypeDecorator

from token_crypto import seal, unseal


class EncryptedText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return seal(value)

    def process_result_value(self, value, dialect):
        return unseal(value)
