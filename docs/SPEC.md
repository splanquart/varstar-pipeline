# Spécification — varstar-pipeline

## 1. Objectif
Avec une seule commande, passer des images brutes d'une cible (plusieurs sessions, plusieurs filtres) à :
- des courbes de lumière différentielles de **toutes** les étoiles mesurables du champ ;
- une liste d'étoiles **candidates variables**, croisée avec le catalogue VSX (variables connues / nouvelles candidates) ;
- un rapport lisible (en français) qui expose aussi la qualité de calibration de chaque session.

L'utilisateur continue à traiter ses « belles images » dans PixInsight. Ce pipeline est une chaîne **scientifique** séparée.

## 2. Périmètre
**v1** : caméra monochrome (ASI294MM), acquisition N.I.N.A., FITS bruts, filtres quelconques (y compris bandes étroites Hα/OIII/SII), photométrie d'ouverture forcée, détection de variabilité, rapport.

**Hors v1** : caméras couleur, photométrie PSF, magnitudes standard (transformation vers V/B…), export AAVSO (les filtres étroits ne sont pas acceptés par l'AAVSO ; à prévoir quand des filtres photométriques seront utilisés), interface graphique.

## 3. Entrées
- Un dossier racine (ex. `NGC1499/YEAR_2021`) exploré récursivement.
- Seuls les `*.fits` / `*.fit` / `*.fts` sont considérés. Ignorés par défaut (configurable) : dossiers `output/`, `*.pxiproject/`, fichiers `.xisf`, `.tif`, `.jpg`. Le dossier `removed/` est lu par défaut (`inventory.include_removed`, D29).
- Classification **par en-têtes** :
  - `IMAGETYP` (LIGHT / DARK / FLAT / BIAS ; tolérer les variantes « Light Frame », « Dark Frame »…),
  - `EXPTIME` (ou `EXPOSURE`), `GAIN`, `OFFSET` (souvent absent → considéré constant, avertissement unique), `XBINNING`/`YBINNING`, `NAXIS1/2`, `CCD-TEMP`, `SET-TEMP`, `FILTER`, `DATE-OBS` (UTC), `OBJECT`, `RA`/`DEC`, `FOCALLEN`, `XPIXSZ`, `EGAIN`, `SITELAT`/`SITELONG`/`SITEELEV`, `AIRMASS`, `INSTRUME`, `TELESCOP`.
- Un fichier dont l'en-tête est incohérent avec son dossier (ex. dark de 180 s rangé dans `300s/`) est classé selon son en-tête, avec un avertissement.

## 4. Pipeline

### 4.1 Inventaire (`varstar inventory`)
- Lire uniquement les en-têtes (rapide, sans charger les pixels).
- **Session** = nuit d'observation : date de `DATE-OBS` décalée de −12 h (une nuit du 6 au 7 = session du 6). Les sous-dossiers `SESSION_xxx` éventuels servent seulement de libellés.
- **Clé de configuration capteur** : (instrument, gain, offset, binning, dimensions). Tout appariement exige une clé identique.
- Appariement :
  - light ↔ dark : même clé capteur, même `EXPTIME` (tolérance 0,01 s), |ΔT| ≤ `temp_tolerance` (défaut 1,5 °C sur la moyenne du groupe) ;
  - flat ↔ light : même filtre ; priorité aux flats de la même session ; sinon flats de la session la plus proche dans le temps (≤ `max_flat_age_days`) **si** `same_optical_setup` est confirmé dans la config (voir DECISIONS) ;
  - flat ↔ dark de flat : même clé capteur, même `EXPTIME` (tolérance 0,05 s) ; sinon le plus proche (niveau B).
- Attribution d'un **niveau de calibration** par (session, filtre) :

| Niveau | Darks des lights | Flats | Dark de flat |
|---|---|---|---|
| A | même pose, gain, binning, ΔT ok | même session | même pose |
| B | pose différente → dark mis à l'échelle à partir de darks courts | session voisine, même montage déclaré | pose la plus proche |
| C | aucun → seulement masque de pixels chauds | aucun → courbes valables **intra-session uniquement** | — |

- Sorties : `inventory.md` (tableau lisible), `inventory.json` (machine), liste des anomalies.
- `varstar darks-todo` : liste des combinaisons (pose, gain, binning, température) pour lesquelles il manque des darks, pour pouvoir les refaire après coup.

### 4.2 Masters (via Siril)
- Bibliothèque de masters en cache, indexée par leurs paramètres (réutilisable entre cibles et années) : `library/darks/`, `library/flats/`.
- Combinaison par **moyenne avec rejet**, algorithme choisi selon le nombre d'images N :
  - N < 8 : rejet par percentile (ou médiane) ;
  - 8 ≤ N < 15 : sigma clipping 3/3 ;
  - 15 ≤ N ≤ 25 : winsorized sigma clipping 3/3 ;
  - N > 25 : linear fit clipping (ou GESD).
- Masters darks : aucune normalisation.
- Masters flats : chaque flat − master dark de flat, puis normalisation **multiplicative**, puis combinaison avec rejet. Vérifier que le niveau médian des flats est entre 15 % et 85 % de la dynamique, sinon avertissement.
- Masters en FITS float32, avec en-têtes de provenance (liste des fichiers sources, algorithme, N, date).
- Siril est piloté par des scripts `.ssf` générés, exécutés par `siril-cli -s script.ssf -d <workdir>`. Travailler sur des liens symboliques aux noms sans espaces. Capturer stdout/stderr dans les logs ; échec Siril = erreur claire avec la commande fautive.
- **Validation croisée (facultative)** : si des masters PixInsight existent (`output/master/*.xisf`), comparer statistiquement nos masters aux leurs (médiane, écart-type de la différence) et l'indiquer dans le rapport.

### 4.3 Calibration des lights (via Siril)
- light_cal = (light − master_dark) / master_flat_normalisé, en float32.
- Pas d'optimisation de dark (`-opt`) en niveau A ; activée uniquement en niveau B pour les darks.
- **Pas de correction cosmétique** dans Siril : on construit un **masque de pixels défectueux** (BPM) depuis le master dark (pixels chauds > k·σ, pixels froids) et depuis le master flat (pixels morts), stocké à part.
- Masque des **coins d'amp glow** (zones où le master dark dépasse un seuil de gradient) : les étoiles dans ces zones sont marquées.

### 4.4 Astrométrie
- Une WCS par image calibrée, **sans rééchantillonner l'image** (la WCS est seulement ajoutée à l'en-tête ou stockée à côté).
- Moteur : solveur interne (étoiles détectées ↔ Gaia DR3, ajustement TAN + SIP), voir DECISIONS D17 ; Siril ou ASTAP pourront être branchés plus tard comme adaptateurs. Indices fournis : `RA`, `DEC`, `FOCALLEN`, `XPIXSZ` (N.I.N.A. écrit déjà `XPIXSZ` multiplié par le binning : ne pas le remultiplier).
- Échelle attendue pour le matériel de référence : ≈ 3,49″/px, champ ≈ 4,0° × 2,7°.
- Avant l'ajustement, les positions Gaia (époque 2016,0) sont ramenées à la date moyenne des images de chaque groupe grâce aux mouvements propres (époque arrondie à 0,01 an ; DECISIONS D17).
- Image non résolue → exclue, et listée dans le rapport (contrôle A1, avec la raison).
- Déduire de l'angle de rotation de la WCS un **segment** (orientation 0° / 180° = avant / après retournement au méridien). Un changement d'orientation coupe la session en segments indépendants pour la photométrie. Les segments sont calculés par nuit, tous filtres confondus (`astrometry.segment_angle_deg`).
- Contrôles A1–A5 (QA_CHECKS §4) : images non résolues, focale réelle, cadrage, retournements, rotation de la caméra entre nuits (flats partagés).

### 4.5 Qualité des images
Pour chaque image calibrée (étape `quality`, après l'astrométrie) : nombre d'étoiles détectées, FWHM médiane et ellipticité (profil gaussien elliptique ajusté sur les étoiles isolées et non saturées les plus brillantes, sans rééchantillonner l'image), fond de ciel, bruit, fraction de pixels saturés. La FWHM est donnée en pixels et en secondes d'arc (échelle de la WCS) ; c'est elle qui fixe les ouvertures (§4.7).
- Référence : le **groupe** (nuit, filtre) — FWHM médiane, nombre d'étoiles de la meilleure image, fond médian.
- Rejet automatique (configurable, `quality.reject_on`, défaut `[fwhm, stars, elongation]`) si FWHM > `fwhm_max_factor` × médiane du groupe, si le nombre d'étoiles tombe sous `min_star_fraction` × celui de la meilleure image (nuages, buée), ou si les étoiles sont allongées **parmi des images rondes** : ellipticité > `ellipticity_max` (0,3) **et** > médiane du groupe + `ellipticity_max_excess` (0,15) (coup de vent, raté de guidage). Un groupe dont toutes les images sont allongées (dérive du suivi sur la nuit, sept12 en 2021) est gardé et signalé (`elongated_group`, DECISIONS D32). Une image sans étoile mesurable ou illisible est toujours écartée.
- Contrôle P6 (QA_CHECKS) : fond anormal (`background_max_factor` × la médiane : Lune, aube), fraction saturée (`saturated_frac_max`), groupe entièrement allongé. Ces critères sont **signalés** ; le fond et la saturation n'écartent l'image que s'ils sont ajoutés à `quality.reject_on`.
- **Traînées de satellites et d'avions** (DECISIONS D24, `quality.trails`) : cherchées sur chaque image retenue. La référence est la médiane de ses `trail_neighbours` voisines retenues, les plus proches dans le temps, du même groupe et du même segment. Ces voisines sont recalées d'un nombre entier de pixels par la WCS, seulement pour le masque. Dans le résidu, une transformée de Hough trouve les droites, puis chacune est vérifiée le long de son axe. Chaque traînée est notée comme un segment (extrémités, demi-largeur) dans `quality/<groupe>.json`. L'image n'est **jamais écartée** : P6 compte les images traversées, et la photométrie marque les mesures touchées (§4.7).
- Une image sans WCS (A1) est mesurée mais reste « sans astrométrie » : elle n'est pas comptée parmi les rejets.
- Le rejet sur chute du point zéro (`zp_drop_max_mag`) a besoin de la photométrie : il se fait à l'étape `differential`.
- Les images écartées sont listées avec la raison (`qa/qa.md`) ; détail par image dans `quality/<groupe>.json`. Les mesures sont en cache par groupe ; les décisions sont reprises à chaque exécution (elles ne coûtent rien).

### 4.6 Catalogue de référence des étoiles
Étape `catalog` (DECISIONS D20).
- Requête **Gaia DR3** par TAP : le même port `StarCatalog` que l'astrométrie, avec le même cache `<library>/catalogs`, ou un CSV local (`catalog.source`). Elle porte sur l'**union** des images retenues par l'étape `quality` (images avec WCS et statut `ok`). Le cône contient tous les coins des images et descend jusqu'à G < `mag_limit_g` + `contamination_delta_mag`, pour avoir les voisines.
- Étoiles mesurées : G < `catalog.mag_limit_g` (défaut **14,5**, soit un SNR d'environ 5 par image de 300 s en H/S, Q6), couvertes par au moins une image retenue.
- Chaque étoile garde son identifiant Gaia, RA/Dec, G, BP−RP, ses mouvements propres et le nombre d'images qui la couvrent. RA/Dec sont ramenées de l'époque 2016,0 à la date moyenne des images retenues grâce au mouvement propre.
- Signalement des **voisines** : une étoile est marquée « contaminée » si une autre étoile Gaia plus brillante que G + Δmag se trouve dans l'anneau de ciel ou à moins de 2 rayons d'ouverture. Les rayons viennent de la FWHM médiane mesurée par `quality` ; la zone (`aperture` ou `annulus`) est notée. Toutes les voisines sont listées pour que la photométrie puisse refaire ce calcul avec la FWHM de chaque image.
- Sorties : `catalog/stars.csv`, `catalog/neighbors.csv`, `catalog/catalog.json`, provenance. L'étape est sautée si ses entrées n'ont pas changé.

### 4.7 Photométrie d'ouverture forcée
Étape `photometry` (DECISIONS D21), image par image, sur les images calibrées non alignées. Aucun pixel n'est modifié.
- **Images mesurées** : celles que l'étape `quality` retient (statut `ok`, avec WCS et FWHM). Une image écartée par `quality` ou non résolue (A1) n'est pas mesurée ; elle est listée avec sa raison dans `photometry/photometry.json`, comme une image illisible.
- **Positions** : RA/Dec du catalogue (`catalog/stars.csv`, à l'époque des images) → pixels par la WCS de chaque image. Seules les étoiles dont le centre tombe sur l'image sont mesurées. Recentrage fin (centroïde) seulement pour les étoiles à SNR ≥ `min_snr`, déplacement ≤ `recenter_max_px` (0 : aucun recentrage) ; sinon la position de la WCS est gardée. Le centroïde d'une étoile faible suivrait le bruit et gonflerait son flux. Le décalage (`dx`, `dy`) est noté.
- **Ouvertures** : rayon `k_aperture` × FWHM de l'image (défaut 1,5), plus `extra_apertures` (1,0 et 2,0) pour choisir après coup le meilleur rayon par plage de magnitude. Chaque pixel compte pour l'**aire exacte** de son intersection avec le cercle : le flux ne saute pas quand l'étoile se déplace d'une fraction de pixel d'une image à l'autre (ouvertures de 2,3 px en 2021).
- **Ciel** : pixels dont le centre est dans l'anneau `annulus_in`–`annulus_out` × FWHM (défaut 4–7), pixels défectueux exclus, médiane après écrêtage itératif à 3 σ. Important : le fond Hα de NGC 1499 est structuré, l'anneau doit rester local. Moins de 20 pixels de ciel : pas de mesure, marqueur `edge`.
- **Erreur** : équation CCD en électrons, avec le gain effectif **détecté** (EGAIN / facteur d'échelle 14→16 bits, jamais codé en dur ; sans gain, le groupe est en erreur). Terme par pixel = le plus grand entre le modèle (fond × gain + `read_noise_e`²) et la dispersion mesurée dans l'anneau (fond structuré) ; les deux sont conservés (`sky_noise_model_adu`, `sky_sigma_adu`). σ² = F·g + n_pix (1 + n_pix / n_ciel) σ²_pixel.
- **Marqueurs** par mesure (la mesure est gardée, jamais « réparée ») : `saturated` (pic de l'image **brute** dans l'ouverture ≥ `saturation_frac` × la saturation du capteur), `edge` (une ouverture sort de l'image : le flux de cette ouverture est vide), `bad_pixel` (bits de `masks.bad_pixel_flags` du BPM dans l'ouverture), `amp_glow` (ouverture dans le masque d'amp glow), `contaminated` (voisines de `catalog/neighbors.csv`, rayons recalculés avec la FWHM de **chaque image** ; zone `aperture` ou `annulus` dans `contamination_zone`), `low_snr` (SNR < `low_snr`, défaut 5), `trail` (une traînée de l'étape `quality` passe à moins de sa demi-largeur + `quality.trail_margin_fwhm` × FWHM de l'ouverture ou de l'anneau ; zone dans `trail_zone`, DECISIONS D24). `flagged` = au moins un marqueur. L'exclusion d'une mesure marquée se décide à l'étape `differential` (comparaisons non contaminées, cibles gardées).
- **Sortie** : `photometry/raw_measurements.parquet`, une ligne par (image, étoile) : groupe, nuit, filtre, niveau, segment, image brute et calibrée, `DATE-OBS`, pose, `jd_utc`, masse d'air, FWHM, gain, identifiant Gaia, G, BP−RP, `bjd_tdb`, position, flux, erreur, SNR, magnitude instrumentale, flux des autres ouvertures, ciel, pic brut, marqueurs. Résumé dans `photometry/photometry.json`. Cache par groupe (`photometry/groups/<groupe>.parquet`) : un groupe dont les images, les WCS, les FWHM, le catalogue et les réglages sont inchangés n'est pas remesuré ; la table finale réunit tous les groupes déjà mesurés.
- **Temps** (DECISIONS D22) : milieu de pose = `DATE-OBS` (début de pose chez N.I.N.A.) + `EXPTIME`/2.
  - Colonne `jd_utc` : JD UTC du milieu de pose.
  - Colonne `bjd_tdb` : BJD_TDB **de chaque étoile**, avec ses coordonnées à l'époque des images. Le délai de propagation varie de 37 s d'un coin à l'autre du champ de 4°.
  - Le site vient de `SITELAT`/`SITELONG`/`SITEELEV`. À défaut, il vient de la section `site` de la configuration. Sinon, le calcul se fait au géocentre (erreur ≤ 21 ms). Chaque repli est annoncé : contrôle H11 et avertissement de l'étape. L'origine du site est notée par groupe (`time` dans `photometry.json`).
  - Éphéméride `builtin` d'astropy, hors ligne. Les deux colonnes sont en float64 : résolution d'environ 40 µs.

### 4.8 Photométrie différentielle (par filtre)
Étape `differential` (DECISIONS D23, D31), sur `photometry/raw_measurements.parquet` (tous les groupes déjà mesurés).
- Traitement **séparé par filtre**, toutes les nuits du filtre ensemble. L'étape est refaite en entier si les mesures ou ses réglages changent (moins d'une seconde pour une nuit), sans cache par groupe.
- **Étoiles de comparaison** : mesures non marquées (aucun marqueur de `photometry`, contamination comprise) avec SNR ≥ `photometry.min_snr` ; une étoile entre dans l'ensemble d'un segment si elle a de telles mesures dans au moins `differential.min_frame_fraction` (80 %) des images du segment. Les variables connues VSX en sont exclues (`catalog/vsx.csv`, DECISIONS D27) ; sans la liste VSX (service muet, `catalog.vsx_source: none`), le résumé et la ligne de commande le disent.
- **Modèle à deux niveaux** :
  1. dans un segment : magnitude instrumentale = niveau de l'étoile dans le segment + point zéro de l'image (+ terme de champ) ;
  2. entre segments : niveau de l'étoile dans le segment = magnitude moyenne de l'étoile + **point zéro du segment** (+ terme de champ).
  Les résidus de flat propres à chaque segment (retournement, autre nuit) restent dans le niveau des comparaisons au lieu de bruiter les points zéro ; une cible garde ses variations d'une nuit à l'autre.
- **Ajustement** : moyennes pondérées (1/σ², plancher de 3 mmag ajouté en quadrature), écrêtage itératif à 3 σ des résidus normalisés autour de leur médiane ; puis on retire de l'ensemble les étoiles dont dispersion robuste / erreur prévue dépasse médiane + 3 σ (MAD) des comparaisons, et on recommence, au plus `ensemble_iterations` fois (arrêt dès que l'ensemble ne change plus).
- **Terme de champ** (`differential.field_term`) : polynôme en (x, y) normalisés, linéaire (u, v) ou quadratique (+ u², uv, v²), ajusté sur les résidus des comparaisons, par image et par segment. Défaut `quadratic` (D32 : −20 à −25 % de dispersion pour G 9–10 sur l'année 2021, les flats de nuits différentes laissant un gradient qui change d'une nuit à l'autre) ; `auto` : quadratique pour les groupes de niveau C (sans flat) seulement. Abaissé (avec une note) s'il y a moins de 10 comparaisons par coefficient.
- **Rejet des images** : point zéro plus de `quality.zp_drop_max_mag` au-dessus de la meilleure image du groupe (nuit, filtre, pose : nuages), ou moins de `differential.min_comparisons` comparaisons. L'ensemble est refait sans elles ; elles sont listées (contrôle D1, `photometry/differential.json`) et absentes des courbes de lumière.
- **Ouverture** (`differential.best_aperture`, DECISIONS D31) : un ensemble complet par ouverture (`k_aperture` et `extra_apertures`), les images rejetées étant celles de l'ouverture principale. Par filtre et par tranche de G (`differential.aperture_bins_g`), chaque étoile prend l'ouverture dont les courbes dispersent le moins : médiane, sur toutes les étoiles de la tranche (mesures non marquées, hors variables connues), de la dispersion robuste des magnitudes différentielles. Une tranche de moins de 10 étoiles, ou un gain de moins de 2 %, garde l'ouverture principale. L'étoile est alors corrigée par les points zéro de son ouverture.
- **Échelle** : instrumentale, pas de calage sur Gaia G (les bandes H et S dépendent de la couleur de l'étoile) ; la constante est choisie pour que le point zéro médian des images du filtre vaille 0.
- **Sortie** : `photometry/lightcurves.parquet`, une ligne par mesure des images gardées (cibles marquées comprises) : groupe, session, filtre, **niveau**, segment, images, temps (`jd_utc`, `bjd_tdb`), identifiant Gaia, G, BP−RP, position, `aperture` (rayon retenu, × FWHM), SNR, `mag_inst`/`mag_inst_err` (de cette ouverture), magnitude différentielle `mag` et son erreur `mag_err` = √(σ_inst² + σ_zp²), `zp`, `zp_err`, `zp_segment`, `comparison` (mesure d'une comparaison retenue dans l'ajustement de son image), marqueurs. Résumé `photometry/differential.json` : réglages, ensemble et itérations, étoiles retirées, points zéro par image et par segment (avec les coefficients du terme de champ), images rejetées, dispersion des comparaisons par tranche de G, choix de l'ouverture par tranche (`apertures`).

### 4.9 Détection de variabilité
Étape `detect` (DECISIONS D25), sur `photometry/lightcurves.parquet`. Mesures valides : magnitude et erreur finies, sans marqueur `saturated`, `edge`, `bad_pixel`, `amp_glow` ni `trail` (`low_snr` et `contaminated` gardées : une éclipse peut faire passer l'étoile sous le seuil de SNR).

Pour chaque étoile et chaque filtre (minimum `min_points` mesures valides) :
- magnitude médiane, dispersion robuste (1,4826 × MAD), erreur médiane attendue ;
- χ² réduit par rapport à une constante (moyenne pondérée) ;
- indice **Stetson J**, un par étoile, tous filtres ensemble : chaque mesure normalisée par rapport à la moyenne de son filtre ; paires chronologiques de mesures à moins de `stetson_pair_max_dt_min`, chaque mesure dans au plus une paire (l'utilisateur alterne les filtres H/S ou O/S toutes les ~5 min, donc paires inter-filtres) ; J est la moyenne sur les paires seulement (une mesure seule n'est pas comptée : avec δ² − 1, comme chez Stetson 1996, un seul mauvais point suffisait à donner un J élevé, #39) ;
- rapport de von Neumann (1/η) — sensible aux variations lentes ;
- amplitude intra-nuit (plus grand écart entre les centiles 95 et 5 d'une nuit) et amplitude entre nuits (plus grande médiane de nuit − plus petite), nuits d'au moins 5 mesures.

Critère de candidature (configurable) :
- dispersion robuste **ou** plage entre les centiles 5 et 95 au-dessus de son enveloppe « indice vs magnitude » : médiane glissante sur les 50 étoiles voisines en magnitude et sa dispersion (1,4826 × MAD), en échelle linéaire, les valeurs de la fenêtre étant ramenées à la magnitude de l'étoile par les erreurs attendues ; une étoile est candidate si elle dépasse de `n_sigma_envelope` (défaut 5). La plage voit les éclipses courtes, que la dispersion robuste ignore (#39) ;
- **et** variabilité confirmée par au moins un critère indépendant : un autre filtre à 3 σ au moins au-dessus de son enveloppe (dispersion ou plage), deux nuits au moins à 3 σ au-dessus des enveloppes de la nuit, ou Stetson J ≥ 1. Une étoile entrée **par la plage seule** n'est confirmée que par Stetson J ou plusieurs nuits : un mauvais point isolé élargit la plage d'un filtre, et l'autre filtre atteint 3 σ par hasard.
- Sont rétrogradées « à confirmer » (`to_confirm`) : les variations visibles **uniquement entre sessions de niveau C** (aucune nuit ne varie, et hors niveau C il reste moins de deux nuits ou leurs médianes s'accordent à 3 σ près) et les étoiles contaminées par une voisine dans l'ouverture pour plus de la moitié de leurs mesures.
- Sorties : `results/variability.parquet` (toutes les étoiles × filtres, indices, enveloppe, statut), `results/candidates.csv` (candidates et étoiles à confirmer, une ligne par filtre, RA/Dec, raison en français), `results/detect.json` (réglages, enveloppes échantillonnées, compteurs).

**Périodes** (DECISIONS D27), pour chaque candidate et chaque étoile à confirmer (`detection.lomb_scargle`) : périodogramme de Lomb–Scargle généralisé, un par étoile, tous filtres ensemble (chaque filtre ramené à sa médiane) ; périodes de 30 min à la durée couverte ; période retenue si sa probabilité de fausse alarme (Baluev) est sous `detection.ls_fap_max` (1 %). Avertissements : moins de deux cycles couverts ; avec deux nuits ou plus, période proche de 1/k jour (k ≤ 4) et alias journaliers (fréquence ± 1 ou 2 cycles par jour) presque aussi forts que le pic (≥ 80 %). Figure `results/folded/<source_id>.png` : courbe en fonction du temps, et, si la période est retenue, courbe repliée sur deux cycles et périodogramme.

Croisement **VSX** (DECISIONS D27) : la liste des variables connues du champ est lue à la fin de l'étape `catalog` (pour que `differential` les écarte des comparaisons) : VizieR `B/vsx/vsx`, serveurs `catalog.vsx_urls` essayés dans l'ordre, cache dans `<library>/catalogs`, ou fichier CSV (`catalog.vsx_source`). Une entrée nommée « Gaia DR3 n » est reconnue par son identifiant Gaia seulement, les autres par position à moins de `detection.vsx_match_radius_arcsec` (7″). Sortie `catalog/vsx.csv` (toutes les entrées du cône, avec leur étoile) et `catalog/vsx.json` (statut, compteurs). Chaque candidate est **connue** (nom, type, période, amplitude VSX), **nouvelle**, ou « VSX non consulté » quand la liste n'a pas pu être lue (jamais « nouvelle » alors).

**Contrôle de cohérence** (`results/known_variables.csv`) : chaque variable VSX mesurée, son statut et, si elle ne ressort pas, la raison probable. Elle « devrait ressortir » si son amplitude VSX atteint le seuil de détection de la plage 5–95 % à sa magnitude (dans son meilleur filtre) et si sa période VSX tient dans la durée couverte ; sans période VSX (irrégulière, sans type), elle est « attendue : inconnu » (colonne `expected` vide), sauf si son amplitude est déjà sous le seuil. Raisons : amplitude sous le seuil, période trop longue, trop peu de mesures valides, mesures marquées, au-dessus de l'enveloppe sans confirmation, ou « à examiner ».

### 4.10 Sorties
```
<workdir>/
  inventory.md / inventory.json
  library/            masters (cache partagé, peut être hors workdir)
  calibrated/<session>/<filtre>/*.fits   (float32, non modifiés après calibration)
  astrometry/<groupe>.json               (WCS de chaque image, segments ; astrometry.md)
  quality/<groupe>.json                  (FWHM, ellipticité, fond, étoiles, statut et raisons par image)
  catalog/stars.csv, neighbors.csv       (étoiles Gaia à mesurer à l'époque des images, voisines ; catalog.json)
  masks/              BPM, amp glow
  photometry/raw_measurements.parquet   (une ligne par image et par étoile ; photometry.json, groups/ : cache par groupe)
  photometry/lightcurves.parquet         (toutes les étoiles, différentiel ; differential.json : ensemble, points zéro)
  results/variability.parquet           (indices de toutes les étoiles × filtres ; detect.json : enveloppes, compteurs)
  catalog/vsx.csv, vsx.json              (variables connues VSX du champ, avec leur étoile du catalogue)
  results/candidates.csv                (candidates et à confirmer : identification VSX, période)
  results/known_variables.csv           (variables VSX mesurées : ressortent ou non, raison probable)
  results/folded/<source_id>.png        (courbe de chaque candidate, brute + repliée si la période est retenue)
  results/plots/      rms_mag_<filtre>.png, quality_<nuit>.png, cutouts/<source_id>.png (vignettes)
  report.html         rapport auto-contenu en français (figures intégrées ; `varstar report <workdir>` le régénère)
  injection/          test d'injection (`varstar inject`) : frames/ (copies), injection.json, stars.csv, et les sorties
                      des étapes photometry à detect sur les copies
  provenance.json
  logs/
```
Le rapport contient : résumé, inventaire et niveau par session, images rejetées et pourquoi, qualité (FWHM, fond, point zéro au fil du temps), diagrammes RMS-magnitude, tableau des candidates (Gaia ID, RA/Dec, mag médiane, amplitude, indices, période, statut VSX), vignettes et courbes de lumière, et la sensibilité (test d'injection) quand `varstar inject` a tourné. Une section dont les données manquent le dit et nomme l'étape à relancer (DECISIONS D28).

## 5. Configuration
Voir `config.example.yaml`. Toute valeur a un défaut raisonnable ; la config effective est copiée dans le dossier de travail.

## 6. CLI
- `varstar doctor [-c config] [--offline]` — vérifie l'installation (Python, configuration, Siril, bibliothèque, serveurs Gaia et VSX), sans rien écrire. `python3 tools/doctor.py` fait de même quand rien n'est installé (`.venv` ou bibliothèques absents).
- `varstar inventory <dossier>` — inventaire seul.
- `varstar run <dossier> [-c config] [--workdir chemin] [--from étape] [--sessions s1,s2] [--filters H,S]`.
- `varstar darks-todo <dossier>`.
- `varstar report <workdir>` — régénère le rapport à partir des sorties déjà écrites, sans rien recalculer.
- `varstar inject <workdir> [--force]` — test d'injection (§9) sur les sorties d'un `run` complet.
Étapes nommées : `inventory`, `masters`, `calibrate`, `astrometry`, `quality`, `catalog`, `photometry`, `differential`, `detect`, `report`.

## 7. Robustesse
- Idempotence : chaque étape écrit un manifeste (entrées + hash de config) ; si rien n'a changé, elle est sautée.
- Une image ou une session en erreur n'arrête pas le pipeline : elle est exclue et signalée.
- Journalisation : un log par étape + résumé en fin d'exécution.

## 8. Performance
- Image 4144 × 2822 en float32 ≈ 47 Mo. Traiter image par image, en parallèle (`multiprocessing`, nombre de processus configurable), sans charger toute la série en mémoire.
- Le jeu de référence (~15 Go de bruts, 170 lights) doit tourner en une nuit sur un MacBook Pro ; viser bien moins.

## 9. Validation
- **Tests unitaires** sur FITS synthétiques : appariement darks/flats et niveaux A/B/C, conversion d'unités (facteur ×4), photométrie d'étoiles gaussiennes de flux connu, point zéro d'ensemble, indices de variabilité sur séries simulées (constante, sinusoïde, éclipse).
- **Test d'injection** sur données réelles (`varstar inject <workdir>`, DECISIONS D32), après un `run` complet :
  - étoiles variables artificielles (sinusoïdes de période 0,1 à 30 j tirée au hasard, même amplitude dans tous les filtres ; grille `injection.g_bins` × `injection.amplitudes`, `stars_per_cell` étoiles par case, amplitude 0 = étoiles constantes pour les fausses alarmes ; graine `injection.seed`) ;
  - placées loin des étoiles du catalogue ((`annulus_out` + plus grande ouverture) × FWHM, centile 90) et sur au moins 90 % des images retenues ; profil gaussien à la FWHM de chaque image, intégré sur les pixels, bruit de photons ; flux calé sur le point zéro de l'image (`mag_inst − G` des étoiles de même couleur) ;
  - ajoutées à des **copies** des images calibrées (`injection/frames/<groupe>/`, jamais les bruts ni `calibrated/`) ; `photometry`, `differential` (étoiles artificielles jamais comparaisons) et `detect` (étoiles artificielles hors de l'enveloppe, sans périodogramme) tournent inchangées dans `injection/` ;
  - une étoile est retrouvée si elle sort **candidate** (statut décidé par étoile, tous filtres) ; taux par tranche de G et amplitude, plus petite amplitude retrouvée une fois sur deux et neuf fois sur dix, fausses alarmes : `injection/injection.json`, `injection/stars.csv`, section « Sensibilité » du rapport.
- **Contrôles réels** : plancher de dispersion des étoiles brillantes (quelques millimagnitudes attendus pour les meilleures) ; variables VSX connues du champ retrouvées.

## 9 bis. Contrôles qualité précoces
Voir `docs/QA_CHECKS.md` : contrôles sur les en-têtes, sur les bruts puis après calibration, chacun avec un conseil pour la prochaine séance ; section « Contrôles qualité » en tête des rapports ; commande `varstar check` et étape `check` du pipeline (entre `inventory` et `masters`), résultats dans `qa/qa.json` et `qa/qa.md`. Darks : même nuit uniquement (DECISIONS D16).

## 10. Jalons
1. **M1 — Inventaire** : lecture des en-têtes, sessions, appariements, niveaux A/B/C, `inventory.md`, `darks-todo`.
2. **M2 — Masters + calibration via Siril** : bibliothèque, scripts `.ssf`, BPM, masque d'amp glow, comparaison avec les masters PixInsight.
3. **M3 — Astrométrie** : WCS par image, segments, rejet des échecs.
4. **M4 — Catalogue + photométrie forcée** : Gaia, ouvertures, marqueurs, BJD.
5. **M5 — Différentiel + détection** : ensemble, points zéro, indices, candidates, VSX, Lomb–Scargle.
6. **M6 — Rapport** HTML + graphiques.
7. **M7 — Jeu complet** NGC 1499 2021, test d'injection, réglages par défaut finaux.
