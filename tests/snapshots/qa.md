# Contrôles qualité

- Généré le 2026-11-22T10:00:00
- Bilan : 1 erreur(s), 4 avertissement(s), 1 info(s)

## 1. En-têtes

- **H9 — info** : sept06 / H : 5 darks seulement (< 15) pour le master
  - Impact : master dark plus bruité
  - Conseil pour la prochaine séance : faire au moins 15 darks par pose et par nuit

## 2. Pixels des images brutes

- **P1 — avertissement** : darks 300 s, nuit(s) du 06/09 (sept06) : niveau 541.0 ADU contre 516.0 ADU
  - Impact : décalage du fond
  - Conseil pour la prochaine séance : fixer l'offset
  - Fichiers : `2021-09-07_02-00-00_Dark.fits`, `2021-09-07_02-01-00_Dark.fits`, `2021-09-07_02-02-00_Dark.fits` (+2)

## 3. Après calibration

- **C3 — erreur** : sept06 / H : fond calibré négatif sur 1/3 image(s)
  - Fichiers : `a.fits`

## 5. Qualité des images

- **P6 — avertissement** : sept06 / H : 1/3 image(s) écartée(s) avant la photométrie — FWHM trop forte (1)
  - Impact : étoiles étalées
  - Conseil pour la prochaine séance : refaire l'autofocus
  - Fichiers : `b.fits`
- **P6 — avertissement** : sept06 / H : traînée(s) de satellite ou d'avion sur 1/3 image(s) (1 traînée(s), jusqu'à 2900 px) — gardée(s) : mesures touchées marquées « trail »
  - Impact : flux en trop sur les étoiles traversées
  - Conseil pour la prochaine séance : rien à refaire
  - Fichiers : `a.fits`

## 6. Photométrie différentielle

- **D1 — avertissement** : sept06 / H : 1/10 image(s) rejetée(s) par la photométrie différentielle — chute du point zéro (1)
  - Impact : transparence en forte baisse
  - Conseil pour la prochaine séance : vérifier la météo
  - Fichiers : `c.fits`

## Niveau des darks par nuit (contrôle P1)

| Série | Pose | Nuit | N | Niveau ADU | σ ADU | T °C | Dossier(s) |
|---|---|---|---|---|---|---|---|
| DARK-300s-20210902 | 300 s | 2021-09-02 | 5 | 516.0 | 12.00 | -12.0 | dark/a |
| DARK-300s-20210907 | 300 s | 2021-09-06 | 5 | 541.0 | 12.00 | — | dark/b |

## Fond de ciel brut estimé (contrôle P8)

Médiane des lights − niveau des darks appariés. Une valeur négative signifie des darks plus hauts que les lights.

| Groupe | Lights ADU | Darks ADU | Fond estimé ADU | Niveau dark |
|---|---|---|---|---|
| sept06 / H | 600.0 | 541.0 | +59.0 | A |

## Flats successifs (contrôle P4)

Rapport de deux flats normalisés. *Structure locale* : anneaux de poussière déplacés ; *forme* : vignetage différent (caméra tournée, tirage, panneau). Les rapports sont dans `qa/flats/ratio_*.fits`.

| Filtre | Flat 1 | Flat 2 | Structure locale % | Forme % | Bruit % | Verdict |
|---|---|---|---|---|---|---|
| H | FLAT-H-1 (sept06) | FLAT-H-2 | 2.10 | 0.40 | 0.10 | poussières déplacées |

## Images calibrées (contrôles C1, C3)

| Groupe | N | Fond min ADU | Fond médian ADU | σ ADU | Amp glow résiduel ADU (zone la plus forte) | NaN max | Zéros max |
|---|---|---|---|---|---|---|---|
| sept06 / H | 3 | -4.0 | 12.0 | 5.00 | — | 0.000 % | 0.000 % |

## Qualité des images (contrôle P6)

Médianes des images retenues. FWHM et ellipticité : profils gaussiens ajustés sur les étoiles isolées et non saturées, sans rééchantillonner l'image. Traînées : images traversées par un satellite ou un avion (gardées, mesures touchées marquées « trail »). Détail par image : `quality/<groupe>.json`.

| Groupe | Images | Retenues | Écartées | Sans WCS | FWHM px | FWHM ″ | Ellipticité | Fond ADU | Étoiles (meilleure) | Traînées |
|---|---|---|---|---|---|---|---|---|---|---|
| sept06 / H | 3 | 2 | 1 | 0 | 1.62 | 5.7 | 0.15 | 1350 | 8100 (8348) | 1 |
| oct08 / S | 1 | 0 | 1 | 0 | — | — | — | — | — | 0 |

## Images écartées avant la photométrie

| Groupe | Image | Raison(s) |
|---|---|---|
| sept06 / H | `b.fits` | FWHM 3.20 px > 1.8 × la médiane du groupe (1.62 px) |

## Images rejetées par la photométrie différentielle (contrôle D1)

| Groupe | Image | Raison |
|---|---|---|
| sept06 / H | `c.fits` | point zéro 0.92 mag sous la meilleure image du groupe |

