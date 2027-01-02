"""
job_site_fallbacks.py - Templates HTML de secours pour les sections obligatoires.

Ce module contient les 4 templates de fallback utilisés lorsqu'une section
obligatoire est manquante dans le HTML généré par l'IA :

    1. hero         → Bannière principale avec logo, titre, CTA
    2. description  → Description du poste + localisation + salaire
    3. apply        → Formulaire de candidature complet
    4. footer       → Pied de page avec mention Mindus Forge

Ces templates utilisent des variables au format {{variable}} qui sont
substituées avec les données réelles du job.

Les 4 sections sont TOUJOURS injectées si manquantes, garantissant
que le mini-site contient tous les éléments critiques pour le candidat.
"""

import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


# ============================================================
# TEMPLATE 1 : SECTION HERO
# ============================================================
# Utilisé si la section "hero" est manquante dans le HTML généré.
# Contient : logo entreprise, nom entreprise, tagline, titre du poste,
# localisation, type de contrat, CTA "Postuler maintenant".
# ============================================================

FALLBACK_HERO_TEMPLATE = """
<section data-mf-section="hero" class="mf-hero">
    <div class="mf-hero-container">
        <div class="mf-hero-logo-wrapper">
            {{#if logo_url}}
            <img src="{{logo_url}}" alt="{{company_name}}" class="mf-hero-logo">
            {{else}}
            <div class="mf-hero-logo-placeholder">
                {{company_initial}}
            </div>
            {{/if}}
        </div>
        <div class="mf-hero-content">
            <div class="mf-hero-company">
                <span class="mf-hero-company-name">{{company_name}}</span>
                {{#if company_tagline}}
                <span class="mf-hero-company-tagline">{{company_tagline}}</span>
                {{/if}}
            </div>
            <h1 class="mf-hero-title">{{job_title}}</h1>
            <div class="mf-hero-meta">
                <span class="mf-hero-meta-item">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"></path>
                        <circle cx="12" cy="10" r="3"></circle>
                    </svg>
                    {{location}}
                </span>
                <span class="mf-hero-meta-item">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <rect x="2" y="7" width="20" height="14" rx="2" ry="2"></rect>
                        <path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"></path>
                    </svg>
                    {{job_type}}
                </span>
                <span class="mf-hero-meta-item">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M3 12h18M3 6h18M3 18h18"></path>
                    </svg>
                    {{work_model}}
                </span>
            </div>
            <a href="#apply" class="mf-hero-cta">
                Postuler maintenant
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <line x1="5" y1="12" x2="19" y2="12"></line>
                    <polyline points="12 5 19 12 12 19"></polyline>
                </svg>
            </a>
        </div>
    </div>
</section>
"""


# ============================================================
# TEMPLATE 2 : SECTION DESCRIPTION
# ============================================================
# Utilisé si la section "description" est manquante.
# Contient : description du poste, salaire si visible, responsabilités,
# prérequis, bénéfices.
# ============================================================

FALLBACK_DESCRIPTION_TEMPLATE = """
<section data-mf-section="description" class="mf-description">
    <div class="mf-description-container">
        <div class="mf-description-main">
            <h2 class="mf-section-title">À propos du poste</h2>
            <div class="mf-description-text">
                {{description}}
            </div>
            
            {{#if salary_visible}}
            <div class="mf-salary-box">
                <h3 class="mf-salary-title">Rémunération</h3>
                <p class="mf-salary-value">{{salary_text}}</p>
            </div>
            {{/if}}
            
            {{#if responsibilities_list}}
            <div class="mf-list-section">
                <h3 class="mf-list-title">Responsabilités</h3>
                <ul class="mf-list">
                    {{#each responsibilities_list}}
                    <li>{{this}}</li>
                    {{/each}}
                </ul>
            </div>
            {{/if}}
            
            {{#if requirements_list}}
            <div class="mf-list-section">
                <h3 class="mf-list-title">Prérequis</h3>
                <ul class="mf-list">
                    {{#each requirements_list}}
                    <li>{{this}}</li>
                    {{/each}}
                </ul>
            </div>
            {{/if}}
            
            {{#if benefits_list}}
            <div class="mf-list-section">
                <h3 class="mf-list-title">Bénéfices</h3>
                <ul class="mf-list">
                    {{#each benefits_list}}
                    <li>{{this}}</li>
                    {{/each}}
                </ul>
            </div>
            {{/if}}
        </div>
    </div>
</section>
"""


# ============================================================
# TEMPLATE 3 : SECTION APPLY
# ============================================================
# Utilisé si la section "apply" est manquante.
# Contient : formulaire de candidature complet avec nom, email, CV,
# cover letter, portfolio, linkedin, github, questions custom.
# ============================================================

FALLBACK_APPLY_TEMPLATE = """
<section data-mf-section="apply" class="mf-apply" id="apply">
    <div class="mf-apply-container">
        <div class="mf-apply-header">
            <h2 class="mf-section-title">Postuler à cette offre</h2>
            <p class="mf-apply-subtitle">Remplissez le formulaire ci-dessous pour soumettre votre candidature.</p>
        </div>
        
        <form class="mf-apply-form" action="#" method="post" enctype="multipart/form-data">
            
            <div class="mf-form-row">
                <div class="mf-form-group">
                    <label for="mf-name" class="mf-form-label">
                        Nom complet <span class="mf-required">*</span>
                    </label>
                    <input type="text" id="mf-name" name="name" class="mf-form-input" required>
                </div>
                
                <div class="mf-form-group">
                    <label for="mf-email" class="mf-form-label">
                        Email <span class="mf-required">*</span>
                    </label>
                    <input type="email" id="mf-email" name="email" class="mf-form-input" required>
                </div>
            </div>
            
            {{#if require_cv}}
            <div class="mf-form-group">
                <label for="mf-cv" class="mf-form-label">
                    CV <span class="mf-required">*</span>
                </label>
                <input type="file" id="mf-cv" name="cv" class="mf-form-file" accept=".pdf,.doc,.docx" required>
                <p class="mf-form-help">Formats acceptés : PDF, DOC, DOCX (max 5 MB)</p>
            </div>
            {{/if}}
            
            {{#if require_cover_letter}}
            <div class="mf-form-group">
                <label for="mf-cover-letter" class="mf-form-label">
                    Lettre de motivation <span class="mf-required">*</span>
                </label>
                <textarea id="mf-cover-letter" name="cover_letter" class="mf-form-textarea" rows="5" required></textarea>
            </div>
            {{/if}}
            
            {{#if require_portfolio}}
            <div class="mf-form-group">
                <label for="mf-portfolio" class="mf-form-label">
                    Portfolio <span class="mf-required">*</span>
                </label>
                <input type="url" id="mf-portfolio" name="portfolio" class="mf-form-input" placeholder="https://..." required>
            </div>
            {{/if}}
            
            {{#if require_linkedin}}
            <div class="mf-form-group">
                <label for="mf-linkedin" class="mf-form-label">
                    LinkedIn <span class="mf-required">*</span>
                </label>
                <input type="url" id="mf-linkedin" name="linkedin" class="mf-form-input" placeholder="https://linkedin.com/in/..." required>
            </div>
            {{/if}}
            
            {{#if require_github}}
            <div class="mf-form-group">
                <label for="mf-github" class="mf-form-label">
                    GitHub <span class="mf-required">*</span>
                </label>
                <input type="url" id="mf-github" name="github" class="mf-form-input" placeholder="https://github.com/..." required>
            </div>
            {{/if}}
            
            {{#if custom_questions_list}}
            {{#each custom_questions_list}}
            <div class="mf-form-group">
                <label for="mf-q-{{@index}}" class="mf-form-label">
                    {{this.question}} {{#if this.required}}<span class="mf-required">*</span>{{/if}}
                </label>
                {{#if (eq this.type "textarea")}}
                <textarea id="mf-q-{{@index}}" name="q_{{@index}}" class="mf-form-textarea" rows="3" {{#if this.required}}required{{/if}}></textarea>
                {{else if (eq this.type "select")}}
                <select id="mf-q-{{@index}}" name="q_{{@index}}" class="mf-form-select" {{#if this.required}}required{{/if}}>
                    <option value="">-- Choisir --</option>
                    {{#each this.options}}
                    <option value="{{this}}">{{this}}</option>
                    {{/each}}
                </select>
                {{else}}
                <input type="text" id="mf-q-{{@index}}" name="q_{{@index}}" class="mf-form-input" {{#if this.required}}required{{/if}}>
                {{/if}}
            </div>
            {{/each}}
            {{/if}}
            
            <div class="mf-form-actions">
                <button type="submit" class="submit-btn mf-submit-btn">
                    Envoyer ma candidature
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                        <line x1="22" y1="2" x2="11" y2="13"></line>
                        <polygon points="22 2 15 22 11 13 2 9 22 2"></polygon>
                    </svg>
                </button>
            </div>
            
            <p class="mf-form-privacy">
                En soumettant ce formulaire, vous acceptez que vos données soient traitées conformément au RGPD.
            </p>
        </form>
    </div>
</section>
"""


# ============================================================
# TEMPLATE 4 : SECTION FOOTER
# ============================================================
# Utilisé si la section "footer" est manquante.
# Contient : mention Mindus Forge (si plan gratuit), liens légaux.
# ============================================================

FALLBACK_FOOTER_TEMPLATE = """
<footer data-mf-section="footer" class="mf-footer">
    <div class="mf-footer-container">
        {{#unless remove_watermark}}
        <div class="mf-footer-watermark">
            <span>Publié via</span>
            <a href="https://forge.indpns.com" target="_blank" rel="noopener" class="mf-footer-brand">
                Mindus Forge
            </a>
        </div>
        {{/unless}}
        
        <div class="mf-footer-meta">
            <p class="mf-footer-copyright">
                © {{current_year}} {{company_name}}. Tous droits réservés.
            </p>
            {{#if company_website}}
            <a href="{{company_website}}" target="_blank" rel="noopener" class="mf-footer-link">
                Site web de l'entreprise
            </a>
            {{/if}}
        </div>
    </div>
</footer>
"""


# ============================================================
# CSS GLOBAL POUR LES SECTIONS DE FALLBACK
# ============================================================
# Ce CSS est injecté dans le HTML si une section est ajoutée en fallback.
# Il suit un design moderne et responsive.
# ============================================================

FALLBACK_CSS = """
/* ============================================================
   FALLBACK SECTIONS CSS - Injecté par Mindus Forge
   ============================================================ */

.mf-hero {
    background: linear-gradient(135deg, {{brand_color}} 0%, {{brand_secondary_color}} 100%);
    padding: 80px 24px 60px;
    color: white;
    position: relative;
    overflow: hidden;
}

.mf-hero-container {
    max-width: 1100px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    gap: 32px;
    flex-wrap: wrap;
}

.mf-hero-logo-wrapper {
    flex-shrink: 0;
}

.mf-hero-logo {
    width: 96px;
    height: 96px;
    border-radius: 20px;
    object-fit: cover;
    background: white;
    padding: 8px;
    box-shadow: 0 8px 32px rgba(0, 0, 0, 0.2);
}

.mf-hero-logo-placeholder {
    width: 96px;
    height: 96px;
    border-radius: 20px;
    background: white;
    color: {{brand_color}};
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 40px;
    font-weight: 800;
    box-shadow: 0 8px 32px rgba(0, 0, 0, 0.2);
}

.mf-hero-content {
    flex: 1;
    min-width: 280px;
}

.mf-hero-company {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 12px;
    font-size: 15px;
    opacity: 0.95;
    flex-wrap: wrap;
}

.mf-hero-company-name {
    font-weight: 600;
}

.mf-hero-company-tagline {
    opacity: 0.8;
    font-style: italic;
}

.mf-hero-title {
    font-size: 42px;
    font-weight: 800;
    line-height: 1.15;
    margin-bottom: 16px;
    letter-spacing: -0.5px;
}

.mf-hero-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    margin-bottom: 24px;
    font-size: 14px;
    opacity: 0.95;
}

.mf-hero-meta-item {
    display: inline-flex;
    align-items: center;
    gap: 6px;
}

.mf-hero-cta {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 14px 32px;
    background: white;
    color: {{brand_color}};
    text-decoration: none;
    border-radius: 999px;
    font-weight: 700;
    font-size: 15px;
    transition: transform 0.2s, box-shadow 0.2s;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.15);
}

.mf-hero-cta:hover {
    transform: translateY(-2px);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.25);
}

.mf-description {
    padding: 60px 24px;
    background: white;
}

.mf-description-container {
    max-width: 800px;
    margin: 0 auto;
}

.mf-section-title {
    font-size: 28px;
    font-weight: 700;
    color: #111;
    margin-bottom: 20px;
    letter-spacing: -0.5px;
}

.mf-description-text {
    font-size: 16px;
    line-height: 1.7;
    color: #444;
    margin-bottom: 32px;
    white-space: pre-wrap;
}

.mf-salary-box {
    background: #f8fafc;
    border-left: 4px solid {{brand_color}};
    padding: 20px 24px;
    border-radius: 8px;
    margin-bottom: 32px;
}

.mf-salary-title {
    font-size: 14px;
    font-weight: 600;
    color: #64748b;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    margin-bottom: 6px;
}

.mf-salary-value {
    font-size: 22px;
    font-weight: 700;
    color: #111;
    margin: 0;
}

.mf-list-section {
    margin-bottom: 32px;
}

.mf-list-title {
    font-size: 18px;
    font-weight: 700;
    color: #111;
    margin-bottom: 12px;
}

.mf-list {
    list-style: none;
    padding: 0;
    margin: 0;
}

.mf-list li {
    position: relative;
    padding: 8px 0 8px 28px;
    font-size: 15px;
    line-height: 1.6;
    color: #444;
}

.mf-list li::before {
    content: "";
    position: absolute;
    left: 0;
    top: 15px;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: {{brand_color}};
}

.mf-apply {
    padding: 60px 24px;
    background: #f8fafc;
}

.mf-apply-container {
    max-width: 700px;
    margin: 0 auto;
}

.mf-apply-header {
    text-align: center;
    margin-bottom: 40px;
}

.mf-apply-subtitle {
    color: #64748b;
    font-size: 15px;
    margin: 0;
}

.mf-apply-form {
    background: white;
    padding: 40px;
    border-radius: 16px;
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.06);
}

.mf-form-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
}

@media (max-width: 640px) {
    .mf-form-row {
        grid-template-columns: 1fr;
    }
}

.mf-form-group {
    margin-bottom: 20px;
}

.mf-form-label {
    display: block;
    font-size: 14px;
    font-weight: 600;
    color: #111;
    margin-bottom: 8px;
}

.mf-required {
    color: #ef4444;
}

.mf-form-input,
.mf-form-textarea,
.mf-form-select {
    width: 100%;
    padding: 12px 16px;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    font-size: 15px;
    font-family: inherit;
    transition: border-color 0.2s, box-shadow 0.2s;
    background: white;
}

.mf-form-input:focus,
.mf-form-textarea:focus,
.mf-form-select:focus {
    outline: none;
    border-color: {{brand_color}};
    box-shadow: 0 0 0 3px {{brand_color}}20;
}

.mf-form-textarea {
    resize: vertical;
    min-height: 100px;
}

.mf-form-file {
    width: 100%;
    padding: 10px 16px;
    border: 2px dashed #e2e8f0;
    border-radius: 10px;
    font-size: 14px;
    background: #f8fafc;
    cursor: pointer;
}

.mf-form-help {
    font-size: 12px;
    color: #94a3b8;
    margin-top: 6px;
}

.mf-form-actions {
    margin-top: 24px;
}

.mf-submit-btn {
    width: 100%;
    padding: 16px 32px;
    background: {{brand_color}};
    color: white;
    border: none;
    border-radius: 12px;
    font-size: 16px;
    font-weight: 700;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    transition: opacity 0.2s, transform 0.2s;
}

.mf-submit-btn:hover {
    opacity: 0.9;
    transform: translateY(-2px);
}

.mf-form-privacy {
    font-size: 12px;
    color: #94a3b8;
    text-align: center;
    margin-top: 20px;
}

.mf-footer {
    padding: 40px 24px;
    background: #111;
    color: #94a3b8;
    text-align: center;
}

.mf-footer-container {
    max-width: 1100px;
    margin: 0 auto;
}

.mf-footer-watermark {
    margin-bottom: 20px;
    font-size: 14px;
}

.mf-footer-brand {
    color: {{brand_color}};
    text-decoration: none;
    font-weight: 700;
    margin-left: 4px;
}

.mf-footer-brand:hover {
    text-decoration: underline;
}

.mf-footer-meta {
    display: flex;
    justify-content: center;
    align-items: center;
    gap: 16px;
    flex-wrap: wrap;
    font-size: 13px;
}

.mf-footer-copyright {
    margin: 0;
}

.mf-footer-link {
    color: {{brand_color}};
    text-decoration: none;
}

.mf-footer-link:hover {
    text-decoration: underline;
}

@media (max-width: 640px) {
    .mf-hero {
        padding: 60px 20px 40px;
    }
    .mf-hero-title {
        font-size: 28px;
    }
    .mf-hero-container {
        flex-direction: column;
        align-items: flex-start;
        gap: 20px;
    }
    .mf-apply-form {
        padding: 24px;
    }
    .mf-section-title {
        font-size: 22px;
    }
}
"""


# ============================================================
# FONCTION DE CONSTRUCTION DU CONTEXTE POUR LES TEMPLATES
# ============================================================

def build_template_context(job_data: Dict[str, Any], config: Dict[str, Any] = None) -> Dict[str, Any]:
    """
    Construit le dictionnaire de contexte pour la substitution des templates.
    
    Args:
        job_data: Dictionnaire contenant les données du job
        config: Configuration optionnelle (couleurs, options)
    
    Returns:
        Dict avec toutes les variables nécessaires aux templates
    """
    if config is None:
        config = {}
    
    # Extraire les valeurs avec valeurs par défaut
    company_name = job_data.get('company_name') or 'Entreprise'
    job_title = job_data.get('title') or 'Poste'
    location = job_data.get('location') or 'Non spécifié'
    work_model = job_data.get('work_model') or 'On-site'
    job_type = job_data.get('job_type') or 'Full-time'
    description = job_data.get('description') or ''
    company_tagline = job_data.get('company_tagline') or ''
    company_website = job_data.get('company_website') or ''
    
    # Logo : on cherche dans les médias ou company_logo_url
    logo_url = None
    if job_data.get('media_by_type'):
        logo_media = job_data['media_by_type'].get('logo')
        if logo_media:
            logo_url = logo_media.get('image_url')
    if not logo_url:
        logo_url = job_data.get('company_logo_url')
    
    # Salaire
    salary_visible = job_data.get('salary_visible', True)
    salary_text = "Non spécifié"
    if salary_visible:
        salary_min = job_data.get('salary_min')
        salary_max = job_data.get('salary_max')
        salary_currency = job_data.get('salary_currency', 'USD')
        
        if salary_min and salary_max:
            salary_text = f"{salary_min} - {salary_max} {salary_currency}"
        elif salary_min:
            salary_text = f"À partir de {salary_min} {salary_currency}"
        elif salary_max:
            salary_text = f"Jusqu'à {salary_max} {salary_currency}"
    
    # Responsabilités / Prérequis / Bénéfices
    responsibilities_list = job_data.get('responsibilities') or []
    requirements_list = job_data.get('requirements') or []
    benefits_list = job_data.get('benefits') or []
    
    # Formulaire de candidature
    require_cv = job_data.get('require_cv', False)
    require_cover_letter = job_data.get('require_cover_letter', False)
    require_portfolio = job_data.get('require_portfolio', False)
    require_linkedin = job_data.get('require_linkedin', False)
    require_github = job_data.get('require_github', False)
    custom_questions_list = job_data.get('custom_questions') or []
    
    # Branding
    brand_color = config.get('brand_color') or job_data.get('brand_color') or '#0a66c2'
    brand_secondary_color = config.get('brand_secondary_color') or job_data.get('brand_secondary_color') or '#f3f4f6'
    
    # Watermark
    remove_watermark = config.get('remove_watermark', False)
    
    # Année courante
    from datetime import datetime
    current_year = datetime.utcnow().year
    
    return {
        'company_name': company_name,
        'company_initial': company_name[0].upper() if company_name else 'C',
        'company_tagline': company_tagline,
        'company_website': company_website,
        'job_title': job_title,
        'location': location,
        'work_model': work_model,
        'job_type': job_type,
        'description': description,
        'logo_url': logo_url,
        'salary_visible': salary_visible,
        'salary_text': salary_text,
        'responsibilities_list': responsibilities_list,
        'requirements_list': requirements_list,
        'benefits_list': benefits_list,
        'require_cv': require_cv,
        'require_cover_letter': require_cover_letter,
        'require_portfolio': require_portfolio,
        'require_linkedin': require_linkedin,
        'require_github': require_github,
        'custom_questions_list': custom_questions_list,
        'brand_color': brand_color,
        'brand_secondary_color': brand_secondary_color,
        'remove_watermark': remove_watermark,
        'current_year': current_year,
    }


def get_all_fallback_templates() -> Dict[str, str]:
    """
    Retourne tous les templates de fallback dans un dictionnaire.
    
    Returns:
        Dict avec les clés 'hero', 'description', 'apply', 'footer', 'css'
    """
    return {
        'hero': FALLBACK_HERO_TEMPLATE,
        'description': FALLBACK_DESCRIPTION_TEMPLATE,
        'apply': FALLBACK_APPLY_TEMPLATE,
        'footer': FALLBACK_FOOTER_TEMPLATE,
        'css': FALLBACK_CSS,
    }


__all__ = [
    'FALLBACK_HERO_TEMPLATE',
    'FALLBACK_DESCRIPTION_TEMPLATE',
    'FALLBACK_APPLY_TEMPLATE',
    'FALLBACK_FOOTER_TEMPLATE',
    'FALLBACK_CSS',
    'build_template_context',
    'get_all_fallback_templates',
]
