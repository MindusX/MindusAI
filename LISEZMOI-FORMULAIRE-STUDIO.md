# Formulaire de contact Studio INDPNS → e-mail (via Mindus Forge)

Le formulaire de https://studio.indpns.com envoie le message à Mindus Forge (https://forge.indpns.com), qui l'enregistre
en base puis te l'envoie par e-mail avec l'API Brevo déjà configurée. Le visiteur reste sur la page Studio : il voit
« Votre demande a été envoyée » sans changer d'adresse.

```
Visiteur ── Studio (site statique) ── POST /api/forms/studio/contact ──► Forge ──► base (form_submissions)
                                                                           └──► Brevo ──► ta boîte e-mail
```

En répondant à l'e-mail reçu, tu écris directement au client (l'adresse du client est en « Répondre à »).

## 1. Ce que contient ce paquet

| Dossier | Fichier | Rôle |
|---|---|---|
| `forge/` | `studio_contact_routes.py` | **Nouveau** — adresse /api/forms/<site>/contact, sécurité, e-mails |
| `forge/` | `models_forms.py` | **Nouveau** — table `form_submissions` (chaque message est gardé avant l'envoi) |
| `forge/` | `app.py` | Modifié — enregistre le nouveau module (6 lignes ajoutées) |
| `forge/` | `mailer.py` | Modifié — ajoute « Répondre à » (Brevo, Resend, SMTP) ; le reste est inchangé |
| `forge/` | `tests/test_studio_contact.py` | **Nouveau** — 19 tests automatiques |
| `forge/` | `.env.forms.example`, `requirements.txt` | Variables à ajouter / dépendances (inchangées) |
| `studio/site/` | `assets/js/config.js` | Modifié — adresse du backend |
| `studio/site/` | `assets/js/forms.js` | Modifié — envoi JSON, réveil du backend, nouvelle tentative, délai max 25 s |
| `studio/site/` | `_headers` | Modifié — autorise forge.indpns.com (utile si le site passe sur Cloudflare) |

Aucune nouvelle librairie à installer.

## 2. Mise en ligne (dans cet ordre)

1. **Forge** : copie les fichiers du dossier `forge/` dans ton projet (mêmes noms, même endroit) et pousse sur Git.
2. **Render → Forge → Environment** : ajoute les variables de `.env.forms.example`. Au minimum :
   - `FORMS_STUDIO_TO` = l'adresse qui doit recevoir les messages.
3. Redéploie Forge. Dans les journaux, tu dois voir :
   `✉️ Blueprint formulaires de contact enregistré (/api/forms/<site>/contact — Studio INDPNS)`
4. **Studio** : remplace les 3 fichiers du dossier `studio/site/` et redéploie le site.
5. **Test réel** : ouvre https://studio.indpns.com/contact, envoie un message, vérifie ta boîte (et les spams).

Test sans le site (depuis un terminal), après avoir mis `FORMS_ALLOW_NO_ORIGIN=1` le temps du test :

```
curl -i -X POST https://forge.indpns.com/api/forms/studio/contact \
  -H "Content-Type: application/json" \
  -d '{"name":"Test","email":"test@example.com","description":"Message de test pour vérifier la réception.","consent":true}'
```

## 3. Sécurité intégrée

- Seul https://studio.indpns.com peut appeler l'adresse (en-tête Origin vérifié, sinon 403).
- Champ piège anti-robot : rempli → réponse « ok » silencieuse, rien n'est envoyé.
- Limites : 5 messages par visiteur et par 10 min, 3 par adresse e-mail et par heure, 120 par heure au total.
  Elles sont comptées par worker (Forge en a 2) : le plafond réel peut aller jusqu'au double.
- Champs nettoyés et plafonnés (message : 3 000 caractères max) ; en-têtes d'e-mail protégés contre l'injection.
- L'adresse IP n'est jamais stockée en clair (empreinte hachée seulement).
- Aucune clé secrète dans le site Studio : la clé Brevo reste dans les variables de Render.

## 4. Retrouver les messages

Chaque message est dans la table `form_submissions` (créée automatiquement au premier envoi), avec un statut :
`sent` (e-mail parti) ou `failed` (e-mail refusé : le message n'est pas perdu).

```sql
SELECT id, created_at, name, email, status FROM form_submissions ORDER BY id DESC LIMIT 20;
SELECT * FROM form_submissions WHERE status = 'failed';
-- Nettoyage (ex. conserver 12 mois) — à indiquer dans la politique de confidentialité :
DELETE FROM form_submissions WHERE created_at < now() - interval '12 months';
```

Pense à renseigner la durée de conservation (`legal.retention`) dans `studio/site/assets/js/config.js`.

## 5. Si ça ne marche pas

| Ce que tu vois | Cause probable |
|---|---|
| Studio affiche « n'a pas pu être envoyé » avec les boutons e-mail / WhatsApp | Forge injoignable ou erreur ci-dessous : regarde les journaux Forge |
| 403 `origin_not_allowed` | `FORMS_STUDIO_ORIGINS` ne contient pas exactement `https://studio.indpns.com` (sans `/` final) |
| 503 `not_configured` | `FORMS_STUDIO_TO` (ou `ADMIN_EMAIL`) manquant |
| 502 `mail_failed` | Brevo refuse : `BREVO_API_KEY` ou expéditeur `MAIL_FROM` non validé dans Brevo (le message reste en base, statut `failed`) |
| 429 `rate_limited` | Trop d'envois : attendre, ou augmenter `FORMS_RATE_*` |
| 400 `invalid` | Champ invalide (nom, e-mail, message d'au moins 10 caractères, consentement) |

## 6. Ajouter un autre site plus tard (Market, Pay…)

Sans modifier le code : ajoute dans Render `FORMS_EXTRA_SITES=market`, puis `FORMS_MARKET_TO` et
`FORMS_MARKET_ORIGINS=https://market.indpns.com`. Le site appelle alors `/api/forms/market/contact` avec les mêmes champs.

## 7. Tests

```
python -m unittest tests.test_studio_contact -v
```

Ils vérifient : envoi et « Répondre à », enregistrement, échec d'e-mail, origine refusée, piège anti-robot,
validation, injection d'en-têtes, limites de débit, accusé de réception, pré-requêtes CORS et ajout d'un site.
