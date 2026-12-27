"""Plateforme de test : vraies routes (api_public_routes, api_chat, github_agent), base/portefeuille/IA simulés."""
import hashlib
import os
import sys
import types
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _var in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'GROQ_API_KEY', 'OPENROUTER_API_KEY', 'GEMINI_API_KEY',
             'MISTRAL_API_KEY', 'INDPNSAI_API_KEY'):
    os.environ.setdefault(_var, 'cle-factice-de-test')

KEY, READ_KEY, OTHER_KEY = 'mf_' + 'a' * 40, 'mf_' + 'r' * 40, 'mf_' + 'o' * 40


class Col:
    def desc(self):
        return None

    asc = desc


class Query:
    def __init__(self, rows):
        self.rows = rows

    def filter_by(self, **kw):
        return Query([r for r in self.rows if all(getattr(r, k, None) == v for k, v in kw.items())])

    def first(self):
        return self.rows[0] if self.rows else None

    def get(self, i):
        return next((r for r in self.rows if r.id == i), None)

    def order_by(self, *_):
        return self

    def offset(self, n):
        return Query(self.rows[n:])

    def limit(self, n):
        return Query(self.rows[:n])

    def all(self):
        return list(self.rows)

    def count(self):
        return len(self.rows)


class Meta(type):
    @property
    def query(cls):
        return Query(list(cls.store))


def model(name, **columns):
    def init(self, **kw):
        self.__dict__.update(kw)

    return Meta(name, (), dict({'__init__': init, 'store': [], 'created_at': Col()}, **columns))


User, ApiKey, ApiUsageLog, GitHubAgentRun = (model(n) for n in ('User', 'ApiKey', 'ApiUsageLog', 'GitHubAgentRun'))
User.__getattr__ = lambda self, _name: None
_IDS = [0]


class DB:
    class session:
        @staticmethod
        def add(obj):
            _IDS[0] += 1
            obj.__dict__.setdefault('id', _IDS[0])
            type(obj).store.append(obj)

        @staticmethod
        def delete(obj):
            type(obj).store.remove(obj)

        @staticmethod
        def commit():
            pass

        rollback = commit


class Sub:
    forge_credits, plan_type = 5, 'free_tier'

    def is_in_good_standing(self):
        return True


class Provider:
    """Fournisseur IA simulé : reply(messages) -> texte."""
    reply = staticmethod(lambda messages: 'ok')
    respond = None                                   # respond(payload) -> réponse HTTP simulée (erreurs comprises)


class _Resp:
    status_code, text = 200, ''

    def __init__(self, content):
        self.content = content

    def json(self):
        return {'choices': [{'message': {'content': self.content}, 'finish_reason': 'stop'}]}


class Engine:
    http_client = types.SimpleNamespace(
        post=lambda url, json=None, **kw: Provider.respond(json) if Provider.respond else _Resp(Provider.reply(json['messages'])))

    def _get_provider_chain(self, _):
        return []

    def _build_provider_request(self, model_id, messages, **_):
        return {'url': 'x', 'payload': {'messages': messages}, 'headers': {}}


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod


def reset():
    for cls in (User, ApiKey, ApiUsageLog, GitHubAgentRun):
        cls.store.clear()
    for uid in (1, 2):
        User.store.append(User(id=uid, name=f'u{uid}', username=f'u{uid}', email=f'u{uid}@example.com', is_active=True,
                               created_at=datetime.utcnow()))
    for kid, (uid, raw, scopes) in enumerate([(1, KEY, 'read,write'), (1, READ_KEY, 'read'), (2, OTHER_KEY, 'read,write')], 1):
        ApiKey.store.append(ApiKey(id=kid, user_id=uid, name='k', status='active', scopes=scopes,
                                   hashed_key=hashlib.sha256(raw.encode()).hexdigest(), created_at=datetime.utcnow(),
                                   last_used=None))


def create_app():
    _module('models', db=DB, User=User, ApiKey=ApiKey, ApiUsageLog=ApiUsageLog, GitHubAgentRun=GitHubAgentRun,
            Subscription=model('Subscription'), ChatSession=model('ChatSession'), ChatMessage=model('ChatMessage'),
            Notification=model('Notification'))
    _module('handlers', get_chat_engine=lambda: Engine(), login_required=lambda f: f)
    _module('credits_wallet', _skip=lambda *a: False, _get_subscription=lambda u: Sub(),
            spend_credits=lambda *a, **k: {'ok': True, 'charged': 0})
    from flask import Flask
    import api_keys_handlers
    api_keys_handlers.User, api_keys_handlers.ApiKey = User, ApiKey
    api_keys_handlers.update_last_access = lambda *a: None
    import api_public_routes
    import github_agent
    app = Flask('fake_platform', template_folder=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates'))
    app.secret_key = 'test'
    github_agent.init_github_agent(app)
    app.register_blueprint(api_public_routes.api_public_bp)
    reset()
    return app
