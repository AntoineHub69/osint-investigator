"""Normalisation et clés de déduplication des entités."""
import re

from .qualify import normalize

TRANCHES_EFFECTIFS = {
    "NN": (None, None, "Non employeuse / non renseigné"), "00": (0, 0, "0 salarié"),
    "01": (1, 2, "1 ou 2 salariés"), "02": (3, 5, "3 à 5 salariés"), "03": (6, 9, "6 à 9 salariés"),
    "11": (10, 19, "10 à 19 salariés"), "12": (20, 49, "20 à 49 salariés"), "21": (50, 99, "50 à 99 salariés"),
    "22": (100, 199, "100 à 199 salariés"), "31": (200, 249, "200 à 249 salariés"),
    "32": (250, 499, "250 à 499 salariés"), "41": (500, 999, "500 à 999 salariés"),
    "42": (1000, 1999, "1 000 à 1 999 salariés"), "51": (2000, 4999, "2 000 à 4 999 salariés"),
    "52": (5000, 9999, "5 000 à 9 999 salariés"), "53": (10000, None, "10 000 salariés et plus"),
}


def company_key(siren: str) -> str:
    return f"company:{siren}"


def split_prenoms(prenoms: str | None) -> str:
    if not prenoms:
        return ""
    return re.split(r"[ ,]+", prenoms.strip())[0]


def person_key(nom: str | None, prenoms: str | None, birth: str | None) -> str:
    n = normalize(nom).upper()
    p = normalize(split_prenoms(prenoms)).upper()
    b = (birth or "")[:7] or "?"
    return f"person:{n}|{p}|{b}"


def person_label(nom: str | None, prenoms: str | None) -> str:
    return f"{(prenoms or '').strip()} {(nom or '').strip().upper()}".strip()


def parse_bodacc_person(text: str) -> tuple[str, str] | None:
    """« DUPONT Jean, Paul » -> ("DUPONT", "Jean Paul"). Renvoie None pour une personne morale probable."""
    t = text.strip()
    if re.search(r"\d|:|\badresse\b|repr[ée]sent", t, re.IGNORECASE):
        return None  # mention d'adresse ou de représentation, pas une identité
    tokens = t.replace(",", " ").split()
    if not tokens or len(tokens) > 7:
        return None
    upper = [tok for tok in tokens if tok.isupper() and len(tok) > 1]
    lower = [tok for tok in tokens if not tok.isupper()]
    if not upper or not lower:
        return None  # dénomination sociale (tout en majuscules) ou format inconnu
    legal_markers = ("SAS", "SARL", "SA", "AUDIT", "CONSEIL", "EXPERTISE", "&", "ASSOCIES", "SOCIETE")
    if any(m in tokens for m in legal_markers):
        return None
    nom = " ".join(tok for tok in tokens if tok.isupper())
    prenoms = " ".join(lower)
    return nom, prenoms


def address_signature(addr: str | None) -> str:
    """Signature d'adresse pour la détection d'adresses partagées (numéro + voie + CP)."""
    a = normalize(addr)
    a = re.sub(r"\b(bis|ter|quater)\b", "", a)
    a = re.sub(r"[^a-z0-9 ]", " ", a)
    return re.sub(r"\s+", " ", a).strip()


NON_DIFFUSIBLE = "[NON-DIFFUSIBLE]"


def is_masked(value) -> bool:
    """Valeur masquée par l'INSEE/RNE (statut de diffusion partielle) : « [NON-DIFFUSIBLE] »."""
    return isinstance(value, str) and "NON-DIFFUSIBLE" in value.upper()


def clean(value):
    """Renvoie None pour une valeur masquée, sinon la valeur."""
    return None if is_masked(value) else value


def to_float(value) -> float | None:
    if value is None or is_masked(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
