"""Configuration centralisée (variables d'environnement, fichier .env)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "OSINT Investigator"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://osint:osint@localhost:5432/osint"
    cors_origins: str = "http://localhost:3000"
    # Clé d'accès simple à l'API (optionnelle). Si définie, toutes les routes /api exigent
    # l'en-tête "X-API-Key". Recommandé dès que l'application est exposée sur Internet.
    api_key: str | None = None
    # Comptes utilisateurs : premier administrateur créé au démarrage (voir app/auth.py)
    admin_email: str | None = None
    admin_password: str | None = None
    auth_secret: str | None = None
    # E-mails d'alerte de la surveillance (facultatif) : tout serveur SMTP, ex. Brevo (offre gratuite 300 e-mails/jour)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    public_web_url: str | None = None  # adresse de l'interface, pour le lien dans les e-mails  # clé de signature des sessions (API_KEY par défaut)

    # Cache HTTP des connecteurs (secondes)
    http_cache_ttl: int = 86400
    # Durée de cache propre à une source, en secondes : SOURCE_TTL='{"bodacc": 3600}' (identifiants : services/sources.py)
    source_ttl: dict[str, int] = {}
    http_cache_max_days: int = 30     # une réponse plus ancienne ne sert plus, même de secours
    http_cache_max_mb: int = 250      # volume maximal du cache en base
    http_timeout: float = 30.0
    user_agent: str = "OSINT-Investigator/0.1 (+https://github.com/)"

    # --- Connecteurs nécessitant un compte gratuit ---
    # INSEE API Sirene : https://portail-api.insee.fr (compte gratuit, clé d'API "plan public")
    insee_api_key: str | None = None
    # INPI RNE : https://data.inpi.fr (compte gratuit)
    inpi_username: str | None = None
    inpi_password: str | None = None
    # PISTE (Judilibre / Légifrance) : https://piste.gouv.fr (compte gratuit, OAuth client credentials)
    piste_client_id: str | None = None
    piste_client_secret: str | None = None
    # --- Fournisseurs payants (désactivés par défaut) ---
    pappers_api_key: str | None = None

    # --- Intelligence artificielle (optionnelle) ---
    # N'importe quel point d'accès compatible OpenAI : Ollama local (http://ollama:11434/v1),
    # Groq (offre gratuite), OpenRouter (modèles :free), etc.
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    # Raccourci Groq : GROQ_API_KEY seule suffit (point d'accès et modèle par défaut renseignés automatiquement)
    groq_api_key: str | None = None

    # Garde-fous du moteur d'investigation
    max_depth: int = 3
    # Remontée des holdings au-delà de la profondeur : niveaux de « dirigeant personne morale » suivis vers le haut
    holding_max_levels: int = 6
    holding_max_companies: int = 25
    # Ressources (valeurs adaptées à une instance gratuite de 512 Mo)
    concurrency: int = 4                  # collectes simultanées au sein d'une investigation
    cascade_budget_min: int = 25          # durée maximale de la cascade (minutes)
    max_concurrent_investigations: int = 1  # investigations exécutées en parallèle (les autres attendent)
    # Chaque investigation tourne dans un processus séparé : un manque de mémoire n'arrête qu'elle, jamais l'API
    worker_process: bool = True
    memory_limit_mb: int = 512            # mémoire de l'instance : un rapport PDF attend s'il ne tient pas dans le reste (0 = illimitée)
    # Limitation d'usage par adresse IP (accès public) : 0 = désactivé
    rate_investigations_per_hour: int = 15
    rate_search_per_minute: int = 30
    rate_ai_per_hour: int = 20
    # Essais successifs sans aucune avancée avant de renoncer à reprendre une investigation interrompue
    resume_max_attempts: int = 3
    max_entities: int = 250
    enable_press: bool = True
    # Référentiels croisés avec les dirigeants : élus (data.gouv.fr) et représentants d'intérêts (HATVP).
    # Chargés en base au démarrage s'ils sont vides ou anciens (plus de 30 jours), puis chaque mois.
    referentials_autoload: bool = True
    # Surveillance : l'API vérifie elle-même les entreprises en retard quand elle est éveillée (en plus de la tâche GitHub)
    watch_auto: bool = True
    # Conseillers municipaux sans fonction (environ 450 000 lignes) : désactivé par défaut pour ménager une base gratuite
    elus_all_municipal_councillors: bool = False
    # Lecture des actes et comptes numérisés (OCR Tesseract) : budget par investigation
    ocr_enabled: bool = True
    ocr_budget_min: int = 15          # durée maximale cumulée de lecture des PDF par investigation
    document_cache_max_mb: int = 80   # texte des actes et comptes déjà lus, conservé en base (compressé)
    ocr_max_pages: int = 40           # pages numérisées lues par document
    ocr_docs_per_company: int = 6     # actes lus par société (les plus récents touchant au capital)
    ocr_mandate_docs: int = 2         # actes lus en plus sur les mandats et les rapports du commissaire aux apports
    ocr_linked_companies: int = 3     # sociétés associées ou détenues dont les actes sont lus aussi
    linked_accounts_companies: int = 8  # sociétés liées dont les comptes détaillés (liasse INPI) sont contrôlés aussi

    @property
    def llm_endpoint(self) -> tuple[str | None, str | None, str]:
        """(base_url, clé, modèle) du fournisseur d'IA effectif."""
        if self.llm_base_url:
            return self.llm_base_url, self.llm_api_key, self.llm_model or "llama3.1:8b"
        if self.groq_api_key:
            return "https://api.groq.com/openai/v1", self.groq_api_key, self.llm_model or "llama-3.3-70b-versatile"
        return None, None, self.llm_model or ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
