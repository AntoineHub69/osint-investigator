"""Pistes d'investigation : les six vérifications de l'enquêteur, automatisées autant que les
sources publiques le permettent.

Chaque piste renvoie :
- statut : "alerte" (élément à creuser trouvé), "rien_signale" (vérifié, rien trouvé), "partiel" (donnée
  manquante, ex. comptes confidentiels ou RNE non configuré), "manuel" (aucune source automatisable) ;
- constats : faits relevés, chacun avec sa source (URL) ;
- a_faire : vérifications qui restent manuelles (greffe, sources payantes ou non publiques) ;
- liens : accès directs aux sources publiques.
Aucun constat n'est inventé : sans donnée, la piste le dit."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, Entity, Event, Investigation, Relation
from .accounts_audit import bfr_series, flows_series
from .qualify import normalize


def _d(v) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


MANDATAIRE_RE = re.compile(
    r"(mandataire judiciaire|liquidateur(?: judiciaire)?|administrateur judiciaire|commissaire a l'execution du plan)"
    r"\s*:?\s*([^,;.]{3,80})")
CESSION_RE = re.compile(r"(?:plan de cession|cession).{0,120}?au profit de\s+(?:la societe\s+|la sas\s+|la sarl\s+)?([^,;.]{3,80})")


def _company_label(e: Entity) -> str:
    return e.label or (e.data or {}).get("profil_mandat", {}).get("nom_complet") or e.siren or "?"


class Context:
    def __init__(self, db: Session, inv: Investigation):
        self.inv = inv
        self.ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv.id)))
        self.by_id = {e.id: e for e in self.ents}
        self.by_siren = {e.siren: e for e in self.ents if e.kind == "company" and e.siren}
        self.root = next((e for e in self.ents if e.is_root), None)
        self.rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id)))
        self.events = list(db.scalars(select(Event).where(Event.investigation_id == inv.id)))
        self.docs = list(db.scalars(select(Document).where(Document.investigation_id == inv.id)))


# ---------------------------------------------------------------- 1. procédures et reprise d'actifs
def procedures_and_takeovers(c: Context) -> dict:
    constats, reprises = [], []
    procs = [ev for ev in c.events if ev.category == "bodacc_collective"]
    for ev in sorted(procs, key=lambda e: e.date or date.min, reverse=True)[:15]:
        ent = c.by_id.get(ev.entity_id)
        j = (ev.data or {}).get("jugement") or {}
        txt = normalize(j.get("complementJugement") or ev.description or "")
        mandataires = sorted({m.group(1) + " : " + m.group(2).strip() for m in MANDATAIRE_RE.finditer(txt)})[:3]
        constats.append({"texte": f"{ent.label if ent else '?'} – {j.get('nature') or ev.title} ({ev.date})"
                         + (f" ; {', '.join(mandataires)}" if mandataires else "")
                         + (f" ; tribunal : {(ev.data or {}).get('tribunal')}" if (ev.data or {}).get("tribunal") else ""),
                         "url": ev.url, "date": str(ev.date) if ev.date else None})
        for m in CESSION_RE.finditer(txt):
            buyer = m.group(1).strip()
            linked = [e for e in c.ents if e.kind == "company" and normalize(e.label) and normalize(e.label) in buyer]
            reprises.append({"repreneur": buyer, "societe_liee": linked[0].label if linked else None,
                             "via": "plan de cession", "date": str(ev.date) if ev.date else None, "url": ev.url})
    # Fonds de commerce de la cible repris par une autre société (annonces BODACC « vente » / « création »)
    if c.root:
        for ev in c.events:
            if ev.entity_id != c.root.id or ev.category not in ("bodacc_vente", "bodacc_creation"):
                continue
            prec = (ev.data or {}).get("precedent_exploitant") or {}
            num = normalize(str(prec)).replace(" ", "")
            if not c.root.siren or c.root.siren not in num:
                continue
            for siren in (ev.data or {}).get("registre") or []:
                if siren == c.root.siren:
                    continue
                linked = c.by_siren.get(siren)
                reprises.append({"repreneur": linked.label if linked else siren, "siren": siren,
                                 "societe_liee": linked.label if linked else None, "via": "cession de fonds",
                                 "date": str(ev.date) if ev.date else None, "url": ev.url})
    for r in reprises:
        constats.append({"texte": f"Reprise ({r['via']}) par {r['repreneur']}"
                         + (" — société présente dans le réseau de l'entreprise" if r["societe_liee"] else " — lien avec le réseau non établi"),
                         "url": r["url"], "date": r["date"], "alerte": bool(r["societe_liee"])})
    statut = "alerte" if any(r["societe_liee"] for r in reprises) or any(
        ev.entity_id == (c.root.id if c.root else None) for ev in procs) else ("rien_signale" if not procs else "alerte")
    return {
        "id": "procedures", "titre": "Jugements et reprise d'actifs par des sociétés liées",
        "statut": statut if (procs or reprises) else "rien_signale",
        "resume": (f"{len(procs)} jugement(s) de procédure collective dans le réseau, {len(reprises)} reprise(s) identifiée(s)"
                   if procs or reprises else "Aucune procédure collective ni reprise publiée au BODACC dans le réseau collecté"),
        "constats": constats, "reprises": reprises,
        "a_faire": ["Obtenir la copie des jugements au greffe du tribunal compétent (plan, liquidation, désignation du mandataire).",
                    "Pour chaque repreneur, comparer dirigeants et associés avec ceux de la société cédée (reprise par les mêmes personnes)."],
    }


# ---------------------------------------------------------------- 2. chronologie des nominations
def nominations_timeline(c: Context) -> dict:
    root = c.root
    if not root:
        return {"id": "nominations", "titre": "Chronologie des nominations", "statut": "partiel", "resume": "Entreprise introuvable",
                "constats": [], "a_faire": []}
    gouv = [{**g, "roles": [r for r in g.get("roles") or [] if r]} for g in (root.data or {}).get("gouvernance") or [] if g]
    timeline = []
    first_seen, last_seen = {}, {}
    for g in gouv:
        d = _d(g.get("date"))
        names = [f"{r.get('role')} : {r.get('nom')}" for r in g.get("roles") or []]
        timeline.append({"date": g.get("date"), "source": "BODACC", "texte": " ; ".join(names)[:400], "url": g.get("url")})
        for r in g.get("roles") or []:
            k = normalize(r.get("nom"))
            if not k or "commissaire" in normalize(r.get("role")):
                continue
            first_seen.setdefault(k, (d, r.get("nom")))
            last_seen[k] = d
    actes = [doc for doc in c.docs if doc.kind == "acte" and doc.entity_id == root.id]
    for a in actes:
        t = normalize(a.title)
        if any(w in t for w in ("nomination", "proces-verbal", "proces verbal", "decision", "changement", "demission", "statuts")):
            timeline.append({"date": str(a.date) if a.date else None, "source": "RNE (acte déposé)", "texte": a.title, "url": a.url})
    timeline.sort(key=lambda x: x["date"] or "")
    constats = []
    # Mandats courts : présent dans une composition publiée, absent de la composition suivante moins de 12 mois
    # plus tard. Limité aux petites gouvernances : pour les grands conseils, le BODACC ne publie souvent que
    # les changements, et une absence n'y signifie pas un départ.
    if 2 <= len(gouv) and len(first_seen) <= 6:
        comps = [(_d(g.get("date")), {normalize(r.get("nom")) for r in g.get("roles") or []}) for g in gouv]
        for k, (d0, label) in first_seen.items():
            d_last = last_seen.get(k)
            nxt = next((d for d, names in comps if d and d_last and d > d_last and k not in names), None)
            if d0 and nxt and (nxt - d0).days < 365:
                constats.append({"texte": f"{label} : nommé(e) au plus tard le {d0}, n'apparaît plus dans la composition "
                                 f"publiée le {nxt} (mandat de moins d'un an)", "alerte": True})
    # Changements de dirigeants dans les 6 mois précédant une procédure collective
    procs = [ev.date for ev in c.events if ev.category == "bodacc_collective" and ev.entity_id == root.id and ev.date]
    changes = [ev for ev in c.events if ev.entity_id == root.id and ev.category == "bodacc_modification"
               and "administration" in normalize(ev.description) and ev.date]
    for p in procs:
        before = [ev for ev in changes if 0 <= (p - ev.date).days <= 183]
        if before:
            constats.append({"texte": f"{len(before)} changement(s) de dirigeants dans les 6 mois précédant le jugement du {p}",
                             "url": before[0].url, "alerte": True})
    per_year = defaultdict(int)
    for ev in changes:
        per_year[ev.date.year] += 1
    busy = {y: n for y, n in per_year.items() if n >= 2}
    if busy:
        constats.append({"texte": "Années avec plusieurs changements de dirigeants : "
                         + ", ".join(f"{y} ({n})" for y, n in sorted(busy.items())), "alerte": len(busy) > 1 and len(first_seen) <= 6})
    statut = "alerte" if any(x.get("alerte") for x in constats) else ("rien_signale" if timeline else "partiel")
    return {
        "id": "nominations", "titre": "Chronologie des nominations",
        "statut": statut, "resume": f"{len(timeline)} événement(s) de gouvernance reconstitué(s) (BODACC et actes RNE)",
        "constats": constats, "chronologie": timeline[-40:],
        "a_faire": ["Télécharger les procès-verbaux d'AG et décisions listés (RNE) pour connaître le motif de chaque changement "
                    "(cession de parts, révocation, démission, conflit).",
                    "Rechercher un éventuel prête-nom : dirigeant sans autre mandat ni lien apparent avec l'activité, nommé peu avant des difficultés."],
    }


# ---------------------------------------------------------------- 3. dépôt des comptes
def accounts_filing(c: Context, today: date | None = None) -> dict:
    today = today or date.today()
    root = c.root
    if not root:
        return {"id": "comptes", "titre": "Dépôt des comptes", "statut": "partiel", "resume": "", "constats": [], "a_faire": []}
    data = root.data or {}
    inpi = data.get("comptes_inpi")
    depots_inpi = {str(_d(x.get("date_cloture"))): x for x in (inpi or {}).get("depots") or [] if _d(x.get("date_cloture"))}
    bodacc_years = {str(_d(x)) for x in ((data.get("bodacc") or {}).get("depots_comptes") or []) if _d(x)}
    created = _d((data.get("identite") or {}).get("date_creation"))
    # Exercices attendus : clôtures observées, sinon 31/12 des 5 dernières années échues depuis plus de 7 mois
    known = sorted(set(depots_inpi) | bodacc_years)
    month_day = (12, 31)
    if known:
        last = _d(known[-1])
        month_day = (last.month, last.day)
    expected = []
    for y in range(today.year - 5, today.year + 1):
        try:
            d = date(y, *month_day)
        except ValueError:
            d = date(y, month_day[0], 28)
        if (today - d).days > 214 and (not created or d > created):
            expected.append(d)
    rows, missing = [], []
    for d in expected:
        k = str(d)
        if k in depots_inpi:
            conf = depots_inpi[k].get("confidentialite")
            etat = "déposés" + (" (confidentiels)" if conf and "onfidentiel" in str(conf) else "")
        elif k in bodacc_years:
            etat = "dépôt publié au BODACC"
        else:
            etat = "aucune trace de dépôt"
            missing.append(k)
        rows.append({"exercice": k, "etat": etat})
    constats = [{"texte": f"Exercice clos le {r['exercice']} : {r['etat']}", "alerte": r["etat"] == "aucune trace de dépôt"} for r in rows]
    conf = [r for r in rows if "confidentiels" in r["etat"]]
    statut = "alerte" if missing else ("partiel" if inpi is None else "rien_signale")
    return {
        "id": "comptes", "titre": "Comptes déposés, confidentiels ou non déposés",
        "statut": statut,
        "resume": (f"{len(missing)} exercice(s) sans trace de dépôt sur {len(rows)}" if missing
                   else f"{len(rows)} exercice(s) vérifié(s), dont {len(conf)} sous option de confidentialité")
                  + ("" if inpi is not None else " (RNE INPI non consulté : vérification basée sur le BODACC)"),
        "constats": constats, "exercices": rows,
        "a_faire": ["En cas d'absence de dépôt, demander au greffe si une injonction de déposer a été prononcée par le président du tribunal."],
    }


# ---------------------------------------------------------------- 4. parcours des dirigeants
def directors_track_record(c: Context) -> dict:
    root = c.root
    out, constats = [], []
    if not root:
        return {"id": "dirigeants", "titre": "Parcours des dirigeants", "statut": "partiel", "resume": "", "constats": [], "a_faire": []}
    dir_ids = {r.source_id for r in c.rels if r.target_id == root.id and r.kind in ("dirigeant", "ancien_dirigeant")
               and c.by_id.get(r.source_id) and c.by_id[r.source_id].kind == "person"}
    if root.kind == "person":
        dir_ids = {root.id}
    for pid in dir_ids:
        p = c.by_id[pid]
        comps = [c.by_id[r.target_id] for r in c.rels if r.source_id == pid and r.kind in ("dirigeant", "ancien_dirigeant")
                 and r.target_id in c.by_id]
        comps = list({e.id: e for e in comps}.values())
        ceased, ephemeral, procs = [], [], []
        for e in comps:
            d = e.data or {}
            ident = d.get("identite") or d.get("profil_mandat") or {}
            if ident.get("etat_administratif") == "C":
                ceased.append(e.label)
                c0, c1 = _d(ident.get("date_creation")), _d(ident.get("date_fermeture"))
                if c0 and c1 and (c1 - c0).days < 3 * 365:
                    ephemeral.append(f"{e.label} ({c0.year}-{c1.year})")
            if (d.get("bodacc") or {}).get("procedures"):
                procs.append(e.label)
        sanctions = ((p.data or {}).get("sanctions_bodacc") or {}).get("resultats") or []
        item = {"personne": p.label, "mandats": len(comps), "cessees": len(ceased), "ephemeres": ephemeral,
                "procedures": procs, "sanctions": sanctions}
        out.append(item)
        alert = len(procs) >= 2 or len(ephemeral) >= 2 or bool(sanctions)
        txt = f"{p.label} : {len(comps)} mandat(s) identifié(s), {len(ceased)} société(s) cessée(s)"
        if ephemeral:
            txt += f", dont {len(ephemeral)} de moins de 3 ans ({', '.join(ephemeral[:4])})"
        if procs:
            txt += f" ; procédures collectives : {', '.join(procs[:4])}"
        constats.append({"texte": txt, "alerte": alert})
        for s in sanctions:
            constats.append({"texte": f"{s.get('nature')} publié le {s.get('date')} au nom de « {s.get('personne')} »"
                             + (f" — mentionne {', '.join(s['societe_citee_liee'])} (société du réseau : identité très probable)"
                                if s.get("societe_citee_liee") else " — homonymie possible (le BODACC ne publie pas la date de naissance)"),
                             "url": s.get("url"), "alerte": True})
    statut = "alerte" if any(x.get("alerte") for x in constats) else ("rien_signale" if out else "partiel")
    return {
        "id": "dirigeants", "titre": "Parcours des dirigeants multi-mandataires",
        "statut": statut, "resume": f"{len(out)} dirigeant(s) personne(s) physique(s) analysé(s)",
        "constats": constats, "dirigeants": out,
        "a_faire": ["Le fichier national des interdits de gérer n'est pas public : interroger le greffe en cas de doute.",
                    "Confirmer l'identité (date de naissance) avant toute conclusion sur une sanction publiée au BODACC."],
    }


# ---------------------------------------------------------------- 5. BFR et dettes fiscales et sociales
def working_capital(c: Context) -> dict:
    root = c.root
    inpi = ((root.data or {}).get("comptes_inpi") if root else None)
    series = bfr_series((inpi or {}).get("bilans_saisis") or [])
    constats = []
    if len(series) >= 2:
        a, b = series[-2], series[-1]
        if a["dettes_fiscales_sociales"] and b["dettes_fiscales_sociales"] and b["dettes_fiscales_sociales"] > 1.5 * a["dettes_fiscales_sociales"]:
            ca_a, ca_b = a.get("chiffre_affaires") or 0, b.get("chiffre_affaires") or 0
            if not ca_a or ca_b < 1.2 * ca_a:
                constats.append({"texte": f"Dettes fiscales et sociales en hausse de {(b['dettes_fiscales_sociales'] / a['dettes_fiscales_sociales'] - 1) * 100:.0f} % "
                                 f"({a['exercice']} → {b['exercice']}) sans hausse comparable du chiffre d'affaires", "alerte": True})
        if a.get("bfr_jours_ca") is not None and b.get("bfr_jours_ca") is not None and b["bfr_jours_ca"] - a["bfr_jours_ca"] >= 30:
            constats.append({"texte": f"BFR passé de {a['bfr_jours_ca']} à {b['bfr_jours_ca']} jours de chiffre d'affaires", "alerte": True})
    if series and series[-1].get("dfs_pct_ca") is not None and series[-1]["dfs_pct_ca"] > 20:
        constats.append({"texte": f"Dettes fiscales et sociales = {series[-1]['dfs_pct_ca']} % du chiffre d'affaires ({series[-1]['exercice']})",
                         "alerte": True})
    if series:
        statut = "alerte" if constats else "rien_signale"
        resume = f"BFR et dettes fiscales et sociales calculés sur {len(series)} exercice(s) (comptes saisis INPI)"
    else:
        statut = "partiel"
        resume = ("Comptes détaillés indisponibles : RNE INPI non configuré, comptes confidentiels ou bilan simplifié"
                  if inpi is None or not (inpi or {}).get("bilans_saisis") else "Bilans simplifiés : détail des dettes non disponible")
    return {
        "id": "bfr", "titre": "Liasse : BFR, dettes fiscales et sociales",
        "statut": statut, "resume": resume, "constats": constats, "series": series,
        "a_faire": ["Consulter l'état des inscriptions de privilèges (Trésor, URSSAF) au greffe : service payant, non automatisable gratuitement."],
    }


# ---------------------------------------------------------------- 5 bis. argent public, distributions, financements
def _eur(v) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def money_flows(c: Context) -> dict:
    """Subventions reçues, dividendes estimés, dividendes reçus des filiales et dépendance aux comptes courants,
    à partir des comptes saisis INPI. Croisé avec les marchés publics déjà collectés pour l'argent public."""
    root = c.root
    inpi = ((root.data or {}).get("comptes_inpi") if root else None)
    rows = flows_series((inpi or {}).get("bilans_saisis") or [])
    constats = []
    for r in rows[-5:]:
        ex = r["exercice"]
        if r.get("subventions_exploitation"):
            constats.append({"texte": f"{ex} : subventions d'exploitation reçues {_eur(r['subventions_exploitation'])}"
                             + (f" ({r['subventions_pct_ca']} % du CA)" if r.get("subventions_pct_ca") is not None else ""),
                             "alerte": (r.get("subventions_pct_ca") or 0) >= 10 and r["subventions_exploitation"] >= 50_000})
        if r.get("distribution_estimee"):
            prev = r.get("resultat_precedent")
            alerte = r["distribution_estimee"] >= 50_000 and ((prev is not None and (prev <= 0 or r["distribution_estimee"] > 1.1 * prev))
                                                              or (r.get("resultat_net") or 0) < 0)
            constats.append({"texte": f"{ex} : environ {_eur(r['distribution_estimee'])} sortis des capitaux propres (dividendes estimés)"
                             + (f", bénéfice de l'exercice précédent {_eur(prev)}" if prev is not None else "")
                             + (" — estimation indicative (capital modifié)" if r.get("distribution_indicative") else ""),
                             "alerte": alerte})
        if r.get("produits_participations"):
            constats.append({"texte": f"{ex} : produits de participations {_eur(r['produits_participations'])} (dividendes remontés des filiales)"})
        if r.get("dettes_financieres_diverses") and (r.get("dfd_pct_bilan") or 0) >= 15:
            constats.append({"texte": f"{ex} : emprunts et dettes financières divers {_eur(r['dettes_financieres_diverses'])}, "
                             f"{r['dfd_pct_bilan']} % du bilan (comptes courants d'associés notamment)",
                             "alerte": r["dfd_pct_bilan"] >= 30 and r["dettes_financieres_diverses"] >= 100_000})
    decp = (root.data or {}).get("decp") if root else None
    if decp and decp.get("total"):
        total = sum((x.get("total") or 0) for x in decp.get("par_nature") or [])
        constats.append({"texte": f"Commande publique : {decp['total']} marché(s) public(s) attribué(s) (titulaire ou co-titulaire)"
                         + (f", {_eur(total)} au total" if total else "") + " (détail dans l'onglet « Marchés publics »)"})
    if rows:
        statut = "alerte" if any(x.get("alerte") for x in constats) else "rien_signale"
        resume = f"Subventions, distributions et comptes courants lus sur {len(rows)} exercice(s) (comptes saisis INPI)"
    else:
        statut = "partiel"
        resume = ("Comptes détaillés indisponibles : RNE INPI non configuré, comptes confidentiels ou non saisis"
                  if root and root.kind == "company" else "Sans objet pour une personne")
    return {
        "id": "flux", "titre": "Argent public, dividendes et financements des associés",
        "statut": statut, "resume": resume, "constats": constats, "flux": rows[-5:],
        "a_faire": ["Le financeur d'une subvention n'apparaît pas dans la liasse : lire l'annexe des comptes, les délibérations "
                    "des collectivités et les fichiers d'aides publiques (aides à la presse, subventions aux associations).",
                    "Dividendes : confirmer avec le procès-verbal d'approbation des comptes (affectation du résultat) déposé au greffe.",
                    "Comptes courants : l'identité du prêteur figure parfois dans l'annexe (entreprises liées, parties liées)."],
    }


# ---------------------------------------------------------------- 6. sources complémentaires
def other_sources(c: Context) -> dict:
    root = c.root
    siren = root.siren if root else ""
    decp = (root.data or {}).get("decp") if root else None
    constats = []
    if decp:
        if decp.get("total"):
            constats.append({"texte": f"{decp['total']} marché(s) public(s) attribué(s) comme titulaire ou co-titulaire"
                             + (f", {decp['montant_total']:,.0f} € au total".replace(",", " ") if decp.get("montant_total") else "")
                             + (f" ({decp['periode']['debut']} – {decp['periode']['fin']})" if (decp.get("periode") or {}).get("debut") else "")})
            for m in [x for x in decp.get("marches") or [] if x][:5]:
                constats.append({"texte": f"{m.get('datenotification')} – {m.get('acheteur_nom') or m.get('acheteur_id')} – {(m.get('objet') or '')[:120]}"
                                 + (f" – {m['montant']:,.0f} €".replace(",", " ") if m.get("montant") else "")})
        else:
            constats.append({"texte": "Aucun marché public trouvé en tant que titulaire ou co-titulaire (DECP)"})
    commande = (root.data or {}).get("commande_publique") if root else None
    for x in [x for x in (commande or {}).get("societes") or [] if not x.get("cible") and x.get("total")][:5]:
        constats.append({"texte": f"Société liée {x['label']} ({x['lien']}) : {x['total']} marché(s) public(s)"
                         + (f", {x['montant_total']:,.0f} €".replace(",", " ") if x.get("montant_total") else "")})
    boamp = (root.data or {}).get("boamp") if root else None
    if boamp:
        if boamp.get("retenus"):
            constats.append({"texte": f"BOAMP : {boamp['retenus']} avis d'attribution au nom de « {boamp['recherche']} »"
                             + (f", dont {boamp['en_groupement']} avec plusieurs titulaires (lots ou groupement)" if boamp.get("en_groupement") else "")
                             + (" ; principaux acheteurs : " + ", ".join(f"{a} ({n})" for a, n in boamp.get("principaux_acheteurs", [])[:5])
                                if boamp.get("principaux_acheteurs") else "")})
            for a in (boamp.get("avis") or [])[:8]:
                constats.append({"texte": f"{a.get('acheteur')} – {(a.get('objet') or '')[:120]}"
                                 + (" (titulaires : " + ", ".join(a["titulaires"][:4]) + ")" if a.get("groupement") else ""),
                                 "url": a.get("url"), "date": a.get("date")})
        else:
            constats.append({"texte": f"BOAMP : aucun avis d'attribution au nom exact de « {boamp['recherche']} »"})
    sanctions = [d for d in c.docs if d.kind == "sanction"]
    screened = any("Sanctions :" in (l.get("msg") or "") for l in (c.inv.log or []))
    for d in sorted(sanctions, key=lambda d: (d.homonym_risk != "faible", str(d.date or "")), reverse=False)[:20]:
        ent = c.by_id.get(d.entity_id)
        constats.append({"texte": f"{d.title} ({d.publisher}) visant {ent.label if ent else '?'}"
                         + (f" — {d.excerpt[:160]}" if d.excerpt else "")
                         + (" — homonymie possible, à vérifier" if d.homonym_risk != "faible" else ""),
                         "url": d.url, "date": str(d.date) if d.date else None, "alerte": True})
    bilan = ((root.data or {}).get("sanctions") or {}).get("sources") or [] if root else []
    # Listes non lues ou lues en partie : ne jamais les présenter comme vérifiées
    gaps = [s for s in bilan if s.get("id") in ("amf", "gels", "sanctions_ue") and s.get("statut") != "ok"]
    for s in gaps:
        constats.append({"texte": f"{s['nom']} : {s.get('erreur') or 'source non vérifiée.'}", "url": s.get("lien")})
    if screened and not sanctions and gaps:
        constats.append({"texte": "Aucune correspondance dans les listes de sanctions effectivement lues ; le criblage est incomplet."})
    elif screened and not sanctions:
        constats.append({"texte": "Aucune correspondance dans les sanctions AMF, le registre des gels des avoirs ni la liste "
                         "consolidée des sanctions de l'UE (entreprise, sociétés liées et dirigeants criblés automatiquement). "
                         "Cela ne prouve pas l'absence de sanction : voir l'onglet Sanctions pour ce que ces listes ne couvrent pas."})
    statut = "alerte" if sanctions else ("rien_signale" if (decp or screened) and not gaps else "partiel")
    return {
        "id": "sources", "titre": "Sources complémentaires : marchés publics, sanctions, gels des avoirs",
        "statut": statut,
        "resume": ("Marchés publics vérifiés automatiquement (DECP) ; criblage des sanctions incomplet, une source était indisponible"
                   if screened and gaps else
                   "Marchés publics (DECP), sanctions AMF, gels des avoirs et sanctions de l'UE vérifiés automatiquement"
                   if screened else "Marchés publics vérifiés automatiquement (DECP) ; sanctions et gels des avoirs à consulter"),
        "constats": constats,
        "a_faire": [("Lire les décisions citées pour confirmer l'identité des personnes visées." if sanctions else
                     "Relancer l'investigation pour cribler automatiquement les sanctions AMF, les gels des avoirs et les sanctions de l'UE." if not screened else
                     "Relancer l'investigation plus tard, ou consulter les listes indisponibles avec leur lien." if gaps else
                     "Aucune action : criblage automatique sans résultat."),
                    "Sanctions de l'ACPR (banque, assurance, paiement, crypto-actifs) : consultation manuelle, le site refuse les accès automatisés.",
                    "Les groupements sont couverts par le BOAMP (recherche par nom : vérifier qu'il s'agit bien de la même société)."],
        "liens": [
            {"label": "Recherche de la personne (Annuaire des entreprises)",
             "url": f"https://annuaire-entreprises.data.gouv.fr/rechercher?q={(root.label if root else '')}"},
        ] if root and root.kind == "person" else [
            {"label": "Fiche RNE (actes et comptes)", "url": f"https://data.inpi.fr/entreprises/{siren}"},
            {"label": "Annuaire des entreprises", "url": f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siren}"},
            {"label": "Marchés publics (DECP)", "url": f"https://data.economie.gouv.fr/explore/dataset/decp-2022-marches-valides/table/?q={siren}"},
            {"label": "AMF (rubrique Sanctions et transactions)", "url": "https://www.amf-france.org/fr"},
            {"label": "BOAMP (avis de marchés)", "url": f"https://www.boamp.fr/pages/recherche/?q={(root.label if root else '')}"},
            {"label": "ACPR (rubrique Commission des sanctions)", "url": "https://acpr.banque-france.fr/fr/sanctions"},
            {"label": "Carte des sanctions de l'UE", "url": "https://www.sanctionsmap.eu/"},
            {"label": "Registre des gels des avoirs", "url": "https://gels-avoirs.dgtresor.gouv.fr/"},
        ],
    }


def build_leads(db: Session, inv: Investigation) -> list[dict]:
    c = Context(db, inv)
    if c.root and c.root.kind == "person":
        return [directors_track_record(c), procedures_and_takeovers(c), other_sources(c)]
    return [procedures_and_takeovers(c), nominations_timeline(c), accounts_filing(c), directors_track_record(c),
            working_capital(c), money_flows(c), other_sources(c)]
