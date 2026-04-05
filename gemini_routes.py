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

# Configuration Gemini
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent"

# Stockage en mémoire des conversations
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
        # Construire le prompt système
        system_context = """Tu es Mindus Forge, un assistant de generation de code IA avance.
        Tu aides les developpeurs a generer du code, analyser des depots, et resoudre des problemes techniques.
        Tu reponds en francais avec des explications claires et du code bien formate.
        Tu utilises le markdown pour la mise en forme des reponses et des blocs de code."""
        
        if context:
            system_context += f"\n\nContexte supplementaire: {context}"
        
        # Construire le prompt complet
        full_prompt = f"{system_context}\n\nUtilisateur: {prompt}\n\nAssistant:"
        
        # Appel à l'API Gemini si clé disponible
        if GEMINI_API_KEY and GEMINI_API_KEY != '':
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
            
            url = f"{GEMINI_API_URL}?key={GEMINI_API_KEY}"
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                if 'candidates' in result and len(result['candidates']) > 0:
                    return result['candidates'][0]['content']['parts'][0]['text']
        
        # Fallback: reponse par defaut
        return generate_fallback_response(prompt)
        
    except Exception as e:
        logger.error(f"Erreur appel Gemini: {str(e)}")
        return generate_fallback_response(prompt)

def generate_fallback_response(prompt):
    """Genere une reponse de fallback"""
    prompt_lower = prompt.lower()
    
    if 'react' in prompt_lower or 'component' in prompt_lower:
        return """# Composant React

Voici un exemple de composant React fonctionnel :

```jsx
import React, { useState, useEffect } from 'react';

const MonComposant = ({ initialData }) => {
    const [data, setData] = useState(initialData || []);
    const [loading, setLoading] = useState(false);

    useEffect(() => {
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
```"""
    
    elif 'python' in prompt_lower or 'flask' in prompt_lower:
        return """# API Flask

Voici un exemple d'API REST avec Flask :

```python
from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

users = []

@app.route('/api/users', methods=['GET'])
def get_users():
    return jsonify({'users': users}), 200

@app.route('/api/users', methods=['POST'])
def create_user():
    data = request.json
    user = {
        'id': len(users) + 1,
        'name': data.get('name'),
        'email': data.get('email')
    }
    users.append(user)
    return jsonify(user), 201

if __name__ == '__main__':
    app.run(debug=True)
```"""
    
    else:
        return f"""# Mindus Forge - Assistance IA

Merci pour votre question concernant : {prompt[:100]}...

## Points cles a considerer

1. **Analyse du besoin** : Definissez clairement vos objectifs techniques
2. **Architecture** : Choisissez les bonnes technologies pour votre projet
3. **Bonnes pratiques** : Structurez votre code de maniere maintenable

## Besoin d'aide supplementaire ?

N'hesitez pas a preciser votre question avec plus de details sur :
- Le langage ou framework utilise
- Le contexte du projet
- Les contraintes specifiques

Je suis la pour vous aider a generer du code de qualite !"""

def init_gemini_routes(app):
    
    @app.route('/api/gemini/chat/message', methods=['POST'])
    @login_required_gemini
    def chat_message():
        """Endpoint principal pour les messages chat"""
        try:
            data = request.json
            prompt = data.get('prompt', '')
            conversation_id = data.get('conversation_id')
            
            if not prompt:
                return jsonify({'error': 'Prompt manquant'}), 400
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            response_text = call_gemini_api(prompt, conversation_id)
            
            if conversation_id not in conversation_history:
                conversation_history[conversation_id] = []
            
            conversation_history[conversation_id].append({
                'prompt': prompt,
                'response': response_text,
                'timestamp': datetime.utcnow().isoformat()
            })
            
            return jsonify({
                'response': response_text,
                'conversation_id': conversation_id
            })
            
        except Exception as e:
            logger.error(f"Erreur chat_message: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/message_with_files', methods=['POST'])
    @login_required_gemini
    def chat_message_with_files():
        """Endpoint pour messages avec fichiers"""
        try:
            conversation_id = request.form.get('conversation_id')
            prompt = request.form.get('prompt', '')
            files = request.files.getlist('files')
            
            if not prompt and not files:
                return jsonify({'error': 'Aucun contenu fourni'}), 400
            
            file_contents = []
            for file in files:
                if file and file.filename:
                    filename = secure_filename(file.filename)
                    content = file.read().decode('utf-8', errors='ignore')
                    file_contents.append(f"Fichier: {filename}\n```\n{content}\n```")
            
            enhanced_prompt = prompt
            if file_contents:
                enhanced_prompt += "\n\nFichiers joints:\n" + "\n".join(file_contents)
            
            if not conversation_id:
                conversation_id = str(uuid.uuid4())
            
            response_text = call_gemini_api(enhanced_prompt, conversation_id, "Fichiers fournis par l'utilisateur")
            
            if conversation_id not in conversation_history:
                conversation_history[conversation_id] = []
            
            conversation_history[conversation_id].append({
                'prompt': enhanced_prompt,
                'response': response_text,
                'files': [f.filename for f in files if f.filename],
                'timestamp': datetime.utcnow().isoformat()
            })
            
            return jsonify({
                'response': response_text,
                'conversation_id': conversation_id
            })
            
        except Exception as e:
            logger.error(f"Erreur chat_message_with_files: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/history/<conversation_id>', methods=['GET'])
    @login_required_gemini
    def get_chat_history(conversation_id):
        """Recupere l'historique d'une conversation"""
        try:
            history = conversation_history.get(conversation_id, [])
            
            formatted_history = []
            for turn in history:
                formatted_history.append({
                    'messages': [
                        {'role': 'user', 'text': turn['prompt']},
                        {'role': 'assistant', 'text': turn['response']}
                    ],
                    'timestamp': turn['timestamp']
                })
            
            return jsonify({
                'conversation_id': conversation_id,
                'history': formatted_history,
                'count': len(history)
            })
            
        except Exception as e:
            logger.error(f"Erreur get_chat_history: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/save', methods=['POST'])
    @login_required_gemini
    def save_conversation_turn():
        """Sauvegarde un tour de conversation"""
        try:
            data = request.json
            conversation_id = data.get('conversation_id')
            prompt = data.get('prompt')
            ai_response = data.get('ai_response')
            
            if not conversation_id or not prompt or not ai_response:
                return jsonify({'error': 'Donnees manquantes'}), 400
            
            if conversation_id not in conversation_history:
                conversation_history[conversation_id] = []
            
            conversation_history[conversation_id].append({
                'prompt': prompt,
                'response': ai_response,
                'timestamp': datetime.utcnow().isoformat()
            })
            
            return jsonify({'status': 'saved', 'conversation_id': conversation_id})
            
        except Exception as e:
            logger.error(f"Erreur save_conversation_turn: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/list', methods=['GET'])
    @login_required_gemini
    def list_conversations():
        """Liste toutes les conversations de l'utilisateur"""
        try:
            user_conversations = []
            
            for conv_id, history in conversation_history.items():
                if history:
                    title = history[0]['prompt'][:50]
                    if len(history[0]['prompt']) > 50:
                        title += '...'
                    user_conversations.append({
                        'id': conv_id,
                        'title': title,
                        'date': history[0]['timestamp'],
                        'message_count': len(history)
                    })
            
            user_conversations.sort(key=lambda x: x['date'], reverse=True)
            
            return jsonify({'chats': user_conversations})
            
        except Exception as e:
            logger.error(f"Erreur list_conversations: {str(e)}")
            return jsonify({'chats': []})
    
    @app.route('/api/gemini/chat/delete/<conversation_id>', methods=['DELETE'])
    @login_required_gemini
    def delete_conversation(conversation_id):
        """Supprime une conversation"""
        try:
            if conversation_id in conversation_history:
                del conversation_history[conversation_id]
                return jsonify({'status': 'deleted'})
            else:
                return jsonify({'error': 'Conversation non trouvee'}), 404
                
        except Exception as e:
            logger.error(f"Erreur delete_conversation: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/gemini/chat/delete_all', methods=['DELETE'])
    @login_required_gemini
    def delete_all_conversations():
        """Supprime toutes les conversations de l'utilisateur"""
        try:
            conversation_history.clear()
            return jsonify({'status': 'all_deleted'})
            
        except Exception as e:
            logger.error(f"Erreur delete_all_conversations: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    logger.info("Routes Gemini initialisees avec succes")
