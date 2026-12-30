# Architecture technique

```
┌────────────────────────┐   HTTPS/JSON   ┌───────────────────────────────────────────────┐
│ Frontend Next.js       │ ─────────────▶ │ API FastAPI                                     │
│ - tableau de bord      │                │  api/routes.py        REST /api/*               │
│ - fiches, graphe,      │ ◀───────────── │  services/investigation.py  moteur en cascade   │
│   finances, timeline   │   PDF          │  services/redflags.py       88 règles           │
└────────────────────────┘                │  services/financial.py      audit pluriannuel   │
                                          │  services/ai.py             IA optionnelle      │
                                          │  services/report.py         HTML → PDF          │
                                          │  services/http.py           cache, quotas       │
                                          │  connectors/*               sources publiques   │
                                          └──────────────┬──────────────────────────────────┘
                                                         │ SQLAlchemy
                                                 ┌───────▼────────┐
                                                 │ PostgreSQL     │
                                                 └────────────────┘
```

## Modèle de données (`backend/app/models.py`)

| Table | Rôle |
|---|---|
| `investigations` | requête, profondeur, options, statut, progression, journal, synthèse |
| `source_records` | **traçabilité** : connecteur, URL, date, code HTTP, SHA-256, extrait de réponse |
| `entities` | nœuds du graphe : `company` (clé `company:SIREN`) ou `person` (clé `person:NOM\|PRENOM\|AAAA-MM`) |
| `relations` | arêtes : dirigeant, dirigeant_pm, ancien_dirigeant, commissaire_aux_comptes, adresse_partagee… |
| `events` | chronologie (création, annonces BODACC, établissements, périodes Sirene) |
| `financials` | un exercice par entité (ratios INPI/BCE), bilan social et consolidé |
| `red_flags` | signal, gravité, confiance, justificatifs, sources |
| `documents` | bibliothèque : annonces BODACC, presse, décisions, actes et comptes INPI |
| `http_cache` | cache persistant des réponses (24 h par défaut, réglable par source), copies de secours |
| `document_files`, `document_pages` | actes et comptes déjà lus : empreinte SHA-256 par adresse, texte et OCR page par page (compressés) |
| `investigation_checkpoints` | point de reprise d'une investigation, effacé quand elle se termine |

Le schéma est versionné par Alembic (`backend/app/migrations`) et mis à jour au démarrage (`init_db`), y compris sur une base
antérieure aux migrations. Nouvelle évolution : modifier `models.py`, puis ajouter un fichier dans `migrations/versions`. Le type JSON bascule automatiquement en JSONB sous PostgreSQL.

## Moteur d'investigation en cascade

1. **Résolution** : SIREN/SIRET direct, sinon recherche plein texte (Annuaire des entreprises).
2. **Entreprise racine** : identité, siège, dirigeants (RNE), comptes publics, annonces BODACC complètes,
   historique Sirene et établissements (si clé INSEE), composition et documents RNE (si compte INPI).
3. **Adresses partagées** : recherche géographique (rayon 50 m) puis égalité stricte de l'adresse normalisée.
4. **Cascade par niveaux** (profondeur 0 à 3, plafond `MAX_ENTITIES`, réglable au lancement jusqu'à `MAX_ENTITIES_LIMIT`) :
   - plafond atteint : ce qui a été écarté est compté et signalé en tête du dossier et dans le rapport ;
   - société que l'Annuaire n'a pas servie : redemandée une fois à la fin du niveau ;
   - personne → autres mandats via recherche `nom + prénom + mois de naissance`, puis vérification que la
     personne retrouvée dans chaque société a **la même clé** (sinon homonyme écarté) ;
   - dirigeant personne morale → société liée (holding, associée), développée au niveau suivant ;
   - les commissaires aux comptes sont reliés mais jamais développés.
5. **Déduplication** par clé d'entité, relations uniques (source, cible, type, qualité).
6. **Presse et justice** (`services/press_search.py`) : Google Actualités et GDELT sur l'entreprise, son SIREN et ses 3 principaux dirigeants (requêtes seules et croisées « dirigeant + société »), ou sur la personne étudiée et ses sociétés ; fusion, score de pertinence et risque d'homonymie fondé sur le titre. Judilibre si compte PISTE.
7. **Red flags**, **score de risque** (voir plus bas), **synthèse** (IA ou règles).

## File d'attente, transactions et reprise

- **File** (`services/jobs.py`) : tenue dans PostgreSQL, sans service supplémentaire. Une instance prend une investigation avec un
  bail de 2 minutes, renouvelé toutes les 30 secondes. Bail expiré : l'instance a disparu, l'investigation est reprise.
- **Transactions** (`services/tx.py`) : aucune transaction ne reste ouverte pendant un appel réseau, un OCR ou un appel à l'IA. Une
  écriture interrompue par une coupure de la base est rejouée une fois.
- **Reprise** (`services/resume.py`) : l'investigation est une suite d'étapes nommées. Chaque étape, chaque société et chaque acte
  lu sont enregistrés aussitôt ; la reprise repart de la première étape inachevée. Après `RESUME_MAX_ATTEMPTS` reprises sans
  avancée, l'investigation passe en erreur. Une étape facultative en échec est signalée et « Reprendre » ne refait qu'elle.

- **Requêtes en avance** (`services/ahead.py`) : les listes de l'AMF et de la H2A, longues à obtenir et indépendantes de la cible, sont
  demandées dès le départ et lues en fin de parcours. Seules les écritures en base restent séquentielles.

## Lecture des documents et mémoire

- **Cache des documents** (`services/doc_cache.py`, `services/page_store.py`) : la lecture brute est conservée page par page, pas son
  interprétation. Une règle modifiée s'applique donc aux documents déjà lus, sans nouvel OCR. Une lecture coupée est complétée, pas
  recommencée. Si la reconnaissance elle-même change (résolution, prétraitement), incrémenter `ENGINE` : tout est relu.
- **Lecture sans limite** (`services/act_reading.py`) : `publish` rend les premiers résultats consultables, puis tous les actes sont
  lus et `follow_acts` refait la cascade et les contrôles si les actes ont révélé de nouvelles entités. L'avancement tient dans la
  ligne `lecture` de `investigation_checkpoints`, servie par `/suivi` ; les lectures complètes par `/actes`. La lecture cède la
  place (`GiveWay`) à une investigation sans premiers résultats ou à une lecture plus courte (`jobs.should_give_way`).
- **Images** (`clean_scan` dans `services/ocr.py`) : points parasites retirés, fond éclairci, page redressée avant Tesseract.
- **Rapport PDF** (`services/pdf_parts.py`) : mis en page partie par partie, puis assemblé et numéroté. Une partie commence à chaque
  repère `<!-- partie -->` du modèle, toujours placé en début de page.
- **Partage de la mémoire** (`services/memory.py`) : un seul document lu ou rapport mis en page à la fois, et un rapport ne démarre que
  s'il tient dans `MEMORY_LIMIT_MB`. Au-delà de 45 secondes d'attente, l'utilisateur est invité à réessayer.

## Score de risque (`services/scoring.py`)

Force d'un signal = poids de sa gravité (critique 60 %, élevé 30 %, modéré 12 %, faible 3 %) × confiance × proximité avec la cible
(100 %, puis 50 %, 25 %, 12 %). Les signaux sont pris du plus fort au plus faible, et chacun ajoute sa force appliquée à la marge
restant jusqu'à 100. La même règle répétée compte moitié moins à chaque fois. Sans signal critique ou élevé, le score est
plafonné à 40. Une source essentielle sans réponse rend le score « incomplet ». La somme des points affichés est le score.

## Client HTTP (`services/http.py`)

- Client `httpx.AsyncClient` partagé (keep-alive).
- Politique par source (`services/sources.py`) : nombre d'essais, attente exponentielle, durée de cache, mise en pause d'une source
  en panne, copie de secours datée. L'état de chaque source est conservé avec l'investigation et affiché.
- Limitation de débit par hôte (`HOST_MIN_INTERVAL`) calée sur les quotas publiés (INSEE 30/min, GDELT 1/5 s…).
- Cache persistant en base : réduit la consommation des quotas gratuits. Purgé après chaque investigation (âge et volume).

## Ajouter une source

Créer une sous-classe de `connectors.base.Connector` (métadonnées d'accès, `is_configured()`, méthodes
asynchrones renvoyant des `ConnectorResult`), l'enregistrer dans `connectors/registry.py`, puis l'appeler
depuis le moteur. Exemple : `connectors/pappers.py` (payant, désactivé sans clé).

## Sécurité

- `API_KEY` : clé partagée exigée sur `/api/*` (en-tête `X-API-Key`) dès que l'API est exposée.
- CORS restreint à `CORS_ORIGINS`.
- Aucun secret dans le code ; identifiants de sources via variables d'environnement.
- Les URL contenant un jeton (Pappers) sont masquées dans la traçabilité.

## Évolutions prévues

Moteur de graphe entre dossiers, preuves accessibles depuis chaque alerte, import de listes à surveiller, comparaison de 2 à 5 sociétés.
