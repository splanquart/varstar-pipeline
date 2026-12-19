# Décisions et questions ouvertes

## Décisions prises

**D1 — Siril pour la calibration, Python pour le reste.**
L'utilisateur a installé Siril : sa calibration est équivalente à celle de PixInsight (même calcul, rejet comparable) et elle s'automatise entièrement en ligne de commande. Python orchestre tout et fait l'astrométrie (si nécessaire), la photométrie, la détection et le rapport. PixInsight reste l'outil des images esthétiques, en dehors de ce projet.

**D2 — Stratégie de calibration B (CMOS).**
Darks de même pose, sans bias, sans mise à l'échelle ; flats corrigés de darks de flat. Raison : l'IMX294 a un amp glow marqué qui ne se met pas correctement à l'échelle avec le temps de pose. La mise à l'échelle n'est qu'un repli (niveau B), toujours signalé.

**D3 — Pas d'alignement ni de stacking des lights.**
L'interpolation modifie le flux et le bruit. Photométrie sur les images calibrées non alignées ; les positions viennent de la WCS de chaque image.

**D4 — Pas de correction cosmétique : masque de pixels défectueux.**
Remplacer des pixels dans une étoile fausse la mesure. On marque les mesures touchées au lieu de les « réparer ».

**D5 — Photométrie forcée sur les positions Gaia DR3.**
Liste d'étoiles stable d'une image à l'autre, identifiants universels, détection des voisines contaminantes, positions précises même pour les étoiles faibles.

**D6 — Analyse filtre par filtre.**
Les bandes étroites ne sont pas des bandes standard ; aucune comparaison avec des magnitudes publiées. La détection est *différentielle*. Une variabilité vue dans plusieurs filtres renforce une candidate.

**D7 — Niveaux de calibration A/B/C par session et filtre.**
Les anciennes sessions sont incomplètes. On exploite tout, mais en rendant visible la qualité de chaque session ; les variations entre sessions de niveau C sont rétrogradées.

**D8 — Bruts en lecture seule, sorties dans un dossier de travail séparé.**

**D9 — Rapports en français, code en anglais.**

**D10 — Bibliothèque de masters partagée.**
Les masters de darks sont indexés par leurs paramètres et réutilisés entre cibles et années. Des darks refaits aujourd'hui avec les mêmes réglages pourront servir aux anciennes sessions (le niveau passe alors de B/C à A).

**D11 — Session sept02 : flats de sept06 (ancienne question Q1, confirmée le 21/11/2026).**
Aucune modification optique entre le 02/09 et le 07/09/2021. `config.yaml` déclare `same_optical_setup: [[2021-09-02, 2021-09-07]]` → sept02 utilise les flats de sept06, niveau **B**.

**D12 — Unités des images calibrées : ADU16 en float32.**
Siril écrit des flottants normalisés sur [0, 1] (= ADU16 / 65535, vérifié sur données synthétiques ; pas de retournement d'image, valeurs négatives conservées). Les masters gardent ce format (entrée directe de Siril) avec le mot-clé `VSNORM = 65535` ; les lights calibrés sont reconvertis en ADU16 (`BUNIT = 'ADU'`), reçoivent l'en-tête brut complet et la provenance (`VSRAW`, `VSLEVEL`, `VSDARK`, `VSFLAT`, `VSBPM`, `VSAMPG`, `EGAINEFF`).

**D13 — Siril isolé des préférences de l'utilisateur.**
`siril-cli -i <workdir>/siril/siril.ini` : les réglages imposés (32 bits, extension `.fits`) ne modifient pas la configuration Siril personnelle.
Sous macOS avec Siril ≥ 1.4.1, chaque script commence par `pyscript /dev/null`, juste après `requires`. Ce contournement de free-astro/siril#2021 force Siril à attendre la fin de sa vérification Python avant de quitter : sinon le Python laissé orphelin est tué par macOS et la fenêtre « Python a quitté de manière imprévue » s'affiche ([#1](https://github.com/splanquart/varstar-pipeline/issues/1)). Le réglage `siril.python_init_guard` vaut `auto`, `on` ou `off`. Si `pyscript` échoue, le script est relancé sans cette ligne, le contournement reste désactivé jusqu'à la fin de l'exécution, avec un avertissement dans le journal. Son état est noté dans `provenance.json`. Coût : environ 0,5 s par appel de Siril. À passer à `off` quand Siril sera corrigé.

**D14 — Masque de pixels défectueux par catégories (bits).**
Sur l'IMX294 en 300 s, ≈ 1,8 % des pixels dépassent 5 σ (σ = bruit temporel d'une pose) : les marquer tous rendrait la moitié des mesures suspectes. Le BPM distingue donc *tièdes* (information), *très chauds* (> 50 σ), *instables* (bruit temporel > 5 × médiane, rayons cosmiques exclus), *froids*, *morts* (flat) et *saturés* (dark). La photométrie (M4) ne marque une mesure que pour les bits listés dans `masks.bad_pixel_flags`.

**D15 — Repli « dark mis à l'échelle » (niveau B).**
`calibrate -opt=exp` de Siril attend un dark sans offset : le pipeline soustrait un offset uniforme estimé par la médiane du dark le plus court disponible, puis passe `-bias="=offset"`. Journalisé et visible dans le rapport.

**D16 — Darks de la même nuit uniquement (réponse à Q2, 22/11/2026).**
Constat M2 : les darks de la nuit du 06 au 07/09 (dossier `INTENSITY_light`, 300 s et 180 s) sont **25,7 ADU plus hauts** que ceux des autres nuits, de façon uniforme et sans bruit supplémentaire → saut d'offset électronique, pas une fuite de lumière. Les darks de flat du 07/09 à 13 h sont revenus au niveau habituel (512 ADU). Aucun mot-clé ne l'explique (`OFFSET` absent ; `SWCREATE` change presque chaque nuit sans lien avec le saut).
Règle choisie par l'utilisateur :
- un groupe de lights n'utilise que les darks **pris la même nuit** (niveau A) ; les darks de deux nuits ne sont **jamais combinés** (`matching.dark_same_night: true`) ;
- dans une même nuit, si deux séries ont des niveaux différents (contrôle P1), seules celles du niveau de la série la plus proche des lights sont combinées ;
- sans dark de la même nuit : darks d'**une seule** autre nuit, niveau **B**. Choix fait sur les en-têtes : la nuit la plus proche ; puis, à l'étape des masters (pixels lus), si cette nuit a un offset anormal (P1), la nuit la plus proche **au niveau habituel** est prise à la place. C'est le cas pour sept12 → oct08 : le 06/09 est écarté au profit du 02/09, car l'offset était revenu à la normale dès le 07/09 ;
- ces sessions n'apparaissent pas dans `darks-todo` : on ne peut pas refaire après coup des darks d'une nuit passée.
Effet sur la photométrie : un décalage uniforme est retiré en grande partie par le fond local (anneau). Cette règle sert donc surtout à garder des masters justes, une mise à l'échelle des darks correcte (repli B, qui dépend de l'offset), des contrôles de fond lisibles et une provenance claire.

**D17 — Astrométrie : solveur interne et Gaia DR3 (réponse à Q5, 27/11/2026).**
Constat au jalon M3 :
- Siril 1.4.5 n'a pas de catalogue local installé. Son mode en ligne passe par TAPVizieR (`tapvizier.u-strasbg.fr`), qui ne répondait pas (délai dépassé, même hors bac à sable).
- ASTAP n'est pas installé.
- Le service TAP de l'ESA renvoyait une page HTML au lieu des données ; le miroir Gaia DR3 d'ARI Heidelberg répondait.

Choix :
- un **solveur interne** (`domain/astrometry.py`) : détection des étoiles, vote sur la rotation, le miroir et la translation à partir du pointage et de l'échelle de l'en-tête, appariement itératif, ajustement TAN + SIP par moindres carrés linéaires ;
- les étoiles de référence viennent de **Gaia DR3** par TAP (ARI puis ESA), interrogé **une fois par champ** et mis en cache dans `<library>/catalogs` ; un CSV local peut le remplacer (`astrometry.catalog`) ;
- pas de résolution « à l'aveugle » : sans RA/DEC, FOCALLEN ou XPIXSZ, l'image est déclarée non résolue (A1).

Pourquoi :
- aucune dépendance à un serveur tiers à chaque exécution ;
- le même catalogue servira au jalon M4 ;
- le résultat est vérifiable : résidus, nombre d'étoiles appariées, contrôles A*.

Résultat sur sept06 :
- 29/29 images résolues, environ 300 étoiles appariées par image ;
- résidus médians 0,3″ (0,09 px), échelle réelle 3,486″/px ;
- une distorsion d'ordre 3 est nécessaire : 2,1″ de résidus sans elle ;
- la WCS est relue à l'identique par astropy, et 1886 des 1947 étoiles Gaia (G < 13) tombent à moins d'1 px d'une étoile détectée.

Sur l'ensemble de 2021 : **170/170 images résolues** en 27 s, une fois le cas de l'OIII de sept23 corrigé. Le fond de ciel y est fort et beaucoup d'étoiles brillantes saturent : le vote compte désormais aussi les étoiles du catalogue qui correspondent à ces étoiles saturées écartées.

**Époque du catalogue (issue #31, 29/11/2026).** Le solveur ne compare plus les étoiles détectées aux positions Gaia de 2016,0. Pour chaque groupe (nuit, filtre, pose), les positions sont d'abord ramenées à la date moyenne de ses images, avec les mouvements propres et la même fonction que l'étape `catalog` (`domain.catalog.propagate`).
- L'époque est calculée **par groupe**, et non sur toute la série. Elle ne dépend ainsi que des images du groupe, et un groupe en cache garde la même époque quand une autre nuit s'ajoute à l'exécution. Elle fait partie de l'empreinte du groupe. Un groupe sans date prend l'époque moyenne de l'exécution ; sans aucune date, les positions restent en 2016,0 (avertissement dans le journal).
- L'époque est arrondie à 0,01 an, soit moins de 5 mas d'erreur pour une étoile qui se déplace de 1″/an. Les groupes d'une même nuit partagent donc un seul catalogue et un seul appel au solveur.
- `ASTROMETRY_VERSION` passe à 3, ce qui invalide les solutions en cache. L'époque est écrite dans `astrometry/<groupe>.json` et dans `provenance.json`.
- Résultat sur sept06 (époque 2021,68) : les résidus baissent sur les 29 images, de 0,322″ à 0,310″ en médiane pour H et de 0,311″ à 0,303″ pour S. Le nombre d'étoiles appariées (300) et les segments ne changent pas. Dans le catalogue de l'étape `catalog`, 3 étoiles en bord de champ perdent une image de couverture. Sur `minisky`, les résidus médians reviennent de 0,12″ à 0,02″.

Les images calibrées **ne sont pas modifiées** : la WCS de chaque image (mots-clés FITS, SIP compris) est enregistrée dans `astrometry/<groupe>.json`. `astrometry.engine` n'accepte que `internal` ; brancher Siril ou ASTAP plus tard demandera un adaptateur `PlateSolver` (tests de contrat compris).

**D18 — Rotation de tout le train optique entre le 02/09 et le 06/09 (réponse à Q7, 28/11/2026).**
L'astrométrie (contrôle A5) mesure une rotation de la caméra **par rapport au ciel** de 4,4° entre le 02/09 (0,4°) et le 06/09 (4,8°), puis de −0,3° le 24/09. D'après l'utilisateur, c'est **tout le train optique** (tube, optique et caméra ensemble) qui a tourné, pour limiter la rotation apparente du champ.
Les poussières et le vignetage restent donc fixes sur le capteur, et les flats de sept06 restent valables pour sept02 (D11 maintenue, niveau B).
Ce n'est pas vrai pour tous les montages : sur un rotateur, ou après un démontage, c'est la caméra seule qui tourne, et le flat ne convient plus. L'astrométrie ne peut pas faire la différence : **c'est une question posée à l'utilisateur**.
- Quand une nuit emprunte le flat d'une nuit où la caméra n'a pas le même angle sur le ciel (au-delà de `camera_rotation_tol_deg`), A5 pose la question (avertissement « QUESTION ») tant qu'elle n'a pas de réponse.
- Réponse nuit par nuit : `astrometry.whole_train_rotation_nights: {AAAA-MM-JJ: true|false}`, prioritaire. Réponse par défaut pour toutes les nuits : `astrometry.whole_train_rotation`, qui vaut `null` (question posée).
- `true` (tout le train optique a tourné) : information, le flat reste valable.
- `false` (la caméra seule a tourné) : **erreur** A5, avec la marche à suivre : retirer la nuit de `matching.same_optical_setup` (le groupe passe au niveau C) ou refaire des flats. Le niveau n'est pas changé en silence.

Pour 2021 : `whole_train_rotation_nights: {2021-09-02: true}` dans `config.yaml`. La forme réelle du flat reste contrôlée par P4.

**D19 — Qualité des images : référence par groupe, deux critères de rejet, les autres signalés (issue #18, 29/11/2026).**
Choix faits à l'étape `quality` (SPEC §4.5) :
- **Mesures** sur l'image calibrée, sans la modifier : étoiles détectées comme pour l'astrométrie (`domain/stars.py`), puis profil gaussien elliptique plus un fond constant, ajusté sur les 100 étoiles isolées et non saturées les plus brillantes (`quality.shape_stars`). FWHM = moyenne géométrique des deux axes ; ellipticité = 1 − petit axe / grand axe. Les étoiles ne sont pas réenregistrées : on les redétecte (≈ 0,8 s par image, en parallèle).
- **Référence = le groupe** (nuit, filtre) plutôt que la nuit tous filtres confondus : la mise au point et le nombre d'étoiles changent d'un filtre à l'autre. Elle est prise sur toutes les images mesurées, y compris celles sans WCS : la pire image ne doit pas abaisser la barre des autres. Exception, le nombre d'étoiles de la « meilleure image » : il est pris parmi les images résolues seulement (D29), car une image sans WCS peut compter des milliers d'artefacts (brouillard, fond très élevé) et relever la barre de toutes les autres ; s'il n'y a aucune image résolue, toutes comptent.
- **Rejet** seulement sur la FWHM et le nombre d'étoiles (`quality.reject_on: [fwhm, stars]`), les deux critères de la configuration d'origine. Fond anormal, fraction saturée et étoiles allongées (P6) sont **signalés**, avec la marche à suivre pour les rendre bloquants. Raison : pas de rejet silencieux sur des critères dont les seuils ne sont pas encore éprouvés ; un fond élevé ou des étoiles un peu allongées n'empêchent pas une photométrie différentielle correcte.
- Une image sans WCS reste « sans astrométrie » (A1) et n'est pas comptée parmi les rejets ; une image illisible ou sans étoile mesurable est toujours écartée.
- **Cache** : les mesures sont gardées par groupe (empreinte : calibration, réglages de mesure, version) ; les décisions sont reprises à chaque exécution. Changer un seuil ne relit donc aucun pixel.

Résultat sur sept06 : 29/29 images retenues, FWHM médiane 1,54 px (5,4″, étoiles sous-échantillonnées à 3,49″/px), ellipticité 0,08–0,24, ≈ 9 000 étoiles par image. Sur toute l'année 2021 (170 images, 39 s) :
- 1 image écartée : sept24 / S à 23 h 25 TU, 3 058 étoiles contre 6 544 pour la meilleure, avec un fond tombé à 330 ADU contre 1 600 à 1 900 pour ses voisines (passage nuageux ou buée ?) ;
- étoiles allongées sur **toutes** les images de sept12 (O et S, ellipticité 0,47–0,72, grand axe selon x) : dérive du suivi, vérifiée à l'œil ; signalées, gardées ;
- fond 1,7 × la médiane sur la première H d'oct07, prise une heure avant les autres (cible plus basse ?) ; une image d'oct07 / H et une de sept23 / O un peu allongées (ellipticité 0,33 et 0,38).

Réponse de l'utilisateur (29/11/2026) : les images allongées sont **écartées** pour 2021. `config.yaml` déclare `quality.reject_on: [fwhm, stars, elongation]` → 161/170 images retenues, 9 écartées : les 6 de sept12 (O et S n'ont plus aucune image ; P6 en erreur), une de sept23 / O et une d'oct07 / H (ellipticité 0,38 et 0,33), et celle de sept24 / S (étoiles). Le défaut du pipeline reste `[fwhm, stars]`.

> Revu le 13/12/2026 (D32, issue #26) : l'élongation se juge désormais **par rapport au groupe**. Un groupe entièrement allongé (sept12) est gardé ; une image allongée parmi des images rondes est écartée, par défaut.

**D20 — Catalogue de référence : G < 14,5, union des images retenues, voisines listées (issue #19, réponse à Q6, 29/11/2026).**

**Q6, mesure.** Mesure faite sur sept06, sur une image H et une image S de 300 s :
- étoiles Gaia dans un rayon de 0,6° autour du centre, en pleine nébuleuse ;
- ouverture de 1,5 × FWHM, anneau de 4 à 7 × FWHM, FWHM de 1,6 px.

| G | SNR médian H | SNR médian S | σ par image |
|---|---|---|---|
| 12,0–12,5 | 25 | 31 | 0,04 mag |
| 13,0–13,5 | 11 | 14 | 0,08–0,10 mag |
| 14,0–14,5 | 5,0 | 6,3 | 0,17–0,22 mag |
| 14,5–15,0 | 3,4 | 4,0 | 0,27–0,32 mag |
| 15,0–15,5 | 2,2 | 2,5 | 0,43–0,50 mag |

Choix de l'utilisateur : **G < 14,5** (`catalog.mag_limit_g`). C'est un SNR d'environ 5 par image, suffisant pour des variations de quelques dixièmes de magnitude. À G = 15, une étoile n'a plus qu'un SNR d'environ 3. Les étoiles de comparaison (`photometry.min_snr` = 20) s'arrêtent vers G ≈ 12,8.

Autres choix de l'étape `catalog` (SPEC §4.6) :
- **Champ = union** des images retenues par l'étape `quality` (statut `ok`, avec WCS), et non leur intersection, sur choix de l'utilisateur. Une étoile est gardée si au moins une de ces images la couvre ; `n_images` dit combien. Les écarts de pointage entre nuits ne font donc pas perdre les bords du champ. Les groupes mesurés lors d'exécutions précédentes comptent aussi : une exécution sur une seule session ne rétrécit pas le champ.
- **Une seule requête Gaia** sur un cône qui contient tous les coins des images, jusqu'à G = 14,5 + `contamination_delta_mag` (17,0), pour avoir les voisines. Elle passe par le port `StarCatalog` de M3 et son cache `<library>/catalogs`, et non par astroquery/VizieR. Le cache passe en version 2 : il ajoute `pmra`, `pmdec` et `bp_rp`, et les entrées de version 1 sont ignorées. Les cônes sont téléchargés 0,1° plus larges que demandé, pour qu'un champ un peu décalé retrouve le cache.
- **Époque** : positions déplacées depuis 2016,0 jusqu'à la date moyenne des images retenues, avec les mouvements propres (mouvement linéaire). Une étoile sans mouvement propre (solution Gaia à 2 paramètres) n'est pas déplacée.
- **Contamination** : la FWHM vient de l'étape `quality`, comme l'a demandé l'utilisateur. Le marqueur `contaminated` utilise la FWHM médiane des images retenues. Une voisine compte si elle est plus brillante que G + 2,5 et se trouve à moins de 2 rayons d'ouverture ou dans l'anneau. `contamination_zone` vaut `aperture` si une voisine est dans l'ouverture, sinon `annulus`. Toutes les voisines jusqu'à la portée de la plus grande FWHM sont listées dans `catalog/neighbors.csv`. La photométrie (#20) pourra ainsi décider image par image (`domain.catalog.contaminated_in_image`).
- **Sorties** :
  - `catalog/stars.csv` (CSV plutôt que Parquet : `pyarrow` n'est pas installé) ;
  - `catalog/neighbors.csv` ;
  - `catalog/catalog.json`, avec résumé, cône, époque, rayons et histogramme par magnitude ;
  - une entrée dans `provenance.json` ;
  - un manifeste : l'étape est sautée si les WCS, les images retenues, les FWHM, les réglages et la source du catalogue sont inchangés.
- Sans image retenue ni FWHM, rien n'est écrit. Le résumé en donne la raison, et le pipeline continue.

Résultat sur sept06 (29 images) :
- 6 225 étoiles G < 14,5, dont 6 014 présentes dans toutes les images ;
- époque 2021,68, FWHM médiane 5,4″ : ouverture 8,1″, anneau de 21 à 38″ ;
- 54 048 étoiles Gaia jusqu'à G = 17 dans le cône de 2,45°, téléchargées en 40 s, puis le catalogue est construit en moins d'une seconde.

Sur l'année 2021 (161 images retenues), 6 491 étoiles, dont 5 760 dans toutes les images, et époque 2021,71.

**Contamination fréquente.** Sur sept06, **2 409 étoiles sur 6 225 (39 %)** sont contaminées :
- 840 par une voisine à moins de 2 rayons d'ouverture ;
- 1 569 seulement par une voisine dans l'anneau.

La proportion monte avec G : 0 % sous G = 9, 8 % entre 9 et 11, 15 % entre 11 et 12, 28 % entre 12 et 13, 41 % entre 13 et 14, 55 % entre 14 et 14,5. Une voisine dans l'anneau est en partie écartée par la médiane écrêtée du fond. Le sort à réserver au marqueur a été tranché à l'étape `photometry` (D21) : la photométrie marque seulement, l'étape `differential` décidera des exclusions.

**D21 — Photométrie forcée : marquer sans exclure, erreur prudente, recentrage des seules étoiles brillantes (issue #20, 30/11/2026).**
Choix validés par l'utilisateur avant de coder (commentaire sur l'issue #20) :
- **Parquet** : `pyarrow` est ajouté aux dépendances. Pour l'année 2021, la table compte environ un million de lignes : en CSV, elle ferait environ 200 Mo, contre 26 Mo en Parquet pour les 29 images de sept06.
- **`contaminated`** : recalculé pour chaque image avec sa propre FWHM (`domain.photometry.contamination_in_frame`, même règle que D20). La zone est notée (`aperture` l'emporte sur `annulus`). La photométrie ne fait que marquer, elle n'exclut jamais. L'étape `differential` décidera : étoiles de comparaison sans contamination, cibles gardées.
- **`low_snr`** : nouvelle clé `photometry.low_snr` = 5, le SNR d'environ G 14,5 mesuré pour Q6. `min_snr` (20) reste le seuil des étoiles de comparaison et sert aussi de seuil de recentrage.
- **Erreur** : équation CCD avec le gain détecté. Le terme par pixel est le plus grand entre le modèle (fond × gain + bruit de lecture²) et la dispersion mesurée dans l'anneau. Sur sept06, la dispersion mesurée dépasse le modèle sur 97 % des mesures, d'environ 11 % (fond Hα structuré).
- **Recentrage** : seulement les étoiles à SNR ≥ 20, avec un déplacement ≤ `recenter_max_px`. Sinon, l'étoile reste à la position de la WCS. Sur sept06, 28 % des mesures sont recentrées, de 0,12 px en moyenne quadratique, sans biais (médiane < 0,01 px) : la WCS est déjà juste.
- **`saturated`** : pic de l'image **brute** (lue en lecture seule) dans l'ouverture, au moins `saturation_frac` × la saturation du capteur (65 532). Sans image brute lisible, le pic calibré la remplace, avec une note.

Autres choix :
- **Poids exacts** : chaque pixel compte pour l'aire de son intersection avec le cercle, calculée de façon analytique. Avec des ouvertures de 2,3 px (FWHM 1,54 px), une simple découpe « pixel dedans / dehors » ferait varier l'aire de plusieurs pour cent d'une image à l'autre.
- **Calcul dans le domaine** (numpy seul, sans photutils, interdit dans `domain`). Les étoiles sont traitées par lots de 1 000, les images sont réparties sur `runtime.processes` processus dans l'adaptateur `InternalPhotometer`.
- **Cache par groupe** (`photometry/groups/<groupe>.parquet`, avec un manifeste). L'empreinte couvre la calibration, les WCS, les FWHM, le statut des images, le catalogue, les réglages, le gain et la version. `raw_measurements.parquet` réunit tous les groupes déjà mesurés : une exécution sur une seule nuit ne fait pas perdre les autres.
- Les images écartées par `quality`, non résolues (A1) ou illisibles ne sont pas mesurées. Leur raison est notée dans `photometry/photometry.json` et dans `provenance.json`.
- Le temps en BJD_TDB a été ajouté ensuite par #21 (D22). La table garde aussi `date_obs` et `exptime`.

Résultat sur sept06 (29 images, 6 225 étoiles, environ 10 s pour l'étape) :
- 177 598 mesures, aucune image exclue, gain détecté 0,2506 e⁻/ADU ;
- mesures marquées : 90 083 (51 %). Le détail : contaminées 70 159 (39 % : 14 % par une voisine dans l'ouverture, 26 % dans l'anneau seulement), SNR faible 14 975, amp glow 11 584 (6,5 %), pixel défectueux 9 641 (5,4 %), saturées 1 736 (G < 10 surtout, plus quelques étoiles faibles collées à une étoile brillante), bord 760 ;
- répétabilité, après un point zéro médian par image sur les étoiles non marquées :

| G | σ observée H | σ prévue H | σ observée S | σ prévue S |
|---|---|---|---|---|
| 9–10 | 0,010 | 0,007 | 0,009 | 0,007 |
| 11–12 | 0,025 | 0,024 | 0,023 | 0,021 |
| 12–13 | 0,051 | 0,051 | 0,043 | 0,042 |
| 13–14 | 0,11 | 0,11 | 0,092 | 0,094 |
| 14–14,5 | 0,21 | 0,21 | 0,17 | 0,17 |

  L'erreur prévue suit la dispersion observée, sauf pour les étoiles brillantes : il reste un plancher de quelques millimagnitudes. Le point zéro d'ensemble de l'étape `differential` devrait le réduire.

**D22 — Temps des mesures : BJD_TDB par étoile, site de l'en-tête, éphéméride intégrée hors ligne (issue #21, 01/12/2026).**
Choix validés par l'utilisateur avant de coder (commentaire sur l'issue #21). Écarts mesurés sur le champ de NGC 1499 :

| Approximation | Écart sur le BJD |
|---|---|
| Centre du champ au lieu de l'étoile (coin du champ de 4° × 2,7°) | jusqu'à 20 s (37 s d'un coin à l'autre) |
| Géocentre au lieu du site | ≤ 21 ms |
| Site faux (0°, 0° au lieu de Paris) | environ 7 ms |
| Altitude fausse de 100 m | 0,2 µs |

- **Calcul par étoile.**
  - Le port `BarycentricClock` (adaptateur `AstropyClock`) donne pour chaque image le JD_TDB du milieu de pose et la position barycentrique de l'observateur. Le chemin est celui de `Time.light_travel_time` d'astropy : site ITRS → GCRS → ICRS.
  - Le domaine (`domain.timing`) calcule `bjd_tdb = jd_tdb + (r · n̂) / c` pour chaque étoile, en numpy. Un seul appel à astropy suffit pour toutes les images.
  - Tests : accord avec astropy étoile par étoile à moins d'1 µs sur le délai, et à 1 ulp sur le JD.
- **Milieu de pose** = `DATE-OBS` + `EXPTIME`/2. Chez N.I.N.A., `DATE-OBS` est le début de pose. Sans `DATE-OBS` ou sans `EXPTIME`, les colonnes restent vides (NaN), avec une note dans le résumé du groupe.
- **Colonnes** : `jd_utc` (par image) et `bjd_tdb` (par étoile), en float64. La résolution d'un JD en float64 est de 40 µs, sans effet pour des étoiles variables. `date_obs` et `exptime` sont gardés.
- **Éphéméride `builtin`** d'astropy (ERFA), avec une erreur d'environ 10 µs. JPL DE432 demanderait un téléchargement et `jplephem`, sans gain utile ici.
- **IERS hors ligne** :
  - aucun téléchargement : `auto_download` désactivé, et seulement un avertissement si les tables sont périmées ;
  - une erreur d'1 s sur UT1 − UTC déplace le site de moins de 0,5 km, soit moins de 2 µs ;
  - la version d'astropy entre dans l'empreinte du cache.
- **Site, sans jamais de repli silencieux** :
  - d'abord `SITELAT`/`SITELONG`/`SITEELEV` de l'image. Un site absent, hors bornes ou à 0/0 est inutilisable.
  - à défaut, la section `site` de la configuration (`lat`, `lon`, `elev` ; `null` par défaut) ;
  - à défaut, le géocentre.
  
  Chaque repli produit un avertissement de l'étape et un contrôle H11. L'origine du site est notée par groupe dans `photometry.json` (`time.site_sources`) et dans `provenance.json`. `SITEELEV` = 0 n'est pas signalé (effet < 1 µs).
- **H11** (avertissements, `qa.site_tolerance_km` = 1 km) : site absent ou inutilisable, site qui change dans une nuit, en-tête loin du site de la configuration. L'en-tête fait foi : la configuration ne sert que de repli.
- **Cache** : `PHOTOMETRY_VERSION` passe à 2, et l'empreinte couvre aussi le site de chaque image, la section `site` et l'horloge. La première exécution après la mise à jour remesure tout.

Résultat sur sept06 (29 images, 177 598 mesures, environ 10 s pour l'étape comme avant) :
- mêmes mesures et mêmes marqueurs que D21 ;
- site des en-têtes sur toutes les images (48,8164° N, 2,2658° E), aucun H11 ;
- sur 500 mesures tirées au hasard : écart à astropy ≤ 40 µs, soit un ulp ;
- BJD − JD UTC entre 124 et 162 s. Sur une même image, le BJD varie de 37,5 s d'un coin à l'autre du champ.

**D23 — Photométrie différentielle : deux niveaux de point zéro, échelle instrumentale (issue #22, 01/12/2026).**
Choix validés par l'utilisateur avant de coder (commentaire sur l'issue #22) :
- **Point zéro par segment, modèle à deux niveaux.** Le point zéro libre de chaque image absorbe déjà tout décalage global. Le point zéro par segment n'a d'intérêt que si chaque comparaison garde un niveau propre à chaque segment :
  - dans un segment, magnitude instrumentale = niveau de l'étoile dans le segment + point zéro de l'image ;
  - entre segments, niveau dans le segment = magnitude moyenne de l'étoile + point zéro du segment.

  Les résidus de flat qui changent avec un retournement ou une autre nuit restent dans le niveau des comparaisons. Une cible garde ses variations entre nuits. Les segments sont reliés par les comparaisons communes ; un segment sans comparaison commune n'est pas relié (point zéro 0, avec une note).
- **Échelle instrumentale, pas de calage sur Gaia G.** Mesuré sur sept06 (comparaisons), (mag H ou S − G) dépend de la couleur :

  | BP−RP | H | S |
  |---|---|---|
  | < 0,5 | +0,30 | +0,21 |
  | 0,5–1,0 | +0,08 | +0,05 |
  | 1,0–2,0 | −0,05 | −0,05 |
  | 2,0–3,0 | +0,03 | +0,03 |
  | > 3,0 | +0,52 | +0,83 |

  La dispersion est d'environ 0,09 mag d'une étoile à l'autre. Une « pseudo-G » ne changerait pas les courbes (une constante par filtre), mais serait trompeuse étoile par étoile. La constante est choisie pour que le point zéro médian des images du filtre vaille 0 ; `g` et `bp_rp` restent dans la table pour se repérer.
- **Comparaisons** : mesures non marquées, SNR ≥ `photometry.min_snr` (20) ; étoile retenue si elle en a dans ≥ 80 % des images du segment (`differential.min_frame_fraction`).
- **VSX** : les trois services ne répondaient pas depuis la machine de développement (AAVSO 403, VizieR 404, TAPVizieR délai dépassé). L'étape accepte une liste d'identifiants à exclure, remplie depuis #24 (D27) ; sans liste, le résumé et la ligne de commande le disent. Une variable qui varie dans les données sort de l'ensemble par sa dispersion ; une variable qui ne varie pas ici ne gêne pas.
- **Itérations** : moyenne pondérée 1/σ² avec un **plancher de 3 mmag** en quadrature (quelques étoiles brillantes ne font pas à elles seules le point zéro ; le plancher observé est de quelques mmag), écrêtage à 3 σ des résidus normalisés autour de leur médiane. Puis retrait des étoiles dont dispersion robuste / erreur prévue dépasse médiane + 3 σ (MAD), au plus `ensemble_iterations` passes.
- **Terme de champ** : `auto` = quadratique en niveau C, aucun sinon ; par image et par segment ; abaissé s'il y a moins de 10 comparaisons par coefficient.
- **Rejet** : point zéro > `quality.zp_drop_max_mag` au-dessus de la meilleure image du groupe (nuit, filtre, pose), ou moins de `differential.min_comparisons` (nouvelle clé, 10) comparaisons ; contrôle **D1**, image absente des courbes de lumière.
- **Sorties** : `photometry/lightcurves.parquet` (toutes les mesures des images gardées, cibles marquées comprises) et `photometry/differential.json`. Pas de cache par groupe : l'ensemble couvre toutes les nuits d'un filtre ; l'étape est refaite quand une empreinte de groupe de `photometry` ou un réglage change.
- **Ouverture** principale seulement ; le choix du meilleur rayon par tranche de magnitude est venu ensuite (D31, [#36](https://github.com/splanquart/varstar-pipeline/issues/36)).

Résultat sur sept06 (29 images, 177 598 mesures, environ 1 s pour l'étape) :
- 886 comparaisons en H (23 retirées en 3 passes), 1 007 en S (13 retirées en 2 passes) ; 760 à 970 comparaisons par image ; aucune image rejetée ;
- points zéro des images entre −0,035 et +0,057 mag (H), −0,039 et +0,034 (S), erreur ≈ 0,6 mmag ;
- dispersion robuste des comparaisons, comparée à l'erreur prévue :

  | G | H observée | H prévue | S observée | S prévue |
  |---|---|---|---|---|
  | 9–10 | 0,0085 | 0,0074 | 0,0080 | 0,0073 |
  | 10–11 | 0,013 | 0,012 | 0,013 | 0,012 |
  | 11–12 | 0,023 | 0,024 | 0,021 | 0,021 |
  | 12–13 | 0,038 | 0,040 | 0,038 | 0,038 |

  Toutes les mesures des comparaisons comptent dans ce tableau, y compris les mesures marquées. Sur les seules mesures retenues dans l'ajustement, le point zéro médian par image de D21 donnait, pour G 9–10, une dispersion robuste de 0,0092 en H et 0,0079 en S. L'ensemble donne 0,0075 en H et 0,0077 en S. Le gain est net en H, nul en S : il reste un plancher de quelques mmag au-dessus de l'erreur prévue. Un terme de champ quadratique forcé (`field_term: quadratic`) baisse le tableau de 0,0085 à 0,0082 en H et de 0,0080 à 0,0076 en S : à réévaluer sur l'année complète (#26) avant d'en faire le défaut des niveaux A et B. Fait (D32) : c'est le défaut depuis le 13/12/2026.
- Sur minisky (e2e), les 10 étoiles plantées sont toutes contaminées : aucune comparaison, les 11 images sont rejetées par D1. C'est le chemin « l'étape dit pourquoi » ; l'algorithme est vérifié sur séries simulées (`tests/domain/test_differential.py`).

**D24 — Traînées de satellites et d'avions : cherchées contre les voisines, mesures marquées, images gardées (issue #29, 01/12/2026).**
Choix validés par l'utilisateur avant de coder (commentaire sur l'issue #29) :
- **Où** : à l'étape `quality`, après les mesures et les décisions, sur les **images retenues** (statut `ok`) seulement. Leurs voisines sont aussi des images retenues : une image floue, nuageuse ou aux étoiles allongées fait une mauvaise référence. Sur minisky, l'image floue de s3 donnait deux fausses traînées. Les traînées sont rangées image par image dans `quality/<groupe>.json` (`trail_search`), avec un cache propre. Son empreinte couvre la calibration, les WCS, les images retenues et les réglages.
- **Méthode** (`domain/trails.py`, port `TrailDetector`, adaptateur `InternalTrailDetector`) :
  - **Référence** : médiane des `trail_neighbours` (4) images les plus proches dans le temps, du même groupe et du même segment. Chaque voisine est décalée d'un nombre entier de pixels par la WCS et mise au niveau de l'image. Ce recalage sert **seulement au masque** : l'image mesurée n'est ni rééchantillonnée ni modifiée. Une voisine qu'un décalage entier laisse à plus de 3 px dans les coins est écartée, avec une note.
  - **Résidu** : image − référence, moins un fond lisse par blocs de 64 px (le gradient du ciel change au cours de la nuit), lissé par une gaussienne de 1 px. Les pixels au-dessus de `trail_sigma` (3) σ sont candidats.
  - **Transformée de Hough** des candidats, puis droite ajustée sur les pixels de chaque pic. Vérification le long de la droite, par cases de 10 px : bande centrale (±2 px) moins deux bandes latérales (8–10 px), excédent plafonné à 3 par case (un résidu d'étoile ne compte pas plus qu'une case de traînée).
  - **Segment retenu** : la plage d'excédent total maximal, moins 0,8 par case. Elle doit faire au moins `trail_min_length_px` (100), avec au moins 40 % de cases positives. Son contraste (excédent médian sur l'axe / bruit) doit atteindre 1,2 au-delà de 300 px, et 1,2 × √(300 / longueur) en dessous : sur les 170 images de 2021, un bout de bruit d'environ 100 px atteint souvent 1,3, alors qu'une vraie traînée faible est longue (1,2 à 1,8 sur 800 à 3 000 px).
  - **Demi-largeur** : là où le profil médian à travers la traînée retombe sous le bruit (au moins 1,5 px).
  - Une traînée retenue retire ses pixels et la recherche continue (au plus 10 traînées, 40 pics examinés).
- **Masque** : des segments (extrémités et demi-largeur) en JSON, pas de FITS de masque.
- **Marqueur** `trail`, ajouté à `FLAGS`, avec une colonne `trail_zone` (`aperture` ou `annulus`, comme pour la contamination). Une mesure est marquée si l'ouverture (`k_aperture` × FWHM) ou l'anneau de ciel (`annulus_out` × FWHM) passe à moins de la demi-largeur + `trail_margin_fwhm` (1) × FWHM de l'axe de la traînée. Le marqueur entre dans `flagged` : l'étape `differential` n'utilise pas ces mesures comme comparaisons, et les cibles les gardent. `PHOTOMETRY_VERSION` passe à 3. Une table plus ancienne, sans ces colonnes, est refusée par `differential` (« relancer l'étape photometry »).
- **Jamais de rejet d'image** pour une traînée. P6 donne un avertissement par groupe (images touchées, nombre et longueur des traînées) et une information pour les images non examinées (seule image retenue de son segment, résidu trop bruité, image illisible). `qa.md` a une colonne « Traînées ».
- Réglages fins (seuils de la vérification, marges) : constantes de `TrailSettings`, hors configuration. Seuls `trails`, `trail_sigma`, `trail_min_length_px`, `trail_neighbours` et `trail_margin_fwhm` sont dans `quality:`.

Réglage sur les 170 images de 2021 (recherche seule, toutes les images résolues) :
- **8 images traversées**, chacune vérifiée à l'œil :
  - oct06 H à 23 h 56 : un avion, 3 traits parallèles de contraste 33 à 78 ;
  - oct06 H à 00 h 17 : une longue traînée de contraste 2,9 et deux morceaux brillants ;
  - oct08 H à 23 h 27 : deux traits brillants dans un coin ;
  - août27 O à 04 h 34 : contraste 3,4 ;
  - sept12 S à 03 h 29 : contraste 2,3 ; cette image est écartée de toute façon (étoiles allongées) ;
  - trois satellites faibles en S : sept02 à 04 h 10 (2 900 px, contraste 1,2), sept06 à 02 h 36 (800 px, 1,5) et sept06 à 03 h 51 (3 000 px, 1,7). Ces trois traînées s'arrêtent dans le champ ou y deviennent presque invisibles.
- **Aucun faux positif** après réglage. Les premiers essais en donnaient deux sortes : des zones larges sur les bords de sept23 et sept12, causées par un gradient du ciel changeant (corrigé par le fond lisse du résidu), et des bouts de 100 px au centre des images H, de contraste ≤ 1,3 (corrigés par le contraste qui dépend de la longueur).
- Environ 2 s par image (5 images lues), réparties sur `runtime.processes` processus.

Résultat sur sept06 (29 images retenues, 25 s pour les étapes `quality` à `differential`) : traînées sur **2 images S sur 19** (02 h 36 et 03 h 51, jusqu'à 3 140 px), aucune en H. **79 mesures** marquées `trail` : 37 dans l'ouverture et 42 dans l'anneau seulement. Après un point zéro par image, les mesures touchées dans l'ouverture sont **plus brillantes de 0,041 mag** en médiane, contre 0,018 mag pour celles touchées dans l'anneau seulement. 8 % des mesures touchées dans l'ouverture dépassent 3 σ, contre 1,9 % des mesures non marquées. Les comparaisons passent de 1 007 à 1 005 en S et restent 886 en H : les mesures touchées ne servent plus au point zéro de leur image.

**D25 — Détection de variabilité : enveloppe de la dispersion robuste, confirmation indépendante, contamination à confirmer (issue #23, 02/12/2026).**
Choix validés par l'utilisateur avant de coder ([commentaire sur l'issue #23](https://github.com/splanquart/varstar-pipeline/issues/23#issuecomment-7338439723)) ; code dans `domain/detection.py`, étape `detect` (`application/detect.py`) :
- **Mesures valides** : on écarte `saturated`, `edge`, `bad_pixel`, `amp_glow` et `trail`. On garde `low_snr`, parce qu'une éclipse peut faire passer l'étoile sous le seuil, et `contaminated`, qui est compté (voir plus bas).
- **Indices par étoile et filtre** (au moins `detection.min_points` mesures valides) :
  - magnitude médiane, dispersion robuste (1,4826 × MAD), erreur attendue (médiane des erreurs) ;
  - χ² réduit (moyenne pondérée) et 1/η de von Neumann (ordre chronologique) ;
  - amplitude intra-nuit : plus grand écart entre les centiles 95 et 5 d'une nuit ;
  - amplitude entre nuits : plus grande médiane de nuit − plus petite ;
  - nuits d'au moins 5 mesures.
- **Stetson J** : un J par étoile, tous filtres ensemble. Chaque mesure est normalisée par rapport à la moyenne pondérée de son filtre. Les paires sont prises dans l'ordre chronologique, à au plus `stetson_pair_max_dt_min`, chaque mesure servant au plus une fois (les chaînes sont coupées en (1, 2), (3, 4)…). Une mesure seule compte δ² − 1 (Stetson 1996). Sur sept06, avec l'alternance H, S, S, presque toutes les paires sont inter-filtres ; le 99ᵉ centile des étoiles non contaminées est à 0,56. Mesuré par rapport à la moyenne de toutes les nuits, J grandit aussi avec un saut entre deux nuits : il confirme une variation mais ne prouve pas qu'elle est intra-nuit.
- **Enveloppe** par filtre : médiane glissante de la dispersion robuste sur les 50 étoiles voisines en magnitude (fenêtre de rang, décalée aux extrémités pour garder sa taille), largeur 1,4826 × MAD dans la fenêtre, échelle linéaire. À 5 σ, l'échelle log ne gardait que 2 étoiles sur sept06, contre 24 en linéaire.
  - Ajout en cours de route : dans la fenêtre, chaque dispersion est **ramenée à la magnitude de l'étoile** par les erreurs attendues (médiane et MAD de dispersion / erreur attendue, multipliées par l'erreur attendue de l'étoile). Sans cela, la fenêtre des étoiles les plus faibles ne contient que des étoiles plus brillantes, et sur une série simulée de 200 étoiles constantes, des étoiles de G ≈ 14 sortaient à plus de 5 σ. Avec la correction, plus aucune sur 10 séries simulées ; sur sept06, les compteurs ne bougent presque pas (H : 16 → 18 au-dessus, S : 26 → 24).
- **Confirmation indépendante** (constantes du domaine, hors configuration) : un autre filtre à au moins 3 σ au-dessus de son enveloppe, ou au moins 3 σ au-dessus de l'enveloppe de la nuit (même règle, nuit par nuit) dans au moins deux nuits, ou Stetson J ≥ 1. Sans confirmation, l'étoile est `unconfirmed` et reste seulement dans `variability.parquet`.
- **À confirmer** (`to_confirm`, avec la raison) :
  - variation visible seulement entre sessions de niveau C : l'étoile a des mesures de niveau C, aucune nuit ne varie, et hors niveau C il reste moins de deux nuits ou leurs médianes s'accordent à 3 σ près (erreur d'une médiane : 1,2533 × max(dispersion, erreur) / √n) ;
  - contaminée par une voisine **dans l'ouverture** pour plus de la moitié de ses mesures. La SPEC ne prévoyait « à confirmer » que pour le niveau C. Mais sur sept06, 15 des 24 étoiles au-dessus de l'enveloppe sont dans ce cas : ce sont des mélanges qui suivent le seeing, varient dans les deux filtres et ont un J élevé, donc ils passent les confirmations.
- **Sorties** :
  - `results/variability.parquet` : toutes les étoiles × filtres, indices, enveloppe, excès, statut, codes de confirmation et de doute, raison ;
  - `results/candidates.csv` : candidates puis étoiles à confirmer, une ligne par filtre, RA/Dec de `catalog/stars.csv` ;
  - `results/detect.json`.

  Pas de cache par groupe : l'étape est refaite quand l'empreinte de `differential` ou un réglage change (environ 1 s pour une nuit).
- `detection.lomb_scargle` et `detection.vsx_match_radius_arcsec` sont lues, mais ne serviront qu'avec #24 (D27).
- **Limite connue** : une éclipse qui couvre moins d'environ un tiers des points d'une étoile change peu la MAD. Sur série simulée, 40 min sur 150 donnent 3 σ seulement, même à 0,3 mag de profondeur, alors que χ² ≈ 100 et J ≈ 8. Une éclipse de 54 min ou plus sort. Corrigé par D26 ([#39](https://github.com/splanquart/varstar-pipeline/issues/39)).

Résultat sur sept06 (177 598 mesures, dont 154 967 valides ; 3 470 étoiles en H et 5 625 en S avec au moins 10 points ; environ 1 s) :
- au-dessus de l'enveloppe : 18 étoiles en H, 24 en S ;
- **1 candidate**, Gaia DR3 219282377095134336 (G 11,9) : baisse lente d'environ 0,2 mag sur la nuit, dans les deux filtres, J = 2,06, sans lien avec le seeing ;
- **17 à confirmer**, toutes contaminées dans l'ouverture ;
- **13 sans confirmation** ;
- étoiles constantes : dispersion / erreur attendue ≈ 1, J médian ≈ 0, 1/η médian ≈ 0,5, comme attendu pour un bruit blanc.

Mesures écartées : 11 584 `amp_glow`, 9 641 `bad_pixel`, 1 736 `saturated`, 760 `edge`, 79 `trail` (une mesure peut en avoir plusieurs).

**D26 — Détection : la plage des mesures comme seconde voie d'entrée, Stetson J sur les paires seulement (issue #39, 04/12/2026).**
Choix validé par l'utilisateur ([commentaire sur l'issue #39](https://github.com/splanquart/varstar-pipeline/issues/39#issuecomment-7426046286)), complété en codant :
- **Plage** : écart entre les centiles 5 et 95 des mesures, par étoile et par filtre. Elle a son enveloppe, calculée comme celle de la dispersion (D25). Une étoile est au-dessus de l'enveloppe si sa dispersion robuste **ou** sa plage dépasse `n_sigma_envelope`. Même chose nuit par nuit pour la confirmation « plusieurs nuits ».
  - Simulation, une nuit de 30 images, éclipse de 20 à 40 min (0,1 à 0,3 mag) : la plage est à 8–35 σ, la dispersion à 2–3 σ.
  - Le rapport dit quel indice dépasse (« H 11,6 σ (plage) »). Nouvelles colonnes : `spread`, `spread_envelope`, `spread_excess`. `DETECTION_VERSION` passe à 2.
- Pourquoi pas Stetson J rapporté à son enveloppe : il n'y a qu'un J par étoile, il ne peut donc pas servir de confirmation par un autre filtre.
- **Ajouts faits en codant, après examen des courbes de sept06.** La plage seule ajoutait 6 candidates, dont deux étaient manifestement **un seul mauvais point** (+0,21 mag sur une image H, +0,25 mag sur une image S), confirmés par des voies trop faciles :
  - **Stetson J sur les paires seulement.** Chez Stetson (1996), une mesure sans voisine proche compte δ² − 1 : un point à 20 σ resté seul donnait J ≈ 1,9 à lui seul. Sur les paires seulement, le mauvais point est multiplié par une voisine normale, et J reste faible. Sur sept06, le 99ᵉ centile de J ne bouge pas (0,68 → 0,65) ; une étoile sans aucune paire n'a pas de J.
  - **Entrée par la plage seule** (aucun filtre au-dessus par la dispersion) : la confirmation « autre filtre à 3 σ » ne compte plus. Seuls Stetson J ≥ 1 ou plusieurs nuits confirment. Un mauvais point élargit la plage d'un filtre, et l'autre filtre atteint 3 σ par hasard une fois sur quelques dizaines. La raison le dit : « plage seule : Stetson J ou plusieurs nuits exigés ».
  - Une éclipse, elle, touche des mesures consécutives : J ≥ 1,3 dès 20 min à 0,1 mag en simulation.

Résultat sur sept06 :
- au-dessus de l'enveloppe : 35 étoiles en H (18 avant), 49 en S (24 avant) ;
- **1 candidate**, la même qu'avant (Gaia DR3 219282377095134336) ;
- **18 à confirmer**, toutes contaminées dans l'ouverture ;
- **51 sans confirmation**, dont 39 entrées par la plage seule.

Les 6 étoiles douteuses de la première version (un point isolé, ou des écarts de 0,05 à 0,09 mag sans cohérence dans le temps) sont rangées « sans confirmation ». Simulations : aucune candidate sur 10 tirages de 200 étoiles constantes ; un point isolé à 0,5 mag reste sans confirmation.

**D27 — Variables connues (VSX) et périodes des candidates (issue #24, 05/12/2026).**
Choix validés par l'utilisateur avant de coder ([commentaire sur l'issue #24](https://github.com/splanquart/varstar-pipeline/issues/24#issuecomment-7428284117)) ; code dans `domain/vsx.py`, `domain/periods.py`, `application/vsx.py`, `application/detect.py`, adaptateurs `adapters/vsx_catalog.py` et `adapters/curve_plot.py` :
- **Source** : VizieR `B/vsx/vsx` par l'interface ASU (texte séparé par des tabulations), serveurs `catalog.vsx_urls` essayés dans l'ordre (Strasbourg, puis Harvard), cache dans `<library>/catalogs` comme Gaia ; ou un fichier CSV (`catalog.vsx_source`), ou `none`. Le 05/12/2026, AAVSO répondait 403, VizieR à Strasbourg 404, TAPVizieR ne répondait pas ; le miroir de Harvard répondait (3 359 entrées dans le champ de NGC 1499, en 1 s). Si rien ne répond et que rien n'est en cache, le pipeline continue et le dit : les candidates sont « VSX non consulté », jamais « nouvelles », et la liste est redemandée à l'exécution suivante.
- **Appariement** : une entrée « Gaia DR3 n » (80 % des entrées du champ) est reconnue par son identifiant Gaia seulement ; si l'étoile n'est pas au catalogue (G > 14,5), l'entrée reste sans étoile, jamais attribuée à une voisine. Les autres entrées vont à l'étoile du catalogue la plus proche, à moins de `detection.vsx_match_radius_arcsec` (7″). Sur sept06, 11 entrées Gaia tombaient à moins de 7″ d'une autre étoile du catalogue.
- **Ordre des étapes** : la liste est lue à la fin de l'étape `catalog` (`catalog/vsx.csv`, `catalog/vsx.json`) ; `differential` écarte de l'ensemble de comparaison **toutes** les variables reconnues, sans seuil d'amplitude ; `detect` étiquette les candidates.
- **Amplitude VSX** : `min − max` dans la même bande, ou `min` quand VSX le donne comme une amplitude (`f_min`). Elle est dans la bande VSX (G, V, CV…), pas en H ni en S : c'est un ordre de grandeur.
- **Contrôle de cohérence** (V1, `results/known_variables.csv`) : une variable VSX « devrait ressortir » si son amplitude atteint le seuil de la plage 5–95 % à sa magnitude (enveloppe + `n_sigma_envelope` × largeur, dans son meilleur filtre ; colonne `spread_width` ajoutée à `variability.parquet`, `DETECTION_VERSION` 3) et si sa période VSX tient dans la durée couverte. Une variable **sans période VSX** (irrégulière, sans type) dont l'amplitude dépasse le seuil est « attendue : inconnu » (colonne `expected` vide) : son amplitude VSX vaut sur des années, pas forcément sur la durée couverte. Règle ajoutée après le premier passage sur sept06 (validée le 05/12/2026).
- **Lomb–Scargle** (`domain/periods.py`, sans astropy : mêmes valeurs que `astropy.timeseries.LombScargle` et que sa formule de Baluev, vérifié par les tests) : candidates et étoiles à confirmer, un périodogramme par étoile, tous filtres ensemble (chaque filtre ramené à sa médiane), généralisé (moyenne libre, poids 1/σ²). Périodes de 30 min à la durée couverte, pas de 1/(10 × durée). Période retenue si la probabilité de fausse alarme est sous `detection.ls_fap_max` (1 %). La formule suppose un bruit blanc : une tendance lente ou des résidus corrélés la rendent optimiste. Avertissements : moins de deux cycles couverts ; avec deux nuits ou plus, période proche de 1/k jour (k ≤ 4), et alias à ± 1 ou 2 cycles par jour d'au moins 80 % du pic (les trois plus forts sont listés).
- **Figures** : `results/folded/<source_id>.png` pour chaque candidate et étoile à confirmer (port `LightCurvePlotter`, matplotlib) : courbe en fonction du temps ; si la période est retenue, courbe repliée sur deux cycles et périodogramme.

Résultat sur sept06 (étapes `catalog` à `detect` en 17 s, dont environ 1 s pour VSX en cache) :
- **480 étoiles du catalogue** sont des variables VSX : 366 reconnues par l'identifiant Gaia, 114 par position.
- **Ensemble** : 820 comparaisons en H (886 avant), 931 en S (1 005 avant). La dispersion des comparaisons ne bouge presque pas : 0,0087 en H et 0,0078 en S pour G 9–10 (0,0085 et 0,0080 avant).
- **Détection** :
  - au-dessus de l'enveloppe : 33 étoiles en H (35 avant), 48 en S (49 avant) ;
  - 1 candidate, 19 à confirmer (18 avant), 47 sans confirmation (51 avant).
- **La seule candidate est connue** : Gaia DR3 219282377095134336 = ASASSN-V J035934.51+351618.8, binaire à éclipses EW, P = 0,392 j, amplitude 0,2 V. La « baisse lente » de D25 est le bas d'une éclipse : la nuit couvre 0,3 cycle, et la courbe remonte après un minimum vers 01 h UTC.
- **Les 19 à confirmer** (toutes contaminées dans l'ouverture) : 2 sont connues (HAT-170-0028815, EW, P = 0,435 j ; Gaia DR3 219484412356591232, RS), et 17 sont absentes de VSX.
- **Cohérence**, sur les 480 variables mesurées :
  - 3 ressortent, 5 sont au-dessus de l'enveloppe sans confirmation, 45 ont trop peu de mesures valides, 427 restent sous l'enveloppe, presque toutes des variables Gaia de 0,02 à 0,05 mag ;
  - avec la première règle, 7 « devaient ressortir » et 6 ne ressortaient pas. Parmi ces 6, quatre sont des variables irrégulières sans période (3 de type L, de 0,38 à 0,48 V, et 1 YSO), et une est NSV 1413, sans type, avec une amplitude photographique de 1 mag : leur amplitude VSX vaut sur des années, pas sur une nuit de 2,8 h. D'où la règle « attendue : inconnu » sans période VSX : il reste 1 variable attendue, manquée ; 6 sont « inconnu » (les 5 précédentes et la RS Gaia DR3 219484412356591232, qui ressort). La variable attendue manquée, Gaia DR3 219409301968195584 (DSCT|GDOR|SXPHE, 0,11 G, P = 54 min, G 10,3), n'est qu'à 1,4 σ au-dessus de son enveloppe : l'amplitude Gaia est sans doute surestimée, à revoir sur plusieurs nuits (#26).
- **Périodes** : 2 sur 20 sont retenues, les deux binaires EW connues, chacune à la durée de la nuit (2,78 h, un seul cycle, avec l'avertissement). Une seule nuit ne donne une vraie période que si elle est plus courte qu'environ 1,4 h.

**D28 — Rapport HTML et commande `varstar report` (issue #25, 06/12/2026).**
Choix validés par l'utilisateur avant de coder ([commentaire sur l'issue #25](https://github.com/splanquart/varstar-pipeline/issues/25#issuecomment-7462267183)) ; code dans `domain/report.py`, `application/report.py`, adaptateurs `adapters/report_plots.py` (port `ReportPlotter`, matplotlib) et `adapters/reporting/html_report.py` (port `ReportRenderer`) :
- **Un seul fichier** `report.html`, sans aucune ressource externe : CSS dans le fichier, figures en base64. Les PNG restent dans `results/plots/` (qualité par nuit, dispersion–magnitude par filtre, `cutouts/<source_id>.png`) ; les courbes de lumière sont celles de `detect` (`results/folded/`), reprises telles quelles.
- **Étape `report`**, la dernière de `run`, et commande `varstar report <workdir>` : relit seulement les sorties déjà écrites, avec `config.used.yaml` du dossier de travail. Réécrit à chaque fois, sans cache (≈ 4 s sur sept06, dont la lecture d'une image calibrée par filtre pour les vignettes).
- **Sorties absentes** : le rapport se génère toujours ; une section sans données le dit (« Non disponible … Relancer l'étape X »), et la ligne de commande liste les sections incomplètes et les étapes à relancer.
- **Sections** : résumé ; inventaire et niveaux A/B/C (toutes les sessions, colonne « Traité », raisons des composants sous A) ; contrôles qualité de `qa/qa.json` (erreurs et avertissements visibles, informations repliées) ; images écartées (qualité, astrométrie, photométrie différentielle) et images signalées mais gardées ; qualité au fil du temps ; dispersion–magnitude ; candidates ; variables connues (VSX).
- **Qualité au fil du temps** : une figure par nuit, trois bandeaux (FWHM, fond, point zéro de l'image) en fonction de l'heure UTC, une couleur par filtre, images écartées en croix. Point zéro relatif (médiane des images du filtre = 0), vers le haut quand l'image perd du flux.
- **Dispersion–magnitude** : un diagramme par filtre, deux panneaux (dispersion robuste, plage 5–95 %), magnitude instrumentale médiane. L'enveloppe et le seuil sont tracés comme des **courbes typiques** (médiane glissante sur 51 étoiles) : le seuil de chaque étoile dépend aussi de sa propre erreur attendue (largeur = MAD × erreur attendue, D25), et la courbe brute, étoile par étoile, était en dents de scie. Une candidate peut donc paraître sous la courbe typique tout en étant au-dessus de son propre seuil (cas de l'EW connue en S sur sept06). Variables VSX en petits points bleus (480 sur sept06 : des cercles noyaient la figure), cerclées de noir parmi les candidates.
- **Candidates** : une ligne par étoile et par filtre, comme `candidates.csv` (Gaia DR3, RA/Dec sexagésimaux, G, magnitude médiane, amplitude = plage 5–95 %, dispersion, excès = le plus grand des deux, χ² réduit, 1/η, Stetson J, période, VSX) ; les étoiles « sans confirmation » sont seulement comptées. Puis une fiche par étoile : faits, raisons par filtre, vignette et courbe.
- **Vignettes** : 61 × 61 px autour de l'étoile, sur l'image retenue la plus nette (FWHM la plus faible, gardée aussi par la photométrie différentielle) de son premier filtre, sinon d'un autre filtre ; ouverture (1,5 × FWHM), anneau du fond (4–7 × FWHM) et autres étoiles du catalogue. Position lue dans `lightcurves.parquet` (WCS de l'image). Étirement asinh entre la médiane et le centile 99,9. Si aucune vignette n'est possible, la fiche dit pourquoi.
- **Variables connues** : bilan V1 et tableau des variables qui ressortent, de celles au-dessus du seuil sans confirmation et des attendues manquées.
- Pied de page : date, version, logiciels de `provenance.json`. `ArtifactStore.read_bytes` ajouté pour relire les figures de `detect`.

Résultat sur sept06 : rapport de 1,9 Mo, 43 figures (1 nuit, 2 diagrammes, 20 vignettes, 20 courbes). Les vignettes montrent d'un coup d'œil la voisine qui contamine l'ouverture des étoiles « à confirmer » (par exemple Gaia DR3 219468705659485312, une étoile plus brillante au bord de l'ouverture).

**D29 — Lights du dossier `removed/` : mesurés (Q4, issue #27, 07/12/2026).**
Les 22 lights écartés dans des dossiers `removed/` (18 dans `removed/` à la racine : S du 24/09, H des 07 et 08/10 ; 4 dans `light/O/SESSION_sept23/removed/` : O du 24/09, alternés avec les S) avaient été écartés par l'utilisateur en 2021, lors du traitement esthétique dans PixInsight ; la raison n'est pas notée. Un rejet esthétique n'est pas un rejet photométrique : traînée de satellite marquée (#29), FWHM un peu forte compensée par les ouvertures proportionnelles, voile léger absorbé par le point zéro de l'image ; les images vraiment mauvaises sont écartées par l'étape `quality`, avec la raison.
- `inventory.include_removed: true` par défaut ; `false` revient à l'ancien comportement.
- Jamais en silence : l'inventaire ajoute l'information `removed_included` avec la liste des lights réintégrés.
- Conséquence sur `quality` (D19) : une image réintégrée de sept23 / O (03 h 09, fond 18 700 ADU, étoiles très allongées, non résolue) comptait 11 916 « étoiles » et faisait écarter les 10 bonnes images O de la nuit pour « trop peu d'étoiles ». Le nombre d'étoiles de référence est désormais pris parmi les images résolues.

Résultat sur sept23, oct07 et oct08 : 12 des 22 lights réintégrés sont retenus (10 H d'oct07, 2 H d'oct08) ; tous ceux du 24/09 (S et O, 02 h 24 – 03 h 19) restent écartés ou sans astrométrie (fond de 4 000 à 26 000 ADU, H7 : moins de 2 °C du point de rosée), ce qui confirme les rejets de 2021 pour cette nuit.

**D30 — Flats d'aout31 pris le 29/08 : valables (Q3, issue #15, 07/12/2026).**
L'utilisateur confirme que le montage n'a pas bougé entre le 29/08 et le 01/09 : les flats d'un même dossier SESSION restent acceptés (comportement inchangé), avec l'avertissement de date dans le rapport.

**D31 — Meilleur rayon d'ouverture par tranche de G (issue #36, 12/12/2026).**
Choix validés par l'utilisateur avant de coder (commentaire sur l'issue #36) :
- **Un ensemble complet par ouverture** (`photometry.k_aperture` et `extra_apertures` : 1,5, 1,0 et 2,0 × FWHM). Une étoile mesurée à k × FWHM est corrigée par les points zéro calculés à k × FWHM : la part du flux hors de l'ouverture varie avec le seeing, et pas de la même façon selon le rayon, donc on ne mélange pas les ouvertures. Magnitudes d'une ouverture supplémentaire : −2,5 log₁₀ `flux_k…`, erreur 1,0857 × σ_F / F, SNR = F / σ_F (comparaisons choisies avec ce SNR).
- **Images rejetées** : décidées par l'ouverture principale ; les autres reprennent la même liste (aucun autre rejet). Une ouverture qui n'a pas de point zéro sur une image gardée est écartée pour ce filtre, avec une note.
- **Critère** : dispersion robuste **observée** (1,4826 × MAD) des magnitudes différentielles, et non l'erreur prévue. L'erreur prévue ignore le seeing et le recentrage, justement ce que corrige une grande ouverture.
- **Étoiles jugées** : toutes les étoiles de la tranche, et pas seulement les comparaisons, absentes au-delà de G ≈ 13 (SNR ≥ 20). Mesures non marquées des images gardées, hors variables connues VSX, et les mêmes mesures pour toutes les ouvertures (finies dans chacune) ; au moins 5 mesures par étoile. Valeur de la tranche : médiane des étoiles ; les quelques variables ne la déplacent pas.
- **Tranches et garde-fous** : `differential.aperture_bins_g` (6, 9, 10, …, 15, comme le tableau des comparaisons). Une tranche de moins de 10 étoiles, ou dont la meilleure ouverture baisse la dispersion de moins de 2 %, garde l'ouverture principale (pas de bascule sur du bruit). Une étoile hors des tranches garde l'ouverture principale. `differential.best_aperture: false` revient au comportement de D23.
- **Sorties** : colonne `aperture` (× FWHM) de `lightcurves.parquet` ; `mag_inst`, `mag_inst_err`, `snr`, `mag`, `mag_err`, `zp`, `zp_err`, `zp_segment` et `comparison` sont ceux de l'ouverture de l'étoile. Dans `differential.json`, `apertures` par filtre : tableau par tranche (étoiles, dispersion par ouverture, ouverture retenue, gain, note), comparaisons de chaque ensemble, nombre d'étoiles par ouverture. Les images et les segments du résumé restent ceux de l'ouverture principale ; la dispersion des comparaisons par tranche de G est celle des courbes finales. `DIFFERENTIAL_VERSION` passe à 2.
- **Marqueurs** inchangés : ils sont calculés sur l'ouverture principale (pixel défectueux, amp glow, contamination, traînée), sauf `edge` qui couvre toutes les ouvertures. Limite connue : une ouverture de 2,0 × FWHM peut toucher un pixel défectueux ou une voisine sans que la mesure soit marquée. Les recalculer par ouverture relève de l'étape `photometry` (nouvelle issue seulement si les résultats le justifient).
- **Rapport** : la vignette dessine le cercle de l'ouverture choisie pour l'étoile.

Résultat sur sept06 (29 images, moins de 9 s de `differential` à `report`) : dispersion médiane des étoiles par tranche, ouverture principale → ouverture retenue :

| G | H | S |
|---|---|---|
| 9–10 | 0,0075 (1,5 gardée ; 2,0 : 0,0079) | 0,0084 → **0,0076** (2,0) |
| 10–11 | 0,013 (1,5) | 0,013 (1,5) |
| 11–12 | 0,0231 → 0,0223 (1,0) | 0,021 (1,5) |
| 12–13 | 0,044 → **0,038** (1,0) | 0,040 → **0,036** (1,0) |
| 13–14 | 0,093 → **0,074** (1,0) | 0,084 → **0,070** (1,0) |
| 14–15 | 0,120 → **0,101** (1,0) | 0,129 → **0,106** (1,0) |

- Les étoiles faibles (G > 12), la grande majorité du champ, gagnent 10 à 20 % avec 1,0 × FWHM. En H, le plancher de G 9–10 ne vient pas de l'ouverture (2,0 × FWHM fait un peu moins bien que 1,5) ; en S, 2,0 × FWHM le baisse de 9 %.
- Ensembles : en H 991 comparaisons à 1,0, 820 à 1,5, 691 à 2,0 ; en S 1 086, 931, 774. Aucune image rejetée.
- Détection : 2 candidates (1 avant), 17 à confirmer (19), 51 sans confirmation (47). Les variables VSX qui ressortent passent de 3 à 6 sur 480 mesurées, et les « nouvelles » de 17 à 13. WISE J040230.9+360509 (EW, G 12,6) devient candidate confirmée. Deux variables connues (Gaia DR3 219703077732011776, ROT, G 9,5 ; Gaia DR3 219723624855373312, RS) entrent parmi les « à confirmer ». Huit mélanges inconnus sortent de cette liste.

**D32 — Jeu complet 2021 : temps, plancher, test d'injection, défauts finaux (issue #26, 13/12/2026).**
Choix validés par l'utilisateur sur l'issue (commentaire du 13/12/2026), puis mesurés sur les 192 lights de 2021 (170 + 22 de `removed/`), dans un dossier de travail neuf avec une bibliothèque vide.

- **Temps** (Mac de l'utilisateur, `runtime.processes` par défaut) :
  - exécution complète à froid : 9 min 36 s, dont 8 min 04 s d'`inventory` à `quality` (masters, calibration Siril, astrométrie) et 1 min 32 s de `catalog` à `report` ;
  - relance sans changement : 24 s ;
  - relance après un changement de réglage de `quality` : 2 min ; de `differential` : 68 s ;
  - aucune issue de performance n'est donc nécessaire.
  - Le service Gaia (TAP, ARI et ESA) a répondu 500 ou « timeout » plusieurs fois pour le cône G < 17 de 2,5° : le catalogue a été fourni en CSV (`catalog.source`), copie de celui de la bibliothèque. Le message d'erreur du pipeline propose déjà ce repli.
- **Résultats sur l'année** :
  - 179 images mesurées, 13 exclues : 7 sans astrométrie (A1 : sept23 surtout, des nuages) et 6 écartées par `quality` (2 allongées parmi des rondes, 3 au fond trop haut, 1 au nombre d'étoiles trop faible) ;
  - 6 692 étoiles G < 14,5, dont 2 755 contaminées ; 179/179 images gardées par `differential` ; comparaisons H 943, O 720, S 1 131 ;
  - 28 candidates (17 connues VSX, 11 nouvelles), 52 à confirmer, 60 sans confirmation.
- **Variables VSX** : 23 des 527 du catalogue ressortent. Sur l'année, les binaires à éclipses courtes ressortent toutes (5 EW, 2 E, plus V0340 Per EA/SD et KELT KC03C05249 EA), ainsi que le δ Scuti Gaia DR3 219409301968195584 manqué sur sept06 seul (D27). Sur les 18 attendues (amplitude VSX au-dessus du seuil), 7 manquent :
  - 5 semi-régulières de 25 à 40 j, dont 2 au-dessus de l'enveloppe mais sans confirmation : 6 semaines et 10 nuits couvrent mal une période de 25 à 40 j ;
  - une ROT de 5,6 j d'amplitude 0,13 en V ;
  - NSVS 6707359, une EA dont aucune nuit ne tombe dans l'éclipse.
- **Plancher des étoiles brillantes** (dispersion robuste sur l'année, mesures non marquées, sans les variables VSX) : 4 à 7 mmag pour les meilleures. Médiane de G 9–10 : 9,2 mmag en H, 12,3 en O, 8,6 en S. Pour G 12–14,5, la dispersion vaut 0,9 à 1,05 × l'erreur prévue.
- **Terme de champ : `quadratic` par défaut** (avant : `auto`, c'est-à-dire aucun terme aux niveaux A et B). Comparaison sur l'année, toutes choses égales par ailleurs :

  | `field_term` | G 9–10 H / O / S (mmag) | G 11–12 H / O / S | candidates (connues / nouvelles) | VSX ressortent |
  |---|---|---|---|---|
  | aucun (`auto`) | 11,9 / 15,8 / 9,8 | 29,3 / 32,9 / 26,1 | 34 (16 / 18) | 21 |
  | `linear` | 10,3 / 13,1 / 9,5 | 28,2 / 32,1 / 25,0 | 29 (20 / 9) | 26 |
  | `quadratic` | 9,2 / 12,3 / 8,6 | 26,7 / 31,3 / 25,4 | 28 (17 / 11) | 23 |

  - Le gain est net : −20 à −25 % pour les étoiles brillantes. Les nouvelles candidates qui disparaissent sont surtout des étoiles brillantes (G 8,6–10,5), poussées par un gradient du champ qui change d'une nuit à l'autre (flats de nuits différentes).
  - Le linéaire retrouve 3 variables VSX de plus, des semi-régulières à la limite. Le quadratique a le plancher le plus bas, critère de l'issue. `auto` (quadratique au niveau C seulement) reste disponible.
- **Élongation : rejet relatif au groupe, par défaut** (réponse de l'utilisateur, remplace D19 sur ce point). « Si elles sont toutes allongées, ce n'est pas un problème ; une étoile allongée dans un champ d'étoiles rondes, on la rejette. »
  - Une image est écartée si son ellipticité dépasse `quality.ellipticity_max` (0,3) **et** la médiane de son groupe (nuit, filtre) + `quality.ellipticity_max_excess` (0,15).
  - Un groupe entièrement allongé est gardé et signalé (`elongated_group`, P6). C'est le cas de sept12 en O et S (ellipticité 0,47–0,72, dérive du suivi) : ses magnitudes ne sont pas plus dispersées que celles des autres nuits (rapport dispersion / erreur prévue 1,08, contre 0,92–1,20).
  - `reject_on` vaut désormais `[fwhm, stars, elongation]` par défaut, et `config.yaml` n'a plus besoin de le déclarer.
  - Sont écartées : sept23 / O (0,38) et oct07 / H (0,33), parmi des images rondes.
- **Test d'injection** (`varstar inject <workdir>`, SPEC §9) :
  - Étoiles artificielles : sinusoïdes de période 0,1–30 j et de phase tirées au hasard (graine fixe), même amplitude crête à crête dans tous les filtres.
  - Grille : tranches de G 9–10, …, 14–14,5 × amplitudes 0, 0,01, 0,02, 0,05, 0,1, 0,2, 0,5 mag, 20 étoiles par case, soit 840 étoiles. L'amplitude 0 donne les fausses alarmes.
  - Placement : loin des étoiles du catalogue, à au moins (rayon extérieur de l'anneau + plus grande ouverture) × FWHM ; présentes sur au moins 90 % des images.
  - Profil gaussien à la FWHM de chaque image, intégré sur les pixels, bruit de photons en électrons. Le flux est calé sur le point zéro de l'image (`mag_inst − G` des étoiles de BP−RP 1 ± 0,3) **dans l'ouverture qui mesure l'étoile** (D31). Calé dans l'ouverture principale, il décalait les étoiles faibles d'une nuit à l'autre : 7 fausses alarmes sur 118 au lieu de 4.
  - Copies dans `injection/frames/` (8,2 Go, gardées) ; `photometry`, `differential` et `detect` tournent inchangées. Les étoiles artificielles ne sont jamais comparaisons et ne font pas l'enveloppe ; le périodogramme est coupé.
  - Le statut étant décidé par étoile (tous filtres), un seul tableau. Retrouvée = candidate (pas « à confirmer »). 1 min 40 s.
  - Résultat, amplitude crête à crête retrouvée une fois sur deux / neuf fois sur dix :

    | G | 9–10 | 10–11 | 11–12 | 12–13 | 13–14 | 14–14,5 |
    |---|---|---|---|---|---|---|
    | 50 % | 0,05 | 0,1 | 0,1 | 0,2 | 0,5 | jamais |
    | 90 % | 0,1 | 0,1 | 0,5 | 0,5 | jamais | jamais |

  - Les amplitudes retrouvées suivent les amplitudes injectées (pente 0,99–1,00, résidu ≈ erreur). Les ratés viennent de l'échantillonnage en phase (10 nuits) et du seuil de l'enveloppe.
  - **Fausses alarmes : 4/118 (3,4 %), borne haute.** Ce sont 4 étoiles constantes brillantes (G 9–10) décalées de 1 à 2 % la nuit du 27/08, que les vraies étoiles n'ont pas. La cause tient au modèle d'injection : point zéro global par image, alors que le terme de champ varie selon la nuit, et profil gaussien. Elle est suivie dans https://github.com/splanquart/varstar-pipeline/issues/46.
- **Réglages réexaminés et gardés** :
  - `detection.n_sigma` 5 : les fausses alarmes du test d'injection viennent d'un défaut du modèle d'injection, pas du bruit ; rien ne justifie de le monter.
  - `photometry.read_noise_e` 1,5 e⁻ : les étoiles faibles sont dominées par le fond (≈ 18 e⁻ par pixel) ; passer à 2 e⁻ changerait la variance de 0,5 %.
  - Les clés propres au jeu de données (`same_optical_setup`, `whole_train_rotation_nights`) restent dans `config.yaml`.
- **Tests `real_data`** : `tests/e2e/test_real_data.py` relit les sorties d'une exécution complète sans rien recalculer (toutes les nuits, élongation, plancher, variables VSX, test d'injection). Ils visent `varstar_work/YEAR_2021`, ou le dossier `VARSTAR_FULL_WORKDIR`, et sont sautés si l'année n'y est pas complète.

**D33 — `varstar doctor` : ce qui bloque et ce qui avertit (issue #50, 15/12/2026).**
- **Siril** absent, ou antérieur à 1.4 : erreur. Les versions plus anciennes n'ont jamais été testées.
- **Serveurs Gaia et VSX** : une vraie petite requête par serveur (RR Lyr, présente dans les deux catalogues) et **une ligne par serveur**, qui dit s'il fonctionne ou pourquoi non. Un test de connexion ne suffit pas : le 15/12/2026, VizieR à Harvard répondait « 200 » alors que sa base de données était arrêtée.
- **Délais : 60 s par serveur Gaia, 15 s par serveur VSX.** L'ESA coupe les requêtes synchrones à 60 s, avec ou sans compte ([quotas](https://www.cosmos.esa.int/web/gaia-users/archive/collaborate#GaiaArchiveUserQuotas)) : attendre plus ne sert à rien. Heidelberg déclare 30 min par défaut : 60 s est notre choix pour lui. VSX passe par VizieR, non concerné. Un premier délai commun de 15 s donnait de fausses pannes : l'ESA a répondu entre 4 et 15 s le 15/12/2026, et une fois pas à temps. Pas d'état « trop lent » : un serveur muet est « en panne » (« pas de réponse en 60 s »).
- Aucun serveur Gaia : erreur (`run` échoue, sauf champ déjà en cache). Aucun serveur VSX : avertissement (`run` continue, D27).
- **Sans `-c`**, les défauts sont vérifiés, comme pour les autres commandes, et un `./config.yaml` ignoré est signalé ([#49](https://github.com/splanquart/varstar-pipeline/issues/49)).
- **Affichage** (choisi par l'utilisateur) : sections indentées, un emoji et une couleur par état, verdict et corrections dans un cadre à la fin (`rich`, déjà installé par typer). Un serveur en panne remplacé par un autre est montré, mais ne compte pas dans le verdict.
- **Installation incomplète** (demande de l'utilisateur, 17/12/2026) : une bibliothèque manquante doit être dite clairement, pas par une erreur Python. Le démarrage (`cli/launcher.py`) n'utilise que la bibliothèque standard et protège toutes les commandes. La liste vient de `pyproject.toml`, à jour après un `git pull`, contrairement aux métadonnées de la dernière installation. Un `.venv` absent n'est pas traité : sans lui la commande `varstar` n'existe pas et aucun code du projet ne peut répondre ; `tools/setup.sh` le crée, et le README explique `command not found`. Un script à lancer à part (`tools/doctor.py`) a été essayé puis retiré : personne ne l'aurait lancé.
- Rien n'est écrit ; la bibliothèque n'est pas créée. `tools/setup.sh` se termine par cette commande, et un problème signalé n'annule pas l'installation.

## Questions ouvertes (à confirmer par l'utilisateur ; défauts entre crochets)

Aucune pour l'instant.
