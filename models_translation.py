# models_translation.py
"""
Modèle pour le cache de traduction.
Stocke les traductions pour éviter de rappeler l'API DeepL à chaque chargement de page.
"""

from datetime import datetime
from models_core import db
import logging

logger = logging.getLogger(__name__)

class TranslationCache(db.Model):
    """
    Table de cache pour les traductions DeepL.
    Utilise un hash SHA256 du texte source pour des recherches ultra-rapides.
    """
    __tablename__ = 'translation_cache'
    __table_args__ = (
        db.UniqueConstraint('source_text_hash', 'target_lang', name='unique_translation_hash_lang'),
        db.Index('idx_translation_lang', 'target_lang'),
        db.Index('idx_translation_created', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    
    # Hash SHA256 du texte source (64 caractères)
    source_text_hash = db.Column(db.String(64), nullable=False, index=True)
    
    # Texte original (pour debug et fallback)
    source_text = db.Column(db.Text, nullable=False)
    
    # Langue cible (ex: 'es', 'fr', 'ar')
    target_lang = db.Column(db.String(10), nullable=False)
    
    # Texte traduit
    translated_text = db.Column(db.Text, nullable=False)
    
    # Métadonnées
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id,
            'source_text': self.source_text,
            'target_lang': self.target_lang,
            'translated_text': self.translated_text,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }

    def __repr__(self):
        preview = self.source_text[:30] + '...' if len(self.source_text) > 30 else self.source_text
        return f'<TranslationCache {self.target_lang}: "{preview}">'
