"""Intelligence artificielle : synthèse, pistes d'investigation, analyse de documents.

Fournisseur au choix, via n'importe quel point d'accès compatible OpenAI :
  - Ollama auto-hébergé (gratuit, open source)            LLM_BASE_URL=http://ollama:11434/v1
  - Groq (offre gratuite, modèles open source Llama…)     LLM_BASE_URL=https://api.groq.com/openai/v1
  - OpenRouter (modèles suffixés « :free »)               LLM_BASE_URL=https://openrouter.ai/api/v1
Si aucun fournisseur n'est configuré, un moteur déterministe (règles + gabarits)
produit la synthèse : l'IA n'est jamais obligatoire.

Garde-fou : le modèle ne reçoit QUE les faits collectés (avec leurs sources) et a pour
consigne de ne rien inventer ; ses sorties sont étiquetées « générées par IA »."""
import json
import logging
from collections import Counter

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Document, Entity, Financial, Investigation, RedFlag, Relation
from . import executive

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Tu es analyste en intelligence économique et audit financier. Tu rédiges en français, de façon factuelle, "
    "prudente et sourcée. Tu n'utilises QUE les faits fournis dans le contexte JSON. Tu n'inventes aucun fait, "
    "aucun chiffre, aucune décision. Tu distingues les condamnations définitives, les procédures en cours et les "
    "simples mentions médiatiques. Tu signales les risques d'homonymie. Si une information manque, dis-le."
)

SEVERITY_FR = {"critical": "critique", "high": "élevé", "medium": "modéré", "low": "faible", "info": "info"}


def llm_configured() -> bool:
    return bool(get_settings().llm_endpoint[0])


def llm_model() -> str:
    return get_settings().llm_endpoint[2]


async def chat(messages: list[dict], max_tokens: int = 1200, temperature: float = 0.2) -> str:
    base, key, model = get_settings().llm_endpoint
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            f"{base.rstrip('/')}/chat/completions",
            headers=headers,
            json={"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature},
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()


def build_context(db: Session, inv: Investigation, max_items: int = 40) -> dict:
    ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv.id)))
    root = next((e for e in ents if e.is_root), None)
    flags = list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv.id)))
    fins = list(db.scalars(select(Financial).where(Financial.investigation_id == inv.id)))
    rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id)))
    docs = list(db.scalars(select(Document).where(Document.investigation_id == inv.id)))
    by_id = {e.id: e for e in ents}
    ctx = {
        "entreprise": (root.data or {}).get("identite") if root else None,
        "siege": (root.data or {}).get("siege") if root else None,
        "dirigeants": [
            {"nom": by_id[r.source_id].label, "role": r.role, "type": r.kind}
            for r in rels if root and r.target_id == root.id and r.kind in ("dirigeant", "dirigeant_pm", "ancien_dirigeant")
        ][:max_items],
        "reseau": {
            "nb_entites": len(ents),
            "nb_societes": sum(1 for e in ents if e.kind == "company"),
            "nb_personnes": sum(1 for e in ents if e.kind == "person"),
            "types_relations": dict(Counter(r.kind for r in rels)),
        },
        "finances": [
            {"exercice": str(f.fiscal_year_end), **{k: v for k, v in f.metrics.items() if not k.startswith("_")}}
            for f in sorted(fins, key=lambda f: f.fiscal_year_end, reverse=True) if root and f.entity_id == root.id
        ][:5],
        "red_flags": [
            {"code": f.code, "gravite": f.severity, "confiance": f.confidence, "titre": f.title, "description": f.description}
            for f in sorted(flags, key=lambda f: -SEVERITY_ORDER.get(f.severity, 0))
        ][:max_items],
        "bodacc": (root.data or {}).get("bodacc") if root else None,
        "presse": [
            {"titre": d.title, "media": d.publisher, "date": str(d.date), "qualification": d.qualification,
             "homonymie": d.homonym_risk, "pertinence": (d.data or {}).get("score")}
            for d in sorted((d for d in docs if d.kind == "presse" and d.homonym_risk != "eleve"),
                            key=lambda d: -((d.data or {}).get("score") or 0))
        ][:15],
        "decisions": [{"titre": d.title, "qualification": d.qualification} for d in docs if d.kind == "decision"][:10],
    }
    ctx["synthese"] = executive.build(flags, by_id, inv.risk_detail)
    if root and root.kind == "person":
        prof = (root.data or {}).get("profil_personne") or {}
        ctx["entreprise"] = None
        ctx["personne"] = {
            "nom": root.label, "naissance": (prof.get("personne") or {}).get("naissance"),
            "homonymie": prof.get("homonymie"), "statistiques": prof.get("stats"),
            "mandats": [{k: m.get(k) for k in ("denomination", "siren", "fonctions", "statut_mandat", "etat_administratif",
                                                "date_creation", "date_fermeture", "courte_duree", "procedure_collective",
                                                "identite_confirmee", "sources")} for m in (prof.get("mandats") or [])][:max_items],
            "sanctions_bodacc": prof.get("sanctions_bodacc"),
        }
    return ctx


SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


def person_summary(ctx: dict) -> str:
    p = ctx["personne"]
    st = p.get("statistiques") or {}
    flags = ctx.get("red_flags") or []
    lines = [f"{p['nom']}" + (f", né(e) en {p['naissance']}" if p.get("naissance") else " (date de naissance non précisée)")
             + f" : {st.get('mandats', 0)} mandat(s) identifié(s), dont {st.get('en_cours', 0)} en cours et {st.get('passes', 0)} "
             f"passé(s). {st.get('confirmes', 0)} sont confirmés par le registre national des entreprises"
             + (f" ; {st.get('a_confirmer')} proviennent uniquement d'annonces BODACC et restent à confirmer." if st.get("a_confirmer") else ".")]
    risk = []
    if st.get("societes_fermees"):
        risk.append(f"{st['societes_fermees']} société(s) fermée(s)")
    if st.get("courte_duree"):
        risk.append(f"{st['courte_duree']} de courte durée (moins de 3 ans)")
    if st.get("procedures_collectives"):
        risk.append(f"{st['procedures_collectives']} ayant fait l'objet d'une procédure collective")
    if risk:
        lines.append("Parmi ses sociétés : " + ", ".join(risk) + ".")
    sanctions = p.get("sanctions_bodacc") or []
    if sanctions:
        lines.append(f"{len(sanctions)} jugement(s) d'interdiction de gérer ou de faillite personnelle publié(s) au BODACC à ce nom"
                     " ; le BODACC ne publie pas la date de naissance : identité à confirmer en lisant le jugement.")
    else:
        lines.append("Aucune interdiction de gérer ni faillite personnelle publiée au BODACC à ce nom.")
    if (p.get("homonymie") or {}).get("texte"):
        lines.append("Homonymie : " + p["homonymie"]["texte"])
    if flags:
        counts = Counter(f["gravite"] for f in flags)
        lines.append(f"{len(flags)} signal(aux) d'alerte : "
                     + ", ".join(f"{v} {SEVERITY_FR[k]}" for k, v in sorted(counts.items(), key=lambda kv: -SEVERITY_ORDER[kv[0]]))
                     + ". Principaux : " + "; ".join(f["titre"] for f in flags[:4]) + ".")
    else:
        lines.append("Aucun signal d'alerte n'a été détecté par les règles automatiques sur les sources consultées.")
    if (more := executive.plain(ctx.get("synthese") or executive.EMPTY)):
        lines.append(more)
    lines.append("Synthèse générée automatiquement à partir des seules données collectées ; à valider par l'analyste.")
    return "\n\n".join(lines)


def deterministic_summary(ctx: dict) -> str:
    if ctx.get("personne"):
        return person_summary(ctx)
    ident = ctx.get("entreprise") or {}
    flags = ctx.get("red_flags") or []
    fins = ctx.get("finances") or []
    lines = []
    etat = {"A": "active", "C": "cessée"}.get(ident.get("etat_administratif"), "d'état inconnu")
    lines.append(
        f"{ident.get('nom_complet', 'L’entreprise')} (SIREN {ident.get('siren', '?')}), créée le {ident.get('date_creation') or '?'}, "
        f"est {etat}. Activité principale (NAF) : {ident.get('activite_principale') or '?'}. "
        f"Siège : {(ctx.get('siege') or {}).get('adresse') or '?'}."
    )
    if ident.get("non_diffusible"):
        lines.append(
            "Cette entreprise est « non diffusible » au répertoire Sirene (opposition à la diffusion des données "
            "personnelles) : l'adresse et l'identité des personnes physiques sont masquées. Les éléments affichés "
            "proviennent des publications légales (BODACC) et, si configuré, du RNE de l'INPI."
        )
    net = ctx.get("reseau") or {}
    lines.append(
        f"L'investigation en cascade a identifié {net.get('nb_societes', 0)} société(s) et {net.get('nb_personnes', 0)} personne(s) "
        f"reliées par {sum((net.get('types_relations') or {}).values())} relation(s) documentée(s)."
    )
    if fins:
        f0 = fins[0]
        ca = f0.get("chiffre_d_affaires")
        rn = f0.get("resultat_net")
        lines.append(
            f"Dernier exercice publié ({f0['exercice']}) : chiffre d'affaires "
            f"{_eur(ca)}, résultat net {_eur(rn)}"
            + (f", EBE {_eur(f0.get('ebe'))}" if f0.get("ebe") is not None else "") + "."
        )
    else:
        lines.append("Aucun compte annuel public n'a été trouvé (comptes confidentiels, non déposés ou non encore publiés).")
    if flags:
        counts = Counter(f["gravite"] for f in flags)
        lines.append(
            f"{len(flags)} signal(aux) d'alerte : "
            + ", ".join(f"{v} {SEVERITY_FR[k]}" for k, v in sorted(counts.items(), key=lambda kv: -SEVERITY_ORDER[kv[0]]))
            + ". Principaux : " + "; ".join(f["titre"] for f in flags[:4]) + "."
        )
    else:
        lines.append("Aucun signal d'alerte n'a été détecté par les règles automatiques sur les sources consultées.")
    if (more := executive.plain(ctx.get("synthese") or executive.EMPTY)):
        lines.append(more)
    lines.append("Synthèse générée automatiquement à partir des seules données collectées ; à valider par l'analyste.")
    return "\n\n".join(lines)


def deterministic_hypotheses(ctx: dict) -> list[str]:
    codes = {f["code"] for f in ctx.get("red_flags") or []}
    out = []
    if "PROCEDURE_COLLECTIVE" in codes or "PROCEDURE_COLLECTIVE_LIEE" in codes:
        out.append("Consulter les jugements au greffe (plan, liquidation, mandataire) et vérifier la reprise d'actifs par des sociétés liées.")
    if "TURNOVER_DIRIGEANTS" in codes or "CHANGEMENT_CAC" in codes:
        out.append("Reconstituer la chronologie des nominations (procès-verbaux d'AG au RNE) et l'expliquer (cession, conflit, prête-nom).")
    if "COMPTES_NON_DEPOSES" in codes:
        out.append("Vérifier au RNE si les comptes ont été déposés sous option de confidentialité ou non déposés (injonction du tribunal).")
    if "ADRESSE_DOMICILIATION" in codes:
        out.append("Vérifier si l'adresse correspond à un domiciliataire agréé et si l'entreprise dispose de locaux réels.")
    if "MULTI_MANDATS" in codes or "SOCIETES_DEFAILLANTES_DIRIGEANT" in codes:
        out.append("Analyser le parcours des dirigeants multi-mandataires (sociétés éphémères, faillites en série, interdiction de gérer).")
    if "STRUCTURE_COMPLEXE" in codes:
        out.append("Remonter la chaîne de détention jusqu'aux bénéficiaires effectifs (demande d'accès RBE avec intérêt légitime).")
    if codes & {"DEGRADATION_CA", "PERTES_RECURRENTES", "AUTONOMIE_FAIBLE", "ENDETTEMENT_ELEVE"}:
        out.append("Obtenir la liasse fiscale complète et analyser l'évolution du BFR, des dettes fiscales et sociales (privilèges).")
    if "PRESSE_NEGATIVE" in codes:
        out.append("Qualifier chaque article (source primaire, date, identité exacte des personnes visées) pour écarter les homonymes.")
    out.append("Croiser avec les sources non automatisées : greffe (actes), marchés publics (DECP), sanctions AMF/ACPR, gels des avoirs.")
    return out


def _eur(v) -> str:
    if v is None:
        return "n.c."
    return f"{v:,.0f} €".replace(",", " ")


async def summarize_investigation(db: Session, inv: Investigation) -> tuple[str, str]:
    ctx = build_context(db, inv)
    synthese = ctx["synthese"]
    base = deterministic_summary(ctx)
    if not llm_configured():
        return base, "règles"
    db.commit()  # pas de transaction ouverte pendant l'appel au modèle
    try:
        text = await chat([
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Rédige la synthèse exécutive de cette investigation en texte simple, sans "
             "Markdown, avec exactement ces quatre titres, chacun sur sa ligne : « Faits marquants », « Montages détectés », "
             "« Qualifications juridiques possibles », « Pistes d'investigation ». Trois à cinq phrases par partie. Appuie-toi sur la clé "
             "« synthese ». Ne cite que les articles qui y figurent, avec leur numéro exact, et écris toujours « infraction possible, à "
             "vérifier », jamais « caractérisée ». Si une partie est vide, écris « Rien de relevé ». Contexte JSON :\n"
             + json.dumps({"synthese": synthese, **ctx}, ensure_ascii=False, default=str)[:24000]},
        ])
        invented = executive.articles(text) - executive.allowed(synthese)
        if invented:
            log.warning("Synthèse IA écartée, articles hors liste : %s", ", ".join(sorted(invented)))
            return base, "règles (texte de l'IA écarté : articles de loi non vérifiés)"
        return text + "\n\n— Synthèse générée par IA (" + llm_model() + ") à partir des données collectées ; à valider.", f"ia:{llm_model()}"
    except Exception as exc:
        log.warning("LLM indisponible, repli sur la synthèse déterministe : %s", exc)
        return base, "règles (IA indisponible)"


async def ask(db: Session, inv: Investigation, question: str) -> dict:
    ctx = build_context(db, inv)
    if not llm_configured():
        return {"answer": None, "engine": "aucun",
                "error": "Aucun modèle d'IA configuré. Renseignez LLM_BASE_URL (Ollama, Groq gratuit, OpenRouter…)."}
    db.commit()  # pas de transaction ouverte pendant l'appel au modèle
    answer = await chat([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Contexte JSON :\n{json.dumps(ctx, ensure_ascii=False, default=str)[:24000]}\n\nQuestion : {question}"},
    ])
    return {"answer": answer, "engine": f"ia:{llm_model()}"}


async def analyze_text(text: str) -> dict:
    """Analyse d'un document (texte extrait) : entités, montants, dates, incohérences."""
    if not llm_configured():
        return {"engine": "aucun", "error": "Aucun modèle d'IA configuré."}
    answer = await chat([
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "Analyse ce document. Réponds en JSON avec les clés : resume, personnes, societes (avec SIREN "
         "si présent), montants, dates_cles, incoherences, pistes. Document :\n" + text[:20000]},
    ], max_tokens=1500)
    try:
        start, end = answer.index("{"), answer.rindex("}") + 1
        return {"engine": f"ia:{llm_model()}", "result": json.loads(answer[start:end])}
    except ValueError:
        return {"engine": f"ia:{llm_model()}", "result": {"resume": answer}}
