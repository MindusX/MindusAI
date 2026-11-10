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
- Images : au moins 5 photos <img> en ligne (https://picsum.photos/seed/MOT/LARGEUR/HAUTEUR, MOT différent à chaque image), toujours avec alt, width, height, object-fit:cover et fond de couleur de repli ; logos et icônes en SVG inline.
- Animations discrètes seulement (apparition au défilement avec IntersectionObserver, facultatif).
"""
