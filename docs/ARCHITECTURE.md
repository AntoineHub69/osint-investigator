# Architecture technique

```
┌────────────────────────┐   HTTPS/JSON   ┌───────────────────────────────────────────────┐
│ Frontend Next.js       │ ─────────────▶ │ API FastAPI                                     │
│ - tableau de bord      │                │  api/routes.py        REST /api/*               │
│ - fiches, graphe,      │ ◀───────────── │  services/investigation.py  moteur en cascade   │
│   finances, timeline   │   PDF          │  services/redflags.py       20 règles           │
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
| `http_cache` | cache persistant des réponses (24 h par défaut) |

Les tables sont créées au démarrage (`init_db`). Le type JSON bascule automatiquement en JSONB sous PostgreSQL.

## Moteur d'investigation en cascade

1. **Résolution** : SIREN/SIRET direct, sinon recherche plein texte (Annuaire des entreprises).
2. **Entreprise racine** : identité, siège, dirigeants (RNE), comptes publics, annonces BODACC complètes,
   historique Sirene et établissements (si clé INSEE), composition et documents RNE (si compte INPI).
3. **Adresses partagées** : recherche géographique (rayon 50 m) puis égalité stricte de l'adresse normalisée.
4. **Cascade par niveaux** (profondeur 0 à 3, plafond `MAX_ENTITIES`) :
   - personne → autres mandats via recherche `nom + prénom + mois de naissance`, puis vérification que la
     personne retrouvée dans chaque société a **la même clé** (sinon homonyme écarté) ;
   - dirigeant personne morale → société liée (holding, associée), développée au niveau suivant ;
   - les commissaires aux comptes sont reliés mais jamais développés.
5. **Déduplication** par clé d'entité, relations uniques (source, cible, type, qualité).
6. **Presse et justice** (`services/press_search.py`) : Google Actualités et GDELT sur l'entreprise, son SIREN et ses 3 principaux dirigeants (requêtes seules et croisées « dirigeant + société »), ou sur la personne étudiée et ses sociétés ; fusion, score de pertinence et risque d'homonymie fondé sur le titre. Judilibre si compte PISTE.
7. **Red flags**, score de risque par entité, **synthèse** (IA ou règles).

Les investigations s'exécutent en tâche asynchrone dans le processus API (adapté aux offres gratuites,
sans worker séparé). Une file (RQ/Celery + Redis) pourra être ajoutée pour la montée en charge.

## Client HTTP (`services/http.py`)

- Client `httpx.AsyncClient` partagé (keep-alive), nouvelles tentatives avec temporisation (erreurs réseau, 429, 5xx).
- Limitation de débit par hôte (`HOST_MIN_INTERVAL`) calée sur les quotas publiés (INSEE 30/min, GDELT 1/5 s…).
- Cache persistant en base : réduit la consommation des quotas gratuits.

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

Authentification multi-utilisateurs et espaces d'équipe, file de tâches dédiée, migrations Alembic,
connecteurs gels des avoirs / AMF / HATVP / DECP, extraction de texte des PDF INPI pour l'analyse IA.
