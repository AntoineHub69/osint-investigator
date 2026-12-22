"""Signaux tirés d'affaires publiques et de la méthode de contrôle manuelle. Noms et chiffres fictifs."""
from datetime import date

import pytest

from app.db import SessionLocal
from app.models import Event
from app.services.act_facts import extract_facts
from app.services.legal import control_grid
from app.services.ocr import Page
from app.services.redflags import detect_red_flags
from tests.test_legality import bilan, net

TODAY = date(2026, 12, 22)


def event(n, ent, category, when, description="", **data):
    n.add(Event(investigation_id=n.inv.id, entity_id=ent.id, date=when, category=f"bodacc_{category}", title=category, description=description, data=data))


def points(n, *ents):
    found = detect_red_flags(n.db, n.inv, today=TODAY)
    return {p["id"]: p["statut"] for p in control_grid(n.inv, list(ents), found, set())["points"]}


@pytest.mark.parametrize("creances,ca,attendu", [(300_000, 1_000_000, 1), (300_000, 2_000_000, 0), (130_000, 1_000_000, 0)])
def test_other_receivables(creances, ca, attendu):
    with SessionLocal() as db:
        n = net(db)
        root = n.company("CREANCES", root=True, saisis=[bilan(2023, autres_creances=100_000, chiffre_affaires=1_000_000, total_bilan=1_000_000),
                                                        bilan(2024, autres_creances=creances, chiffre_affaires=ca, total_bilan=1_000_000)])
        assert len(n.flags("AUTRES_CREANCES_HAUSSE")) == attendu
        assert points(n, root)["3.1"] != "signal"  # le poste ne prouve pas un compte courant débiteur


@pytest.mark.parametrize("dettes,cash,attendu", [((50_000, 70_000, 110_000), (90_000, 60_000, 20_000), 1),
                                                 ((50_000, 70_000, 110_000), (90_000, 95_000, 99_000), 0),
                                                 ((50_000, 110_000, 100_000), (90_000, 60_000, 20_000), 0)])
def test_tax_debts_and_cash(dettes, cash, attendu):
    with SessionLocal() as db:
        n = net(db)
        n.company("DETTES", root=True, saisis=[bilan(2022 + i, dettes_fiscales_sociales=d, disponibilites=c) for i, (d, c) in enumerate(zip(dettes, cash))])
        assert len(n.flags("DETTES_FISCALES_TRESORERIE")) == attendu


def moved(n, label, created="2010-01-01", new="Nouveau, Luc", **ident):
    """Société dont le siège et le dirigeant changent le même jour."""
    e = n.company(label, root=True, date_creation=created, **ident)
    e.data = {**e.data, "bodacc": {"transferts_siege": ["2024-03-01"]},
              "gouvernance": [{"date": "2015-01-01", "roles": [{"role": "Gérant", "nom": "Ancien, Paul"}]},
                              {"date": "2024-03-01", "roles": [{"role": "Gérant", "nom": new}]}]}
    event(n, e, "modification", date(2024, 3, 1), "modification survenue sur l'administration, transfert du siège social")
    return e


def test_seat_and_manager_changed_before_procedure():
    with SessionLocal() as db:
        n = net(db)
        e = moved(n, "DEPART")
        assert not n.flags("SIEGE_ET_DIRIGEANT_MODIFIES") and len(n.flags("REMPLACEMENT_COMPLET_DIRECTION")) == 1
        assert points(n, e)["1.8"] == "manuel"
        event(n, e, "collective", date(2024, 9, 1))
        assert len(n.flags("SIEGE_ET_DIRIGEANT_MODIFIES")) == 1 and not n.flags("REMPLACEMENT_COMPLET_DIRECTION")
        assert points(n, e)["5.1"] == "signal"


@pytest.mark.parametrize("kwargs", [{"created": "2022-01-01"}, {"new": "Ancien, Paul"}])
def test_no_complete_replacement(kwargs):
    with SessionLocal() as db:
        n = net(db)
        moved(n, "STABLE", **kwargs)
        assert not n.flags("REMPLACEMENT_COMPLET_DIRECTION")


@pytest.mark.parametrize("vente,commun,attendu", [(date(2024, 1, 10), True, ["high"]), (date(2020, 1, 10), True, []), (date(2024, 1, 10), False, [])])
def test_business_sold_to_linked_company(vente, commun, attendu):
    with SessionLocal() as db:
        n = net(db)
        seller, buyer, boss = n.company("VENDEUR", root=True), n.company("ACHETEUR"), n.person("PATRON")
        n.link(boss, seller, "ancien_dirigeant")
        n.link(boss if commun else n.person("AUTRE"), buyer)
        event(n, seller, "collective", date(2024, 6, 1))
        event(n, buyer, "vente", vente, registre=[buyer.siren], precedent_exploitant={"numeroImmatriculation": seller.siren})
        assert [f.severity for f in n.flags("FONDS_CEDE_AVANT_PROCEDURE")] == attendu


def test_short_lived_profile():
    with SessionLocal() as db:
        n = net(db)
        e = n.company("ECLAIR", root=True, date_creation="2023-01-01", tranche_effectif_salarie="NN", activite_principale="43.29A",
                      saisis=[bilan(2023, capital_social=100)])
        assert not n.flags("PROFIL_SOCIETE_EPHEMERE")  # toujours en activité
        event(n, e, "collective", date(2024, 6, 1))
        assert [f.severity for f in n.flags("PROFIL_SOCIETE_EPHEMERE")] == ["medium"]
        n.ratios(e, 2023, chiffre_d_affaires=2_000_000)
        event(n, e, "modification", date(2024, 4, 1), "modification survenue sur l'administration")
        assert [f.severity for f in n.flags("PROFIL_SOCIETE_EPHEMERE")] == ["high"]
        n2 = net(db)
        event(n2, n2.company("ANCIENNE", root=True, date_creation="2010-01-01", tranche_effectif_salarie="NN", activite_principale="43.29A",
                             saisis=[bilan(2023, capital_social=100)]), "collective", date(2024, 6, 1))
        assert not n2.flags("PROFIL_SOCIETE_EPHEMERE")


def test_holding_and_property_company():
    with SessionLocal() as db:
        n = net(db)
        where = {"siege_adresse": "12 RUE FICTIVE 69000 LYON"}
        root = n.company("ATELIER", root=True, activite_principale="25.62B", **where)
        holding = n.company("TETE", activite_principale="70.22Z", tranche_effectif_salarie="NN")
        sci = n.company("MURS", nj="6540", activite_principale="68.20B", **where)
        boss = n.person("PATRON")
        for c in (root, holding, sci):
            n.link(boss, c)
        assert not n.flags("HOLDING_SANS_MOYENS")  # chiffre d'affaires inconnu
        n.ratios(holding, 2024, chiffre_d_affaires=240_000)
        assert [(f.entity_id, f.severity) for f in n.flags("HOLDING_SANS_MOYENS")] == [(holding.id, "low")]
        assert [(f.entity_id, f.severity) for f in n.flags("SCI_MEME_ADRESSE")] == [(root.id, "info")]
        p = points(n, root, holding, sci, boss)
        assert p["3.2"] == "signal" and p["3.3"] == "manuel"


def test_auditor_with_trading_company():
    with SessionLocal() as db:
        n = net(db)
        root, shop, firm = (n.company("CLIENTE", root=True, activite_principale="25.62B"), n.company("BOUTIQUE", activite_principale="47.65Z"),
                            n.company("CABINET", activite_principale="69.20Z"))
        auditor = n.person("AUDITEUR")
        n.link(auditor, root, "commissaire_aux_comptes", "Commissaire aux comptes titulaire")
        n.link(auditor, firm)
        assert not n.flags("CAC_ACTIVITE_COMMERCIALE") and points(n, root, auditor)["1.4"] == "manuel"
        n.link(auditor, shop)
        assert [f.entity_id for f in n.flags("CAC_ACTIVITE_COMMERCIALE")] == [auditor.id]


def test_association_whose_head_runs_a_company():
    with SessionLocal() as db:
        n = net(db)
        root, firm, boss = n.company("ASSOCIATION FICTIVE", root=True, nj="9220", activite_principale="94.99Z"), n.company("CONSEIL", activite_principale="73.11Z"), n.person("PATRON")
        n.link(boss, root)
        n.link(boss, firm)
        assert len(n.flags("ASSOCIATION_DIRIGEANT_SOCIETE")) == 1 and points(n, root, firm, boss)["2.6"] == "manuel"


def test_powers_limited_by_statutes():
    def codes(text):
        return [m["code"] for m in extract_facts([Page.native(1, text)], None)["mentions"]]
    assert "limitation_pouvoirs" in codes("Le gérant ne peut, sans l'autorisation préalable des associés, contracter un emprunt.")
    assert "limitation_pouvoirs" not in codes("Le gérant dispose des pouvoirs les plus étendus pour agir au nom de la société.")
