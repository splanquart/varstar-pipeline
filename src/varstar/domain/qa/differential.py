"""Zero point check (D1): frames rejected by the « differential » step (clouds, too few comparison stars).

Input: per filter, the frames of ``domain.differential.solve_filter`` (``FrameZeroPoint.to_dict``) and
the label of each group. Pure: no file access.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping, Sequence

from .model import QAItem, sort_items

IMPACT = {
    "zp_drop": "transparence en forte baisse (nuages, buée) : flux faibles et bruités, point zéro douteux",
    "few": "trop peu d'étoiles de comparaison : point zéro mal déterminé",
}
ADVICE = {
    "zp_drop": "vérifier la météo (CLOUDCVR) et le chauffage anti-buée ; ces poses sont écartées des courbes de "
               "lumière",
    "few": "vérifier la mise au point et le cadrage ; abaisser differential.min_comparisons seulement pour un "
           "champ pauvre en étoiles",
}


def _kind(reason: str) -> str:
    return "zp_drop" if "point zéro" in reason else "few"


def differential_checks(frames: Sequence[Mapping[str, Any]], labels: Mapping[str, str]) -> list[QAItem]:
    """One D1 item per group with rejected frames: warning, error when the whole group is rejected."""
    by_group: dict[str, list[Mapping[str, Any]]] = {}
    for f in frames:
        by_group.setdefault(f["group"], []).append(f)
    items = []
    for group, rows in sorted(by_group.items()):
        rejected = [r for r in rows if r["status"] != "ok"]
        if not rejected:
            continue
        why = Counter(_kind(r["reason"]) for r in rejected)
        every = len(rejected) == len(rows)
        what = {"zp_drop": "chute du point zéro", "few": "trop peu de comparaisons"}
        items.append(QAItem(
            "D1", "error" if every else "warning",
            f"{labels.get(group, group)} : {len(rejected)}/{len(rows)} image(s) rejetée(s) par la photométrie "
            "différentielle — " + " ; ".join(f"{what[k]} ({n})" for k, n in why.most_common()),
            sorted(r.get("raw") or r["frame"] for r in rejected),
            "; ".join(IMPACT[k] for k, _ in why.most_common()), " ; ".join(ADVICE[k] for k, _ in why.most_common()),
            {"group": group, "n_rejected": len(rejected), "criteria": dict(why)}))
    return sort_items(items)


def rejected_rows(frames: Sequence[Mapping[str, Any]], labels: Mapping[str, str]) -> list[dict[str, Any]]:
    """Every rejected frame with its reason (qa.md table)."""
    return sorted(({"group": f["group"], "label": labels.get(f["group"], f["group"]), "raw": f.get("raw") or f["frame"],
                    "zp": f.get("zp"), "reason": f["reason"]} for f in frames if f["status"] != "ok"),
                  key=lambda r: (r["group"], r["raw"]))


__all__ = ["differential_checks", "rejected_rows"]
