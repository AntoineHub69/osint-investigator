"""Liste consolidée des sanctions de l'UE (extrait synthétique au format FSF 1.1) et bilan du criblage par source."""
import asyncio
from pathlib import Path

from app.connectors.base import ConnectorResult
from app.connectors.eu_sanctions import parse_fsf
from app.db import SessionLocal, init_db
from app.models import Document, Entity, Investigation
from app.services.ahead import Ahead
from app.services import sanctions
from app.services.sanctions import eu_hits

FIX = Path(__file__).parent / "fixtures" / "eu_fsf_extrait.xml"


def test_parse_fsf():
    entries, generated = parse_fsf(str(FIX))
    assert generated.startswith("2026-12-18") and len(entries) == 3
    ivan = entries[0]
    assert ivan["ref"] == "EU.9001.01" and ivan["nature"] == "personne" and ivan["programmes"] == ["UKR"]
    assert [n["complet"] for n in ivan["noms"]] == ["Ivan Petrovich TESTOV", "Иван Петрович Тестов"]
    assert ivan["naissances"] == ["1971-06"] and ivan["nationalites"] == ["RUSSIAN FEDERATION"]
    assert ivan["reglements"][0]["url"].startswith("https://eur-lex.europa.eu/")
    assert entries[1]["nature"] == "entite" and entries[2]["naissances"] == ["1960"] and entries[2]["onu"] == "QDi.999"


def _ents():
    def e(id, kind, label, **data):
        return Entity(id=id, kind=kind, label=label, depth=1, data=data)
    return {
        "boreal": e("boreal", "company", "BOREAL TRADING SAS", identite={"nom_raison_sociale": "BOREAL TRADING"}),
        "borealx": e("borealx", "company", "BOREAL TRADING EUROPE", identite={}),
        "ivan": e("ivan", "person", "Ivan TESTOV", nom="TESTOV", prenoms="Ivan", date_de_naissance="1971-06"),
        "ivan2": e("ivan2", "person", "Ivan TESTOV", nom="TESTOV", prenoms="Ivan", date_de_naissance="1985-01"),
        "olga": e("olga", "person", "Olga TESTOV", nom="TESTOV", prenoms="Olga"),
        "marc": e("marc", "person", "Marc DUPONT", nom="DUPONT", prenoms="Marc Henri"),
    }


def test_eu_matching_rules():
    entries, _ = parse_fsf(str(FIX))
    ents = _ents()
    companies = [ents["boreal"], ents["borealx"]]
    persons = [ents[k] for k in ("ivan", "ivan2", "olga", "marc")]
    hits = {(ent.id, e["ref"]): risk for ent, e, risk, _ in eu_hits(entries, companies, persons)}
    # dénomination identique hors forme juridique ; nom plus long écarté ; naissance divergente écartée ;
    # prénom différent écarté ; année seule sans date côté dossier : à vérifier
    assert hits == {("boreal", "EU.9002.02"): "moyen", ("ivan", "EU.9001.01"): "faible", ("marc", "EU.9003.03"): "moyen"}


class FakeEngine:
    options = {"judicial": True}

    def __init__(self, db, inv, entities, entries):
        self.ahead = Ahead()
        self.db, self.inv, self.entities, self.entries = db, inv, entities, entries

    async def safe(self, label, coro, timeout=60):
        coro.close()
        if label.startswith("Sanctions financières de l'UE"):
            return ConnectorResult(connector="sanctions_ue", source_name="UE", url="https://webgate.ec.europa.eu/fsd",
                                   data=self.entries, payload={"generationDate": "2026-12-18"}, public_url="https://www.sanctionsmap.eu/")
        return None  # AMF et DG Trésor injoignables

    def record(self, res):
        return "src-ue"


def test_screen_reports_coverage_and_unreachable_sources():
    init_db()
    entries, _ = parse_fsf(str(FIX))
    with SessionLocal() as db:
        inv = Investigation(title="t", query="t", status="running", options={}, log=[])
        db.add(inv)
        db.flush()
        root = Entity(investigation_id=inv.id, kind="company", key="company:1", label="BOREAL TRADING SAS", depth=0,
                      is_root=True, source_ids=[], data={"identite": {"nom_raison_sociale": "BOREAL TRADING"}})
        ivan = Entity(investigation_id=inv.id, kind="person", key="person:ivan", label="Ivan TESTOV", depth=0, source_ids=[],
                      data={"nom": "TESTOV", "prenoms": "Ivan", "date_de_naissance": "1971-06-02"})
        db.add_all([root, ivan])
        db.flush()
        out = asyncio.run(sanctions.screen(FakeEngine(db, inv, {"r": root, "i": ivan}, entries), root))
        assert out == {"amf": 0, "gels": 0, "ue": 2, "entites_criblees": 2}
        bilan = root.data["sanctions"]
        st = {s["id"]: s["statut"] for s in bilan["sources"]}
        assert st == {"amf": "inaccessible", "gels": "inaccessible", "sanctions_ue": "ok", "h2a": "voir_onglet",
                      "acpr": "manuel", "judilibre": "non_configure"}
        ue = next(s for s in bilan["sources"] if s["id"] == "sanctions_ue")
        assert ue["total"] == 3 and ue["correspondances"] == 2 and ue["ne_couvre_pas"]
        assert "ne prouve pas l'absence de sanction" in bilan["avertissement"]
        docs = db.query(Document).filter_by(investigation_id=inv.id, qualification="sanction_ue").all()
        assert {d.homonym_risk for d in docs} == {"moyen", "faible"}
        sanctions.set_source(root, "judilibre", statut="ok", correspondances=4)
        assert next(s for s in root.data["sanctions"]["sources"] if s["id"] == "judilibre")["correspondances"] == 4
