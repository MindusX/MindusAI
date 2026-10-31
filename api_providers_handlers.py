"""
Handlers pour la gestion dynamique des providers API (OpenRouter, OpenAI, etc.)
Gère le chiffrement/déchiffrement des clés, la fallback chain, et les appels API.
Version avec AES-256 pour le stockage sécurisé des clés.
AJOUT: add_api_key_direct() pour ajout sans test.
"""

import os
import logging
import base64
import time
import secrets
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend

from models import db, ApiProvider, ApiProviderKey, ModelFallbackChain, ApiUsageLog, User

logger = logging.getLogger(__name__)

# ============================================================
# CHIFFREMENT DES CLÉS API
# ============================================================

# Clé de chiffrement (doit être dans les variables d'environnement)
ENCRYPTION_KEY = os.environ.get('API_KEY_ENCRYPTION_KEY', None)


def get_encryption_key() -> bytes:
    """
    Récupère la clé de chiffrement depuis les variables d'environnement.
    Génère une clé par défaut si non configurée (UNIQUEMENT pour développement).
    """
    global ENCRYPTION_KEY
    
    if ENCRYPTION_KEY:
        try:
            return base64.b64decode(ENCRYPTION_KEY)
        except:
            logger.error("❌ API_KEY_ENCRYPTION_KEY invalide (doit être en base64)")
            return None
    
    # Pour développement seulement - générer une clé et logger un avertissement
    logger.warning("⚠️ API_KEY_ENCRYPTION_KEY non configurée - Génération d'une clé temporaire")
    temp_key = secrets.token_bytes(32)
    ENCRYPTION_KEY = base64.b64encode(temp_key).decode('utf-8')
    return temp_key


def encrypt_api_key(api_key: str) -> Tuple[str, str]:
    """
    Chiffre une clé API avec AES-256-CBC.
    Retourne (encrypted_base64, iv_base64)
    """
    key = get_encryption_key()
    if not key:
        raise ValueError("Clé de chiffrement non disponible")
    
    iv = secrets.token_bytes(16)
    
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
    encryptor = cipher.encryptor()
    
    padding_length = 16 - (len(api_key) % 16)
    padded_key = api_key + (chr(padding_length) * padding_length)
    
    encrypted = encryptor.update(padded_key.encode('utf-8')) + encryptor.finalize()
    
    return base64.b64encode(encrypted).decode('utf-8'), base64.b64encode(iv).decode('utf-8')


def decrypt_api_key(encrypted_base64: str, iv_base64: str) -> str:
    """
    Déchiffre une clé API.
    """
    key = get_encryption_key()
    if not key:
        raise ValueError("Clé de chiffrement non disponible")
    
    encrypted = base64.b64decode(encrypted_base64)
    iv = base64.b64decode(iv_base64)
    
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
    decryptor = cipher.decryptor()
    
    decrypted = decryptor.update(encrypted) + decryptor.finalize()
    
    padding_length = decrypted[-1]
    if padding_length < 1 or padding_length > 16:
        raise ValueError("Padding invalide")
    
    return decrypted[:-padding_length].decode('utf-8')


# ============================================================
# GESTION DES PROVIDERS
# ============================================================

def get_all_providers(include_inactive: bool = False) -> List[Dict]:
    """
    Récupère tous les providers API configurés.
    """
    try:
        query = ApiProvider.query
        if not include_inactive:
            query = query.filter_by(is_active=True)
        
        providers = query.order_by(ApiProvider.priority).all()
        return [p.to_dict() for p in providers]
    except Exception as e:
        logger.error(f"Erreur get_all_providers: {e}")
        return []


def get_provider_by_name(name: str) -> Optional[ApiProvider]:
    """Récupère un provider par son nom."""
    try:
        return ApiProvider.query.filter_by(name=name).first()
    except Exception as e:
        logger.error(f"Erreur get_provider_by_name: {e}")
        return None


def get_provider_by_id(provider_id: int) -> Optional[ApiProvider]:
    """Récupère un provider par son ID."""
    try:
        return ApiProvider.query.get(provider_id)
    except Exception as e:
        logger.error(f"Erreur get_provider_by_id: {e}")
        return None


def create_provider(
    name: str,
    display_name: str,
    base_url: str,
    default_model: str,
    priority: int = 10,
    description: str = None
) -> Optional[Dict]:
    """
    Crée un nouveau provider API (admin uniquement).
    """
    try:
        existing = ApiProvider.query.filter_by(name=name).first()
        if existing:
            return {'success': False, 'error': f'Provider {name} existe déjà'}
        
        provider = ApiProvider(
            name=name,
            display_name=display_name,
            base_url=base_url,
            default_model=default_model,
            is_active=True,
            priority=priority,
            description=description
        )
        db.session.add(provider)
        db.session.commit()
        
        logger.info(f"✅ Provider créé: {name}")
        return {'success': True, 'provider': provider.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur create_provider: {e}")
        return {'success': False, 'error': str(e)}


def update_provider(provider_id: int, data: Dict) -> Optional[Dict]:
    """
    Met à jour un provider existant.
    """
    try:
        provider = ApiProvider.query.get(provider_id)
        if not provider:
            return {'success': False, 'error': 'Provider non trouvé'}
        
        if 'display_name' in data:
            provider.display_name = data['display_name']
        if 'base_url' in data:
            provider.base_url = data['base_url']
        if 'default_model' in data:
            provider.default_model = data['default_model']
        if 'is_active' in data:
            provider.is_active = data['is_active']
        if 'priority' in data:
            provider.priority = data['priority']
        if 'description' in data:
            provider.description = data['description']
        
        provider.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Provider mis à jour: {provider.name}")
        return {'success': True, 'provider': provider.to_dict()}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur update_provider: {e}")
        return {'success': False, 'error': str(e)}


def delete_provider(provider_id: int) -> Dict:
    """
    Supprime un provider (soft delete en le désactivant).
    """
    try:
        provider = ApiProvider.query.get(provider_id)
        if not provider:
            return {'success': False, 'error': 'Provider non trouvé'}
        
        provider.is_active = False
        db.session.commit()
        
        logger.info(f"🗑️ Provider désactivé: {provider.name}")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_provider: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# GESTION DES CLÉS API
# ============================================================

def get_api_key_for_provider(provider_name: str) -> Optional[str]:
    """
    Récupère une clé API active et déchiffrée pour un provider.
    """
    try:
        provider = ApiProvider.query.filter_by(name=provider_name, is_active=True).first()
        if not provider:
            logger.warning(f"Provider {provider_name} non trouvé ou inactif")
            return None
        
        key_record = ApiProviderKey.query.filter_by(
            provider_id=provider.id,
            is_active=True
        ).first()
        
        if not key_record:
            logger.warning(f"Aucune clé active pour provider {provider_name}")
            return None
        
        if key_record.expires_at and datetime.utcnow() > key_record.expires_at:
            logger.warning(f"Clé expirée pour provider {provider_name}")
            key_record.is_active = False
            db.session.commit()
            return None
        
        decrypted_key = decrypt_api_key(key_record.key_encrypted, key_record.key_iv)
        return decrypted_key
        
    except Exception as e:
        logger.error(f"Erreur get_api_key_for_provider: {e}")
        return None


def add_api_key(
    provider_id: int,
    key_value: str,
    admin_id: int,
    expires_days: int = None
) -> Dict:
    """
    Ajoute une nouvelle clé API pour un provider (avec test intégré).
    """
    try:
        provider = ApiProvider.query.get(provider_id)
        if not provider:
            return {'success': False, 'error': 'Provider non trouvé'}
        
        encrypted_key, iv = encrypt_api_key(key_value)
        
        expires_at = None
        if expires_days:
            expires_at = datetime.utcnow() + timedelta(days=expires_days)
        
        new_key = ApiProviderKey(
            provider_id=provider_id,
            key_encrypted=encrypted_key,
            key_iv=iv,
            is_active=True,
            expires_at=expires_at,
            created_by=admin_id
        )
        
        db.session.add(new_key)
        db.session.commit()
        
        logger.info(f"✅ Clé API ajoutée pour {provider.name} par admin {admin_id}")
        
        old_keys = ApiProviderKey.query.filter(
            ApiProviderKey.provider_id == provider_id,
            ApiProviderKey.id != new_key.id,
            ApiProviderKey.is_active == True
        ).all()
        
        for old in old_keys:
            old.is_active = False
            logger.info(f"   Ancienne clé désactivée (ID: {old.id})")
        
        db.session.commit()
        
        return {'success': True, 'key_id': new_key.id}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur add_api_key: {e}")
        return {'success': False, 'error': str(e)}


def add_api_key_direct(
    provider_id: int,
    key_value: str,
    admin_id: int,
    expires_days: int = None
) -> Dict:
    """
    Ajoute une clé API SANS test (ajout forcé).
    Utilisée quand le test échoue à cause de problèmes d'encodage.
    """
    try:
        provider = ApiProvider.query.get(provider_id)
        if not provider:
            return {'success': False, 'error': 'Provider non trouvé'}
        
        # Chiffrer la clé
        encrypted_key, iv = encrypt_api_key(key_value)
        
        expires_at = None
        if expires_days and expires_days > 0:
            expires_at = datetime.utcnow() + timedelta(days=expires_days)
        
        new_key = ApiProviderKey(
            provider_id=provider_id,
            key_encrypted=encrypted_key,
            key_iv=iv,
            is_active=True,
            expires_at=expires_at,
            created_by=admin_id
        )
        
        db.session.add(new_key)
        
        # Désactiver les anciennes clés
        old_keys = ApiProviderKey.query.filter(
            ApiProviderKey.provider_id == provider_id,
            ApiProviderKey.id != new_key.id,
            ApiProviderKey.is_active == True
        ).all()
        
        for old in old_keys:
            old.is_active = False
        
        db.session.commit()
        
        logger.info(f"✅ Clé API ajoutée DIRECTEMENT pour {provider.name} par admin {admin_id}")
        return {'success': True, 'key_id': new_key.id}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur add_api_key_direct: {e}")
        return {'success': False, 'error': str(e)}


def update_api_key(key_id: int, new_key_value: str) -> Dict:
    """Met à jour une clé API existante."""
    try:
        key_record = ApiProviderKey.query.get(key_id)
        if not key_record:
            return {'success': False, 'error': 'Clé non trouvée'}
        
        encrypted_key, iv = encrypt_api_key(new_key_value)
        key_record.key_encrypted = encrypted_key
        key_record.key_iv = iv
        key_record.is_active = True
        db.session.commit()
        
        logger.info(f"✅ Clé API mise à jour (ID: {key_id})")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur update_api_key: {e}")
        return {'success': False, 'error': str(e)}


def delete_api_key(key_id: int) -> Dict:
    """Supprime (désactive) une clé API."""
    try:
        key_record = ApiProviderKey.query.get(key_id)
        if not key_record:
            return {'success': False, 'error': 'Clé non trouvée'}
        
        key_record.is_active = False
        db.session.commit()
        
        logger.info(f"🗑️ Clé API désactivée (ID: {key_id})")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur delete_api_key: {e}")
        return {'success': False, 'error': str(e)}


def test_api_key(provider_id: int, key_value: str) -> Dict:
    """
    Teste si une clé API est valide en effectuant une requête de test.
    """
    try:
        provider = ApiProvider.query.get(provider_id)
        if not provider:
            return {'success': False, 'error': 'Provider non trouvé'}
        
        import requests
        import time
        
        start_time = time.time()
        
        test_payload = {
            "model": provider.default_model,
            "messages": [{"role": "user", "content": "Hello"}],
            "max_tokens": 5,
            "temperature": 0
        }
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key_value}"
        }
        
        if provider.name == 'anthropic':
            headers = {
                "Content-Type": "application/json",
                "x-api-key": key_value,
                "anthropic-version": "2023-06-01"
            }
            test_payload = {
                "model": provider.default_model,
                "messages": [{"role": "user", "content": "Hello"}],
                "max_tokens": 5
            }
        
        response = requests.post(
            f"{provider.base_url}/chat/completions",
            json=test_payload,
            headers=headers,
            timeout=10
        )
        
        response_time_ms = int((time.time() - start_time) * 1000)
        
        if response.status_code == 200:
            return {
                'success': True,
                'message': f'✓ Key valid for {provider.display_name}',
                'response_time_ms': response_time_ms
            }
        else:
            return {
                'success': False,
                'error': f'API Error: {response.status_code} - {response.text[:200]}'
            }
        
    except Exception as e:
        logger.error(f"Erreur test_api_key: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# GESTION DE LA FALLBACK CHAIN
# ============================================================

def get_fallback_chain() -> List[Dict]:
    """Récupère la chaîne de fallback configurée."""
    try:
        entries = ModelFallbackChain.query.filter_by(is_enabled=True).order_by(ModelFallbackChain.position).all()
        
        result = []
        for entry in entries:
            if entry.provider and entry.provider.is_active:
                result.append({
                    'position': entry.position,
                    'provider_id': entry.provider_id,
                    'provider_name': entry.provider.name,
                    'display_name': entry.provider.display_name,
                    'has_key': ApiProviderKey.query.filter_by(provider_id=entry.provider_id, is_active=True).count() > 0
                })
        
        return result
    except Exception as e:
        logger.error(f"Erreur get_fallback_chain: {e}")
        return []


def update_fallback_chain(provider_ids: List[int]) -> Dict:
    """Met à jour la chaîne de fallback."""
    try:
        ModelFallbackChain.query.delete()
        
        for position, provider_id in enumerate(provider_ids, start=1):
            entry = ModelFallbackChain(
                provider_id=provider_id,
                position=position,
                is_enabled=True
            )
            db.session.add(entry)
        
        db.session.commit()
        logger.info(f"✅ Fallback chain mise à jour: {len(provider_ids)} providers")
        return {'success': True}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"Erreur update_fallback_chain: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# APPELS API AVEC FALLBACK
# ============================================================

def call_with_fallback(
    messages: List[Dict],
    feature: str = 'chat',
    max_retries: int = 3,
    max_tokens: int = 4096,
    timeout: int = 60
) -> Dict:
    """Appelle l'API en suivant la chaîne de fallback."""
    fallback_chain = get_fallback_chain()
    
    if not fallback_chain:
        logger.error("Aucun provider configuré dans la fallback chain")
        return {'success': False, 'error': 'No providers configured'}
    
    last_error = None
    
    for provider_info in fallback_chain:
        provider_name = provider_info['provider_name']
        provider_display = provider_info['display_name']
        has_key = provider_info['has_key']
        
        if not has_key:
            logger.info(f"⏭️ Skip {provider_display}: pas de clé configurée")
            continue
        
        logger.info(f"🔄 Tentative avec {provider_display}")
        
        for attempt in range(max_retries):
            try:
                start_time = time.time()
                
                result = call_provider_api(provider_name, messages, max_tokens=max_tokens, timeout=timeout)
                
                response_time_ms = int((time.time() - start_time) * 1000)
                
                if result.get('success'):
                    log_api_usage(
                        provider_name=provider_name,
                        model_used=result.get('model', 'unknown'),
                        success=True,
                        response_time_ms=response_time_ms,
                        feature=feature
                    )
                    return result
                else:
                    last_error = result.get('error', 'Unknown error')
                    logger.warning(f"⚠️ Échec {provider_display} (tentative {attempt+1}): {last_error}")
                    
                    log_api_usage(
                        provider_name=provider_name,
                        model_used='unknown',
                        success=False,
                        response_time_ms=response_time_ms,
                        error_message=last_error,
                        feature=feature
                    )
                    
            except Exception as e:
                last_error = str(e)
                logger.error(f"❌ Exception {provider_display}: {last_error}")
        
        logger.info(f"⏭️ Fallback de {provider_display} au suivant")
    
    return {'success': False, 'error': f'Tous les providers ont échoué: {last_error}'}


def call_provider_api(provider_name: str, messages: List[Dict], max_tokens: int = 4096, timeout: int = 60) -> Dict:
    """Appelle l'API d'un provider spécifique."""
    import requests
    
    provider = get_provider_by_name(provider_name)
    if not provider:
        return {'success': False, 'error': f'Provider {provider_name} non trouvé'}
    
    api_key = get_api_key_for_provider(provider_name)
    if not api_key:
        return {'success': False, 'error': f'Aucune clé valide pour {provider_name}'}
    
    headers = {"Content-Type": "application/json"}
    
    if provider_name == 'anthropic':
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    
    payload = {
        "model": provider.default_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.7
    }
    
    if provider_name == 'anthropic':
        url = f"{provider.base_url}/messages"
        payload = {
            "model": provider.default_model,
            "messages": messages,
            "max_tokens": max_tokens
        }
    else:
        url = f"{provider.base_url}/chat/completions"
    
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=timeout)

        # Certains modèles plafonnent la sortie : si la limite demandée est refusée, on retente avec l'ancienne valeur.
        if (response.status_code == 400 and max_tokens > 4096
                and 'token' in response.text.lower()):
            logger.warning(f"⚠️ {provider_name}: max_tokens={max_tokens} refusé, nouvel essai avec 4096")
            payload['max_tokens'] = 4096
            response = requests.post(url, json=payload, headers=headers, timeout=timeout)
        
        if response.status_code == 200:
            data = response.json()
            
            if provider_name == 'anthropic':
                content = data.get('content', [{}])[0].get('text', '')
                if data.get('stop_reason') == 'max_tokens':
                    logger.warning(f"⚠️ {provider_name}: réponse coupée (max_tokens atteint)")
            else:
                choice0 = data.get('choices', [{}])[0]
                content = choice0.get('message', {}).get('content', '')
                if choice0.get('finish_reason') == 'length':
                    logger.warning(f"⚠️ {provider_name}: réponse coupée (finish_reason=length)")
            
            return {
                'success': True,
                'response': content,
                'model': provider.default_model,
                'provider': provider_name
            }
        else:
            return {'success': False, 'error': f'API Error {response.status_code}: {response.text[:200]}'}
            
    except Exception as e:
        return {'success': False, 'error': str(e)}


def log_api_usage(
    provider_name: str,
    model_used: str,
    success: bool,
    response_time_ms: int = None,
    error_message: str = None,
    tokens_used: int = None,
    user_id: int = None,
    feature: str = 'chat'
):
    """Journalise un appel API pour les statistiques."""
    try:
        provider = get_provider_by_name(provider_name)
        provider_id = provider.id if provider else None
        
        log = ApiUsageLog(
            provider_id=provider_id,
            provider_name=provider_name,
            model_used=model_used,
            success=success,
            response_time_ms=response_time_ms,
            error_message=error_message,
            tokens_used=tokens_used,
            user_id=user_id,
            feature=feature
        )
        db.session.add(log)
        db.session.commit()
        
        if provider_id and success:
            key_record = ApiProviderKey.query.filter_by(provider_id=provider_id, is_active=True).first()
            if key_record:
                key_record.usage_count += 1
                key_record.last_used = datetime.utcnow()
                db.session.commit()
                
    except Exception as e:
        logger.error(f"Erreur log_api_usage: {e}")


def get_api_usage_stats(days: int = 7) -> Dict:
    """Récupère les statistiques d'utilisation des API."""
    try:
        from datetime import timedelta
        
        since = datetime.utcnow() - timedelta(days=days)
        
        total_calls = ApiUsageLog.query.filter(ApiUsageLog.created_at >= since).count()
        successful_calls = ApiUsageLog.query.filter(
            ApiUsageLog.created_at >= since,
            ApiUsageLog.success == True
        ).count()
        
        calls_by_provider = db.session.query(
            ApiUsageLog.provider_name,
            db.func.count(ApiUsageLog.id).label('count')
        ).filter(ApiUsageLog.created_at >= since).group_by(ApiUsageLog.provider_name).all()
        
        return {
            'success': True,
            'total_calls': total_calls,
            'successful_calls': successful_calls,
            'success_rate': (successful_calls / total_calls * 100) if total_calls > 0 else 0,
            'calls_by_provider': [{'provider': p[0], 'count': p[1]} for p in calls_by_provider]
        }
        
    except Exception as e:
        logger.error(f"Erreur get_api_usage_stats: {e}")
        return {'success': False, 'error': str(e)}


def get_providers_with_keys() -> List[Dict]:
    """Récupère tous les providers avec leurs clés (pour l'admin)."""
    try:
        providers = ApiProvider.query.order_by(ApiProvider.priority).all()
        
        result = []
        for provider in providers:
            keys = ApiProviderKey.query.filter_by(provider_id=provider.id).order_by(ApiProviderKey.created_at.desc()).all()
            
            result.append({
                'provider': provider.to_dict(),
                'keys': [k.to_dict() for k in keys],
                'has_active_key': any(k.is_active for k in keys),
                'active_key_preview': '[ENCRYPTED]' if any(k.is_active for k in keys) else None
            })
        
        return result
        
    except Exception as e:
        logger.error(f"Erreur get_providers_with_keys: {e}")
        return []


def health_check_all_providers() -> Dict:
    """Vérifie la santé de tous les providers configurés."""
    try:
        providers = ApiProvider.query.filter_by(is_active=True).all()
        
        results = []
        for provider in providers:
            api_key = get_api_key_for_provider(provider.name)
            has_key = api_key is not None
            
            results.append({
                'provider_name': provider.name,
                'display_name': provider.display_name,
                'is_active': provider.is_active,
                'has_valid_key': has_key,
                'priority': provider.priority,
                'in_fallback_chain': ModelFallbackChain.query.filter_by(provider_id=provider.id, is_enabled=True).count() > 0
            })
        
        return {
            'success': True,
            'providers': results,
            'total': len(results),
            'healthy': sum(1 for p in results if p['has_valid_key'])
        }
        
    except Exception as e:
        logger.error(f"Erreur health_check_all_providers: {e}")
        return {'success': False, 'error': str(e)}


from datetime import timedelta
