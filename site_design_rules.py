"""
site_design_rules.py
====================
Règles de structure et de design pour que l'IA génère TOUJOURS des sites professionnels
(barre de navigation horizontale, menu burger mobile, hero soigné, sections, footer...).

Utilisé par :
  - hosting_intent.STATIC_SITE_RULES  (génération Forge + mise en ligne)
  - chat_engine.MINDUS_FORGE_SYSTEM_PROMPT  (génération depuis le chat + deploy_website)
"""

PRO_SITE_STRUCTURE = """
## STRUCTURE PROFESSIONNELLE OBLIGATOIRE (chaque site généré doit la respecter)

### 1. Base technique
- <html lang="..."> dans la langue de la demande ; <meta charset>, <meta name="viewport" content="width=device-width, initial-scale=1">, <title> et <meta name="description"> pertinents.
- Balises sémantiques : <header>, <nav>, <main>, <section id="...">, <footer>. Une seule <h1>.
- Design mobile-first, responsive (points de rupture ~768px et ~1024px). Aucun défilement horizontal.
- Variables CSS dans :root : 1 couleur principale, 1 couleur d'accent, fond, texte (contraste lisible). Maximum 2 polices (Google Fonts + police système de secours).
- `scroll-behavior: smooth` et `scroll-margin-top` sur les sections pour que le menu sticky ne les cache pas.

### 2. En-tête / navigation (le point le plus important)
- <header> sticky en haut : logo ou nom à GAUCHE, liens de navigation en BARRE HORIZONTALE à droite, bouton d'appel à l'action (ex. « Réserver », « Contact ») en bout de barre. Hauteur ~64–72px, fond opaque ou flou, ombre légère.
- Site d'UNE page : les liens sont des ancres (#accueil, #menu, #horaires, #contact...) qui correspondent EXACTEMENT aux id des sections. Site MULTI-PAGES : les liens pointent vers les pages (index.html, menu.html, contact.html...), même en-tête sur toutes les pages.
- Sur mobile (< 768px) : la barre horizontale est remplacée par un bouton burger (☰ / ✕, aria-label, aria-expanded). Le menu est MASQUÉ par défaut, s'ouvre en panneau/déroulant sous l'en-tête, et se referme au clic sur un lien (JavaScript). Ne JAMAIS afficher la liste de liens en grand bloc vertical au chargement.

### 3. Section héros (accueil)
- Pleine largeur, hauteur ~70–90vh, contenu centré ou à gauche : titre <h1> fort, sous-titre, 1 à 2 boutons (principal + secondaire).
- Fond TOUJOURS travaillé : dégradé CSS aux couleurs de la marque, ou image (URL) AVEC un fond de couleur de repli et une surcouche sombre/colorée pour garder le texte lisible. Jamais de fond gris uni ni de texte peu contrasté.

### 4. Sections de contenu
- Conteneur centré (max-width ~1100px, padding horizontal 20px), espacement vertical 64–80px, fonds alternés (clair / teinté) pour rythmer la page.
- Titre de section centré + courte phrase d'intro, puis contenu en grille CSS (`grid-template-columns: repeat(auto-fit, minmax(240px, 1fr))`) avec cartes (rayon de bordure cohérent, ombre douce, effet au survol).
- Contenu réel et crédible (jamais de lorem ipsum), adapté au type de site :
  • Restaurant : à propos, plats/menu avec prix, horaires, réservation, adresse + téléphone.
  • Portfolio : galerie en grille, à propos, services, contact.
  • Landing page d'application : fonctionnalités, aperçu (mockup en CSS/SVG), témoignages, tarifs, FAQ, appel à l'action final.
  • Entreprise / service : services, à propos, chiffres clés, équipe, témoignages, contact.
- Formulaire de contact avec <label> visibles, champs bien espacés et bouton d'envoi.

### 5. Barre latérale (seulement si le projet est une application, un tableau de bord, une documentation ou un espace admin)
- Sidebar fixe à GAUCHE (~240px) avec logo, liens avec icônes, section active mise en évidence ; barre horizontale supérieure (titre de page, recherche, profil) ; zone de contenu à droite.
- Sur mobile, la sidebar devient un tiroir (drawer) ouvert par un bouton burger, avec fond assombri.
- Pour un site vitrine, NE PAS mettre de sidebar : barre horizontale uniquement.

### 6. Pied de page
- <footer> sombre ou teinté, 3 à 4 colonnes (marque + courte description, liens rapides, contact : adresse / téléphone / e-mail, réseaux sociaux ou horaires), puis ligne de copyright avec l'année générée en JavaScript. Les colonnes s'empilent proprement sur mobile.

### 7. Finition
- Boutons avec états :hover et :focus-visible, transitions ~0.2s, tailles tactiles ≥ 44px.
- Titres fluides (`font-size: clamp(...)`), interligne confortable (~1.6) pour le texte.
- Images : au moins 5 photos <img> en ligne qui CORRESPONDENT AU SUJET du site (https://loremflickr.com/LARGEUR/HAUTEUR/mot1,mot2?lock=N — mots-clés ANGLAIS du sujet, N différent à chaque image), toujours avec alt, width, height ; icônes : <i class="bi bi-NOM"></i> (Bootstrap Icons en ligne), jamais d'emoji.
- Animations discrètes seulement (apparition au défilement avec IntersectionObserver, facultatif).
"""


PRO_SITE_BLUEPRINT = """
## CONTENU : 6 SECTIONS PAR PAGE (OBLIGATOIRE)
Dans <main>, CHAQUE page contient AU MINIMUM 6 sections distinctes, chacune avec un titre (h2), un sur-titre (.eyebrow), une intro (.section-head) et un vrai contenu :
- Page d'ACCUEIL : (1) héros plein écran avec photo, titre, sous-titre, 2 boutons ; (2) présentation / à propos (texte + photo en .grid-2) ; (3) 3 à 6 services / produits / plats en cartes (.card avec photo ou icône) ; (4) points forts ou chiffres clés (.stats) ou étapes (.steps) ; (5) témoignages (3 .testimonial avec étoiles) ou galerie photo ; (6) bandeau d'appel à l'action (.cta-band) — puis le pied de page.
- Pages SECONDAIRES (menu, services, galerie, à propos, contact...) : (1) petit héros .page-hero avec titre ; puis au moins 5 autres sections propres à la page (listes de cartes, tableau de tarifs, galerie, équipe, FAQ en <details>, carte d'horaires, formulaire + coordonnées, bandeau CTA...).
- Landing page (une seule page demandée) : 6 à 8 sections reliées par des ancres.
- JAMAIS de section vide, de titre sans contenu ni de lorem ipsum : écris des textes concrets (noms, prix, horaires, adresses plausibles, chiffres, citations de clients avec prénom).

## PLANS DE SITE SELON LE SUJET (choisis celui qui correspond, adapte les noms de pages)
- Restaurant / café / traiteur : index (héros, notre histoire, plats vedettes, ambiance galerie, avis, réservation CTA) · menu.html (entrées, plats, desserts, boissons avec prix, allergènes, formules) · galerie.html · apropos.html (chef, équipe, valeurs) · contact.html (formulaire de réservation, horaires, adresse, plan, FAQ).
- Plateforme de formation / cybersécurité / école : index · cours.html (catalogue en cartes avec niveau, durée, prix) · parcours.html (étapes) · tarifs.html · apropos.html · contact.html ; simule inscription/connexion/progression en localStorage.
- Entreprise / agence / freelance : index · services.html · realisations.html · apropos.html (équipe, chiffres) · contact.html.
- Boutique / e-commerce : index · produits.html (grille filtrable en JS) · produit.html · panier.html (localStorage) · contact.html.
- Hôtel / voyage / immobilier : index · chambres-ou-offres.html · galerie.html · services.html · contact.html.
- Santé / beauté / sport : index · prestations.html · equipe.html · tarifs.html · contact.html (prise de rendez-vous simulée).
- Association / ONG / portfolio : index · projets.html · apropos.html · actualites.html · contact.html.
Par défaut : index + 3 ou 4 autres pages (5 pages au total).

## FORMULAIRES PROFESSIONNELS (OBLIGATOIRE sur la page contact/réservation/inscription)
- Utilise le modèle .form-card > form > .form-grid > .field (label + champ + .hint) du mémo : labels visibles, placeholders réalistes, attributs required / type=email / type=tel / minlength / autocomplete, case de consentement, champ anti-spam .hp, bouton .btn-primary avec icône.
- Le formulaire correspond au sujet : restaurant = réservation (date, heure, personnes, allergies) ; formation = inscription (niveau, session) ; entreprise = demande de devis (service, budget, délai) ; boutique = contact + newsletter.
- Place aussi une newsletter (.newsletter) dans le pied de page ou une section dédiée, et à côté du formulaire : coordonnées (bi-geo-alt, bi-telephone, bi-envelope, bi-clock), horaires, réseaux sociaux (bi-instagram...).
- Aucun envoi réel (site statique) : kit.js affiche la validation et la confirmation ; ne touche pas au JavaScript du formulaire.

## ICÔNES (OBLIGATOIRE)
Uniquement des icônes vectorielles chargées en ligne : <i class="bi bi-NOM"></i> (Bootstrap Icons, chargé automatiquement). Jamais d'emoji, jamais d'icône dessinée à la main, jamais de fichier image local pour une icône. Chaque carte de service/avantage a son icône dans <span class="icon">.

## STYLE VISUEL PROFESSIONNEL
- Choisis une identité cohérente propre au sujet (couleur principale + accent adaptés : ex. restaurant caribéen = turquoise/corail/jaune soleil ; cybersécurité = bleu nuit/vert néon ; santé = bleu clair/vert).
- Titres expressifs (pas « Bienvenue »), boutons clairs (.btn), cartes régulières, beaucoup d'air, alternance de fonds (.section / .section-alt), 1 section sombre (.section-dark) ou bandeau CTA coloré.
- Chaque image est dans un conteneur aux proportions fixes (aspect-ratio) avec object-fit:cover : AUCUNE image ne dépasse son conteneur ni l'écran. Les photos de héros sont des <img class="hero-img"> à l'intérieur de section.hero (jamais une <img> libre de 1600px dans le flux de la page).
- Les images doivent CORRESPONDRE AU SUJET (un restaurant montre de la nourriture, pas un monument) : utilise des mots-clés anglais précis du sujet dans l'URL.
"""

PRO_IMAGE_RULE = (
    "IMAGES (OBLIGATOIRE) : au moins 5 images <img> en tout (héros, cartes, galerie, à propos...), chargées EN LIGNE. "
    "Tu n'écris JAMAIS de fichier image local (.jpg, .png...). La SEULE source autorisée est : "
    "https://loremflickr.com/LARGEUR/HAUTEUR/mot1,mot2?lock=N  — mot1,mot2 = 1 à 2 mots-clés ANGLAIS du sujet de l'image "
    "(restaurant: food,restaurant / plat: seafood,dish / plage: caribbean,beach / formation: classroom,students / cyber: hacker,security / bureau: office,team), "
    "N = un numéro DIFFÉRENT pour chaque image (lock=1, lock=2, lock=3...). "
    "Ex. https://loremflickr.com/1600/900/caribbean,restaurant?lock=1 (héros) · https://loremflickr.com/800/600/seafood,dish?lock=2 (carte). "
    "Chaque <img> a : alt descriptif, width, height, loading=\"lazy\" (sauf le héros). Icônes : uniquement <i class=\"bi bi-NOM\"></i> (jamais d'emoji)."
)
