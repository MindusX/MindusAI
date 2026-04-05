from flask import request, jsonify, session, Response, stream_with_context
from functools import wraps
import requests
import json
import logging
import uuid
from datetime import datetime
import os
import base64
from werkzeug.utils import secure_filename

logger = logging.getLogger(__name__)

# Configuration Gemini (utilisation de l'API Google Gemini)
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent"

# Stockage en mémoire des conversations (en production, utiliser une base de données)
conversations = {}
conversation_history = {}

def login_required_gemini(f):
    """Décorateur pour protéger les routes Gemini"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in') and not session.get('user_id'):
            return jsonify({'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return decorated_function

def call_gemini_api(prompt, conversation_id=None, context=None):
    """Appelle l'API Gemini avec le prompt et le contexte"""
    try:
        # Récupérer l'historique de la conversation
        messages = []
        
        if conversation_id and conversation_id in conversation_history:
            # Ajouter les derniers messages pour le contexte
            history = conversation_history[conversation_id][-5:]  # Derniers 5 échanges
            for turn in history:
                messages.append({'role': 'user', 'parts': [{'text': turn['prompt']}]})
                messages.append({'role': 'model', 'parts': [{'text': turn['response']}]})
        
        # Ajouter le contexte système
        system_context = """Tu es Mindus Forge, un assistant de génération de code IA avancé.
        Tu aides les développeurs à générer du code, analyser des dépôts, et résoudre des problèmes techniques.
        Tu réponds en français avec des explications claires et du code bien formaté.
        Tu utilises le markdown pour la mise en forme des réponses et des blocs de code.
        Tu es concis mais complet dans tes explications."""
        
        if context:
            system_context += f"\n\nContexte supplémentaire: {context}"
        
        # Construire le prompt complet
        full_prompt = f"{system_context}\n\nUtilisateur: {prompt}\n\nAssistant:"
        
        # Appel à l'API Gemini
        headers = {'Content-Type': 'application/json'}
        payload = {
            "contents": [{
                "parts": [{"text": full_prompt}]
            }],
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 4096,
                "topP": 0.9
            }
        }
        
        # Utiliser une clé API si disponible, sinon simulation
        if GEMINI_API_KEY and GEMINI_API_KEY != '':
            url = f"{GEMINI_API_URL}?key={GEMINI_API_KEY}"
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                if 'candidates' in result and len(result['candidates']) > 0:
                    return result['candidates'][0]['content']['parts'][0]['text']
        
        # Fallback: simulation intelligente (pour démo sans clé API)
        return generate_fallback_response(prompt)
        
    except Exception as e:
        logger.error(f"Erreur appel Gemini: {str(e)}")
        return generate_fallback_response(prompt)

def generate_fallback_response(prompt):
    """Génère une réponse de fallback lorsque l'API Gemini n'est pas disponible"""
    prompt_lower = prompt.lower()
    
    if any(word in prompt_lower for word in ['react', 'component', 'frontend']):
        return """# Composant React

Voici un exemple de composant React fonctionnel :

```jsx
import React, { useState, useEffect } from 'react';

const MonComposant = ({ initialData }) => {
    const [data, setData] = useState(initialData || []);
    const [loading, setLoading] = useState(false);

    useEffect(() => {
        // Chargement des données
        fetchData();
    }, []);

    const fetchData = async () => {
        setLoading(true);
        try {
            const response = await fetch('/api/data');
            const result = await response.json();
            setData(result);
        } catch (error) {
            console.error('Erreur:', error);
        } finally {
            setLoading(false);
        }
    };

    return (
        <div className="p-4">
            {loading ? (
                <p>Chargement...</p>
            ) : (
                <ul>
                    {data.map(item => (
                        <li key={item.id}>{item.name}</li>
                    ))}
                </ul>
            )}
        </div>
    );
};

export default MonComposant;
