"""Durée des mandats et apports en nature lus dans les actes (noms et sociétés fictifs)."""
from datetime import date

import pytest

from app.db import SessionLocal
from app.services.act_facts import extract_facts
from app.services.legal import control_grid
from app.services.ocr import Page
from app.services.redflags import detect_red_flags
from tests.test_legality import net

NOMME = ("DEUXIEME RESOLUTION\nL'assemblée générale décide de nommer Monsieur Paul MARTINON en qualité de Président de la société pour une durée "
         "de trois (3) ans. Cette résolution est adoptée.\nTROISIEME RESOLUTION\nLe mandat du commissaire est de six exercices.")
RENOUVELLE = "L'assemblée décide de renouveler le mandat de Président de Monsieur Paul MARTINON pour une durée de trois années."
APPORT = ("Article 6 - Apports\nMonsieur Paul MARTINON fait apport en nature à la société d'un fonds de commerce de menuiserie, "
          "évalué à la somme de 85 000 euros. Le capital est divisé en actions d'une valeur nominale de 10 euros.")
DISPENSE = "Les associés ont décidé à l'unanimité de ne pas recourir à un commissaire aux apports."
RAPPORT = "Au vu du rapport établi par Madame Claire DURANDEL, commissaire aux apports, l'évaluation est approuvée."


def facts(*texts):
    return extract_facts([Page.native(i + 1, t) for i, t in enumerate(texts)], "111111118")


def flags(actes, titres=(), nj="5710", today=date(2026, 12, 22), role="Président", chef="MARTINON"):
    """Signaux d'une société dont on a lu ces actes : [(date de dépôt, texte)]."""
    with SessionLocal() as db:
        n = net(db)
        root = n.company("MENUISERIE FICTIVE", root=True, nj=nj)
        n.link(n.person(chef, "Paul"), root, role=role)
        docs = [{"kind": "acte", "document": f"Acte {d}", "date_document": d, "source_id": None, "faits": facts(t)} for d, t in actes]
        root.data = {**root.data, "lecture_actes": {"societes": [{
            "entity_id": root.id, "documents": docs, "operations": [],
            "depots_actes": [{"date": d, "titre": "Procès-verbal"} for d, _ in actes] + [{"date": d, "titre": t} for d, t in titres]}]}}
        found = detect_red_flags(db, n.inv, today=today)
        points = {p["id"]: p["statut"] for p in control_grid(n.inv, [root], found, set())["points"]}
        return {f.code: f for f in found}, points


@pytest.mark.parametrize("texte,duree", [
    ("pour une durée de trois (3) ans", {"nombre": 3, "unite": "ans"}),
    ("pour une nouvelle période de six exercices", {"nombre": 6, "unite": "exercices"}),
    ("pour une durée de 3 années", {"nombre": 3, "unite": "ans"}),
    ("sans limitation de durée", {"indeterminee": True}),
    ("pour une durée indéterminée", {"indeterminee": True}),
    ("qui prendra fin à l'issue de l'assemblée appelée à statuer sur les comptes de l'exercice clos le 31 décembre 2024", {"dernier_exercice": "2024-12-31"}),
    ("jusqu'à l'assemblée qui statuera sur les comptes de l'exercice clos en 2025", {"dernier_exercice": "2025-12-31"}),
])
def test_term_wordings(texte, duree):
    m = facts(f"L'assemblée décide de nommer Monsieur Paul MARTINON en qualité de Président {texte}.")["mandats"]
    assert [x["action"] for x in m] == ["nomination"] and m[0]["duree"] == duree


def test_term_is_not_taken_from_the_next_decision():
    m = facts("L'assemblée décide de nommer Monsieur Paul MARTINON en qualité de Président.\n\nDEUXIEME RESOLUTION\n"
              "L'assemblée décide de nommer la société CABINET FICTIF en qualité de commissaire aux comptes pour une durée de six exercices.")["mandats"]
    assert "duree" not in next(x for x in m if x["fonction"] == "president")
    assert next(x for x in m if "commissaire" in x["fonction"])["duree"]["nombre"] == 6


def test_renewal_and_statutory_term():
    m = facts(RENOUVELLE)["mandats"]
    assert [(x["action"], x["qui"]["nom"], x["duree"]["nombre"]) for x in m] == [("renouvellement", "MARTINON", 3)]
    assert not facts("L'assemblée décide de ne pas renouveler le mandat de Président de Monsieur Paul MARTINON.")["mandats"]
    r = facts("Article 14 - Le Président est nommé pour une durée de quatre ans, renouvelable.")["durees_mandats"]
    assert [(x["fonction"], x["duree"]) for x in r] == [("président", {"nombre": 4, "unite": "ans"})]


def test_expired_mandate():
    got, points = flags([("2019-03-01", NOMME)])
    assert got["MANDAT_EXPIRE"].severity == "low" and "2022-03-01" in got["MANDAT_EXPIRE"].description
    assert points["1.5"] == "signal"


@pytest.mark.parametrize("kwargs", [
    {"actes": [("2019-03-01", NOMME), ("2022-04-01", RENOUVELLE)], "today": date(2025, 1, 1)},     # renouvelé
    {"actes": [("2019-03-01", NOMME)], "titres": [("2022-05-01", "Renouvellement(s) de mandat(s)")]},  # dépôt non lu
    {"actes": [("2019-03-01", NOMME)], "chef": "DURANDEL"},                                        # n'est plus au registre
    {"actes": [("2024-03-01", NOMME)]},                                                            # en cours
    {"actes": [("2019-03-01", NOMME.replace("de trois (3) ans", "indéterminée"))]},
])
def test_no_expired_mandate(kwargs):
    got, _ = flags(**kwargs)
    assert "MANDAT_EXPIRE" not in got


def test_term_from_the_statutes_and_unknown_term():
    bare = "L'assemblée décide de nommer Monsieur Paul MARTINON en qualité de Président."
    got, points = flags([("2015-01-05", bare)])
    assert "MANDAT_EXPIRE" not in got and points["1.5"] == "donnees_manquantes"
    got, _ = flags([("2015-01-05", bare), ("2015-01-06", "Le Président est nommé pour une durée de quatre ans.")])
    assert "les statuts" in got["MANDAT_EXPIRE"].description


def test_contribution_facts():
    f = facts(APPORT)
    assert [(a["valeur"], a["biens"]) for a in f["apports_nature"]] == [(85_000, ["fonds de commerce"])]
    assert not facts("Il n'est fait aucun apport en nature. Apports en numéraire : 10 000 euros.")["apports_nature"]
    assert not facts("En cas d'apport en nature, la valeur de 40 000 euros est contrôlée.")["apports_nature"]
    assert [c["constat"] for c in facts(DISPENSE)["commissaire_apports"]] == ["dispense"]
    assert [c["constat"] for c in facts(RAPPORT)["commissaire_apports"]] == ["intervention"]
    # clause générale des statuts : ni dispense, ni intervention
    assert not facts("Les futurs associés peuvent décider à l'unanimité que le recours à un commissaire aux apports ne sera pas obligatoire.")["commissaire_apports"]
    assert not facts("En cas d'apport en nature, un commissaire aux apports est désigné par les associés.")["commissaire_apports"]


def test_contribution_rules():
    got, points = flags([("2024-01-01", APPORT + "\n" + DISPENSE)])
    assert got["APPORT_SANS_COMMISSAIRE"].severity == "medium" and points["2.5"] == "signal" and points["4.6"] == "manuel"
    got, _ = flags([("2024-01-01", APPORT)])
    assert got["APPORT_SANS_COMMISSAIRE"].severity == "low"
    for actes, titres, nj in (([("2024-01-01", APPORT + "\n" + RAPPORT)], (), "5710"),
                              ([("2024-01-01", APPORT)], [("2024-01-02", "Rapport du commissaire aux apports")], "5710"),
                              ([("2024-01-01", APPORT)], (), "6540"),
                              ([("2024-01-01", APPORT.replace("85 000", "12 000"))], (), "5710")):
        got, _ = flags(actes, titres, nj)
        assert "APPORT_SANS_COMMISSAIRE" not in got


def test_contribution_value_reserve():
    clean = RAPPORT + " Nous concluons que la valeur des apports n'est pas surévaluée."
    assert "APPORT_VALEUR_CONTESTEE" not in flags([("2024-01-01", clean)])[0]
    got, points = flags([("2024-01-01", RAPPORT + " Nous ne sommes pas en mesure de conclure que la valeur des apports n'est pas surévaluée.")])
    assert "APPORT_VALEUR_CONTESTEE" in got and points["4.6"] == "signal"


def test_every_act_is_read_the_most_telling_first(monkeypatch):
    """Tous les actes sont lus, sans limite de nombre : ceux sur le capital, puis les autres actes sociaux, puis le reste."""
    import asyncio

    from app.services.investigation import Investigator

    seen = []

    async def read(self, ent, doc):
        seen.append(doc["id"])
        raise ValueError("lecture simulée")

    monkeypatch.setattr(Investigator, "read_pdf_url", read)
    with SessionLocal() as db:
        n = net(db)
        root = n.company("LECTURES", root=True)
        engine = Investigator(db, n.inv)
        docs = [{"kind": "acte", "id": f"c{i}", "date": f"2020-01-{i + 1:02d}", "title": "Cession de parts", "types": []} for i in range(8)]
        docs += [{"kind": "acte", "id": f"m{i}", "date": f"202{i}-05-01", "title": "Renouvellement de mandat", "types": []} for i in range(3)]
        docs += [{"kind": "acte", "id": "x", "date": "2024-01-01", "title": "Divers", "types": []}]
        docs = [{**d, "url": f"https://inpi.test/{d['id']}"} for d in docs]
        asyncio.run(engine.read_acts(root, docs))
        assert seen == [*(f"c{7 - i}" for i in range(8)), "m2", "m1", "m0", "x"]
        b = engine.lecture_bucket(root)
        assert len(b["depots_actes"]) == 12 and len(b["non_lus"]) == 12 and b["complet"], "illisibles : signalés, pas redemandés"
