"""Criblage des sanctions (extrait réel de la liste AMF) et comparaison de deux investigations (données synthétiques)."""
import json
from pathlib import Path

from app.connectors.sanctions import parse_amf_listing, parse_gel_detail
from app.db import SessionLocal, init_db
from app.models import Entity, Investigation, Relation
from app.services.compare import compare
from app.services.sanctions import amf_hits, company_matches, gel_birth_check, person_matches

FIX = Path(__file__).parent / "fixtures"


def test_amf_listing_parsing_and_matching():
    items = parse_amf_listing(json.loads((FIX / "amf_sanctions.json").read_text()), "sanction")
    assert items[0]["reference"] == "SAN-2026-10" and items[0]["personnes_visees"] == ["La société Crédit Lyonnais"]
    assert items[0]["pdf"].startswith("https://www.amf-france.org/") and "7 000 000" in items[0]["sanction"]
    assert items[1]["personnes_visees"] == ["La société MC Finances", "M. Claudio Muskus"]
    lcl = Entity(id="c", kind="company", label="LCL - LE CREDIT LYONNAIS", depth=0, is_root=True,
                 data={"identite": {"nom_raison_sociale": "CREDIT LYONNAIS"}})
    other = Entity(id="o", kind="company", label="CREDIT AGRICOLE SA", depth=1, data={})
    p = Entity(id="p", kind="person", label="Claudio MUSKUS", depth=1, data={"nom": "MUSKUS", "prenoms": "Claudio"})
    homonym = Entity(id="h", kind="person", label="Jean MUSKUS", depth=1, data={"nom": "MUSKUS", "prenoms": "Jean"})
    hits = {(e.id, it["reference"]): risk for e, it, risk in amf_hits(items, [lcl, other], [p, homonym])}
    assert hits == {("c", "SAN-2026-10"): "faible", ("p", "SAN-2026-09"): "moyen"}


def test_matching_rules():
    assert not company_matches("FRANCE", "La société France Conseil")  # nom générique ignoré
    assert not company_matches("ABC", "La société ABC")  # trop court
    assert company_matches("SOCIETE GENERALE SA", "La société Société Générale")
    assert person_matches("DUPONT", "Jean Pierre", "M. Jean Dupont")
    assert not person_matches("DUPONT", "Paul", "M. Jean Dupont")
    assert gel_birth_check("1975-03", ["1975-03"]) == "concorde"
    assert gel_birth_check("1975-04", ["1975-03"]) == "diverge"
    assert gel_birth_check(None, ["1975-03"]) is None
    d = parse_gel_detail({"idregistre": 1, "nom": "X", "nature": "Personne physique", "registredetail": json.dumps([
        {"TypeChamp": "PRENOM", "Valeur": [{"Prenom": "Elena "}]},
        {"TypeChamp": "DATE_DE_NAISSANCE", "Valeur": [{"Jour": "20", "Mois": "3", "Annee": "1975"}]}])})
    assert d["prenoms"] == ["Elena"] and d["naissances"] == ["1975-03"]


def _inv(db, root_siren, label):
    inv = Investigation(title=label, query=root_siren, status="done", options={}, log=[])
    db.add(inv)
    db.flush()
    root = Entity(investigation_id=inv.id, kind="company", key=f"company:{root_siren}", label=label, siren=root_siren,
                  is_root=True, depth=0, source_ids=[], data={"siege": {"adresse": "10 RUE DE LA PAIX 75002 PARIS", "code_postal": "75002"}})
    db.add(root)
    db.flush()
    return inv, root


def test_compare_two_networks():
    init_db()
    with SessionLocal() as db:
        a, ra = _inv(db, "300000001", "ALPHA SAS")
        b, rb = _inv(db, "300000002", "BETA SAS")
        # Personne commune (même mois de naissance), holding commune, homonyme sans date
        pa = Entity(investigation_id=a.id, kind="person", key="person:MARTIN|LUC|1970-05", label="Luc MARTIN", depth=0, source_ids=[], data={})
        pb = Entity(investigation_id=b.id, kind="person", key="person:MARTIN|LUC|1970-05", label="Luc MARTIN", depth=1, source_ids=[], data={})
        ha = Entity(investigation_id=a.id, kind="company", key="company:300000009", label="HOLDING H", siren="300000009", depth=1, source_ids=[], data={})
        hb = Entity(investigation_id=b.id, kind="company", key="company:300000009", label="HOLDING H", siren="300000009", depth=1, source_ids=[], data={})
        xa = Entity(investigation_id=a.id, kind="person", key="person:DURAND|ANNE|?", label="Anne DURAND", depth=1, source_ids=[], data={})
        xb = Entity(investigation_id=b.id, kind="person", key="person:DURAND|ANNE|1980-01", label="Anne DURAND", depth=1, source_ids=[], data={})
        za = Entity(investigation_id=a.id, kind="person", key="person:PETIT|JO|1960-01", label="Jo PETIT", depth=1, source_ids=[], data={})
        zb = Entity(investigation_id=b.id, kind="person", key="person:PETIT|JO|1990-01", label="Jo PETIT", depth=1, source_ids=[], data={})
        db.add_all([pa, pb, ha, hb, xa, xb, za, zb])
        db.flush()
        db.add_all([
            Relation(investigation_id=a.id, source_id=pa.id, target_id=ra.id, kind="dirigeant", role="Président", source_ids=[]),
            Relation(investigation_id=a.id, source_id=pa.id, target_id=ha.id, kind="dirigeant", role="Gérant", source_ids=[]),
            Relation(investigation_id=b.id, source_id=hb.id, target_id=rb.id, kind="dirigeant_pm", role="Présidente", source_ids=[]),
            Relation(investigation_id=b.id, source_id=pb.id, target_id=hb.id, kind="dirigeant", role="Gérant", source_ids=[]),
        ])
        db.commit()
        out = compare(db, a, b)
        assert [c["siren"] for c in out["societes_communes"]] == ["300000009"]
        assert [s["vers"] for s in out["societes_communes"][0]["chemin_a"]] == ["ALPHA SAS", "HOLDING H"]
        assert len(out["societes_communes"][0]["chemin_b"]) == 1
        assert [p["label"] for p in out["personnes_communes"]] == ["Luc MARTIN"]
        assert [p["label"] for p in out["homonymes_possibles"]] == ["Anne DURAND"]  # Jo PETIT : naissances différentes
        assert len(out["adresses_communes"]) == 1
        assert out["verdict"].startswith("Liens trouvés")


def test_company_match_level():
    from app.services.sanctions import company_match_level
    assert company_match_level(["SOCIETE GENERALE"], "Société Générale Gestion") == "moyen"
    assert company_match_level(["SOCIETE GENERALE"], "Allianz Global Investors France, BNP Paribas, la Société Générale et M. Y") == "faible"
    assert company_match_level(["SOCIETE GENERALE"], "Crédit Lyonnais") is None
