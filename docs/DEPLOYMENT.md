# Déploiement sur Internet à 0 €

## Option A (recommandée pour démarrer) : Render + Neon

| Composant | Service | Offre gratuite (vérifiée en décembre 2026) |
|---|---|---|
| Base PostgreSQL | [Neon](https://neon.com) Free | 1 Go par projet, 100 CU-heures/mois, mise en veille après 5 min |
| API FastAPI | [Render](https://render.com) Free web service (Docker) | 512 Mo RAM, 750 h/mois, **mise en veille après 15 min d'inactivité, réveil ≈ 1 min** |
| Interface Next.js | Render Free web service (Docker) | idem |

Étapes :
1. Créer un projet Neon, copier la chaîne de connexion (`postgresql://…?sslmode=require`).
2. Sur Render : *New → Blueprint*, choisir le dépôt GitHub ; `render.yaml` crée `osint-api` et `osint-web`.
3. Renseigner pour `osint-api` : `DATABASE_URL` (Neon), `CORS_ORIGINS` (URL de `osint-web`), clés facultatives.
4. Renseigner pour `osint-web` : `API_URL` = URL publique de l'API (ex. `https://osint-api-xxxx.onrender.com`).
   L'interface appelle `/api/*` sur sa propre origine ; le proxy Next.js relaie vers `API_URL` et y ajoute
   `API_KEY` (recopiée automatiquement depuis `osint-api`) : aucune clé à saisir dans le navigateur.
5. Le conteneur web écoute sur `0.0.0.0:$PORT` (Render fournit `PORT=10000`).

Réveil de l'API : l'interface réveille `osint-api` dès son propre démarrage, affiche un bandeau d'attente et recharge
les données quand l'API répond (jusqu'à 3 minutes). Les lectures sont relancées ; les écritures attendent le réveil et ne
sont jamais envoyées deux fois. La cause exacte d'un échec est dans les journaux Render de `osint-web`.

Lecture des actes : tous les actes de la cible et des sociétés reliées directement à elle sont lus, sans limite de temps. Sur
l'offre gratuite (processeur très partagé) cela peut prendre des heures. Aucune requête web ne dure aussi longtemps : la
lecture se fait dans un processus séparé et l'interface ne demande que l'avancement. Pour que Render n'endorme pas l'API au bout
de 15 minutes, elle s'appelle elle-même toutes les 10 minutes par son adresse publique (`RENDER_EXTERNAL_URL`, fournie par
Render), seulement pendant qu'un travail est en cours. Quotas à surveiller si des lectures tournent jour et nuit : 750 heures par
mois pour l'ensemble des services gratuits Render (au-delà, ils sont suspendus jusqu'au mois suivant), 100 CU-heures chez Neon,
10 000 appels ou 10 000 Mo par jour à l'INPI. Une lecture interrompue par l'un d'eux reprend où elle en était.

Place en base : texte des documents lus plafonné (`DOCUMENT_CACHE_MAX_MB`, 80 Mo), réponses des sources plafonnées
(`HTTP_CACHE_MAX_MB`, 250 Mo), les plus anciennes étant retirées, aussi pendant une longue lecture. Les PDF ne sont jamais conservés.

Limites : réveil lent après inactivité ; une investigation profonde peut durer plusieurs minutes ;
Render déconseille ses instances gratuites pour la production. Render Postgres gratuit expire après 30 jours
(d'où Neon). Vercel Hobby est réservé à un usage non commercial.

## Option B (plus robuste) : VM Oracle Cloud « Always Free » + Docker Compose

VM ARM Ampere gratuite (selon disponibilité régionale ; carte bancaire demandée pour la vérification
d'identité, non débitée en restant dans le périmètre gratuit). Elle permet aussi l'IA locale avec Ollama.

```bash
git clone https://github.com/<compte>/osint-investigator && cd osint-investigator
cp .env.example .env   # PUBLIC_API_URL=https://api.mondomaine.fr, CORS_ORIGINS=https://mondomaine.fr, API_KEY=…
docker compose up -d --build
docker compose --profile ia up -d && docker compose exec ollama ollama pull llama3.1:8b   # IA locale
```

Placer un reverse proxy HTTPS (Caddy) devant les ports 3000 et 8000.

## IA gratuite

| Fournisseur | `LLM_BASE_URL` | Remarque |
|---|---|---|
| Ollama (local) | `http://ollama:11434/v1` | open source, aucune donnée ne sort du serveur ; 8 Go de RAM conseillés |
| Groq | `https://api.groq.com/openai/v1` | offre gratuite limitée en requêtes, modèles Llama open source |
| OpenRouter | `https://openrouter.ai/api/v1` | modèles suffixés `:free`, quotas journaliers |

Sans IA configurée, la plateforme reste entièrement fonctionnelle (synthèse et hypothèses par règles).


## Accès public et garde-fous

- **Limitation par IP** (variables de `osint-api`) : `RATE_INVESTIGATIONS_PER_HOUR` (15), `RATE_SEARCH_PER_MINUTE` (30), `RATE_AI_PER_HOUR` (20). `0` désactive une limite. L'IP réelle est transmise par le proxy du frontend (en-tête `x-osint-client-ip`), cru uniquement avec la clé `API_KEY` partagée.
- **Mémoire** : `MAX_CONCURRENT_INVESTIGATIONS=1` (les suivantes attendent en file), `CONCURRENCY=2` requêtes parallèles par investigation, `MALLOC_ARENA_MAX=2` dans l'image.
- **IA** : `GROQ_API_KEY` suffit (modèle `LLM_MODEL`, par défaut `llama-3.3-70b-versatile`) ; `LLM_BASE_URL`/`LLM_API_KEY` restent prioritaires si renseignés.
- **Redémarrage** : une investigation interrompue reprend seule là où elle s'était arrêtée (2 minutes d'attente au plus après un arrêt brutal).
- **Base de données** : les migrations sont appliquées au démarrage. Elles ne suppriment aucune donnée.


## Comptes et mot de passe

Sans compte, l'application est ouverte à toute personne qui connaît son adresse. Pour la protéger :
1. Render → service `osint-api` → *Environment* : ajouter `ADMIN_EMAIL` et `ADMIN_PASSWORD` (10 caractères minimum).
2. Redéployer : le compte administrateur est créé au démarrage, et l'interface demande alors de se connecter.
3. *Paramètres* → *Comptes utilisateurs* : créer les comptes des autres personnes (mot de passe à leur communiquer).

Sessions de 14 jours (cookie httpOnly signé avec `API_KEY`), mots de passe hachés (scrypt), 8 tentatives de connexion
par quart d'heure et par adresse IP. Les appels directs à l'API avec `API_KEY` (tâches planifiées) restent possibles.
Changer `ADMIN_PASSWORD` ensuite ne modifie pas un compte existant : utiliser *Paramètres* → *Mon compte*.


## Surveillance quotidienne et e-mails d'alerte

L'offre gratuite de Render met l'API en veille après 15 minutes : une tâche de fond interne ne tournerait pas.
La vérification quotidienne est donc lancée par GitHub Actions (gratuit), fichier `.github/workflows/surveillance.yml` :
1. GitHub → dépôt → *Settings* → *Secrets and variables* → *Actions* → *New repository secret* :
   `OSINT_API_URL` (adresse publique de `osint-api`) et `OSINT_API_KEY` (valeur de `API_KEY` de `osint-api` sur Render).
2. Onglet *Actions* → *Surveillance* → *Run workflow* pour un premier essai. Ensuite : chaque jour vers 7 h 15.

Sans ces secrets, la surveillance fonctionne à la demande (bouton « Vérifier maintenant ») et les alertes s'affichent dans l'application.

E-mails (facultatif) : créer un compte gratuit Brevo (300 e-mails/jour), puis renseigner sur `osint-api` :
`SMTP_HOST=smtp-relay.brevo.com`, `SMTP_USER` et `SMTP_PASSWORD` (identifiants SMTP Brevo), `SMTP_FROM` (expéditeur validé
dans Brevo) et `PUBLIC_WEB_URL` (adresse de l'interface, pour le lien dans l'e-mail).
