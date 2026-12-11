"""Stage 9: totals and review queue. Pure code, no model involved. Totals are always recomputed from the
lines, so any figure in the report can be traced to the lines that make it up."""
from __future__ import annotations

from .schema import Book, ClaimPacket, Item, ReviewEntry, Totals


def compute_totals(books: list[Book], items: list[Item]) -> Totals:
    t = Totals()
    t.book_count = len(books)
    t.books_identified = sum(1 for b in books if b.status == "identified")
    t.books_unidentified = sum(1 for b in books if b.status == "unidentified")
    t.books_needs_appraisal = sum(1 for b in books if b.status == "needs_appraisal")
    t.shelf_run_m = round(shelf_run_cm(books) / 100, 2)

    excluded = 0
    for b in books:
        priced = False
        if b.status != "needs_appraisal" and b.replacement_cost.amount is not None:
            t.books_replacement_cost += b.replacement_cost.amount
            priced = True
        if b.status != "needs_appraisal" and b.used_value.amount is not None:
            t.books_used_value += b.used_value.amount
            priced = True
        if not priced:
            excluded += 1
    for it in items:
        if it.status in ("priced", "range") and it.replacement_cost.low is not None and it.replacement_cost.high is not None:
            t.items_replacement_cost_low += it.replacement_cost.low
            t.items_replacement_cost_high += it.replacement_cost.high
        else:
            excluded += 1
        if it.status == "needs_appraisal":
            t.items_needs_appraisal += 1
    t.excluded_from_totals = excluded
    for k in ("books_replacement_cost", "books_used_value", "items_replacement_cost_low", "items_replacement_cost_high"):
        setattr(t, k, round(getattr(t, k), 2))
    return t


def shelf_run_cm(books: list[Book]) -> float:
    """Linear shelf length occupied. Upright books: sum of thickness. Flat books: books in the same stack
    (same shelf, consecutive flat positions) take up one footprint = the longest spine in the stack."""
    run = 0.0
    by_shelf: dict[str, list[Book]] = {}
    for b in books:
        by_shelf.setdefault(b.shelf, []).append(b)
    for shelf_books in by_shelf.values():
        stack: list[Book] = []
        for b in sorted(shelf_books, key=lambda x: x.position) + [None]:  # sentinel flushes last stack
            if b is not None and b.orientation == "horizontal":
                stack.append(b)
                continue
            if stack:
                run += max((s.spine_height_cm or 0) for s in stack)
                stack = []
            if b is not None and b.spine_thickness_cm:
                run += b.spine_thickness_cm
    return run


def review_queue(packet: ClaimPacket, extra: list[ReviewEntry]) -> list[ReviewEntry]:
    q: list[ReviewEntry] = list(extra)
    for b in packet.books:
        if b.status == "unidentified":
            q.append(ReviewEntry(ref_id=b.id, reason="spine not identified" + (f" (read: '{b.spine_text}')" if b.spine_text else "")))
        if b.status == "identified" and b.id_confidence < 0.85:
            q.append(ReviewEntry(ref_id=b.id, reason=f"low identification confidence {b.id_confidence:.2f}"))
        if b.status == "identified" and b.replacement_cost.amount is None:
            q.append(ReviewEntry(ref_id=b.id, reason="no replacement price found; excluded from totals"))
        if b.status == "identified" and b.used_value.amount is None:
            q.append(ReviewEntry(ref_id=b.id, reason="no used-market price found; excluded from used total"))
        if (b.used_value.amount is not None and b.replacement_cost.amount is not None
                and b.used_value.amount > b.replacement_cost.amount):
            q.append(ReviewEntry(ref_id=b.id, reason=f"used value {b.used_value.amount:.2f} is above the new price "
                                 f"{b.replacement_cost.amount:.2f} (few or atypical used listings); check before paying"))
        if b.used_value.sample_size and b.used_value.sample_size < 3:
            q.append(ReviewEntry(ref_id=b.id, reason=f"used value from only {b.used_value.sample_size} listing(s)"))
        if b.replacement_cost.converted or b.used_value.converted:
            q.append(ReviewEntry(ref_id=b.id, reason="price converted from another market"))
        if b.spine_height_cm is None:
            q.append(ReviewEntry(ref_id=b.id, reason="no metric scale for any frame showing this book; dimensions empty"))
        elif b.scale_source.startswith("format_prior"):  # may carry a calibration note after it
            q.append(ReviewEntry(ref_id=b.id, reason="dimensions from standard-format assumption only"))
    for it in packet.items:
        if it.status == "unpriced":
            q.append(ReviewEntry(ref_id=it.id, reason="no replacement price found; excluded from totals"))
        if it.confidence < 0.6:
            q.append(ReviewEntry(ref_id=it.id, reason=f"low detection confidence {it.confidence:.2f}"))
    if packet.room.confidence < 0.6:
        q.append(ReviewEntry(ref_id="room", reason=f"room measurement confidence {packet.room.confidence:.2f}: {packet.room.shape_note}"))
    return q
