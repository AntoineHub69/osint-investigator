"""Comparaison sectorielle et tendances : calculs sur des valeurs synthétiques."""
from datetime import date

from app.models import Financial
from app.services.benchmark import compute, neighbour_tranches, position, quantiles
from app.services.financial import analyze


def test_quantiles_and_position():
    st = quantiles([1, 2, 3, 4, 5, 6, 7, 8, 9])
    assert st["mediane"] == 5 and st["q1"] == 3 and st["q3"] == 7 and st["n"] == 9
    assert position(8, st, True) == "quart supérieur (favorable)"
    assert position(8, st, False) == "quart supérieur (défavorable)"
    assert position(5, st, True) == "dans la moyenne"
    assert neighbour_tranches("11") == ["03", "11", "12"] and neighbour_tranches("NN") == []


def test_compute_requires_enough_peers():
    peers = [{"marge_ebe": float(i), "chiffre_d_affaires": 100.0, "resultat_net": float(i)} for i in range(10)]
    out = compute({"marge_ebe": 9.5, "chiffre_d_affaires": 100.0, "resultat_net": 1.0}, peers)
    assert out["marge_ebe"]["position"] == "quart supérieur (favorable)"
    assert out["marge_nette"]["n"] == 10
    assert compute({"marge_ebe": 1}, peers[:5]) == {}


def test_trends():
    rows = [Financial(fiscal_year_end=date(2020 + i, 12, 31), metrics={"chiffre_d_affaires": 100 + 10 * i, "resultat_net": 10 - 5 * i,
                                                                         "_type_bilan": "C"}) for i in range(4)]
    t = {x["indicateur"]: x for x in analyze(rows)["tendances"]}
    assert t["chiffre_d_affaires"]["sens"] == "hausse continue" and t["chiffre_d_affaires"]["favorable"] is True
    assert t["resultat_net"]["sens"] == "baisse continue" and t["resultat_net"]["favorable"] is False
