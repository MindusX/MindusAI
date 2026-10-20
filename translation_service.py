# translation_service.py
"""
Service de traduction avec cache PostgreSQL.
Gère l'appel à l'API DeepL et le stockage des traductions.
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
    # Les autres langues (es, fr, de, it, nl, pl, ru, uk, tr, ja, ko, id, ar, sv, ro, cs, el)
    # utilisent leurs codes ISO standard à 2 lettres, acceptés par DeepL.
}

def get_text_hash(text: str) -> str:
    """Génère un hash SHA256 pour un texte donné."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()

def translate_text(text: str, target_lang: str) -> str:
    """
    Traduit un texte en utilisant le cache PostgreSQL ou l'API DeepL.
    """
    if not text or not text.strip():
        return text

    # Normalisation de la langue cible
    target_lang = target_lang.lower().strip()
    
    # Si on demande l'anglais, on ne traduit pas (c'est la langue source de base)
    if target_lang == 'en':
        return text

    # Détection automatique de la langue (si le texte est déjà dans la langue cible, on ne fait rien)
    if HAS_LANGDETECT:
        try:
            # On vérifie si le texte est déjà dans la langue cible
            detected = detect(text)
            if detected == target_lang:
                return text
            # Si le texte est en anglais, on le traduit
        except LangDetectException:
            pass # Si on ne peut pas détecter (ex: "OK", "1, 2, 3"), on continue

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
        # On continue vers l'API en cas d'erreur DB

    # 2. Appel à l'API DeepL
    if not DEEPL_API_KEY:
        logger.error("❌ DEEPL_API_KEY non configurée dans les variables d'environnement")
        return text

    deepl_target = DEEPL_LANG_MAP.get(target_lang, target_lang.upper())
    
    # DeepL a une limite de 128 Ko par requête, on coupe si c'est trop long (sécurité)
    text_to_translate = text
    if len(text_to_translate) > 10000:
        logger.warning(f"⚠️ Texte trop long ({len(text_to_translate)} chars), tronqué à 10000 chars pour DeepL")
        text_to_translate = text_to_translate[:10000]

    try:
        start_time = time.time()
        response = requests.post(
            'https://api-free.deepl.com/v2/translate', # Utilise api.deepl.com si compte Pro
            headers={'Authorization': f'DeepL-Auth-Key {DEEPL_API_KEY}'},
            data={
                'text': text_to_translate,
                'target_lang': deepl_target
            },
            timeout=8 # Timeout court pour ne pas bloquer la requête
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
                # On a la traduction, on la retourne quand même
            
            return translated_text
        else:
            logger.error(f"❌ Erreur API DeepL {response.status_code}: {response.text}")
            return text

    except requests.exceptions.Timeout:
        logger.error("❌ Timeout de l'API DeepL")
        return text
    except Exception as e:
        logger.error(f"❌ Exception DeepL: {e}")
        return text # Retourne l'original en cas de crash

def translate_html(html_content: str, target_lang: str) -> str:
    """
    (Optionnel - pour plus tard) 
    Traduit le contenu d'une page HTML en utilisant BeautifulSoup.
    Nécessite : pip install beautifulsoup4
    """
    # Cette fonction sera utile quand tu voudras traduire tout le HTML d'un coup
    # sans passer par Jinja.
    pass
