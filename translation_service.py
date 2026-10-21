# translation_service.py
"""
Service de traduction avec cache PostgreSQL.
Gère l'appel à l'API DeepL et le stockage des traductions.
VERSION OPTIMISÉE : Support du chargement en masse pour éviter les requêtes SQL redondantes.
"""

import os
import hashlib
import requests
import logging
import time
from models_core import db
from models_translation import TranslationCache

# Optionnel : pip install langdetect
try:
    from langdetect import detect, LangDetectException
    HAS_LANGDETECT = True
except ImportError:
    HAS_LANGDETECT = False

logger = logging.getLogger(__name__)

# Clé API récupérée depuis les variables d'environnement de Render
DEEPL_API_KEY = os.environ.get('DEEPL_API_KEY')

# Mapping des codes langues du frontend vers les codes spécifiques DeepL
DEEPL_LANG_MAP = {
    'en': 'EN-US',
    'pt': 'PT-PT',
    'zh': 'ZH',
}

def get_text_hash(text: str) -> str:
    """Génère un hash SHA256 pour un texte donné."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()

def get_full_translation_dict(target_lang: str) -> dict:
    """
    🚀 OPTIMISATION MAJEURE : Charge TOUTES les traductions d'une langue en UNE SEULE requête SQL.
    Retourne un dictionnaire {source_text_hash: translated_text}.
    """
    if target_lang == 'en':
        return {}
    
    try:
        # 1 SEULE requête pour récupérer toutes les traductions de cette langue
        translations = TranslationCache.query.filter_by(target_lang=target_lang).all()
        
        # Construction du dictionnaire en RAM
        translation_dict = {t.source_text_hash: t.translated_text for t in translations}
        
        logger.info(f"✅ [PERF] {len(translation_dict)} traductions chargées en RAM pour '{target_lang}'")
        return translation_dict
        
    except Exception as e:
        logger.error(f"❌ Erreur chargement dictionnaire: {e}")
        return {}

def translate_text(text: str, target_lang: str) -> str:
    """
    Traduit un texte en utilisant le cache PostgreSQL ou l'API DeepL.
    Note : Cette fonction est principalement utilisée comme fallback pour les textes
    non présents dans le dictionnaire en RAM.
    """
    if not text or not text.strip():
        return text

    target_lang = target_lang.lower().strip()
    if target_lang == 'en':
        return text

    # Détection automatique de la langue
    if HAS_LANGDETECT:
        try:
            detected = detect(text)
            if detected == target_lang:
                return text
        except LangDetectException:
            pass

    source_hash = get_text_hash(text)

    # 1. Recherche dans le cache PostgreSQL
    try:
        cached = TranslationCache.query.filter_by(
            source_text_hash=source_hash,
            target_lang=target_lang
        ).first()

        if cached:
            logger.debug(f"🎯 [CACHE HIT] Langue: {target_lang} - Texte: {text[:30]}...")
            return cached.translated_text
    except Exception as e:
        logger.error(f"❌ Erreur lecture cache DB: {e}")

    # 2. Appel à l'API DeepL
    if not DEEPL_API_KEY:
        logger.error("❌ DEEPL_API_KEY non configurée dans les variables d'environnement")
        return text

    deepl_target = DEEPL_LANG_MAP.get(target_lang, target_lang.upper())
    
    text_to_translate = text
    if len(text_to_translate) > 10000:
        logger.warning(f"⚠️ Texte trop long ({len(text_to_translate)} chars), tronqué à 10000 chars pour DeepL")
        text_to_translate = text_to_translate[:10000]

    try:
        start_time = time.time()
        response = requests.post(
            'https://api-free.deepl.com/v2/translate',
            headers={'Authorization': f'DeepL-Auth-Key {DEEPL_API_KEY}'},
            data={
                'text': text_to_translate,
                'target_lang': deepl_target
            },
            timeout=8
        )
        
        duration = int((time.time() - start_time) * 1000)
        
        if response.status_code == 200:
            translated_text = response.json()['translations'][0]['text']
            
            # 3. Sauvegarde dans le cache
            try:
                new_cache = TranslationCache(
                    source_text_hash=source_hash,
                    source_text=text_to_translate,
                    target_lang=target_lang,
                    translated_text=translated_text
                )
                db.session.add(new_cache)
                db.session.commit()
                logger.info(f"✅ [DEEPL] Traduit ({target_lang}) en {duration}ms: {text[:30]}...")
            except Exception as db_err:
                db.session.rollback()
                logger.error(f"⚠️ Erreur sauvegarde cache DB: {db_err}")
            
            return translated_text
        else:
            logger.error(f"❌ Erreur API DeepL {response.status_code}: {response.text}")
            return text

    except requests.exceptions.Timeout:
        logger.error("❌ Timeout de l'API DeepL")
        return text
    except Exception as e:
        logger.error(f"❌ Exception DeepL: {e}")
        return text
