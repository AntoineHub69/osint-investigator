"""Référentiel des textes cités à l'appui des signaux, et grille de contrôle de légalité.

Chaque article a été relu dans sa version en vigueur à la date VERIFIED_ON (base LEGI de la DILA). L'identifiant
LEGIARTI désigne une version précise : si l'article est modifié, Légifrance l'indique sur la page liée.
Un texte cité à l'appui d'un signal est celui qu'il faut vérifier, jamais une infraction établie : seule une
juridiction peut la constater, et la plupart de ces délits supposent une intention que les registres ne montrent pas."""
from __future__ import annotations

from ..models import Entity, Investigation, RedFlag

VERIFIED_ON = "2026-12-22"
DISCLAIMER = ("Un signal décrit un constat tiré de sources publiques et le texte à vérifier. Il n'établit aucune infraction : "
              "celle-ci suppose le plus souvent une intention et ne peut être constatée que par un juge.")

COM, CMF, CP, CT, CC = "Code de commerce", "Code monétaire et financier", "Code pénal", "Code du travail", "Code civil"
CSI, CTR, CAS, CGFP = "Code de la sécurité intérieure", "Code des transports", "Code des assurances", "Code général de la fonction publique"

# clé : (code, article, identifiant Légifrance, version en vigueur depuis, objet)
ARTICLES = {
    "L123-5-1": (COM, "L. 123-5-1", "LEGIARTI000006219291", "2003-01-04", "Injonction de déposer les pièces au registre"),
    "L123-11": (COM, "L. 123-11", "LEGIARTI000049876781", "2024-07-04", "Jouissance des locaux du siège et domiciliation"),
    "L223-9": (COM, "L. 223-9", "LEGIARTI000033613555", "2016-12-10", "SARL : évaluation des apports en nature et commissaire aux apports"),
    "D223-6-1": (COM, "D. 223-6-1", "LEGIARTI000023329906", "2010-12-30", "Seuil de 30 000 € par apport en nature"),
    "L223-19": (COM, "L. 223-19", "LEGIARTI000006223120", "2003-01-04", "SARL : conventions avec le gérant ou un associé"),
    "L223-21": (COM, "L. 223-21", "LEGIARTI000006223124", "2003-01-04", "SARL : emprunts, découverts et cautions interdits aux gérants et associés personnes physiques"),
    "L223-26": (COM, "L. 223-26", "LEGIARTI000048535091", "2023-12-07", "SARL : approbation des comptes dans les six mois"),
    "L223-34": (COM, "L. 223-34", "LEGIARTI000006223287", "2003-01-04", "SARL : réduction du capital et égalité des associés"),
    "L223-35": (COM, "L. 223-35", "LEGIARTI000038838163", "2019-07-20", "SARL : désignation d'un commissaire aux comptes"),
    "L223-42": (COM, "L. 223-42", "LEGIARTI000047292166", "2023-03-10", "SARL : capitaux propres inférieurs à la moitié du capital"),
    "L210-9": (COM, "L. 210-9", "LEGIARTI000006222441", "2003-01-04", "Irrégularité d'une nomination publiée : ni la société ni les tiers ne peuvent s'en prévaloir pour échapper à leurs engagements"),
    "L223-18": (COM, "L. 223-18", "LEGIARTI000031013015", "2015-08-07", "SARL : gérants nommés pour la durée de la société, sauf disposition des statuts"),
    "L223-33": (COM, "L. 223-33", "LEGIARTI000033613910", "2016-12-10", "SARL : apports en nature lors d'une augmentation de capital"),
    "L225-14": (COM, "L. 225-14", "LEGIARTI000006223547", "2003-01-04", "Sociétés par actions : évaluation des apports en nature à la constitution"),
    "L225-147-1": (COM, "L. 225-147-1", "LEGIARTI000042339675", "2020-09-17", "Sociétés par actions : apports dispensés d'une nouvelle évaluation"),
    "L227-1": (COM, "L. 227-1", "LEGIARTI000048535177", "2023-12-07", "SAS : dispense de commissaire aux apports à la constitution"),
    "D227-3": (COM, "D. 227-3", "LEGIARTI000034494298", "2017-04-27", "SAS : seuil de 30 000 € par apport en nature"),
    "L227-5": (COM, "L. 227-5", "LEGIARTI000006227032", "2003-01-04", "SAS : les statuts fixent les conditions de direction"),
    "L821-44": (COM, "L. 821-44", "LEGIARTI000048525298", "2023-12-07", "Commissaire aux comptes : mandat de six exercices"),
    "L612-5": (COM, "L. 612-5", "LEGIARTI000019981373", "2008-12-19", "Associations : rapport sur les conventions passées avec un dirigeant ou une société qu'il dirige"),
    "L631-8": (COM, "L. 631-8", "LEGIARTI000028724110", "2014-03-14", "Date de cessation des paiements, reportée de dix-huit mois au plus avant le jugement"),
    "L225-18": (COM, "L. 225-18", "LEGIARTI000051322385", "2025-03-13", "SA : durée du mandat des administrateurs, six ans au plus"),
    "L225-21": (COM, "L. 225-21", "LEGIARTI000006223614", "2003-01-04", "SA : cinq mandats d'administrateur au plus"),
    "L225-38": (COM, "L. 225-38", "LEGIARTI000029329315", "2014-08-02", "SA : conventions réglementées"),
    "L225-43": (COM, "L. 225-43", "LEGIARTI000020465599", "2009-03-27", "SA : emprunts, découverts et cautions interdits aux administrateurs personnes physiques et aux directeurs généraux"),
    "L225-54-1": (COM, "L. 225-54-1", "LEGIARTI000051322491", "2025-03-13", "SA : cumul des mandats de directeur général"),
    "L225-67": (COM, "L. 225-67", "LEGIARTI000051322517", "2025-03-13", "SA : cumul des mandats de membre du directoire"),
    "L225-77": (COM, "L. 225-77", "LEGIARTI000051322561", "2025-03-13", "SA : cinq mandats de membre du conseil de surveillance au plus"),
    "L225-94-1": (COM, "L. 225-94-1", "LEGIARTI000031012976", "2015-08-07", "SA : cinq mandats au total, toutes fonctions confondues"),
    "L225-100": (COM, "L. 225-100", "LEGIARTI000048535138", "2023-12-07", "SA : assemblée annuelle dans les six mois"),
    "L225-147": (COM, "L. 225-147", "LEGIARTI000048539465", "2023-12-07", "Sociétés par actions : commissaire aux apports"),
    "L225-204": (COM, "L. 225-204", "LEGIARTI000038610466", "2019-05-23", "Sociétés par actions : réduction du capital et égalité des actionnaires"),
    "L225-218": (COM, "L. 225-218", "LEGIARTI000042339836", "2020-09-17", "SA : désignation d'un commissaire aux comptes"),
    "L225-248": (COM, "L. 225-248", "LEGIARTI000047292156", "2023-03-10", "Sociétés par actions : capitaux propres inférieurs à la moitié du capital"),
    "L227-9": (COM, "L. 227-9", "LEGIARTI000051322706", "2025-03-13", "SAS : décisions collectives, approbation des comptes"),
    "L227-9-1": (COM, "L. 227-9-1", "LEGIARTI000038799598", "2019-07-20", "SAS : désignation d'un commissaire aux comptes"),
    "L227-10": (COM, "L. 227-10", "LEGIARTI000034584108", "2017-05-05", "SAS : conventions avec les dirigeants et associés"),
    "L227-12": (COM, "L. 227-12", "LEGIARTI000006227093", "2003-01-04", "SAS : l'interdiction de l'article L. 225-43 vise le président et les dirigeants"),
    "L233-29": (COM, "L. 233-29", "LEGIARTI000006229418", "2000-09-21", "Sociétés par actions : participations réciproques interdites au-delà de 10 %"),
    "L233-30": (COM, "L. 233-30", "LEGIARTI000006229419", "2000-09-21", "Participations réciproques avec une société d'une autre forme"),
    "L233-31": (COM, "L. 233-31", "LEGIARTI000006229420", "2000-09-21", "Autocontrôle : actions privées de droit de vote"),
    "L232-11": (COM, "L. 232-11", "LEGIARTI000006229026", "2003-01-04", "Bénéfice distribuable ; pas de distribution si les capitaux propres deviennent inférieurs au capital"),
    "L232-12": (COM, "L. 232-12", "LEGIARTI000006229031", "2003-01-04", "Définition du dividende fictif"),
    "L232-22": (COM, "L. 232-22", "LEGIARTI000048535223", "2023-12-07", "SARL : dépôt des comptes annuels"),
    "L232-23": (COM, "L. 232-23", "LEGIARTI000051559583", "2025-05-02", "Sociétés par actions : dépôt des comptes annuels"),
    "R247-3": (COM, "R. 247-3", "LEGIARTI000006265627", "2007-03-27", "Défaut de dépôt des comptes : contravention"),
    "D221-5": (COM, "D. 221-5", "LEGIARTI000049216674", "2024-02-29", "Seuils du commissaire aux comptes : 5 M€ de bilan, 10 M€ de CA, 50 salariés"),
    "D821-172": (COM, "D. 821-172", "LEGIARTI000049216656", "2024-02-29", "Seuils des sociétés contrôlées : 2,5 M€, 5 M€, 25 salariés"),
    "L241-3": (COM, "L. 241-3", "LEGIARTI000028312103", "2013-12-07", "SARL : apports surévalués, dividendes fictifs, comptes infidèles, abus de biens sociaux"),
    "L241-5": (COM, "L. 241-5", "LEGIARTI000025559695", "2012-03-23", "SARL : comptes non soumis à l'approbation"),
    "L241-9": (COM, "L. 241-9", "LEGIARTI000006230337", "2003-08-05", "SARL : ces délits visent aussi le gérant de fait"),
    "L242-2": (COM, "L. 242-2", "LEGIARTI000006230348", "2003-01-04", "Sociétés par actions : apport en nature surévalué"),
    "L242-6": (COM, "L. 242-6", "LEGIARTI000028312097", "2013-12-07", "SA et SAS : dividendes fictifs, comptes infidèles, abus de biens sociaux"),
    "L242-10": (COM, "L. 242-10", "LEGIARTI000054141267", "2026-05-27", "SA : comptes non soumis à l'approbation"),
    "L244-1": (COM, "L. 244-1", "LEGIARTI000048539531", "2023-12-07", "Délits des SA étendus aux dirigeants de SAS"),
    "L244-4": (COM, "L. 244-4", "LEGIARTI000006230604", "2003-01-04", "SAS : ces délits visent aussi le dirigeant de fait"),
    "L245-16": (COM, "L. 245-16", "LEGIARTI000006230817", "2003-01-04", "Sociétés par actions : dirigeant de fait (délits du même chapitre)"),
    "L611-2": (COM, "L. 611-2", "LEGIARTI000044052535", "2021-09-16", "Convocation par le président du tribunal, injonction de déposer les comptes"),
    "L621-2": (COM, "L. 621-2", "LEGIARTI000045178127", "2022-02-15", "Extension de la procédure : confusion des patrimoines, société fictive"),
    "L631-4": (COM, "L. 631-4", "LEGIARTI000028724106", "2014-03-14", "Déclaration de cessation des paiements dans les 45 jours"),
    "L632-1": (COM, "L. 632-1", "LEGIARTI000045178091", "2022-02-15", "Nullité d'actes passés après la cessation des paiements"),
    "L653-4": (COM, "L. 653-4", "LEGIARTI000019984455", "2008-12-19", "Faillite personnelle : poursuite abusive d'une exploitation déficitaire, détournement d'actif"),
    "L653-2": (COM, "L. 653-2", "LEGIARTI000006239242", "2005-07-27", "La faillite personnelle interdit de diriger une entreprise"),
    "L653-8": (COM, "L. 653-8", "LEGIARTI000031013446", "2015-08-07", "Interdiction de gérer"),
    "L654-2": (COM, "L. 654-2", "LEGIARTI000019984474", "2008-12-19", "Banqueroute"),
    "L654-15": (COM, "L. 654-15", "LEGIARTI000006239425", "2005-07-27", "Exercice de fonctions malgré une interdiction"),
    "L821-6": (COM, "L. 821-6", "LEGIARTI000051559603", "2025-05-02", "Défaut de désignation d'un commissaire aux comptes, obstacle à ses contrôles"),
    "L821-10": (COM, "L. 821-10", "LEGIARTI000048535369", "2023-12-07", "Signalement des irrégularités et révélation des faits délictueux par le commissaire aux comptes"),
    "L821-27": (COM, "L. 821-27", "LEGIARTI000048524783", "2023-12-07", "Commissaire aux comptes : activités incompatibles"),
    "L821-28": (COM, "L. 821-28", "LEGIARTI000048524788", "2023-12-07", "Entités d'intérêt public : services interdits au commissaire aux comptes et à son réseau"),
    "L821-31": (COM, "L. 821-31", "LEGIARTI000048524900", "2023-12-07", "Commissaire aux comptes : aucun intérêt auprès de la société contrôlée, liens incompatibles"),
    "L821-33": (COM, "L. 821-33", "LEGIARTI000048532070", "2023-12-07", "Ancien dirigeant ou salarié : cinq ans avant d'être commissaire aux comptes"),
    "CMF-L511-5": (CMF, "L. 511-5", "LEGIARTI000027643716", "2013-06-28", "Monopole bancaire : pas d'opérations de crédit à titre habituel"),
    "CMF-L511-7": (CMF, "L. 511-7", "LEGIARTI000052990094", "2025-12-03", "Exception : trésorerie entre sociétés liées par un contrôle effectif"),
    "CMF-L561-46": (CMF, "L. 561-46", "LEGIARTI000051559441", "2025-05-02", "Déclaration des bénéficiaires effectifs"),
    "CMF-L574-5": (CMF, "L. 574-5", "LEGIARTI000054141234", "2026-05-27", "Bénéficiaires effectifs : défaut de déclaration ou déclaration inexacte"),
    "CMF-R561-1": (CMF, "R. 561-1", "LEGIARTI000036824564", "2018-04-20", "Bénéficiaire effectif : plus de 25 %, directement ou indirectement, ou contrôle par tout autre moyen"),
    "CP-226-4-1": (CP, "226-4-1", "LEGIARTI000042193593", "2020-07-31", "Usurpation d'identité"),
    "CP-314-7": (CP, "314-7", "LEGIARTI000006418226", "2000-09-22", "Organisation frauduleuse de l'insolvabilité, pour échapper à une condamnation"),
    "CP-432-12": (CP, "432-12", "LEGIARTI000053152943", "2025-12-23", "Prise illégale d'intérêts"),
    "CP-432-15": (CP, "432-15", "LEGIARTI000042780068", "2020-12-27", "Détournement de fonds ou de biens publics par la personne qui en a la charge"),
    "CP-441-1": (CP, "441-1", "LEGIARTI000006418753", "2000-09-22", "Faux et usage de faux"),
    "CT-L8221-3": (CT, "L. 8221-3", "LEGIARTI000044056622", "2023-01-01", "Travail dissimulé par dissimulation d'activité"),
    "CT-L8221-5": (CT, "L. 8221-5", "LEGIARTI000033024966", "2016-08-10", "Travail dissimulé par dissimulation d'emploi salarié"),
    "CC-1844-5": (CC, "1844-5", "LEGIARTI000006444165", "2001-05-16", "Transmission universelle du patrimoine, opposition des créanciers sous 30 jours"),
    "CSI-L612-9": (CSI, "L. 612-9", "LEGIARTI000029188570", "2014-07-02", "Sécurité privée : autorisation par établissement"),
    "CTR-L3211-1": (CTR, "L. 3211-1", "LEGIARTI000025576860", "2012-03-23", "Transport routier de marchandises : inscription au registre"),
    "CAS-L512-1": (CAS, "L. 512-1", "LEGIARTI000038614245", "2019-05-23", "Intermédiaires d'assurance : immatriculation au registre unique"),
    "CGFP-L123-1": (CGFP, "L. 123-1", "LEGIARTI000046933345", "2021-12-05", "Agents publics : interdiction de participer aux organes de direction d'une société"),
}
NEP = {
    "NEP-240": ("NEP 240", "https://h2a-france.org/referentiel-normatif-et-code-de-deontologie/acceder-au-referentiel-normatif/",
                "Prise en considération de la possibilité de fraudes lors de l'audit des comptes (art. A. 821-80 C. com.)"),
    "NEP-250": ("NEP 250", "https://h2a-france.org/referentiel-normatif-et-code-de-deontologie/acceder-au-referentiel-normatif/",
                "Risque d'anomalies résultant du non-respect des textes légaux et réglementaires (art. A. 821-81 C. com.)"),
}

# Articles qui ne valent que pour certaines formes : ils ne sont cités que si la forme de la société correspond
SARL_ONLY = {"L223-9", "L223-18", "L223-33", "D223-6-1", "L223-19", "L223-21", "L223-26", "L223-34", "L223-35", "L223-42", "L232-22", "L241-3", "L241-5", "L241-9"}
SA_ONLY = {"L225-18", "L225-21", "L225-38", "L225-43", "L225-54-1", "L225-67", "L225-77", "L225-94-1", "L225-100", "L225-218", "L242-10"}
SAS_ONLY = {"L227-1", "L227-5", "D227-3", "L227-9", "L227-9-1", "L227-10", "L227-12", "L244-1", "L244-4"}
ACTIONS_ONLY = {"L225-14", "L225-147", "L225-147-1", "L225-204", "L225-248", "L232-23", "L242-2", "L242-6", "L245-16"}

ABS = ("L241-3", "L242-6", "L244-1")
PERTE_MOITIE = ("L223-42", "L225-248")
DEPOT = ("L232-22", "L232-23", "R247-3", "L123-5-1", "L611-2")
APPROBATION = ("L223-26", "L225-100", "L227-9", "L241-5", "L242-10")
PRETS_DIRIGEANT = ("L223-21", "L225-43", "L227-12", *ABS)
SEUILS_CAC = ("L223-35", "L225-218", "L227-9-1", "D221-5", "D821-172", "L821-6")
MANDATS = ("L223-18", "L225-18", "L227-5", "L821-44", "L210-9")
APPORTS = ("L223-9", "D223-6-1", "L223-33", "L227-1", "D227-3", "L225-14", "L225-147", "L225-147-1")
CONVENTIONS = ("L223-19", "L225-38", "L227-10")

# code du signal : (textes à vérifier, ce qui reste à vérifier)
RULE_LEGAL: dict[str, tuple[tuple[str, ...], str]] = {
    "SANCTION_DIRIGEANT": (("L653-2", "L653-8", "L654-15"), "Identité de la personne (date de naissance au jugement), durée de l'interdiction et date de fin, relèvement éventuel."),
    "ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT": (("L241-9", "L244-4", "CMF-L561-46", "CMF-R561-1"), "Qui signe les actes, préside les assemblées et engage la société ; répartition du capital à jour."),
    "MANDAT_EXPIRE": (MANDATS, "Procès-verbaux d'assemblée postérieurs à l'échéance, tacite reconduction prévue par les statuts, modification de la durée depuis l'acte lu."),
    "APPORT_SANS_COMMISSAIRE": (APPORTS, "Valeur de chaque apport pris séparément, part dans le capital, rapport annexé aux statuts, cas de dispense (entrepreneur individuel qui apporte son activité, actifs déjà évalués)."),
    "APPORT_VALEUR_CONTESTEE": ((*APPORTS, "L241-3", "L242-2"), "Conclusion complète du rapport et valeur finalement retenue par les associés."),
    "APPORT_NATURE_IMPORTANT": (APPORTS, "Méthode d'évaluation, conclusion du commissaire aux apports, dépréciation éventuelle dans les comptes suivants."),
    "AUTRES_CREANCES_HAUSSE": (PRETS_DIRIGEANT, "Détail du poste dans l'annexe : TVA, avances au groupe, comptes courants d'associés débiteurs."),
    "DETTES_FISCALES_TRESORERIE": (("L631-4", "L653-4"), "Échéancier accordé, privilèges inscrits au greffe, dettes effectivement échues."),
    "SIEGE_ET_DIRIGEANT_MODIFIES": (("L653-4", "L654-2", "L631-8"), "Adresse d'arrivée (domiciliation ?), expérience du nouveau dirigeant, rôle conservé par l'ancien."),
    "REMPLACEMENT_COMPLET_DIRECTION": (("CP-441-1", "CP-226-4-1"), "Accord de l'ancien dirigeant, cession de parts correspondante, authenticité du procès-verbal déposé."),
    "FONDS_CEDE_AVANT_PROCEDURE": (("L631-8", "L632-1", "L654-2"), "Prix et paiement, valeur réelle du fonds, date de cessation des paiements retenue par le tribunal."),
    "PROFIL_SOCIETE_EPHEMERE": (("L653-4", "L654-2", "CT-L8221-3"), "Cause de la fermeture, clients et sous-traitants, dettes fiscales et sociales laissées."),
    "HOLDING_SANS_MOYENS": ((*ABS, *CONVENTIONS), "Convention de prestations, travail réellement fourni, prix, approbation par les associés."),
    "SCI_MEME_ADRESSE": ((*ABS, *CONVENTIONS), "Bail, montant du loyer comparé au marché, mention parmi les conventions réglementées."),
    "CAC_ACTIVITE_COMMERCIALE": (("L821-27",), "Inscription personnelle sur la liste des commissaires aux comptes, nature réelle de l'activité, exceptions prévues par le texte."),
    "ASSOCIATION_DIRIGEANT_SOCIETE": (("L612-5",), "Rapport sur les conventions, comptes de l'association publiés au Journal officiel, subventions reçues."),
    "CUMUL_MANDATS_SA": (("L225-21", "L225-54-1", "L225-67", "L225-77", "L225-94-1"), "Dates de chaque mandat et exceptions légales : sociétés contrôlées, sociétés non cotées."),
    "DETENTION_SOUS_SEUIL_RBE": (("CMF-R561-1", "CMF-L561-46", "CMF-L574-5"), "Associés de chaque holding et bénéficiaires déclarés : le seuil de 25 % se calcule en additionnant les détentions indirectes."),
    "CAC_LIEN_DIRIGEANT": (("L821-27", "L821-31", "L821-33"), "Lien réel entre les personnes (un nom de famille commun ne prouve rien), dates des mandats."),
    "CAC_ABSENT_SEUILS": (SEUILS_CAC, "Mandat en cours non publié, dates de clôture concernées, effectif moyen réel de l'exercice."),
    "CHANGEMENT_CAC": (("L821-10",), "Motif du départ de chaque commissaire aux comptes (fin de mandat, fusion de cabinets, démission)."),
    "RAPPORT_CAC_ABSENT": (("L232-22", "L232-23", "L821-6"), "Dépôt séparé du rapport au greffe, page numérisée non lue."),
    "CERTIFICATION_REFUSEE": ((*ABS, "L821-10", "NEP-240", "NEP-250"), "Motif exact du refus dans le rapport complet."),
    "CERTIFICATION_RESERVES": (("L821-10", "NEP-250"), "Objet et montant de la réserve dans le rapport complet."),
    "SANCTION_H2A": (("L821-31",), "Personne ou cabinet réellement visé, dates des faits sanctionnés."),
    "COMPTE_COURANT_DEBITEUR": (PRETS_DIRIGEANT, "Bénéficiaire (l'interdiction ne vise pas une personne morale associée), solde à la clôture, remboursement."),
    "CAUTION_DONNEE": (PRETS_DIRIGEANT, "Dette garantie et bénéficiaire : la caution donnée pour un dirigeant ou un associé personne physique est interdite, celle donnée pour une filiale ne l'est pas."),
    "CHARGES_EXTERNES_HAUSSE": (ABS, "Détail du poste dans le grand livre : sous-traitance, loyers, honoraires, prestations facturées par une holding ou une société liée."),
    "CHARGES_EXCEPTIONNELLES_ELEVEES": (ABS, "Nature des charges dans l'annexe : pénalités, abandons de créances, dons."),
    "DONS_LIBERALITES": (ABS, "Bénéficiaires et lien éventuel avec les dirigeants."),
    "COMPTES_OUVERTURE_INCOHERENTS": ((*ABS, "NEP-240"), "Fusion, changement de méthode, réévaluation ou erreur de saisie de la liasse : lire l'annexe et le tableau de variation des capitaux propres."),
    "DISTRIBUTION_CAPITAUX_INSUFFISANTS": (("L232-11", "L232-12", *ABS), "Procès-verbal d'affectation du résultat : confirmer qu'il s'agit bien de dividendes et la date de la décision."),
    "DISTRIBUTION_SUPERIEURE_RESULTAT": (("L232-11", "L232-12"), "Procès-verbal d'affectation du résultat : une distribution prélevée sur les réserves disponibles est régulière."),
    "CAPITAUX_PROPRES_MOITIE_CAPITAL": (PERTE_MOITIE, "Décision des associés sur la dissolution et sa publication ; la règle ne s'applique pas pendant une sauvegarde ou un redressement."),
    "COMPTES_NON_DEPOSES": (DEPOT, "Dépôt effectué mais non encore publié, ordonnance d'injonction au greffe."),
    "DEPOT_TARDIF": ((*APPROBATION, *DEPOT), "Prorogation du délai accordée par le tribunal, date réelle de l'assemblée."),
    "REDUCTION_PUIS_AUGMENTATION": (("L223-34", "L225-204"), "Droit de souscription laissé à tous les associés, motif économique, rapport du commissaire aux comptes."),
    "SOCIETE_CREEE_AUTOUR_PROCEDURE": (("L654-2", "L632-1", "CP-314-7"), "Transfert effectif de clients, de matériel ou de salariés, prix payé, accord du tribunal ou du liquidateur."),
    "REPRISE_ACTIFS_SOCIETE_LIEE": (("L654-2", "L632-1"), "Jugement arrêtant la cession : une reprise autorisée par le tribunal est régulière."),
    "NOMINATIONS_AVANT_PROCEDURE": (("L241-9", "L244-4", "L653-4"), "Motif du changement et rôle réel de l'ancien dirigeant après son départ."),
    "DETTES_FISCALES_SOCIALES": (("L631-4", "L653-4"), "Échéancier accordé, inscriptions de privilèges au greffe, date de cessation des paiements retenue par le tribunal."),
    "SOCIETES_EPHEMERES_DIRIGEANT": (("L653-4", "L654-2", "CT-L8221-3"), "Cause de chaque fermeture et dettes laissées."),
    "SOCIETES_DEFAILLANTES_DIRIGEANT": (("L653-4", "L654-2"), "Clôture de chaque procédure (insuffisance d'actif ou non) et sanctions prononcées."),
    "CA_SANS_SALARIE_MAIN_OEUVRE": (("CT-L8221-3", "CT-L8221-5"), "Recours à la sous-traitance ou à l'intérim, effectif réel de l'exercice, travail personnel du dirigeant."),
    "ACTIVITE_REGLEMENTEE": (("CSI-L612-9", "CTR-L3211-1", "CAS-L512-1"), "Autorisation ou inscription au registre de la profession."),
    "ADRESSE_COMMUNE_DIRIGEANTS": (("L621-2",), "Facturations croisées, salariés et moyens communs, comptes distincts."),
    "ADRESSE_DOMICILIATION": (("L123-11",), "Contrat de domiciliation et lieu réel d'exploitation."),
    "FERMETURE_CAPITAUX_NEGATIFS": (("CC-1844-5", "L631-4", "L653-4"), "Règlement des dettes avant la fermeture, comptes de liquidation, opposition de créanciers."),
    "ELU_ACHETEUR_MARCHES": (("CP-432-12",), "Dates du mandat et des marchés, participation de l'élu à la décision, déport."),
    "ELU_MARCHES_PUBLICS": (("CP-432-12",), "Participation de l'élu à la décision, déport, déclaration d'intérêts."),
    "SUBVENTIONS_ELEVEES": (("CP-432-15",), "Convention de subvention, compte rendu d'emploi des fonds, contrôle exercé par la collectivité."),
    "OFFSHORE_LEAKS": ((), "Identité de la personne ou de la société (adresse, associés de la fiche ICIJ), période de détention, déclaration de la structure et de ses comptes à l'administration fiscale."),
    "CONFIDENTIALITE_HORS_SEUILS": ((), "Effectif et chiffre d'affaires réels des deux derniers exercices, appartenance à un groupe, déclaration de confidentialité jointe au dépôt."),
    "TRESORERIE_NETTE_NEGATIVE": (("L631-4",), "Échéancier des dettes, lignes de crédit autorisées, avances du groupe, trésorerie depuis la clôture."),
    # Règles inter-dossiers (services/cross_rules.py)
    "ELU_LIE_ATTRIBUTAIRE": (("CP-432-12",), "Dates du mandat et des marchés, participation de l'élu à la décision, déport, déclaration d'intérêts."),
    "PONT_ENTRE_DOSSIERS": (CONVENTIONS, "Contrats, prêts et facturations entre les deux groupes ; mention parmi les conventions réglementées."),
    "SCI_LIEE_AUTRE_DOSSIER": ((*ABS, *CONVENTIONS), "Bail et bailleur réels, montant du loyer comparé au marché, lien entre le bailleur et les dirigeants du locataire."),
    "PARTICIPATIONS_CIRCULAIRES": (("L233-29", "L233-30", "L233-31"), "Pourcentages actuels dans les registres de mouvements de titres, notifications et cessions de régularisation."),
    "CARROUSEL_DIRIGEANT": (("L653-4", "L654-2", "CP-314-7"), "Dettes laissées par chaque société, transfert de clients, de salariés ou de matériel, prix payé."),
    "CARROUSEL_DOMICILIATION": (("L123-11", "L653-4"), "Contrats de domiciliation ou baux, payeur du loyer, gestionnaire commun."),
    "PERSONNE_ACTES_HORS_REGISTRE": (("L241-9", "L244-4", "L245-16"), "Pouvoirs donnés, signature bancaire, instructions aux salariés et aux fournisseurs."),
    "CAC_INTERETS_COMMUNS": (("L821-27", "L821-31", "L821-33"), "Dates de la mission et de la participation, montant de l'intérêt, déclaration d'indépendance."),
}
FORM_ACTIVITE = {"80": "CSI-L612-9", "49": "CTR-L3211-1", "66": "CAS-L512-1"}


def form_of(ent: Entity | None) -> str | None:
    """SARL, SA, SAS, « autre », ou None si la forme est inconnue (code de nature juridique de l'INSEE)."""
    data = (ent.data or {}) if ent is not None else {}
    nj = str((data.get("identite") or {}).get("nature_juridique") or (data.get("profil_mandat") or {}).get("nature_juridique") or "")
    if len(nj) != 4:
        return None
    return {"54": "SARL", "55": "SA", "56": "SA", "57": "SAS"}.get(nj[:2], "autre")


def applies(key: str, form: str | None) -> bool:
    if form is None:
        return True
    return not (key in SARL_ONLY and form != "SARL" or key in SA_ONLY and form != "SA"
                or key in SAS_ONLY and form != "SAS" or key in ACTIONS_ONLY and form not in ("SA", "SAS"))


def reference(key: str) -> dict:
    if key in NEP:
        label, url, obj = NEP[key]
        return {"ref": label, "texte": "Norme d'exercice professionnel", "objet": obj, "url": url, "version": None}
    code, num, lid, since, obj = ARTICLES[key]
    return {"ref": f"art. {num}", "texte": code, "objet": obj, "version": since,
            "url": f"https://www.legifrance.gouv.fr/codes/article_lc/{lid}"}


def flag_legal(flag: RedFlag, ent: Entity | None) -> dict:
    """Textes à vérifier et vérifications restantes pour un signal, selon la forme de la société visée."""
    keys, todo = RULE_LEGAL.get(flag.code, ((), None))
    form = form_of(ent) if ent is not None and ent.kind == "company" else None
    if flag.code == "ACTIVITE_REGLEMENTEE":
        only = FORM_ACTIVITE.get(str(next((e.get("naf") for e in flag.evidence or [] if e.get("naf")), ""))[:2])
        keys = (only,) if only else ()
    return {"textes": [reference(k) for k in keys if applies(k, form)], "a_verifier": todo}


# ------------------------------------------------------------------ grille de contrôle
FAMILLES = {
    "1": "Dirigeants, mandataires et actionnaires",
    "2": "Commissaires aux comptes et experts-comptables",
    "3": "Détournements d'actifs, abus de biens sociaux et flux",
    "4": "Infractions comptables, fiscales et financières",
    "5": "Banqueroute, sociétés éphémères et travail dissimulé",
}
NEEDS = {
    "reseau": "mandats des dirigeants", "bodacc": "annonces BODACC", "finances": "ratios financiers publics",
    "liasse": "comptes détaillés (INPI)", "comptes_texte": "texte des comptes déposés (INPI)", "actes": "actes déposés (INPI)",
    "mandats_actes": "durée des mandats, lue dans un acte", "apports": "actes déposés, relus pour les apports en nature",
}
# (point, intitulé, signaux qui le couvrent, données nécessaires, textes, limite ou contrôle à faire à la main)
GRID = [
    ("1.1", "Violation d'une interdiction de gérer", ("SANCTION_DIRIGEANT",), ("reseau", "bodacc"), ("L653-2", "L653-8", "L654-15"),
     "Seuls les jugements publiés au BODACC sont lus : le fichier national des interdits de gérer n'est pas public."),
    ("1.2", "Gérance de fait dissimulée", ("ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT", "NOMINATIONS_AVANT_PROCEDURE", "PERSONNE_ACTES_HORS_REGISTRE"), ("actes",), ("L241-9", "L244-4", "L245-16"),
     "Indices seulement : la gestion de fait se prouve par des actes de direction (signatures, banque, salariés)."),
    ("1.3", "Cumul illégal de mandats sociaux", ("CUMUL_MANDATS_SA",), ("reseau",), ("L225-21", "L225-54-1", "L225-67", "L225-77", "L225-94-1"),
     "Le plafond ne vise que les SA, pas les SAS ni les SARL. Des exceptions existent pour les sociétés contrôlées."),
    ("1.4", "Incompatibilité professionnelle", ("CAC_ACTIVITE_COMMERCIALE",), (), ("CGFP-L123-1", "L821-27"),
     "Seule l'activité commerciale d'un commissaire aux comptes est contrôlée. La profession d'un dirigeant n'est pas publiée au registre. À rechercher : annuaires des ordres, Journal officiel."),
    ("1.5", "Mandat expiré non renouvelé", ("MANDAT_EXPIRE",), ("mandats_actes",), MANDATS,
     "Contrôlé seulement si un acte lu donne la nomination et la durée. Un renouvellement à l'identique n'est pas toujours déposé au greffe."),
    ("1.6", "Omission ou fausse déclaration de bénéficiaires effectifs", (), (), ("CMF-L561-46", "CMF-L574-5", "CMF-R561-1"),
     "Registre fermé au public. Une demande d'accès motivée par un intérêt légitime peut être déposée auprès de l'INPI."),
    ("1.7", "Montage en cascade sous le seuil de 25 %", ("DETENTION_SOUS_SEUIL_RBE", "STRUCTURE_COMPLEXE", "PARTICIPATIONS_CIRCULAIRES"), ("actes",), ("CMF-R561-1", "CMF-L561-46"),
     "Répartition du capital connue seulement si un acte lu la donne."),
    ("1.8", "Usurpation d'identité de dirigeant", ("REMPLACEMENT_COMPLET_DIRECTION",), (), ("CP-226-4-1", "CP-441-1"),
     "Les pièces d'identité ne sont pas publiques. À comparer : parcours, âge, adresse et activité habituelle de la personne."),
    ("2.1", "Cumul expert-comptable et commissaire aux comptes", (), (), ("L821-27", "L821-28", "L821-31"),
     "L'expert-comptable n'est pas inscrit au registre : chercher son nom sur la plaquette des comptes. Les services interdits de l'article L. 821-28 ne visent que les entités d'intérêt public."),
    ("2.2", "Autorévision au sein d'un même réseau", ("SANCTION_H2A",), ("reseau",), ("L821-28", "L821-31"),
     "Les réseaux d'audit ne sont pas publiés en données ouvertes : seules les sanctions déjà prononcées sont croisées."),
    ("2.3", "Lien familial ou capitalistique avec le commissaire aux comptes", ("CAC_LIEN_DIRIGEANT", "CAC_INTERETS_COMMUNS"), ("reseau",), ("L821-31", "L821-33"),
     "Un même nom de famille n'est qu'un indice."),
    ("2.4", "Absence de commissaire aux comptes obligatoire", ("CAC_ABSENT_SEUILS", "RAPPORT_CAC_ABSENT"), ("liasse",), SEUILS_CAC,
     "Le dépassement de deux seuils à la clôture d'un seul exercice suffit ; le délai de deux exercices ne joue que pour sortir de l'obligation."),
    ("2.5", "Absence de commissaire aux apports", ("APPORT_SANS_COMMISSAIRE",), ("apports",), APPORTS,
     "Limité aux actes lus et aux apports de plus de 30 000 €. La règle de la moitié du capital reste à contrôler à la main."),
    ("2.6", "Conventions réglementées dissimulées", ("DONS_LIBERALITES", "ASSOCIATION_DIRIGEANT_SOCIETE"), ("comptes_texte",), CONVENTIONS,
     "Une convention non déclarée est par nature absente des documents : comparer le rapport spécial aux liens de la cartographie."),
    ("3.1", "Compte courant d'associé débiteur", ("COMPTE_COURANT_DEBITEUR", "AUTRES_CREANCES_HAUSSE"), ("comptes_texte",), PRETS_DIRIGEANT,
     "Repéré seulement si les comptes déposés l'écrivent. En SAS, l'interdiction vise le président et les dirigeants, pas les simples associés."),
    ("3.2", "Management fees abusifs", ("HOLDING_SANS_MOYENS", "CHARGES_EXTERNES_HAUSSE"), ("liasse",), (*ABS, *CONVENTIONS),
     "La liasse ne distingue pas les prestations du groupe : seule la hausse globale des charges externes est visible."),
    ("3.3", "Loyers surfacturés par une SCI familiale", ("SCI_MEME_ADRESSE", "SCI_LIEE_AUTRE_DOSSIER", "ADRESSE_COMMUNE_DIRIGEANTS", "CHARGES_EXTERNES_HAUSSE"), ("liasse",), (*ABS, *CONVENTIONS),
     "Le montant du loyer n'est pas publié. Chercher une SCI des dirigeants à l'adresse de la société."),
    ("3.4", "Prêts entre sociétés sans lien de capital", (), (), ("CMF-L511-5", "CMF-L511-7", *ABS),
     "Lire les créances et engagements envers des parties liées dans l'annexe des comptes."),
    ("3.5", "Cautionnement abusif", ("CAUTION_DONNEE",), ("actes",), PRETS_DIRIGEANT,
     "La nature de la dette garantie doit être lue dans l'acte."),
    ("3.6", "Forte hausse des charges externes", ("CHARGES_EXTERNES_HAUSSE", "CHARGES_EXCEPTIONNELLES_ELEVEES"), ("liasse",), ABS,
     "Une hausse peut venir d'un passage à la sous-traitance."),
    ("3.7", "Rémunération excessive non votée", (), (), ABS,
     "La rémunération individuelle du dirigeant n'est pas publiée hors sociétés cotées."),
    ("3.8", "Détournement de fonds publics", ("SUBVENTIONS_ELEVEES", "ELU_LIE_ATTRIBUTAIRE", "ELU_ACHETEUR_MARCHES", "ELU_MARCHES_PUBLICS"), ("liasse",), ("CP-432-15", "CP-432-12"),
     "L'article 432-15 vise celui qui a la charge des fonds publics (élu, agent, comptable public), pas la société qui les reçoit. Des subventions ou marchés indiquent seulement où chercher : délibérations, conventions, rapports de la chambre régionale des comptes."),
    ("4.1", "Comptes incohérents ou certifiés avec réserves", ("COMPTES_OUVERTURE_INCOHERENTS", "BILAN_DESEQUILIBRE", "CERTIFICATION_REFUSEE", "CERTIFICATION_RESERVES"), ("liasse",), (*ABS, "NEP-240"),
     "Contrôle de cohérence entre exercices ; il ne voit pas une fausse facture ou un stock inventé."),
    ("4.2", "Dividendes fictifs", ("DISTRIBUTION_CAPITAUX_INSUFFISANTS", "DISTRIBUTION_SUPERIEURE_RESULTAT"), ("liasse",), ("L232-11", "L232-12", *ABS),
     "Distribution estimée par différence entre deux bilans."),
    ("4.3", "Capitaux propres non reconstitués", ("CAPITAUX_PROPRES_MOITIE_CAPITAL",), ("finances",), PERTE_MOITIE,
     "Sans comptes détaillés, seuls les capitaux propres négatifs sont détectés."),
    ("4.4", "Comptes non déposés", ("COMPTES_NON_DEPOSES",), ("bodacc",), DEPOT,
     "Contrôlé pour la société recherchée. Le défaut de dépôt est une contravention ; l'ordonnance d'injonction est au greffe."),
    ("4.5", "Coup d'accordéon", ("REDUCTION_PUIS_AUGMENTATION",), ("actes",), ("L223-34", "L225-204"),
     "Opération licite si l'égalité des associés est respectée."),
    ("4.6", "Apports en nature surévalués", ("APPORT_VALEUR_CONTESTEE", "APPORT_NATURE_IMPORTANT"), ("apports",), ("L241-3", "L242-2", *APPORTS),
     "Seule une réserve écrite du commissaire aux apports est détectée. Sinon, comparer la valeur retenue aux comptes de ce qui a été apporté."),
    ("5.1", "Organisation d'insolvabilité, détournement d'actif", ("SOCIETE_CREEE_AUTOUR_PROCEDURE", "FONDS_CEDE_AVANT_PROCEDURE", "SIEGE_ET_DIRIGEANT_MODIFIES", "REPRISE_ACTIFS_SOCIETE_LIEE"), ("reseau", "bodacc"), ("L654-2", "L632-1", "CP-314-7"),
     "L'article 314-7 ne vise que l'insolvabilité organisée pour échapper à une condamnation ; avant une procédure collective, le texte est plutôt la banqueroute."),
    ("5.2", "Poursuite d'activité en cessation des paiements", ("DETTES_FISCALES_TRESORERIE", "DETTES_FISCALES_SOCIALES", "PERTES_RECURRENTES"), ("liasse",), ("L631-4", "L653-4"),
     "La date de cessation des paiements est fixée par le tribunal."),
    ("5.3", "Carrousel de sociétés éphémères", ("PROFIL_SOCIETE_EPHEMERE", "SOCIETES_EPHEMERES_DIRIGEANT", "SOCIETES_DEFAILLANTES_DIRIGEANT", "CARROUSEL_DIRIGEANT", "CARROUSEL_DOMICILIATION", "TRANSFERTS_SIEGE", "ADRESSE_DOMICILIATION"), ("reseau", "bodacc"), ("L653-4", "L654-2"),
     "Une personne placée comme prête-nom n'apparaît qu'une fois : croiser aussi les adresses."),
    ("5.4", "Travail dissimulé", ("CA_SANS_SALARIE_MAIN_OEUVRE", "INCOHERENCE_CA_EFFECTIF"), ("finances",), ("CT-L8221-3", "CT-L8221-5"),
     "L'effectif Sirene a souvent un à deux ans de retard."),
    ("5.5", "Exercice illégal d'une profession réglementée", ("ACTIVITE_REGLEMENTEE",), (), ("CSI-L612-9", "CTR-L3211-1", "CAS-L512-1"),
     "L'application signale l'activité réglementée ; l'autorisation se contrôle sur le registre de la profession (ORIAS, CNAPS, transports, CCI pour l'immobilier)."),
    ("5.6", "Confusion de patrimoines", ("ADRESSE_COMMUNE_DIRIGEANTS",), ("reseau",), ("L621-2",),
     "Les facturations croisées ne sont pas publiques."),
    ("5.7", "Dissolution amiable ou TUP laissant des dettes", ("FERMETURE_CAPITAUX_NEGATIFS",), ("finances", "bodacc"), ("CC-1844-5", "L631-4"),
     "Des capitaux propres négatifs ne prouvent pas que les dettes sont restées impayées."),
    ("5.8", "Absence d'approbation annuelle des comptes", ("DEPOT_TARDIF", "COMPTES_NON_DEPOSES"), ("bodacc",), APPROBATION,
     "L'amende vise les SARL (L. 241-5) et les SA (L. 242-10). L'article L. 244-1 n'étend pas ce délit aux SAS."),
]
CONTROLS_VERSION = 5


def coverage(ents: list[Entity]) -> dict[str, int]:
    """Nombre de sociétés (ou de personnes, pour les mandats) pour lesquelles chaque donnée a été obtenue."""
    out = dict.fromkeys(NEEDS, 0)
    for e in ents:
        d = e.data or {}
        if e.kind == "person":
            out["reseau"] += 1
            continue
        out["bodacc"] += bool(d.get("bodacc"))
        out["liasse"] += bool((d.get("comptes_inpi") or {}).get("bilans_saisis"))
        out["comptes_texte"] += any(a.get("texte_exploitable") for a in d.get("audit_documents") or [])
    root = next((e for e in ents if e.is_root), None)
    lectures = ((root.data or {}).get("lecture_actes") or {}).get("societes") if root else None
    out["actes"] = sum(1 for s in lectures or [] if any(x.get("kind") == "acte" and x.get("faits") for x in s.get("documents") or []))
    facts = [[x["faits"] for x in s.get("documents") or [] if x.get("kind") == "acte" and x.get("faits")] for s in lectures or []]
    out["mandats_actes"] = sum(1 for docs in facts if any(m.get("duree") for f in docs for m in f.get("mandats") or [])
                               or any(f.get("durees_mandats") for f in docs) and any(f.get("mandats") for f in docs))
    out["apports"] = sum(1 for docs in facts if any("apports_nature" in f for f in docs))  # absent des lectures anciennes
    return out


# Points dont la règle ne couvre qu'une petite partie : sans constat, ils restent à contrôler à la main
PARTIEL = {"1.4", "1.8", "3.8"}
# Constats trop indirects pour allumer un point à eux seuls : ils y sont affichés, mais le contrôle reste manuel
INDIRECT = {
    "1.2": {"PERSONNE_ACTES_HORS_REGISTRE"},
    "1.7": {"STRUCTURE_COMPLEXE"},
    "1.8": {"REMPLACEMENT_COMPLET_DIRECTION"},
    "2.6": {"DONS_LIBERALITES", "ASSOCIATION_DIRIGEANT_SOCIETE"},
    "3.1": {"AUTRES_CREANCES_HAUSSE"},
    "3.2": {"CHARGES_EXTERNES_HAUSSE"},
    "3.3": {"SCI_LIEE_AUTRE_DOSSIER", "ADRESSE_COMMUNE_DIRIGEANTS", "CHARGES_EXTERNES_HAUSSE"},
    "3.8": {"SUBVENTIONS_ELEVEES", "ELU_LIE_ATTRIBUTAIRE", "ELU_ACHETEUR_MARCHES", "ELU_MARCHES_PUBLICS"},
    "4.1": {"BILAN_DESEQUILIBRE"},
    "5.3": {"CARROUSEL_DOMICILIATION", "ADRESSE_DOMICILIATION", "TRANSFERTS_SIEGE"},
    "5.6": {"ADRESSE_COMMUNE_DIRIGEANTS"},
}


def control_grid(inv: Investigation, ents: list[Entity], flags: list[RedFlag], ratio_entities: set[str]) -> dict:
    """État de chaque point de la grille : signal, rien relevé, données manquantes ou contrôle manuel.
    « Rien relevé » n'est affiché que si les données nécessaires ont été obtenues pour au moins une société."""
    root = next((e for e in ents if e.is_root), None)
    done = ((root.data or {}).get("controles_legaux") or {}) if root else {}
    cov = coverage(ents)
    cov["finances"] = len(ratio_entities | {e.id for e in ents if ((e.data or {}).get("comptes_inpi") or {}).get("bilans_saisis")})
    by_code: dict[str, list[RedFlag]] = {}
    for f in flags:
        by_code.setdefault(f.code, []).append(f)
    form = form_of(root) if root is not None and root.kind == "company" else None
    points = []
    for pid, title, codes, needs, texts, limit in GRID:
        hits = [f for c in codes for f in by_code.get(c, [])]
        missing = [NEEDS[n] for n in needs if not cov[n]]
        if any(f.severity != "info" and f.code not in INDIRECT.get(pid, ()) for f in hits):
            status = "signal"
        elif hits or not codes or pid in PARTIEL:
            status = "manuel"
        else:
            status = "donnees_manquantes" if missing else "rien_releve"
        # Un signal peut viser une société liée d'une autre forme : on ne filtre les textes que hors signal
        shown = [k for k in texts if status == "signal" or applies(k, form)] or list(texts)
        points.append({"id": pid, "famille": pid[0], "titre": title, "statut": status, "manquant": missing,
                       "signaux": [f.id for f in hits], "textes": [reference(k) for k in shown], "limite": limit})
    return {"familles": FAMILLES, "points": points, "couverture": {NEEDS[k]: v for k, v in cov.items()},
            "nb_societes": sum(1 for e in ents if e.kind == "company"), "avertissement": DISCLAIMER, "textes_verifies_le": VERIFIED_ON,
            "a_actualiser": done.get("version") != CONTROLS_VERSION, "statut_investigation": inv.status}
