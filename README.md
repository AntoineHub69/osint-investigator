# OSINT Investigator

Plateforme SaaS d'investigation OSINT, d'intelligence économique et d'audit financier automatisé
pour les entreprises françaises. On saisit un SIREN ou une dénomination : la plateforme collecte,
croise et analyse automatiquement les données juridiques, financières, corporatives et judiciaires
**issues exclusivement de sources publiques réelles**, puis produit un rapport PDF où chaque
information est traçable jusqu'à sa source.

| | |
|---|---|
| Frontend | Next.js 15 (App Router), React 19, Tailwind 4, Cytoscape.js (fcose), Recharts |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, httpx (asynchrone), WeasyPrint |
| Base de données | PostgreSQL 16 (SQLite pour les tests) |
| IA | Optionnelle : tout point d'accès compatible OpenAI (Ollama local, Groq gratuit, OpenRouter `:free`) ; repli déterministe |
| Coût | 0 € : API publiques gratuites, logiciels open source, hébergement en offre gratuite |

## Démarrage rapide (Docker)

```bash
cp .env.example .env          # facultatif : clés gratuites INSEE / INPI / PISTE, IA
docker compose up -d --build  # API :8000, interface :3000, PostgreSQL
# IA locale optionnelle :
docker compose --profile ia up -d && docker compose exec ollama ollama pull llama3.1:8b
```

Interface : http://localhost:3000 · API et documentation OpenAPI : http://localhost:8000/docs

## Développement local

```bash
# Backend
python -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements-dev.txt
cd backend && DATABASE_URL=postgresql+psycopg://osint:osint@localhost:5432/osint uvicorn app.main:app --reload
pytest -q                     # tests (SQLite, réponses réelles enregistrées)

# Frontend
cd frontend && npm install && NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

## Documentation

- [Architecture technique](docs/ARCHITECTURE.md)
- [Sources de données et conditions d'accès](docs/SOURCES.md)
- [Déploiement gratuit sur Internet](docs/DEPLOYMENT.md)
- [Suivi des fonctionnalités](docs/FEATURES.md)

## Principes

1. **Aucune donnée inventée, aucune connexion simulée.** Une source non configurée est signalée comme telle.
2. **Traçabilité totale** : chaque entité, relation, événement, ratio, red flag et document référence la
   `SourceRecord` qui l'a produit (URL interrogée, date, empreinte SHA-256, extrait de réponse).
3. **Prudence juridique** : distinction stricte entre condamnation définitive, procédure en cours et
   mention médiatique ; contrôle d'homonymie systématique (nom + prénom + mois de naissance).
4. **IA non obligatoire** : la détection des anomalies est déterministe et reproductible ; l'IA ne fait que
   synthétiser et suggérer, et ses sorties sont étiquetées.
