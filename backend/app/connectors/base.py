"""Socle commun des connecteurs de données.

Un connecteur déclare ses métadonnées (accès, coût, limites) et renvoie des
ConnectorResult contenant à la fois la donnée normalisée et la trace de la source.
Ajouter un fournisseur (Pappers, Infogreffe…) = créer une sous-classe et l'enregistrer
dans registry.py."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..services.http import HttpResult


class ConnectorNotConfigured(Exception):
    """Levée lorsqu'un connecteur exige des identifiants absents de la configuration."""


@dataclass
class ConnectorResult:
    connector: str
    source_name: str
    url: str
    data: Any
    public_url: str | None = None
    status_code: int | None = None
    sha256: str | None = None
    payload: Any = None
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    copy_reason: str | None = None  # panne de la source : données tirées d'une copie datée de fetched_at

    @classmethod
    def from_http(cls, connector: "Connector", res: HttpResult, data: Any, payload: Any = None, public_url: str | None = None):
        return cls(
            connector=connector.id,
            source_name=connector.name,
            url=res.url,
            data=data,
            public_url=public_url,
            status_code=res.status_code,
            sha256=res.sha256,
            payload=payload,
            fetched_at=res.fetched_at,
            copy_reason=res.copy_reason,
        )


class Connector:
    id: str = ""
    name: str = ""
    description: str = ""
    homepage: str = ""
    # "libre" (aucun compte) | "compte_gratuit" | "payant"
    access: str = "libre"
    signup_url: str | None = None
    limits: str = ""
    categories: tuple[str, ...] = ()
    enabled_by_default: bool = True

    def is_configured(self) -> bool:
        return True

    def require_configured(self):
        if not self.is_configured():
            raise ConnectorNotConfigured(
                f"Le connecteur « {self.name} » nécessite des identifiants ({self.access}). "
                f"Inscription : {self.signup_url or self.homepage}"
            )

    def describe(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "homepage": self.homepage,
            "access": self.access,
            "signup_url": self.signup_url,
            "limits": self.limits,
            "categories": list(self.categories),
            "configured": self.is_configured(),
            "enabled_by_default": self.enabled_by_default,
        }
