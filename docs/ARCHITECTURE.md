# Architecture de varstar-pipeline

Architecture hexagonale pragmatique (ports et adaptateurs), sans framework d'injection.

Le cœur métier est pur et se teste sans disque. Chaque dépendance externe passe par un port
(`typing.Protocol`) : FITS, Siril, dossier de travail, catalogues… La ligne de commande est la
seule racine de composition.

Les règles ci-dessous sont **vérifiées automatiquement** par `tests/architecture/test_layers.py`.

## Les quatre couches

```
src/varstar/
  domain/        règles métier pures
  application/   cas d'usage + ports (Protocol)
  adapters/      implémentations des ports (fichiers, FITS, Siril, PixInsight, Markdown, YAML)
  cli/           commandes Typer + racine de composition (bootstrap.py)
  __init__.py    version ; defaults.yaml : configuration par défaut
```

**Règle de dépendance** : `domain` ← `application` ← `adapters` / `cli`.

| Couche | Peut importer | Interdit |
|---|---|---|
| `domain` | bibliothèque standard, numpy, scipy | toute autre couche, `astropy.io`, `subprocess`, `concurrent.futures`, `logging.handlers`, `shutil`, `typer`, `yaml`, `astroquery`, `matplotlib` |
| `application` | `domain`, ses propres ports | `adapters`, `cli`, les mêmes bibliothèques d'E/S |
| `adapters` | `domain`, `application` | `cli` |
| `cli` | tout | dans `cli/`, seul `bootstrap.py` importe les adaptateurs (sauf `adapters.reporting`, qui n'est que de la mise en forme, et `launcher.py`, qui liste les bibliothèques installées avant que `bootstrap.py` puisse être importé ; bibliothèque standard seulement) |

Autres règles :
- Aucun module ne vit hors des couches.
- Aucun import d'un nom privé (`_xxx`) d'un autre module.
- La liste `TOLERATED` du test est vide. Y ajouter une exception demande une issue GitHub qui la justifie.

## Où placer quoi

| Je dois écrire… | Couche | Exemple existant |
|---|---|---|
| une règle de décision (niveau A/B/C, appariement, contrôle qualité, rejet, masque) | `domain` | `domain/inventory.py`, `domain/qa/raw.py`, `domain/calibration.py` |
| un calcul sur des tableaux déjà lus | `domain` | `domain/qa/pixels.py`, `domain/masks.py` |
| un objet métier, un plan, un réglage typé | `domain` | `domain/model.py`, `domain/plan.py`, `domain/settings.py` |
| l'enchaînement d'une étape (lire → décider → publier, cache, provenance) | `application` | `application/masters.py`, `application/calibrate.py` |
| un besoin envers le monde extérieur | un **port** dans `application/ports.py` | `MasterBuilder`, `PixelStats`, `ArtifactStore` |
| la lecture ou l'écriture d'un fichier, l'appel d'un outil externe | `adapters` | `adapters/siril_masters.py`, `adapters/fits_io.py` |
| un rapport Markdown, JSON ou HTML en français | `adapters/reporting` | `adapters/reporting/qa_markdown.py` |
| une commande, une option, un message de la ligne de commande | `cli/app.py` | `varstar check` |
| le branchement d'un nouvel adaptateur | `cli/bootstrap.py` | `pipeline_services()` |

Repères pratiques :
- Le domaine reçoit des données déjà lues : `Frame`, `FrameSet`, statistiques par image, tableaux numpy, `FileStat` (empreinte d'un fichier). Il n'ouvre jamais de fichier.
- Les messages des anomalies et des contrôles (en français) font partie du domaine : ce sont des décisions métier. Leur mise en page (Markdown) appartient aux adaptateurs.
- Les cas d'usage n'affichent rien. Ils signalent leur progression par un `Progress` (`Reporter.progress`) et journalisent avec `logging.getLogger("varstar")`. Le fichier de journal, un par étape, est géré par `adapters/console.py`.
- Erreurs à montrer à l'utilisateur : `PipelineError` (domaine), `SirilError`, `SettingsError`. La ligne de commande les affiche en « ERREUR : … », sans trace Python.

## Ports

| Port | Rôle | Adaptateur | Fake pour les tests |
|---|---|---|---|
| `FrameSource` | fichiers FITS d'une source, en-têtes, empreinte d'un fichier | `FilesystemFrameSource` | `InMemoryFrameSource` |
| `PixelReader` | facteur ADU d'une image brute | `FitsPixelReader` | `FakePixelReader` |
| `PixelStats` | statistiques rapides, flats binnés, lecture d'images (avec cache) | `PixelStatsCache` | `FakePixelStats` |
| `ArtifactStore` | dossier de travail : JSON, texte, YAML, tables CSV et Parquet (en colonnes), images, masques, fichiers binaires (PNG, écrits et relus) | `Workspace` | `InMemoryArtifactStore` |
| `ProvenanceRecorder` | empreintes (cache), manifestes, `provenance.json` | `ProvenanceStore` | `FakeProvenance` |
| `MasterRepository` | bibliothèque de masters partagée | `DiskMasterRepository` | `InMemoryMasterRepository` |
| `MasterBuilder` | construction des masters | `SirilMasterBuilder` | `FakeMasterBuilder` |
| `Calibrator` | calibration d'un groupe de lights | `SirilCalibrator` | `FakeCalibrator` |
| `ReferenceMasters` | masters PixInsight (validation croisée) | `PixInsightMasters` | `FakeReferenceMasters` |
| `InventoryReport`, `QAReport`, `MastersReport` | `inventory.json/md`, `qa.md`, `masters.md` | `adapters/reporting/*` | `Recording*` |
| `Reporter` | progression affichée à l'utilisateur | `ConsoleReporter` | `RecordingReporter` |
| `StarCatalog` | étoiles de référence : Gaia DR3 par TAP avec cache disque, ou CSV local ; mouvements propres et BP−RP quand la source les a (astrométrie, étape `catalog`) | `GaiaTapCatalog`, `CsvStarCatalog` | `FakeStarCatalog` |
| `VariableCatalog` | variables connues : VSX par les serveurs VizieR (`B/vsx/vsx`) avec cache disque, ou CSV local (fin de l'étape `catalog`) | `VizierVsxCatalog`, `CsvVariableCatalog` | `FakeVariableCatalog` |
| `LightCurvePlotter` | figures PNG des courbes de lumière des candidates (repliées sur leur période) | `MatplotlibCurvePlotter` | `FakeCurvePlotter` |
| `ReportPlotter` | figures PNG du rapport : qualité par nuit, dispersion–magnitude par filtre, vignettes des candidates | `MatplotlibReportPlotter` | `FakeReportPlotter` |
| `ReportRenderer` | `report.html` auto-contenu (mise en page de `domain.report.Report`, figures intégrées) | `HtmlReportAdapter` | `RecordingReportRenderer` |
| `PlateSolver` | WCS des images calibrées (séries en parallèle) | `InternalPlateSolver` | `FakePlateSolver` |
| `AstrometryReport` | `astrometry.md` | `AstrometryReportAdapter` | `RecordingAstrometryReport` |
| `ImageMeasurer` | qualité des images calibrées : étoiles, FWHM, ellipticité, fond (en parallèle) | `InternalImageMeasurer` | `FakeImageMeasurer` |
| `TrailDetector` | traînées de satellites et d'avions sur les images retenues, contre leurs voisines (en parallèle) | `InternalTrailDetector` | `FakeTrailDetector` |
| `Photometer` | photométrie d'ouverture forcée des images calibrées (lit aussi la brute et les masques ; en parallèle) | `InternalPhotometer` | `FakePhotometer` |
| `FrameInjector` | test d'injection : copies des images calibrées avec étoiles artificielles (en parallèle) | `InternalFrameInjector` | `FakeFrameInjector` |
| `BarycentricClock` | temps des mesures : UTC → TDB et position barycentrique de l'observateur, une fois par image (le domaine projette ensuite sur chaque étoile) | `AstropyClock` | `FakeClock` |
| `InstallationProbe` | état de l'ordinateur et des serveurs de catalogues, pour `varstar doctor` | `SystemInstallation` | `FakeInstallation` |

Les fakes sont dans `tests/fakes.py`. Chacun passe les mêmes **tests de contrat** que l'adaptateur
réel (`tests/contracts/`), avec le vrai Siril sous le marqueur `siril`. Les tests de cas d'usage
peuvent donc s'appuyer sur eux.

### Fakes, stubs, spies, mocks : la terminologie

Dans ce projet, **fake** (on garde le mot anglais) désigne toute implémentation d'un port écrite
pour les tests : les classes `Fake*`, `InMemory*` et `Recording*` de `tests/fakes.py`. Elles évitent
le réseau, le disque et Siril, et rendent les tests rapides et reproductibles.

Au sens strict, la terminologie courante (G. Meszaros, *xUnit Test Patterns*, reprise par M. Fowler)
distingue cinq « doublures de test » :

| Terme | Ce que c'est |
|---|---|
| dummy | objet passé seulement pour remplir un paramètre, jamais utilisé |
| stub | renvoie des réponses préparées d'avance, sans logique |
| spy | stub qui enregistre aussi les appels reçus, vérifiés ensuite par le test |
| mock | programmé avec les appels attendus et qui échoue lui-même s'ils n'arrivent pas comme prévu (`unittest.mock`, `assert_called_once_with`) |
| fake | vraie implémentation qui fonctionne, mais simplifiée (en mémoire au lieu du disque ou du réseau) |

Nos classes mélangent ces genres. Par exemple :
- `InMemoryArtifactStore` est un fake au sens strict : le dossier de travail fonctionne, dans un dictionnaire.
- `FakeStarCatalog` filtre comme le vrai catalogue (cône, magnitude, tri), sur une liste fixe : fake et spy (`calls`).
- `FakePlateSolver` ne résout rien : il fabrique une WCS d'après l'en-tête. C'est un stub et un spy.
- `FakeImageMeasurer` ne lit aucun pixel : il renvoie des mesures préparées (une par défaut, d'autres pour certains fichiers). C'est un stub et un spy.
- `FakeTrailDetector` ne lit aucun pixel : il renvoie des traînées préparées pour certaines images, ou des échecs. C'est un stub et un spy (`jobs`).
- `FakePhotometer` ne lit aucun pixel non plus : chaque étoile reçoit le même flux, à sa position WCS, avec des marqueurs ou des échecs préparés pour certaines images. C'est un stub et un spy (`calls`, `jobs`).
- `FakeVariableCatalog` filtre des entrées VSX fixes comme le vrai catalogue (cône) : fake et spy (`calls`). `FakeCurvePlotter` et `FakeReportPlotter` ne dessinent rien et renvoient une signature PNG : stubs et spies (`plots`, `figures`).
- `FakeClock` n'a pas d'éphéméride : TDB = UTC + 69,184 s, Terre sur une orbite circulaire. C'est un stub et un spy (`calls`). Le test de contrat vérifie qu'il reste à quelques secondes-lumière de la vraie position.
- `FakeInstallation` décrit un ordinateur imaginaire (Siril, dossiers, serveurs en panne) : stub et spy (`asked`).
- Les `Recording*` sont des spies : ils notent ce qu'on leur demande d'écrire.

**Pas de mock au sens strict, par choix.** Les tests vérifient le résultat (ce qui est écrit, ce qui
est renvoyé, les appels enregistrés), pas la façon d'appeler les ports. Ils restent donc valables quand
on réorganise le code. Les tests de contrat garantissent en plus que chaque fake se comporte comme le
vrai adaptateur. Pour remplacer ponctuellement une bibliothèque tierce, on utilise `monkeypatch` comme
un stub : par exemple `requests.Session.request` dans le test qui fige le comportement de pyvo.

## Configuration

- `adapters/config_loader.py` lit les défauts (`defaults.yaml`), le fichier de l'utilisateur et d'éventuelles surcharges.
- Il produit des `Settings` figés (`domain/settings.py`), avec une dataclass par section. Une clé inconnue, absente ou de mauvais type donne une `SettingsError` en français qui nomme la clé.
- Une fonction reçoit la seule section utile quand une suffit (`MasksSettings`, `MastersSettings`, `MatchingSettings`), sinon `Settings`.
- `Settings.raw`, la configuration fusionnée et jamais modifiée, est écrite telle quelle dans `config.used.yaml` et `provenance.json`. C'est aussi elle que hachent les empreintes de cache.
- Une nouvelle section (par exemple `photometry` au jalon M4) devient une dataclass dans `TYPED_SECTIONS` le jour où du code l'utilise.
- Toute nouvelle clé ou option de commande est décrite pour l'utilisateur dans `docs/CONFIGURATION.md` ou `docs/CLI.md`, et ajoutée à `config.example.yaml`. `tests/architecture/test_documentation.py` échoue sinon.

## Ajouter un jalon (M3 et suivants) : la marche à suivre

Exemple : l'astrométrie (faite au jalon M3 en suivant ces étapes : `domain/astrometry.py`, `domain/stars.py`, `domain/qa/astrometry.py`, `application/astrometry.py`, `adapters/plate_solver.py`, `adapters/star_catalog.py`).
1. **Domaine** : les décisions et les calculs purs, comme la validation d'une solution WCS ou l'échelle attendue à partir de `FOCALLEN` et `XPIXSZ`, avec leurs tests dans `tests/domain/` (hypothesis si la règle s'y prête, voir plus bas).
2. **Port** : `PlateSolver` dans `application/ports.py`, et son fake dans `tests/fakes.py`.
3. **Cas d'usage** : `application/astrometry.py` (cache, provenance, publication via `ArtifactStore`), testé avec les fakes dans `tests/application/`.
4. **Adaptateur** : `adapters/astap.py` (ou astrometry.net), avec un test de contrat fake/réel dans `tests/contracts/`, sous un marqueur s'il faut l'outil installé.
5. **Branchement** : l'étape dans `application/pipeline.py` (`STEPS`, `IMPLEMENTED`, `PipelineServices`) et l'adaptateur dans `cli/bootstrap.py`.
6. **Bout en bout** : étendre `tests/e2e/minisky.py` (WCS synthétique, catalogue CSV synthétique), puis mettre à jour les références avec `pytest --update-golden`, en expliquant le changement dans le commit.

## Tests

| Dossier | Ce qu'on teste | Dépendances |
|---|---|---|
| `tests/domain/` | règles métier, cas limites, propriétés | `builders.py`, sans disque |
| `tests/application/` | orchestration : appels des ports, cache, erreurs | `builders.py` + `fakes.py` |
| `tests/adapters/` | conversion fidèle (FITS, Siril, Markdown, YAML) | `tmp_path`, `fitsgen.py` |
| `tests/contracts/` | le fake se comporte comme le réel | les deux implémentations |
| `tests/e2e/` | la ligne de commande complète sur la mini-session `minisky` (références dans `golden/`) ; données réelles sous `real_data` | Siril sous `siril` |
| `tests/architecture/` | les règles de ce document | analyse `ast` |

- **Couverture** : `tools/check_coverage.sh` est bloquant, avec domaine ≥ 90 % et application ≥ 85 %.
- **Hypothesis**, seulement pour une fonction pure du domaine qui remplit trois conditions :
  - un grand espace d'entrées ;
  - une propriété qui ne réimplémente pas l'algorithme (invariance, partition, aller-retour, bornes) ;
  - une exécution rapide.

  Tout contre-exemple est épinglé avec `@example`.
