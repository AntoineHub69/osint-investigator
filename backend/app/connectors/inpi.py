"""INPI – Registre national des entreprises (RNE).

Gratuit, nécessite un compte sur https://data.inpi.fr puis la demande d'accès API RNE.
Apporte la composition (pouvoirs) détaillée, l'historique des formalités et la liste des
actes et comptes annuels déposés (documents PDF téléchargeables).

Bénéficiaires effectifs : depuis l'arrêt CJUE du 22/11/2022 et la loi du 2024, le registre
des bénéficiaires effectifs n'est plus accessible au public sans intérêt légitime ; ce
connecteur ne les renvoie donc que si le compte utilisé dispose de cet accès."""
import asyncio
import time

from ..config import get_settings
from ..services.http import download_to_file, json_with, request
from .base import Connector, ConnectorResult

BASE = "https://registre-national-entreprises.inpi.fr/api"

ROLES = {
    "28": "Gérant", "29": "Co-gérant", "30": "Gérant associé unique", "40": "Gérant non associé",
    "51": "Président du conseil d'administration", "52": "Président du directoire", "53": "Directeur général",
    "55": "Directeur général délégué", "56": "Membre du directoire", "60": "Administrateur",
    "61": "Membre du conseil de surveillance", "63": "Président du conseil de surveillance",
    "64": "Directeur général unique", "65": "Président", "66": "Vice-président", "69": "Président de SAS",
    "70": "Commissaire aux comptes titulaire", "71": "Commissaire aux comptes suppléant",
    "73": "Président", "74": "Directeur général", "75": "Associé",
}

_token: dict = {"value": None, "expires": 0.0}


class InpiRneConnector(Connector):
    id = "inpi_rne"
    name = "INPI – Registre national des entreprises"
    description = "Composition détaillée (pouvoirs), historique des formalités, actes et comptes annuels déposés."
    homepage = "https://data.inpi.fr"
    signup_url = "https://data.inpi.fr/register"
    access = "compte_gratuit"
    limits = "Quota journalier par compte (environ 10 000 requêtes/jour selon l'INPI)."
    categories = ("dirigeants", "documents", "historique")

    def is_configured(self) -> bool:
        s = get_settings()
        return bool(s.inpi_username and s.inpi_password)

    async def _auth(self) -> dict:
        self.require_configured()
        if _token["value"] and _token["expires"] > time.time():
            return {"Authorization": f"Bearer {_token['value']}"}
        s = get_settings()
        res = await request(
            "POST", f"{BASE}/sso/login", json_body={"username": s.inpi_username, "password": s.inpi_password},
            use_cache=False, validate=json_with("token"),
        )
        _token["value"] = res.json()["token"]
        _token["expires"] = time.time() + 3000
        return {"Authorization": f"Bearer {_token['value']}"}

    async def company(self, siren: str) -> ConnectorResult:
        """La fiche RNE d'un grand groupe peut peser plusieurs dizaines de Mo : elle est téléchargée en flux
        dans un fichier temporaire puis lue sélectivement (ijson), sans être chargée en mémoire."""
        import os
        import tempfile

        import ijson

        headers = await self._auth()
        url = f"{BASE}/companies/{siren}"
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            size = await download_to_file(url, path, headers=headers)

            def first(prefix):
                with open(path, "rb") as f:
                    return next(ijson.items(f, prefix, use_float=True), None)

            def many(prefix, limit=500):
                out = []
                with open(path, "rb") as f:
                    for i, item in enumerate(ijson.items(f, prefix, use_float=True)):
                        if i >= limit:
                            break
                        out.append(item)
                return out

            def parse():
                return (many("formality.content.personneMorale.composition.pouvoirs.item"),
                        first("formality.content.personneMorale.identite.entreprise") or {},
                        first("formality.content.personneMorale.adresseEntreprise.adresse") or {},
                        first("formality.content.personnePhysique.identite.entrepreneur.descriptionPersonne"),
                        many("historique.item", limit=300), first("updatedAt"))

            # Lecture hors de la boucle d'événements : l'API reste réactive pendant l'analyse
            pouvoirs, ident, adr, ei, hist, updated = await asyncio.to_thread(parse)
        finally:
            os.unlink(path)

        dirigeants = []
        for p in pouvoirs:
            if p.get("individu"):
                d = (p["individu"] or {}).get("descriptionPersonne") or {}
                prenoms = d.get("prenoms") or []
                dirigeants.append(
                    {
                        "type_dirigeant": "personne physique",
                        "nom": d.get("nom"),
                        "prenoms": " ".join(prenoms) if isinstance(prenoms, list) else prenoms,
                        "date_de_naissance": d.get("dateDeNaissance"),
                        "qualite": ROLES.get(str(d.get("role") or p.get("roleEntreprise")), d.get("role")),
                        "actif": p.get("actif", True),
                    }
                )
            elif p.get("entreprise"):
                e = p["entreprise"] or {}
                dirigeants.append(
                    {
                        "type_dirigeant": "personne morale",
                        "siren": e.get("siren"),
                        "denomination": e.get("denomination"),
                        "qualite": ROLES.get(str(e.get("roleEntreprise") or p.get("roleEntreprise")), e.get("roleEntreprise")),
                        "actif": p.get("actif", True),
                    }
                )
        if ei:  # entreprise individuelle : l'exploitant est la personne elle-même
            prenoms = ei.get("prenoms") or []
            dirigeants.append({
                "type_dirigeant": "personne physique", "nom": ei.get("nom"),
                "prenoms": " ".join(prenoms) if isinstance(prenoms, list) else prenoms,
                "date_de_naissance": ei.get("dateDeNaissance"), "qualite": "Entrepreneur individuel", "actif": True,
            })
        historique = [
            {"date": h.get("dateIntegration") or h.get("date"), "libelle": h.get("libelleEvenement") or h.get("codeEvenement")}
            for h in hist if isinstance(h, dict)
        ]
        data = {
            "dirigeants": dirigeants, "historique": historique, "updated_at": updated,
            "denomination": ident.get("denomination"),
            "forme_juridique": ident.get("formeJuridique"),
            "adresse": " ".join(str(adr.get(k)) for k in ("numVoie", "typeVoie", "voie", "codePostal", "commune") if adr.get(k)) or None,
        }
        return ConnectorResult(
            connector=self.id, source_name=self.name, url=url, data=data, status_code=200,
            payload={"siren": siren, "nb_pouvoirs": len(pouvoirs), "taille_octets": size},
            public_url=f"https://data.inpi.fr/entreprises/{siren}",
        )

    async def attachments(self, siren: str) -> ConnectorResult:
        """Actes, comptes déposés (PDF) et comptes saisis (liasse structurée). La réponse peut être
        lourde (liasses de nombreux exercices) : lecture en flux, chaque bilan saisi est réduit
        aux postes utiles dès sa lecture."""
        import os
        import tempfile

        import ijson

        from ..services.accounts_audit import reduce_bilan_saisi

        headers = await self._auth()
        url = f"{BASE}/companies/{siren}/attachments"
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        actes, bilans, saisis = [], [], []
        try:
            size = await download_to_file(url, path, headers=headers, max_bytes=80_000_000)

            def parse():
                for prefix, bucket, limit in (("actes.item", actes, 5000), ("bilans.item", bilans, 60)):
                    with open(path, "rb") as f:
                        for i, item in enumerate(ijson.items(f, prefix, use_float=True)):
                            if i >= limit:
                                break
                            bucket.append(item)
                with open(path, "rb") as f:
                    for i, item in enumerate(ijson.items(f, "bilansSaisis.item", use_float=True)):
                        if i >= 30:
                            break
                        if not item.get("deleted"):
                            saisis.append(reduce_bilan_saisi(item))

            await asyncio.to_thread(parse)
        finally:
            os.unlink(path)

        docs = []
        for a in actes:
            if a.get("deleted"):
                continue
            docs.append(
                {
                    "kind": "acte",
                    "id": a.get("id"),
                    "date": a.get("dateDepot") or a.get("createdAt") or a.get("updatedAt"),
                    "title": ", ".join(t.get("typeActe", "") for t in (a.get("typeRdd") or []) if isinstance(t, dict)) or a.get("nomDocument") or "Acte",
                    "types": [t.get("typeActe") for t in (a.get("typeRdd") or []) if isinstance(t, dict)],
                    "url": f"{BASE}/actes/{a.get('id')}/download",
                }
            )
        for b in bilans:
            if b.get("deleted"):
                continue
            docs.append(
                {
                    "kind": "comptes",
                    "id": b.get("id"),
                    "date": b.get("dateDepot") or b.get("createdAt") or b.get("updatedAt"),
                    "title": f"Comptes annuels clos le {b.get('dateCloture', '?')}"
                    + (" (confidentiels)" if b.get("confidentiality") == "Confidentiel" else ""),
                    "date_cloture": b.get("dateCloture"),
                    "type_bilan": b.get("typeBilan"),
                    "confidentiel": b.get("confidentiality") == "Confidentiel",
                    "confidentialite": b.get("confidentiality"),
                    "url": f"{BASE}/bilans/{b.get('id')}/download",
                }
            )
        return ConnectorResult(
            connector=self.id, source_name=self.name, url=url, data={"documents": docs, "bilans_saisis": saisis},
            status_code=200, payload={"siren": siren, "documents": len(docs), "bilans_saisis": len(saisis), "taille_octets": size},
            public_url=f"https://data.inpi.fr/entreprises/{siren}",
        )

    async def download_pdf(self, url: str, path: str, max_bytes: int = 100_000_000) -> int:
        """Télécharge un acte ou des comptes (PDF) vers un fichier local."""
        headers = await self._auth()
        headers["Accept"] = "application/pdf, application/octet-stream, */*"
        return await download_to_file(url, path, headers=headers, max_bytes=max_bytes)
