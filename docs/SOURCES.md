# Sources de données

Statut au 13/12/2026. « Testé en réel » = appelé avec succès depuis l'environnement de développement.

| Source | Accès | Coût | Apport | Statut |
|---|---|---|---|---|
| API Recherche d'entreprises (Annuaire des entreprises, DINUM) | Libre, sans compte | Gratuit | Identité, siège, dirigeants RNE, CA/résultat, recherche de personnes, recherche géographique | Intégré, testé en réel |
| BODACC (DILA, Opendatasoft) | Libre | Gratuit | Créations, modifications (dirigeants, siège, CAC), dépôts des comptes, procédures collectives, ventes, radiations | Intégré, testé en réel |
| Ratios financiers INPI/BCE (data.economie.gouv.fr) | Libre | Gratuit | CA, marge brute, EBE, EBIT, résultat net, endettement, autonomie financière, BFR, délais | Intégré, testé en réel |
| GDELT DOC 2.0 (presse en ligne) | Libre | Gratuit | Articles de presse (mentions médiatiques) | Intégré, testé en réel (API lente) |
| Google Actualités (flux RSS de recherche) | Libre | Gratuit | Presse française sur plusieurs années : titre, média, date, lien | Intégré, testé en réel le 20/12/2026 |
| INSEE API Sirene | **Compte gratuit** – [portail-api.insee.fr](https://portail-api.insee.fr) | Gratuit | Historique des périodes de l'unité légale, tous les établissements | Intégré, en attente de clé |
| INPI RNE | **Compte gratuit** – [data.inpi.fr](https://data.inpi.fr) | Gratuit | Composition détaillée, actes et comptes annuels PDF | Intégré, en attente de compte |
| Judilibre (Cour de cassation, PISTE) | **Compte gratuit** – [piste.gouv.fr](https://piste.gouv.fr) | Gratuit | Décisions de justice publiques | Intégré, en attente de compte : renseigner `PISTE_CLIENT_ID` et `PISTE_CLIENT_SECRET` (statut affiché dans l'onglet Sanctions) |
| Pappers | Clé API | **Payant** (au-delà d'un essai) | Données consolidées | Connecteur prêt, désactivé |
| Infogreffe | Contrat | **Payant** | Actes, Kbis | Non intégré |
| Registre national des gels (DG Trésor, data.economie.gouv.fr) | Libre | Gratuit | Gels des avoirs (UE, ONU, national) | Intégré, testé en réel |
| Légifrance (PISTE) | Compte gratuit | Gratuit | Textes, JORF | Prévu |
| Sanctions financières de l'UE (liste consolidée FSF, Commission européenne) | Libre (fichier XML public) | Gratuit | Personnes et entités sous mesure restrictive de l'UE, alias, naissances, règlement | Intégré ; fichier téléchargé en flux une fois par jour, index compact sur disque |
| Offshore Leaks Database (ICIJ) | Libre, sans compte | Gratuit (ODbL, CC BY-SA 3.0, ICIJ à citer) | Sociétés offshore, dirigeants, bénéficiaires et intermédiaires cités dans cinq fuites (Panama, Pandora, Paradise Papers…) | Intégré, testé en réel le 29/12/2026 (API de rapprochement, 25 noms par requête) ; ni date de naissance ni SIREN : toujours « à vérifier » |
| Aleph (OCCRP), OpenSanctions | Compte ou licence pour l'automatisation | Consultation gratuite | Fuites, registres étrangers, listes de sanctions et de personnes exposées | Liens de recherche préremplis dans l'onglet Offshore Leaks |
| AMF – Commission des sanctions et transactions | Libre (liste JSON du site) | Gratuit | Sanctions et transactions | Intégré, testé en réel |
| ACPR – Commission des sanctions | Libre (site) | Gratuit | Sanctions bancaires et assurance | Consultation manuelle : le site refuse les accès automatisés (protection Akamai), lien direct dans les pistes et dans l'onglet Sanctions (statut « à consulter ») |
| DECP – données essentielles de la commande publique (data.economie.gouv.fr) | Libre | Gratuit | Marchés attribués (titulaires et co-titulaires, acheteur, objet, montant, date, procédure) ; jeu 2024 à jour et historique 2019-2023 | Intégré, testé en réel |
| BOAMP (DILA, Opendatasoft) | Libre | Gratuit | Avis d'attribution (titulaires, acheteurs, lots, groupements) | Intégré, testé en réel |
| BALO (DILA, via PISTE) | Compte gratuit | Gratuit | Annonces légales des sociétés cotées | Prévu |
| Registre des bénéficiaires effectifs (INPI) | **Restreint** (intérêt légitime) | — | Bénéficiaires effectifs | Non accessible au public depuis 2024 |
| HATVP – répertoire des représentants d'intérêts | Libre (open data, vues fusionnées) | Gratuit | Organisations inscrites, clients déclarés, dirigeants et collaborateurs | Intégré, testé en réel le 20/12/2026 (site HATVP en maintenance : copie data.gouv.fr de juin 2025 utilisée, nouvel essai chaque jour) |
| Répertoire national des élus (ministère de l'Intérieur, data.gouv.fr) | Libre | Gratuit | Tous les mandats en cours avec date de naissance complète | Intégré, testé en réel le 20/12/2026 (261 000 mandats) |

## Limites connues des offres gratuites

- **Annuaire des entreprises** : 7 requêtes/s ; 25 résultats/page ; la recherche de personnes repose sur
  le mois et l'année de naissance publiés (pas le jour) : un risque d'homonymie résiduel subsiste.
- **Bénéficiaires effectifs** : depuis l'arrêt de la CJUE du 22/11/2022, le registre n'est plus public.
  L'accès exige un intérêt légitime ; la plateforme ne les affiche que si un connecteur autorisé les fournit.
- **Actionnariat** : aucune source ouverte ne publie la répartition du capital des sociétés non cotées sous forme de données. La plateforme
  la relève dans les actes déposés quand ils la détaillent (statuts, cessions de parts de SARL et SCI). Les cessions d'actions de SAS et
  de SA ne sont pas déposées au greffe : l'entrée d'un actionnaire peut n'apparaître que dans une assemblée, ou nulle part.
  Les liens capitalistiques sont reconstitués à partir des dirigeants personnes morales (holdings),
  des annonces BODACC et, avec un compte INPI, des actes déposés.
- **Comptes annuels** : les comptes déposés sous option de confidentialité n'apparaissent pas dans le jeu
  ouvert INPI/BCE. Capitaux propres, trésorerie et dette en montant absolu ne sont pas publiés en open data
  (approchés par les ratios) : ils sont lisibles dans les PDF INPI.
- **GDELT** : 1 requête / 5 s, couverture glissante (environ 3 mois), titres seulement : ce sont des mentions, pas des preuves.
- **Google Actualités (RSS)** : 100 articles max par requête, pas de quota publié (1 requête / 1,5 s ici). Le flux ne donne que le titre, le média, la date et un lien de redirection Google ; les guillemets ne sont pas appliqués strictement, d'où le contrôle d'homonymie sur le titre. Conditions Google : flux réservé à un usage personnel et non commercial. Pour un usage commercial, le désactiver (`ENABLE_PRESS=false` coupe toute la presse) ou le remplacer par une API sous licence.
- **Moteurs web généralistes** (Google, Bing, DuckDuckGo) : aucun n'offre d'accès automatisé gratuit et autorisé. L'onglet « Presse et web » fournit des liens de recherche préremplis (nom + société, SIREN, LinkedIn) à ouvrir manuellement.
- **Google Actualités RSS** : écarté, ses conditions interdisent l'usage autre que personnel.
- **INSEE Sirene** : 30 requêtes/min.
- **Judilibre** : décisions pseudonymisées pour les personnes physiques (recherche pertinente pour les sociétés).
- **Répertoire national des élus** : chargé en base (environ 260 000 lignes, quelques dizaines de Mo). Les conseillers municipaux
  sans fonction (environ 450 000 lignes de plus) ne sont chargés que si `ELUS_ALL_MUNICIPAL_COUNCILLORS=true`, pour ménager une base gratuite.
- **HATVP** : aucune date de naissance publiée ; un rapprochement sur une personne est toujours présenté comme « homonymie possible ».
  Seul le rapprochement par SIREN d'une société inscrite est certain.
