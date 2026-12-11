"""Appraisal rules: lines that must go to a human instead of being auto-priced. Pure functions, unit-tested."""
from __future__ import annotations

import re

RARITY_WORDS = re.compile(r"\b(signed|autograph|inscribed|first edition|1st edition|limited edition|numbered|"
                          r"leather|gilt|antiquarian|folio society|association copy)\b", re.I)
OLD_YEAR = 1950
USER_FLAGS = {"first_edition", "signed", "rare", "is_original", "valuable"}


def book_appraisal_reasons(spine: dict, candidate: dict | None, user_kinds: set[str], price: float | None,
                           threshold: float) -> list[str]:
    reasons = []
    cues = f"{spine.get('rarity_cues', '')} {spine.get('spine_text', '')}"
    if RARITY_WORDS.search(cues):
        reasons.append(f"visible rarity cue: {RARITY_WORDS.search(cues).group(0)}")
    hit = user_kinds & USER_FLAGS
    if hit:
        reasons.append(f"policyholder stated: {', '.join(sorted(hit))}")
    if candidate:
        m = re.match(r"(\d{4})", candidate.get("published", "") or "")
        if m and int(m.group(1)) < OLD_YEAR:
            # first publication before 1950 does not make a modern reprint rare, but an old copy might be;
            # only flag when the edition itself is confirmed old
            if candidate.get("_edition_confirmed"):
                reasons.append(f"confirmed edition published {m.group(1)} (before {OLD_YEAR})")
    if price is not None and price >= threshold:
        reasons.append(f"market price {price:.2f} at or above appraisal threshold {threshold:.0f}")
    return reasons


def item_needs_appraisal(category: str, user_kinds: set[str]) -> str | None:
    if category == "art":
        if "is_print" in user_kinds:
            return None
        return "art defaults to appraisal unless the policyholder confirms it is a print"
    if user_kinds & {"is_original", "valuable", "antique"}:
        return "policyholder described the item as original/valuable/antique"
    return None
