# auto_translate_templates.py
"""
Script pour automatiser l'ajout de {{ _('...') }} dans les templates HTML.
⚠️ ATTENTION : Fais un commit Git AVANT de lancer ce script.
"""
import os
import re
from bs4 import BeautifulSoup

# Dossier où se trouvent tes templates
TEMPLATES_DIR = 'templates' 

# Balises dont on ne doit PAS traduire le contenu (code, scripts, styles, métadonnées)
IGNORE_TAGS = ['script', 'style', 'code', 'pre', 'meta', 'link', 'title']

def should_translate(text):
    """Vérifie si le texte mérite d'être traduit (pas juste des chiffres ou des symboles)."""
    text = text.strip()
    if not text:
        return False
    # Si le texte contient au moins une lettre, on le traduit
    if re.search(r'[a-zA-Z]', text):
        return True
    return False

def process_file(filepath):
    print(f"🔄 Traitement de : {filepath}")
    
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    # On utilise BeautifulSoup pour parser le HTML proprement
    soup = BeautifulSoup(content, 'html.parser')

    modified = False

    # On parcourt tous les nœuds de texte du document
    for element in soup.find_all(string=True):
        # On ignore les commentaires HTML
        if element.parent.name == 'comment':
            continue
            
        # On ignore les balises script, style, etc.
        if element.parent.name in IGNORE_TAGS:
            continue
            
        # On ignore si le texte contient déjà une syntaxe Jinja {{ }} ou {% %}
        if '{{' in element or '{%' in element:
            continue

        text = element.strip()
        
        if should_translate(text):
            # On remplace le texte par l'appel Jinja {{ _("...") }}
            # On échappe les guillemets doubles pour ne pas casser le HTML
            safe_text = text.replace('"', '\\"')
            new_text = f'{{{{ _("{safe_text}") }}}}'
            
            element.replace_with(new_text)
            modified = True

    if modified:
        # On sauvegarde le fichier modifié
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(str(soup))
        print(f"✅ Fichier modifié : {filepath}")
    else:
        print(f"⏭️ Aucun texte à traduire trouvé : {filepath}")

def main():
    if not os.path.exists(TEMPLATES_DIR):
        print(f"❌ Dossier '{TEMPLATES_DIR}' introuvable.")
        return

    print("🚀 Démarrage de l'auto-traduction des templates...")
    
    count = 0
    # On parcourt tous les fichiers .html du dossier templates
    for root, dirs, files in os.walk(TEMPLATES_DIR):
        for file in files:
            if file.endswith('.html'):
                filepath = os.path.join(root, file)
                process_file(filepath)
                count += 1
                
    print(f"\n🎉 Terminé ! {count} fichiers traités.")

if __name__ == '__main__':
    main()
