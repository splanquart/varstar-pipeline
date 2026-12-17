# Ligne de commande `varstar`

Référence de toutes les commandes et options. Pour une première prise en main, lire d'abord le
[README](../README.md). Les clés de configuration sont décrites dans [CONFIGURATION.md](CONFIGURATION.md).

`varstar --help` et `varstar <commande> --help` affichent la même information dans le terminal.

## Principes communs

- **`<dossier>`** : le dossier racine des images brutes d'une cible, par exemple `…/NGC1499/YEAR_2021`.
  Il est parcouru récursivement. Les fichiers sont classés **d'après leurs en-têtes FITS**
  (`IMAGETYP`, `FILTER`, `EXPTIME`…), pas d'après les noms de dossiers. Il n'est **jamais modifié**.
- **Dossier de travail** (`<workdir>`) : toutes les sorties y sont écrites. Par défaut :
  `<dossier>/../varstar_work/<nom du dossier>`, par exemple `…/NGC1499/varstar_work/YEAR_2021`.
  On peut le changer avec `--workdir` ou avec la clé `paths.workdir`.
- **`-c / --config <fichier>`** : configuration YAML. **Sans `-c`, seuls les réglages par défaut
  s'appliquent**, même si un `config.yaml` se trouve dans le dossier courant
  ([issue #49](https://github.com/splanquart/varstar-pipeline/issues/49)). La configuration
  effectivement utilisée est recopiée dans `<workdir>/config.used.yaml`.
- **Caches** : chaque étape note ses entrées et sa configuration. Si rien n'a changé, elle est sautée
  quand on relance. `--force` refait tout.
- **Codes de sortie** : `0` succès ; `1` erreur d'utilisation (configuration invalide, dossier
  inconnu, Siril absent…), ou au moins une erreur trouvée par `doctor` ; `2` (`run`) au moins un groupe d'images n'a pas pu être calibré ;
  `3` (`check`) au moins un contrôle qualité en erreur.

## `varstar doctor`

```
varstar doctor [-c config.yaml] [--offline]
```

Vérifie l'installation **avant la première exécution**, sans rien écrire. `tools/setup.sh` la lance à la fin
de l'installation. Une ligne par contrôle, puis le verdict dans un cadre, avec les corrections à faire :

```
🔭 Outils
     ✅  Siril                             1.4.5             /Applications/Siril.app/…/siril-cli
     ✅  Masters                           accessible        ~/varstar_library

🌐 Catalogues
     ✅  Gaia DR3                          1 serveur sur 2   un seul suffit
          🟠  gaia.ari.uni-heidelberg.de   en panne          erreur HTTP 500
          ✅  gea.esac.esa.int             répond            3,7 s

╭─ ✅ Tout est prêt ───────────────────────────────────────────────╮
```

✅ bon, 🟠 à surveiller, ❌ à corriger avant `varstar run`, ⚪ non vérifié ou désactivé. Un serveur en panne
n'est pas compté dans le verdict quand un autre le remplace. Un détail trop long pour la fenêtre est coupé (« … ») :
l'élargir pour en voir plus. Les couleurs disparaissent quand la sortie va
dans un fichier (ou avec la variable d'environnement `NO_COLOR`).


| Contrôle | Erreur | Avertissement |
|---|---|---|
| Python et bibliothèques | Python antérieur à 3.11, bibliothèque manquante | liste des bibliothèques introuvable |
| Configuration (`-c`) | fichier illisible, clé inconnue ou invalide ; les contrôles suivants ne sont alors pas faits | sans `-c` : un `config.yaml` du dossier courant n'est pas lu |
| Siril (`paths.siril_cli`) | absent, ne s'exécute pas, ou version antérieure à 1.4 | version illisible |
| Bibliothèque (`paths.library`) | écriture ou création impossible | — |
| Serveurs Gaia (`astrometry.tap_urls`) | aucun ne fonctionne | une ligne par serveur en panne |
| Serveurs VSX (`catalog.vsx_urls`) | — | une ligne par serveur en panne ; aucun ne fonctionne |
| Catalogues CSV (`astrometry.catalog`, `catalog.source`, `catalog.vsx_source`) | fichier d'étoiles illisible ou vide | liste de variables illisible ou vide |

Chaque serveur reçoit une vraie petite requête (l'étoile RR Lyr), pas un simple test de connexion : un
serveur dont la base de données est arrêtée est donc signalé en panne. Sans réponse, l'attente est de 60 s par
serveur Gaia (l'ESA coupe elle-même les requêtes à 60 s) et de 15 s par serveur VSX, soit environ 2 min 30 au
pire avec les quatre serveurs par défaut. Un seul serveur de chaque catalogue suffit, et aucun n'est
nécessaire si le champ est déjà dans `<library>/catalogs`.

**Si l'installation est incomplète**, n'importe quelle commande `varstar` s'arrête avec la liste des
bibliothèques manquantes au lieu d'une erreur Python. Si la commande `varstar` n'existe pas encore (`.venv` pas
créé ou pas activé), lancer le script suivant depuis le dossier du projet, avec n'importe quel Python 3 :

```
python3 tools/doctor.py [-c config.yaml] [--offline]
```

Il dit si `.venv` est absent, inutilisable ou incomplet ; si tout est en place, il lance `varstar doctor` avec
les mêmes options. Exemple avec un `.venv` vide :

```
💻 Environnement
     ❌  .venv           incomplet        la commande varstar n'y est pas installée
     ✅  Python          3.13.1
     ❌  Bibliothèques   13 manquantes    astropy, astroquery, matplotlib, …

❌ varstar ne peut pas démarrer
   → relancer tools/setup.sh
```

| Option | Rôle |
|---|---|
| `--config`, `-c` | Fichier de configuration YAML à vérifier. |
| `--offline` | Ne pas interroger les serveurs Gaia et VSX. |

Code de sortie : `1` s'il y a au moins une erreur, `0` sinon (même avec des avertissements).

## `varstar inventory`

```
varstar inventory <dossier> [-c config.yaml] [-w <workdir>] [--force]
```

Lit les en-têtes de toutes les images, sans aucun calcul sur les pixels (sauf une image par capteur,
pour détecter le facteur d'échelle des ADU). Il :
- regroupe les images par nuit, filtre et pose ;
- associe à chaque groupe de lights ses darks et ses flats ;
- donne à chaque groupe un **niveau de calibration** :
  - **A** : complet ;
  - **B** : repli, par exemple un dark remis à l'échelle ;
  - **C** : calibration incomplète, mesures moins fiables.

À lancer en premier sur un nouveau jeu de données : rien n'est calculé, et le résultat montre tout de
suite ce qui manque.

| Option | Rôle |
|---|---|
| `--config`, `-c` | Fichier de configuration YAML. |
| `--workdir`, `-w` | Dossier de travail (sorties). |
| `--force` | Recalculer même si rien n'a changé. |

Sorties : `inventory.md` (lisible), `inventory.json`, `provenance.json`, `config.used.yaml`.

## `varstar check`

```
varstar check <dossier> [-c config.yaml] [-w <workdir>] [--headers-only]
```

Contrôles qualité précoces, à lancer **dès le lendemain d'une séance**, avant tout calcul long :
- température du capteur ;
- mise au point ;
- pointage ;
- météo et buée ;
- nombre de darks et de flats ;
- niveau des darks ;
- fuites de lumière ;
- poussières sur les flats…

Chaque problème est accompagné d'un conseil pour la prochaine séance. Le détail des contrôles est dans
[QA_CHECKS.md](QA_CHECKS.md).

| Option | Rôle |
|---|---|
| `--config`, `-c` | Fichier de configuration YAML. |
| `--workdir`, `-w` | Dossier de travail (sorties). |
| `--headers-only` | En-têtes seulement, aucun pixel lu (quelques secondes). |

Sorties : `qa/qa.md`, `qa/qa.json`. Code de sortie `3` si un contrôle est en erreur.

## `varstar darks-todo`

```
varstar darks-todo <dossier> [-c config.yaml]
```

Affiche la liste des darks et des darks de flat qui manquent (pose, gain, température, nuit), pour les
refaire à la prochaine occasion. N'écrit rien.

| Option | Rôle |
|---|---|
| `--config`, `-c` | Fichier de configuration YAML. |

## `varstar run`

```
varstar run <dossier> [-c config.yaml] [-w <workdir>] [--from <étape>] [--sessions s1,s2] [--filters H,S] [--force]
```

Le pipeline complet, des images brutes au rapport. Il a besoin de **Siril** (`paths.siril_cli`) et,
à la première exécution, d'un **accès à internet**, pour les catalogues Gaia DR3 et VSX. Ceux-ci sont
ensuite gardés en cache dans `<library>/catalogs`.

| Option | Rôle |
|---|---|
| `--config`, `-c` | Fichier de configuration YAML. |
| `--workdir`, `-w` | Dossier de travail (sorties). |
| `--from` | Étape de reprise (défaut : `inventory`). Les étapes précédentes ne sont pas relancées ; leurs sorties doivent exister. |
| `--sessions` | Nuits à traiter, séparées par des virgules : date ISO de la nuit (`2021-09-06`) ou nom du dossier `SESSION_<nom>` (`sept06`). |
| `--filters` | Filtres à traiter, valeurs de l'en-tête `FILTER` (`H,S`). |
| `--force` | Ignorer les caches du dossier de travail : tout recalculer. |

### Les étapes, dans l'ordre

| Étape | Ce qu'elle fait | Principales sorties |
|---|---|---|
| `inventory` | Classement des fichiers, appariements, niveaux A/B/C. | `inventory.md` |
| `check` | Contrôles qualité sur les en-têtes et les bruts. | `qa/qa.md` |
| `masters` | Masters de darks et de flats via Siril, masques de pixels défectueux et d'amp glow. Les masters sont rangés dans la bibliothèque partagée (`paths.library`). | `masters/masters.md`, `masks/` |
| `calibrate` | Calibration de chaque light (dark, flat), image par image, sans alignement ni empilement. | `calibrated/<session>/<filtre>/` |
| `astrometry` | Une solution astrométrique (WCS) par image, d'après Gaia. | `astrometry/astrometry.md` |
| `quality` | FWHM, nombre d'étoiles, fond, élongation, traînées de satellites ; écarte les mauvaises images. | `quality/`, `qa/qa.md` |
| `catalog` | Étoiles Gaia à mesurer, voisines gênantes, variables connues (VSX). | `catalog/stars.csv`, `catalog/vsx.csv` |
| `photometry` | Photométrie d'ouverture à des positions imposées, avec un marquage des mesures douteuses. | `photometry/raw_measurements.parquet` |
| `differential` | Magnitudes différentielles par rapport à un ensemble d'étoiles de comparaison. | `photometry/lightcurves.parquet` |
| `detect` | Indices de variabilité, candidates, croisement VSX, périodes. | `results/candidates.csv`, `results/folded/` |
| `report` | Rapport HTML auto-contenu. | `report.html` |

Exemples :

```bash
varstar run ~/Pictures/NGC1499/YEAR_2021 -c config.yaml                     # tout
varstar run ~/Pictures/NGC1499/YEAR_2021 -c config.yaml --sessions sept06   # une nuit
varstar run ~/Pictures/NGC1499/YEAR_2021 -c config.yaml --from detect       # après un changement de detection.*
```

## `varstar report`

```
varstar report <workdir>
```

Régénère `report.html` à partir des sorties déjà écrites, sans rien recalculer. Utile après un
`varstar inject`, ou si le rapport a été supprimé. La configuration lue est celle de
`<workdir>/config.used.yaml`. Une section dont les données manquent le dit, et indique l'étape à
relancer.

## `varstar inject`

```
varstar inject <workdir> [--force]
```

Test de sensibilité, à lancer après un `run` complet :
1. Des étoiles variables artificielles (section `injection` de la configuration) sont ajoutées à des
   **copies** des images calibrées, dans `<workdir>/injection/`. Les images d'origine ne sont pas touchées.
2. La photométrie, le différentiel et la détection sont refaits sur ces copies.
3. Le résultat donne la plus petite amplitude retrouvée, par magnitude, et le taux de fausses alarmes.

Relancer ensuite `varstar report <workdir>` pour ajouter la section « Sensibilité » au rapport.

| Option | Rôle |
|---|---|
| `--force` | Refaire les copies et les mesures. |

Sorties : `injection/injection.json`, `injection/stars.csv`.
