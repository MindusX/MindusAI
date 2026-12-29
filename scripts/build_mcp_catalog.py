"""
Construit static/mcp/catalog_seed.json à partir de listes PUBLIQUES (licence MIT), clonées au préalable.

  python scripts/build_mcp_catalog.py <dossier_des_clones> <sortie.json> [nombre]

Sources : docker/mcp-registry, jaw9c/awesome-remote-mcp-servers, punkpeye/awesome-mcp-servers (entrées « officielles » 🎖️),
et le catalogue de plugins déjà présent dans Mindus Forge (plugins_config.py).
Rien n'est inventé : une adresse MCP n'est reprise que si la source la publie. Aucune entrée n'est « vérifiée » :
ce statut s'obtient uniquement par un test réel depuis le panneau administrateur.
"""
import ast
import glob
import json
import os
import re
import sys
import unicodedata
from urllib.parse import urlsplit

import yaml

CATEGORY_RULES = [
    ('git', r'\bgit(hub|lab)?\b|bitbucket'),
    ('google-workspace', r'google (drive|workspace|calendar|docs|sheets|slides)|\bgmail\b'),
    ('microsoft', r'\bmicrosoft\b|\bazure devops\b|\boutlook\b|\bsharepoint\b|\bms teams\b|\bonedrive\b'),
    ('databases', r'postgres|mysql|redis|mongo|sqlite|database|supabase|neon\b|clickhouse|snowflake|elasticsearch'),
    ('payments', r'\bstripe\b|paypal|payment|invoice|billing'),
]
SECTION_MAP = {
    'ai': 'ai-ml', 'artificial-intelligence': 'ai-ml', 'ai-and-machine-learning': 'ai-ml', 'coding agents': 'ai-ml',
    'conversational ai': 'ai-ml', 'code execution': 'software-development', 'command line': 'software-development',
    'developer tools': 'software-development', 'devops': 'cloud-infrastructure', 'documentation': 'software-development',
    'software development': 'software-development', 'cloud platforms': 'cloud-infrastructure', 'delivery': 'hosting-deployment',
    'deployment': 'hosting-deployment', 'database': 'databases', 'databases': 'databases', 'data platforms': 'business-intelligence',
    'data visualization': 'business-intelligence', 'data science tools': 'analytics', 'data': 'analytics', 'analytics': 'analytics',
    'file systems': 'file-management', 'document management': 'file-management', 'asset management': 'content-management',
    'communication': 'communication', 'social media': 'marketing', 'marketing': 'marketing', 'crm': 'crm',
    'customer data platforms': 'crm', 'support & service management': 'crm', 'product management': 'project-management',
    'project management': 'project-management', 'monitoring': 'monitoring', 'security': 'security', 'identity': 'security',
    'e-commerce': 'ecommerce', 'ecommerce': 'ecommerce', 'finance & fintech': 'finance', 'finance': 'finance',
    'payments': 'payments', 'automation': 'automation', 'os automation': 'automation', 'browser automation': 'web-browsing',
    'search & data extraction': 'search', 'search': 'search', 'web': 'web-browsing', 'content management': 'content-management',
    'multimedia process': 'content-management', 'workplace & productivity': 'productivity', 'productivity': 'productivity',
    'knowledge & memory': 'productivity', 'scheduling': 'productivity', 'meeting notes': 'productivity', 'design': 'design',
    'architecture & design': 'design', 'art & culture': 'design', 'version control': 'git', 'aiml': 'ai-ml',
}
ALIASES = {'ci': 'software-development', 'db': 'databases', 'comm': 'communication', 'deploy': 'hosting-deployment',
           'code': 'software-development', 'development': 'software-development', 'internal-developer-portal': 'software-development',
           'rag-as-a-service': 'ai-ml', 'data-analytics': 'analytics', 'data-analysis': 'analytics', 'cms': 'content-management',
           'observability': 'monitoring', 'web-scraping': 'web-browsing', 'host': 'hosting-deployment', 'scientific-research': 'search',
           'pay': 'payments', 'vcs': 'git', 'storage': 'file-management', 'e-commerce': 'ecommerce'}
MAIN = {'ai-ml', 'software-development', 'git', 'cloud-infrastructure', 'hosting-deployment', 'databases', 'file-management',
        'google-workspace', 'microsoft', 'communication', 'project-management', 'crm', 'marketing', 'analytics', 'monitoring',
        'security', 'ecommerce', 'payments', 'automation', 'web-browsing', 'search', 'content-management', 'productivity',
        'design', 'business-intelligence', 'finance'}
SKIP_SECTIONS = ('aggregators', 'spirituality & esoterica', 'gaming', 'sports', 'official prompt')
SPAM = re.compile(r'x402|usdc|crypto|casino|betting|wager|astrolog|horoscope|tarot|adult|nsfw|memecoin|airdrop|trading bot|wallet', re.I)


def clean(text, limit=300):
    text = unicodedata.normalize('NFC', str(text or ''))
    text = re.sub(r'[\u200b-\u200f\u202a-\u202e\ufeff\x00-\x1f]', ' ', text)
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text).replace('`', '').replace('**', '')
    text = re.sub(r'\s+', ' ', text).strip(' -–—')
    if len(text) > limit:
        text = text[:limit].rsplit(' ', 1)[0].rstrip('.,;:') + '…'
    return text


def key(name):
    return re.sub(r'(mcp|server|official|remote)', '', re.sub(r'[^a-z0-9]', '', name.lower())) or name.lower()


def category(name, raw):
    for slug, pattern in CATEGORY_RULES:
        if re.search(pattern, name, re.I):
            return slug
    raw = re.sub(r'\s+', ' ', str(raw or '').strip().lower())
    value = SECTION_MAP.get(raw) or SECTION_MAP.get(raw.replace('-', ' ')) or raw.replace(' & ', '-').replace(' ', '-')
    value = ALIASES.get(value, value)
    return value if value in MAIN else 'other'


def https(url):
    url = str(url or '').strip()
    return url if url.startswith('https://') and not re.search(r'[{}<>$\s"\']', url) else ''


def domain(url):
    host = (urlsplit(url).hostname or '').split('.')
    return '.'.join(host[-2:])


def entry(name, description, raw_category, provider, docs, endpoint='', kind=None, auth='unknown', official=False,
          source='', icon=''):
    endpoint = https(endpoint)
    kind = kind or ('mcp-remote' if endpoint else 'mcp-local')
    availability = 'connectable' if endpoint else 'api_only' if kind == 'api' else 'needs_adapter'
    return {'name': clean(name, 80), 'description': clean(description) or f'{clean(name, 80)} integration.',
            'category': category(name, raw_category), 'provider': clean(provider, 80), 'docs_url': https(docs) or endpoint,
            'endpoint': endpoint, 'integration_type': kind, 'auth': auth, 'availability': availability,
            'verification': 'listed', 'official': bool(official), 'source': source, 'icon_url': https(icon)}


def from_remote_list(root):
    for line in open(os.path.join(root, 'awesome-remote-mcp-servers/README.md'), encoding='utf-8'):
        cells = [c.strip() for c in line.split('|')[1:-1]]
        if len(cells) < 5 or cells[0] in ('Name', '') or set(cells[0]) <= set('-: '):
            continue
        name, cat, url, auth, maintainer = cells[:5]
        url = url.strip('` ')
        m = re.match(r'\[(.*?)\]\((.*?)\)', maintainer)
        provider, site = (m.group(1), m.group(2)) if m else (maintainer, '')
        a = auth.lower()
        mode = 'oauth' if 'oauth' in a else 'api_key' if 'key' in a else 'none' if 'open' in a else 'unknown'
        if a.startswith('open'):
            mode = 'none'
        yield entry(name, f'{cat} tools from {provider} through a remote MCP server.', cat, provider, site, url,
                    auth=mode, official=bool(site) and domain(site) == domain(url), source='awesome-remote-mcp-servers')


def from_docker(root):
    for path in sorted(glob.glob(os.path.join(root, 'mcp-registry/servers/*/server.yaml'))):
        d = yaml.safe_load(open(path, encoding='utf-8'))
        about, remote = d.get('about') or {}, d.get('remote') or {}
        title = about.get('title') or d.get('name')
        url = remote.get('url') if d.get('type') == 'remote' else ''
        docs = (d.get('source') or {}).get('project') or ''
        auth = 'oauth' if url and d.get('oauth') else 'api_key' if (d.get('config') or {}).get('secrets') else 'unknown'
        icon = about.get('icon') or ''
        official = 'official' in title.lower() or (bool(url) and domain(https(icon)) == domain(url))
        name = re.sub(r'\s*\((?:Official|Reference)\)|\s+Official$|\s+MCP( Server)?$', '', title)
        provider = urlsplit(docs).path.strip('/').split('/')[0] if 'github.com' in docs else name
        yield entry(name, about.get('description'), (d.get('meta') or {}).get('category'), provider, docs, url, auth=auth,
                    official=official, source='docker/mcp-registry', icon=icon)


def from_mindus(repo):
    tree = ast.parse(open(os.path.join(repo, 'plugins_config.py'), encoding='utf-8').read())
    catalog = next(ast.literal_eval(n.value) for n in tree.body
                   if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'PLUGINS_CATALOG')
    names = {'host': 'hosting-deployment', 'database': 'databases', 'communication': 'communication'}
    for slug, cfg in catalog.items():
        yield entry(f"{cfg['name']} (Mindus plugin)", cfg.get('description'), names.get(cfg.get('category'), cfg.get('category')),
                    cfg['name'], cfg.get('docs_url'), kind='api',
                    auth='oauth' if cfg.get('auth_type') == 'oauth' else 'api_key', official=False, source='Mindus Forge plugins')


def from_awesome(root):
    """Entrées marquées 🎖️ (implémentation officielle selon la liste), réparties entre les catégories."""
    sections, current = {}, None
    for line in open(os.path.join(root, 'awesome-mcp-servers/README.md'), encoding='utf-8'):
        if line.startswith('### '):
            current = re.sub(r'<a[^>]*></a>|[^\w &,-]', '', line[4:]).strip().lower()
            continue
        if not current or current.startswith(SKIP_SECTIONS) or not line.startswith('- [') or '🎖' not in line:
            continue
        m = re.match(r'- \[(.+?)\]\((https://[^)\s]+)\)', line)
        if not m or ' - ' not in line:
            continue
        repo, url = m.group(1), m.group(2)
        rest = line[m.end():]
        rest = re.sub(r'\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)', '', rest)
        description = rest.split(' - ', 1)[1] if ' - ' in rest else ''
        if SPAM.search(repo + ' ' + description) or len(description) < 25:
            continue
        owner, _, name = repo.partition('/')
        name = name or owner
        name = re.sub(r'(?i)[-_ ]?mcp[-_ ]?server$|[-_ ]mcp$|^mcp[-_ ]|^server[-_ ]', '', name) or owner
        if name.lower() in ('mcp', 'server', 'servers', 'releases', 'docs', ''):
            name = owner
        sections.setdefault(current, []).append(entry(
            name.replace('-', ' ').replace('_', ' ').title(), description, current, owner, url, official=True,
            source='awesome-mcp-servers'))
    queues = [sorted(v, key=lambda e: e['name'].lower()) for _, v in sorted(sections.items())]
    while any(queues):
        for q in queues:
            if q:
                yield q.pop(0)


def build(root, repo, total=500):
    out, names, endpoints, slugs = [], set(), set(), set()
    for source in (from_remote_list(root), from_docker(root), from_mindus(repo), from_awesome(root)):
        for e in source:
            if len(out) >= total:
                break
            k = key(e['name'])
            ep = e['endpoint'].rstrip('/').lower()
            if not e['name'] or not e['docs_url'] or k in names or (ep and ep in endpoints):
                continue
            slug = re.sub(r'[^a-z0-9]+', '-', e['name'].lower()).strip('-')[:70] or 'plugin'
            while slug in slugs:
                slug += '-2'
            names.add(k)
            slugs.add(slug)
            if ep:
                endpoints.add(ep)
            out.append({'slug': slug, **e})
    return out


if __name__ == '__main__':
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = build(sys.argv[1], repo_dir, int(sys.argv[3]) if len(sys.argv) > 3 else 500)
    with open(sys.argv[2], 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=0)
    print(len(data), 'entries')
