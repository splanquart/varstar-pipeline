"""Image quality check (P6): images to set aside before the photometry.

Input: the judged groups of ``domain.quality.judge_group`` (one row per calibrated image, with
its findings). Rejections and mere flags are both reported, with the files, the likely impact
and an advice for the next session. Pure: no file access.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping, Sequence

from .model import QAItem, sort_items

IMPACT = {
    "fwhm": "étoiles étalées : ouvertures plus grandes, plus de ciel et de voisines dans la mesure",
    "stars": "transparence en baisse : flux faibles et bruités, point zéro instable",
    "background": "bruit du ciel plus fort, gradients : étoiles faibles perdues, fond local moins sûr",
    "saturation": "étoiles brillantes inutilisables, fond saturé par endroits",
    "elongation": "étoiles allongées : flux tronqué par une ouverture circulaire, voisines mélangées",
    "no_stars": "aucune étoile mesurable : image inutilisable",
    "error": "image inutilisable",
}
ADVICE = {
    "fwhm": "refaire l'autofocus en cours de nuit (changement de température, de filtre) ; surveiller le seeing "
            "et le vent",
    "stars": "nuages ou buée : vérifier la météo (CLOUDCVR) et le chauffage anti-buée ; écarter ces poses",
    "background": "éviter la Lune et l'aube (N.I.N.A. : conditions d'arrêt sur l'altitude du Soleil, contraintes "
                  "lunaires) ; vérifier l'éclairage parasite",
    "saturation": "raccourcir la pose si le fond monte (aube) ; sinon, les étoiles brillantes sont marquées à "
                  "la photométrie",
    "elongation": "vérifier le suivi et le guidage (équilibrage, vent, flexion) ; écarter ces poses si l'ellipticité "
                  "dépasse le seuil",
    "no_stars": "vérifier la mise au point, les nuages et la buée",
    "error": "vérifier le fichier calibré (relancer l'étape « calibrate »)",
}
WHAT = {"fwhm": "FWHM trop forte", "stars": "trop peu d'étoiles", "background": "fond de ciel anormal",
        "saturation": "fraction saturée", "elongation": "étoiles allongées (traînées)",
        "no_stars": "aucune étoile mesurable", "error": "mesure impossible"}


def _label(g: Mapping[str, Any]) -> str:
    return g["label"]


def quality_checks(groups: Sequence[Mapping[str, Any]]) -> list[QAItem]:
    """``groups``: {key, label, judged (``judge_group`` result)}; one P6 item per group and finding kind."""
    items: list[QAItem] = []
    for g in groups:
        judged = g["judged"]
        rows = judged["images"]
        measured = {raw: r for raw, r in rows.items() if r["status"] != "unsolved"}
        rejected = {raw: r for raw, r in measured.items() if r["status"] == "rejected"}
        if rejected:
            why = Counter(c for r in rejected.values() for c in r["rejected_by"])
            every = len(rejected) == len(measured)
            items.append(QAItem(
                "P6", "error" if every else "warning",
                f"{_label(g)} : {len(rejected)}/{len(measured)} image(s) écartée(s) avant la photométrie — "
                + " ; ".join(f"{WHAT[c]} ({n})" for c, n in why.most_common()),
                sorted(rejected), "; ".join(IMPACT[c] for c, _ in why.most_common()),
                " ; ".join(ADVICE[c] for c, _ in why.most_common()),
                {"group": g["key"], "n_rejected": len(rejected), "criteria": dict(why)}))
        # Findings that do not reject (not in quality.reject_on): flagged, the images are kept.
        flagged = Counter(c for r in measured.values() for c in r["findings"] if c not in r["rejected_by"])
        for c, n in sorted(flagged.items()):
            files = sorted(raw for raw, r in measured.items() if c in r["findings"] and c not in r["rejected_by"])
            worst = _worst(c, [measured[f] for f in files])
            items.append(QAItem(
                "P6", "warning",
                f"{_label(g)} : {WHAT[c]} sur {n}/{len(measured)} image(s) ({worst}) — gardée(s) : ajouter « {c} » "
                "à quality.reject_on pour les écarter", files, IMPACT[c], ADVICE[c],
                {"group": g["key"], "criterion": c, "n": n}))
    return sort_items(items)


def _worst(criterion: str, rows: Sequence[Mapping[str, Any]]) -> str:
    if criterion == "background":
        return f"jusqu'à {max(r['background_adu'] for r in rows):.0f} ADU"
    if criterion == "saturation":
        return f"jusqu'à {100 * max(r['saturated_frac'] for r in rows):.3f} % de pixels"
    if criterion == "elongation":
        return f"ellipticité jusqu'à {max(r['ellipticity'] for r in rows):.2f}"
    if criterion == "fwhm":
        return f"FWHM jusqu'à {max(r['fwhm_px'] for r in rows):.2f} px"
    return f"jusqu'à {min(r['n_stars'] for r in rows)} étoiles seulement"


def rejected_rows(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every rejected image with its reasons (qa.md table)."""
    out = []
    for g in groups:
        for raw, r in g["judged"]["images"].items():
            if r["status"] == "rejected":
                out.append({"group": g["key"], "label": g["label"], "raw": raw, "time": r.get("time"),
                            "reasons": [reason for c, reason in zip(r["findings"], r["reasons"])
                                        if c in r["rejected_by"]]})
    return sorted(out, key=lambda r: (r["group"], r["time"] or "", r["raw"]))


__all__ = ["quality_checks", "rejected_rows"]
