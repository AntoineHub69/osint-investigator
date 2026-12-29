"""Registre des connecteurs disponibles."""
from .annuaire import AnnuaireConnector
from .base import Connector
from .boamp import BoampConnector
from .bodacc import BodaccConnector
from .decp import DecpConnector
from .eu_sanctions import EuSanctionsConnector
from .h2a import H2aSanctionsConnector
from .inpi import InpiRneConnector
from .insee import InseeSireneConnector
from .judilibre import JudilibreConnector
from .offshore_leaks import OffshoreLeaksConnector
from .pappers import PappersConnector
from .press import GdeltPressConnector, GoogleNewsConnector
from .ratios import RatiosConnector
from .sanctions import AmfSanctionsConnector, GelsAvoirsConnector

annuaire = AnnuaireConnector()
bodacc = BodaccConnector()
ratios = RatiosConnector()
insee = InseeSireneConnector()
inpi = InpiRneConnector()
gdelt = GdeltPressConnector()
google_news = GoogleNewsConnector()
judilibre = JudilibreConnector()
pappers = PappersConnector()
decp = DecpConnector()
amf = AmfSanctionsConnector()
gels = GelsAvoirsConnector()
eu_sanctions = EuSanctionsConnector()
boamp = BoampConnector()
h2a = H2aSanctionsConnector()
offshore_leaks = OffshoreLeaksConnector()

ALL: list[Connector] = [annuaire, bodacc, ratios, decp, boamp, amf, gels, eu_sanctions, h2a, offshore_leaks, insee, inpi, google_news, gdelt, judilibre, pappers]

# Sources identifiées mais pas encore intégrées (statut transparent dans l'interface).
PLANNED = [
    {"id": "legifrance", "name": "Légifrance (PISTE)", "access": "compte_gratuit",
     "status": "prévu", "homepage": "https://piste.gouv.fr"},
    {"id": "acpr", "name": "ACPR – décisions de la Commission des sanctions", "access": "libre",
     "status": "consultation manuelle (site protégé contre les accès automatisés) : listée dans l'onglet Sanctions de chaque investigation",
     "homepage": "https://acpr.banque-france.fr/fr/sanctions"},
    {"id": "balo", "name": "BALO – annonces légales des sociétés cotées (DILA, PISTE)", "access": "compte_gratuit",
     "status": "prévu", "homepage": "https://www.journal-officiel.gouv.fr/balo/"},
    {"id": "rbe", "name": "Registre des bénéficiaires effectifs (INPI)", "access": "restreint",
     "status": "accès réservé par la loi (intérêt légitime)", "homepage": "https://data.inpi.fr"},
    {"id": "infogreffe", "name": "Infogreffe (payant, contrat)", "access": "payant",
     "status": "non intégré", "homepage": "https://www.infogreffe.fr"},
]


def get(connector_id: str) -> Connector | None:
    return next((c for c in ALL if c.id == connector_id), None)
