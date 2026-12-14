# Configuration

Toutes les clés de configuration, section par section. Pour une première prise en main, lire d'abord le
[README](../README.md). Les commandes sont décrites dans [CLI.md](CLI.md).

## Comment fonctionne la configuration

- Chaque clé a une **valeur par défaut** raisonnable. Elles sont regroupées, commentées, dans
  [`config.example.yaml`](../config.example.yaml), qui est identique aux défauts intégrés au programme
  (`src/varstar/defaults.yaml`).
- Votre fichier (`config.yaml`) ne contient **que ce qui diffère des défauts**. Une clé absente prend
  sa valeur par défaut. Exemple réel, la configuration du jeu NGC 1499 2021 ([`config.yaml`](../config.yaml)) :

  ```yaml
  matching:
    same_optical_setup:
      - [2021-09-02, 2021-09-07]   # aucune modification optique entre sept02 et sept06
  astrometry:
    whole_train_rotation_nights:
      2021-09-02: true             # la rotation de 4,4° est celle de tout le train optique
  ```

- Le fichier n'est lu que s'il est passé avec **`-c config.yaml`**, à chaque commande
  ([issue #49](https://github.com/splanquart/varstar-pipeline/issues/49)).
- Le fichier est vérifié au démarrage. Une section inconnue, une valeur du mauvais type ou hors bornes
  arrête la commande avec un message en français qui nomme la clé. Exemple :
  `Configuration invalide : photometry.k_aperture = 'abc' (nombre attendu)`.
- La configuration effective (défauts + votre fichier) est recopiée dans `<workdir>/config.used.yaml`
  et dans `provenance.json`. Modifier une clé invalide le cache des étapes qui l'utilisent : à la
  relance, seules ces étapes sont refaites.

Les clés qu'on règle en pratique sont peu nombreuses :
- `paths.*` ;
- `site.*` (si l'en-tête n'a pas les coordonnées du site) ;
- `matching.same_optical_setup` ;
- `astrometry.whole_train_rotation_nights` (quand le pipeline pose la question) ;
- `catalog.mag_limit_g` ;
- `runtime.processes`.

Les autres sont des seuils de méthode, fixés et justifiés dans [DECISIONS.md](DECISIONS.md).

Unités : ADU = unités brutes du fichier ; σ = écart-type robuste ; FWHM = largeur à mi-hauteur des
étoiles d'une image.

## `paths`

Emplacements des fichiers et des outils externes.

| Clé | Défaut | Rôle |
|---|---|---|
| `workdir` | `null` | Dossier de travail. `null` : `<dossier source>/../varstar_work/<nom du dossier>`. L'option `--workdir` est prioritaire. |
| `library` | `~/varstar_library` | Bibliothèque des masters (darks, flats) et du cache des catalogues (`catalogs/`), partagée entre cibles et années. |
| `siril_cli` | `/Applications/Siril.app/Contents/MacOS/siril-cli` | Exécutable `siril-cli` (Siril 1.4 ou plus récent). |
| `astap_cli` | `null` | Réservé (solveur ASTAP), non utilisé pour l'instant. |
| `pixinsight_masters` | `auto` | Masters PixInsight auxquels comparer ceux de varstar (validation croisée). `auto` : `<source>/output/master` ; `null` : pas de comparaison. |

## `siril`

| Clé | Défaut | Rôle |
|---|---|---|
| `python_init_guard` | `auto` | Contournement d'un bogue de Siril sous macOS : sans lui, chaque appel peut laisser un processus Python orphelin que macOS tue, avec la fenêtre « Python a quitté de manière imprévue » ([issue #1](https://github.com/splanquart/varstar-pipeline/issues/1)). `auto` : macOS et Siril ≥ 1.4.1 ; `on` : toujours ; `off` : jamais. |

## `inventory`

Lecture et classement des fichiers bruts.

| Clé | Défaut | Rôle |
|---|---|---|
| `ignore_dirs` | `[removed, output, "*.pxiproject"]` | Dossiers ignorés (motifs acceptés). |
| `include_removed` | `true` | Lire quand même les lights des dossiers `removed/`, écartés pour le rendu esthétique. C'est l'étape `quality` qui décide de les garder ou non (D29). |
| `extensions` | `[.fits, .fit, .fts]` | Extensions des fichiers lus. |
| `session_day_offset_hours` | `-12` | Décalage appliqué à l'heure UTC pour rattacher une image à sa nuit. Avec −12 h, une nuit entière forme une seule session, datée du soir. |
| `set_gap_hours` | `3` | Écart de temps qui sépare deux séries de calibration (darks, flats). |
| `read_pixels_for_units` | `true` | Lire les pixels d'une image par capteur, pour détecter le facteur d'échelle des ADU (×4 sur l'ASI294MM). |

## `matching`

Appariement des lights avec leurs darks et leurs flats.

| Clé | Défaut | Rôle |
|---|---|---|
| `exptime_tolerance_s` | `0.01` | Écart de pose toléré entre un light et son dark (s). |
| `darkflat_exptime_tolerance_s` | `0.05` | Écart de pose toléré entre un flat et son dark de flat (s). |
| `temp_tolerance_c` | `1.5` | Écart de température du capteur toléré (°C). |
| `max_flat_age_days` | `7` | Âge maximal d'un flat emprunté à une autre nuit (jours). |
| `flat_same_session_hours` | `16` | Flats pris à moins de 16 h des lights : même session (flats du matin). |
| `trust_session_folder_flats` | `true` | Flats rangés dans le même dossier `SESSION_xxx` que les lights : acceptés, avec un avertissement. |
| `same_optical_setup` | `null` | Périodes `[début, fin]` pendant lesquelles le montage n'a pas bougé : leurs flats sont partageables. Ex. `- [2021-09-02, 2021-09-07]`. |
| `allow_dark_scaling` | `true` | Sans dark de même pose, autoriser un dark remis à l'échelle (repli de niveau B, journalisé). |
| `dark_same_night` | `true` | Darks de la même nuit que les lights uniquement ; jamais deux nuits mélangées (D16). |

## `masters`

Construction des masters par Siril.

| Clé | Défaut | Rôle |
|---|---|---|
| `rejection_auto` | `true` | Choisir la méthode de rejet selon le nombre de poses (SPEC §4.2). |
| `sigma_low` | `3.0` | Rejet sigma, seuil bas. |
| `sigma_high` | `3.0` | Rejet sigma, seuil haut. |
| `percentile_low` | `0.2` | Rejet par percentile (moins de 8 poses), seuil bas. |
| `percentile_high` | `0.1` | Rejet par percentile, seuil haut. |
| `flat_level_min_frac` | `0.15` | Niveau moyen minimal d'un flat (fraction de la saturation). |
| `flat_level_max_frac` | `0.85` | Niveau moyen maximal d'un flat (fraction de la saturation). |

## `masks`

Masque des pixels défectueux et de l'amp glow. Les pixels ne sont jamais corrigés : les mesures qui
les touchent sont marquées. Ici, σ est le bruit temporel d'une seule pose de dark.

| Clé | Défaut | Rôle |
|---|---|---|
| `hot_pixel_sigma` | `5.0` | Pixels « tièdes », bien corrigés par le dark (information). |
| `hot_pixel_severe_sigma` | `50.0` | Pixels « très chauds ». |
| `cold_pixel_sigma` | `5.0` | Pixels froids. |
| `unstable_sigma_factor` | `5.0` | Bruit temporel d'un pixel plus de 5 fois au-dessus du bruit médian : pixel instable. |
| `dead_pixel_flat_frac` | `0.5` | Pixel sous 50 % du flat normalisé local : pixel mort. |
| `flat_local_block_px` | `32` | Taille des blocs du flat normalisé local (réduite, et signalée, sur une petite image). |
| `amp_glow_detect` | `true` | Chercher les zones d'amp glow. |
| `amp_glow_block_px` | `64` | Taille des blocs du lissage par médiane. |
| `amp_glow_sigma` | `5.0` | Bloc au-dessus du niveau + 5 σ(blocs) : amp glow. |
| `amp_glow_min_adu` | `2.0` | Excès minimal d'une zone d'amp glow (ADU). |
| `bad_pixel_flags` | `[very_hot, unstable, cold, dead, saturated]` | Types de pixels défectueux qui marquent une mesure. |

## `qa`

Contrôles qualité précoces ([QA_CHECKS.md](QA_CHECKS.md)). Le code du contrôle concerné (H3, P1…) est
indiqué entre parenthèses.

| Clé | Défaut | Rôle |
|---|---|---|
| `ccd_temp_delta_c` | `1.0` | Écart toléré entre la température du capteur et la consigne, image par image (H3). |
| `focpos_tolerance_steps` | `100` | Écart de mise au point toléré entre flats et lights, en pas (H5). |
| `pointing_max_field_frac` | `0.10` | Décalage du pointage toléré, en fraction du champ (H6). |
| `cloud_cover_max` | `50` | Couverture nuageuse `CLOUDCVR` (%) ; indicatif, souvent issue d'une météo en ligne (H7). |
| `dew_margin_c` | `2.0` | Écart minimal entre la température ambiante et le point de rosée (H7). |
| `min_darks` | `15` | Nombre minimal de darks ; en dessous, le rejet est moins robuste (H9). |
| `min_flats` | `15` | Nombre minimal de flats (H9). |
| `pixel_step` | `4` | Sous-échantillonnage des pixels pour les statistiques rapides. |
| `offset_jump_adu` | `5.0` | Écart de niveau toléré entre deux séries de darks de même pose (P1). |
| `leak_frame_excess_adu` | `3.0` | Excès toléré d'une pose par rapport à sa série : fuite de lumière (P2). |
| `flat_compare` | `true` | Comparer les flats successifs d'un même filtre (P4). |
| `flat_compare_max_frames` | `7` | Nombre de flats comparés au plus. |
| `flat_compare_bin` | `8` | Binning de la comparaison. |
| `flat_dust_pct` | `1.0` | Structure locale tolérée (poussière), en % (P4). |
| `flat_shape_pct` | `1.0` | Écart de forme à grande échelle toléré, en % (P4). |
| `dark_above_light_adu` | `3.0` | Lights dont le plancher est sous celui des darks : offset différent (P8). |
| `calibrated_background_min_adu` | `0.0` | Fond minimal attendu après calibration (C3). |
| `site_tolerance_km` | `1.0` | Site qui change dans une nuit, ou loin de la section `site` (H11). |

## `astrometry`

Une solution astrométrique (WCS) par image calibrée, sans rééchantillonnage (D17).

| Clé | Défaut | Rôle |
|---|---|---|
| `engine` | `internal` | Solveur : `internal` (étoiles détectées ↔ catalogue), seul moteur disponible. |
| `catalog` | `gaia` | `gaia` (en ligne, mis en cache dans `<library>/catalogs`) ou chemin d'un CSV `ra,dec,mag`. |
| `catalog_mag_limit` | `13.0` | Magnitude G limite des étoiles de référence. |
| `tap_urls` | serveurs Heidelberg et ESA | Services TAP Gaia DR3, essayés dans l'ordre. |
| `pixel_scale_arcsec` | `null` | Échelle (″/px). `null` : 206,265 × `XPIXSZ` / `FOCALLEN` d'après l'en-tête. |
| `pointing_tolerance_deg` | `0.5` | Écart toléré entre le RA/DEC de l'en-tête et le vrai centre. |
| `scale_tolerance` | `0.05` | Écart relatif toléré à l'échelle attendue. |
| `rotation_step_deg` | `0.5` | Pas de recherche de l'orientation. |
| `detect_sigma` | `5.0` | Seuil de détection des étoiles. |
| `max_stars` | `300` | Étoiles détectées utilisées (les plus brillantes). |
| `match_radius_px` | `2.0` | Rayon d'appariement étoile ↔ catalogue (px). |
| `min_matches` | `20` | Appariements minimaux pour accepter une solution. |
| `max_rms_arcsec` | `1.0` | Résidus maximaux de la solution (″). |
| `sip_order` | `3` | Ordre de la distorsion (0 = aucune) ; 3 est nécessaire sur la 61EDPH. |
| `segment_angle_deg` | `20.0` | Changement d'orientation qui ouvre un nouveau segment (retournement au méridien). |
| `camera_rotation_tol_deg` | `0.5` | Rotation de la caméra tolérée entre sessions (A5). |
| `whole_train_rotation` | `null` | Quand une nuit emprunte le flat d'une nuit où la caméra n'a pas le même angle sur le ciel : qu'est-ce qui a tourné ? `true` : tout le train optique (tube + caméra), le flat reste valable ; `false` : la caméra seule, le flat est inadapté (erreur) ; `null` : la question est posée dans les contrôles. Réponse par défaut pour toutes les nuits. |
| `whole_train_rotation_nights` | `{}` | Mêmes réponses, nuit par nuit (prioritaires). Ex. `{2021-09-02: true}`. |
| `scale_check_pct` | `1.0` | Écart d'échelle réelle / en-tête signalé, en % (A2). |

## `quality`

Mesure de chaque image calibrée, et rejet avant la photométrie (SPEC §4.5). Un « groupe » est une nuit
dans un filtre.

| Clé | Défaut | Rôle |
|---|---|---|
| `fwhm_max_factor` | `1.8` | Rejet si la FWHM dépasse 1,8 × la médiane du groupe. |
| `min_star_fraction` | `0.5` | Rejet si l'image a moins de 50 % des étoiles de la meilleure image du groupe (nuages, buée). |
| `zp_drop_max_mag` | `0.7` | Chute du point zéro tolérée (mag) ; appliquée à l'étape `differential`. |
| `reject_on` | `[fwhm, stars, elongation]` | Critères qui écartent une image. Les autres sont seulement signalés. Choix : `fwhm`, `stars`, `background`, `saturation`, `elongation`. |
| `background_max_factor` | `1.5` | Fond au-dessus de 1,5 × la médiane du groupe (Lune, aube, nuages éclairés). |
| `saturated_frac_max` | `0.001` | Fraction de pixels saturés tolérée. |
| `ellipticity_max` | `0.3` | Étoiles allongées (suivi, guidage, vent) au-delà de 0,3… |
| `ellipticity_max_excess` | `0.15` | … et de 0,15 au-dessus de la médiane du groupe ; un groupe entièrement allongé est gardé. |
| `detect_sigma` | `5.0` | Seuil de détection des étoiles comptées. |
| `max_stars` | `50000` | Plafond des étoiles comptées. |
| `shape_stars` | `100` | Étoiles isolées et non saturées ajustées pour mesurer la FWHM et l'ellipticité. |
| `trails` | `true` | Chercher les traînées de satellites et d'avions ([issue #29](https://github.com/splanquart/varstar-pipeline/issues/29)). |
| `trail_sigma` | `3.0` | Seuil des pixels candidats (image − médiane des voisines). |
| `trail_min_length_px` | `100` | Longueur minimale d'une traînée (px). |
| `trail_neighbours` | `4` | Nombre d'images voisines dans le temps qui servent de référence. |
| `trail_margin_fwhm` | `1.0` | Marge autour d'une traînée, en FWHM : une mesure dont l'ouverture ou l'anneau passe à moins de la demi-largeur + cette marge est marquée `trail`. |

## `catalog`

Étoiles à mesurer, et variables connues (SPEC §4.6).

| Clé | Défaut | Rôle |
|---|---|---|
| `source` | `gaia_dr3` | `gaia_dr3` (services `astrometry.tap_urls`, cache `<library>/catalogs`) ou chemin d'un CSV. |
| `mag_limit_g` | `14.5` | Magnitude G limite des étoiles mesurées. À G = 14,5, le rapport signal/bruit vaut environ 5 par image de 300 s en H et en S. Augmenter cette limite allonge la photométrie. |
| `contamination_delta_mag` | `2.5` | Une voisine plus brillante que G + 2,5 dans l'ouverture ou dans l'anneau rend l'étoile « contaminée ». |
| `vsx_source` | `vizier` | Variables connues : `vizier` (catalogue B/vsx, en cache), `none`, ou chemin d'un CSV. |
| `vsx_urls` | serveurs CDS et Harvard | Serveurs VizieR, essayés dans l'ordre. |

## `photometry`

Photométrie d'ouverture à des positions imposées par la WCS (SPEC §4.7).

| Clé | Défaut | Rôle |
|---|---|---|
| `k_aperture` | `1.5` | Rayon de l'ouverture principale, en FWHM. |
| `extra_apertures` | `[1.0, 2.0]` | Rayons supplémentaires mesurés, en FWHM. |
| `annulus_in` | `4.0` | Rayon intérieur de l'anneau de fond, en FWHM. |
| `annulus_out` | `7.0` | Rayon extérieur de l'anneau de fond, en FWHM. |
| `saturation_frac` | `0.85` | Un pixel de l'ouverture au-dessus de 85 % de la saturation brute du capteur : mesure marquée saturée. |
| `read_noise_e` | `1.5` | Bruit de lecture (e⁻), pour l'erreur des mesures. |
| `recenter_max_px` | `1.0` | Déplacement maximal accepté quand on recentre l'ouverture sur l'étoile (px) ; au-delà, la position donnée par la WCS est gardée. 0 : pas de recentrage. |
| `min_snr` | `20` | Rapport signal/bruit minimal pour recentrer, et pour servir d'étoile de comparaison. |
| `low_snr` | `5` | Sous ce rapport signal/bruit, la mesure est marquée `low_snr`. |

## `site`

Site d'observation de repli, pour calculer les dates en BJD_TDB
([issue #21](https://github.com/splanquart/varstar-pipeline/issues/21)), quand `SITELAT`/`SITELONG`
manquent dans les en-têtes.

| Clé | Défaut | Rôle |
|---|---|---|
| `lat` | `null` | Latitude en degrés, nord positif. |
| `lon` | `null` | Longitude en degrés, est positif. Sans site : on prend le centre de la Terre, l'erreur reste ≤ 21 ms. |
| `elev` | `0` | Altitude (m). L'effet est inférieur à 1 µs par 100 m. |

## `differential`

Magnitudes différentielles par filtre (SPEC §4.8, D23).

| Clé | Défaut | Rôle |
|---|---|---|
| `ensemble_iterations` | `5` | Passes au plus : à chaque passe, on retire les étoiles de comparaison trop dispersées et on recalcule. |
| `field_term` | `quadratic` | Variation du point zéro dans le champ (D32) : `quadratic`, `linear`, `none`, ou `auto` (quadratique seulement pour le niveau C). |
| `min_frame_fraction` | `0.8` | Une étoile de comparaison doit être mesurable dans 80 % des images du segment. |
| `min_comparisons` | `10` | Une image avec moins d'étoiles de comparaison est rejetée. |
| `best_aperture` | `true` | Choisir le meilleur rayon d'ouverture par tranche de G ([issue #36](https://github.com/splanquart/varstar-pipeline/issues/36)) ; `false` : ouverture principale seulement. |
| `aperture_bins_g` | `[6, 9, 10, 11, 12, 13, 14, 15]` | Bornes des tranches de G pour le choix de l'ouverture. |

## `detection`

Indices de variabilité et candidates (SPEC §4.9, D25).

| Clé | Défaut | Rôle |
|---|---|---|
| `min_points` | `10` | Nombre minimal de mesures valides, par étoile et par filtre. |
| `n_sigma_envelope` | `5.0` | Une étoile est candidate si sa dispersion, ou sa plage 5–95 %, dépasse de 5 σ celle des étoiles de même magnitude. |
| `stetson_pair_max_dt_min` | `15` | Indice de Stetson J : paires de mesures prises à moins de 15 min d'écart. |
| `require_independent_confirmation` | `true` | Une candidate doit aussi être confirmée : par un autre filtre, par deux nuits, ou par un Stetson J ≥ 1. |
| `lomb_scargle` | `true` | Chercher une période (périodogramme) pour les candidates et les étoiles à confirmer (D27). |
| `ls_fap_max` | `0.01` | Période retenue si sa probabilité de fausse alarme est sous 1 %. |
| `vsx_match_radius_arcsec` | `7.0` | Rayon du croisement avec VSX par position (″). |

## `injection`

Test d'injection, `varstar inject` ([issue #26](https://github.com/splanquart/varstar-pipeline/issues/26)).

| Clé | Défaut | Rôle |
|---|---|---|
| `seed` | `2021` | Graine des tirages aléatoires (résultats reproductibles). |
| `g_bins` | `[9, 10, 11, 12, 13, 14, 14.5]` | Tranches de G ; la magnitude de chaque étoile est tirée au hasard dans sa tranche. |
| `amplitudes` | `[0, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5]` | Amplitudes crête à crête (mag) ; 0 : étoiles constantes, pour compter les fausses alarmes. |
| `stars_per_cell` | `20` | Nombre d'étoiles par combinaison (tranche de G, amplitude). |
| `period_min_days` | `0.1` | Période minimale des sinusoïdes (jours)… |
| `period_max_days` | `30` | … et maximale (tirage log-uniforme). |
| `bp_rp` | `1.0` | Couleur des étoiles artificielles : le flux est calé sur les étoiles réelles de cette couleur. |

## `runtime`

| Clé | Défaut | Rôle |
|---|---|---|
| `processes` | `6` | Processus en parallèle. Augmenter sur une machine plus puissante ; réduire si la mémoire manque (≈ 50 Mo par image en cours). |
| `log_level` | `INFO` | Détail des journaux dans `<workdir>/logs/` (`DEBUG`, `INFO`, `WARNING`). |
