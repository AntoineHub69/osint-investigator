"""Registre des connecteurs disponibles."""
from .annuaire import AnnuaireConnector
from .base import Connector
from .bodacc import BodaccConnector
from .decp import DecpConnector
from .inpi import InpiRneConnector
from .insee import InseeSireneConnector
from .judilibre import JudilibreConnector
from .pappers import PappersConnector
from .press import GdeltPressConnector
from .ratios import RatiosConnector

annuaire = AnnuaireConnector()
bodacc = BodaccConnector()
ratios = RatiosConnector()
insee = InseeSireneConnector()
inpi = InpiRneConnector()
gdelt = GdeltPressConnector()
judilibre = JudilibreConnector()
pappers = PappersConnector()
decp = DecpConnector()

ALL: list[Connector] = [annuaire, bodacc, ratios, decp, insee, inpi, gdelt, judilibre, pappers]

# Sources identifiées mais pas encore intégrées (statut transparent dans l'interface).
PLANNED = [
    {"id": "gels_avoirs", "name": "Registre national des gels (DG Trésor)", "access": "libre",
     "status": "prévu", "homepage": "https://gels-avoirs.dgtresor.gouv.fr"},
    {"id": "legifrance", "name": "Légifrance (PISTE)", "access": "compte_gratuit",
     "status": "prévu", "homepage": "https://piste.gouv.fr"},
    {"id": "amf", "name": "AMF – décisions de la Commission des sanctions", "access": "libre",
     "status": "prévu", "homepage": "https://www.amf-france.org"},
    {"id": "hatvp", "name": "HATVP – répertoire des représentants d'intérêts", "access": "libre",
     "status": "prévu", "homepage": "https://www.hatvp.fr/open-data/"},
    {"id": "infogreffe", "name": "Infogreffe (payant, contrat)", "access": "payant",
     "status": "non intégré", "homepage": "https://www.infogreffe.fr"},
]


def get(connector_id: str) -> Connector | None:
    return next((c for c in ALL if c.id == connector_id), None)
