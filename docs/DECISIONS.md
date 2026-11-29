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
- **Référence = le groupe** (nuit, filtre) plutôt que la nuit tous filtres confondus : la mise au point et le nombre d'étoiles changent d'un filtre à l'autre. Elle est prise sur toutes les images mesurées, y compris celles sans WCS : la pire image ne doit pas abaisser la barre des autres.
- **Rejet** seulement sur la FWHM et le nombre d'étoiles (`quality.reject_on: [fwhm, stars]`), les deux critères de la configuration d'origine. Fond anormal, fraction saturée et étoiles allongées (P6) sont **signalés**, avec la marche à suivre pour les rendre bloquants. Raison : pas de rejet silencieux sur des critères dont les seuils ne sont pas encore éprouvés ; un fond élevé ou des étoiles un peu allongées n'empêchent pas une photométrie différentielle correcte.
- Une image sans WCS reste « sans astrométrie » (A1) et n'est pas comptée parmi les rejets ; une image illisible ou sans étoile mesurable est toujours écartée.
- **Cache** : les mesures sont gardées par groupe (empreinte : calibration, réglages de mesure, version) ; les décisions sont reprises à chaque exécution. Changer un seuil ne relit donc aucun pixel.

Résultat sur sept06 : 29/29 images retenues, FWHM médiane 1,54 px (5,4″, étoiles sous-échantillonnées à 3,49″/px), ellipticité 0,08–0,24, ≈ 9 000 étoiles par image. Sur toute l'année 2021 (170 images, 39 s) :
- 1 image écartée : sept24 / S à 23 h 25 TU, 3 058 étoiles contre 6 544 pour la meilleure, avec un fond tombé à 330 ADU contre 1 600 à 1 900 pour ses voisines (passage nuageux ou buée ?) ;
- étoiles allongées sur **toutes** les images de sept12 (O et S, ellipticité 0,47–0,72, grand axe selon x) : dérive du suivi, vérifiée à l'œil ; signalées, gardées ;
- fond 1,7 × la médiane sur la première H d'oct07, prise une heure avant les autres (cible plus basse ?) ; une image d'oct07 / H et une de sept23 / O un peu allongées (ellipticité 0,33 et 0,38).

Réponse de l'utilisateur (29/11/2026) : les images allongées sont **écartées** pour 2021. `config.yaml` déclare `quality.reject_on: [fwhm, stars, elongation]` → 161/170 images retenues, 9 écartées : les 6 de sept12 (O et S n'ont plus aucune image ; P6 en erreur), une de sept23 / O et une d'oct07 / H (ellipticité 0,38 et 0,33), et celle de sept24 / S (étoiles). Le défaut du pipeline reste `[fwhm, stars]`.

## Questions ouvertes (à confirmer par l'utilisateur ; défauts entre crochets)

**Q3 — Flats de aout31 pris le 29/08.** Montage inchangé jusqu'au 01/09 ?
[Défaut : oui (les dates de flats d'un même dossier SESSION sont acceptées) ; avertissement dans le rapport.]

**Q4 — Lights du dossier `removed/`.**
[Défaut : ignorés. Option `include_removed` pour les réintégrer : un rejet esthétique, par exemple pour un satellite, n'est pas forcément un rejet photométrique.]

**Q6 — Magnitude limite du catalogue Gaia.**
[Défaut : G < 15, à ajuster au jalon M4 selon la profondeur réelle en 300 s avec un filtre étroit.]
