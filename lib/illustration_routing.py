"""Which unfilled slots become illustrations, and which become text.

THE PROBLEM THIS SOLVES. A `still` slot says what picture the film needs. The
assets stage goes looking for a freely licensed one, and sometimes there is
none — the spring at Ain Musa, a traveller before a wall in the second
century, a scroll that was lost in 1889. Until now the honest answer was an
authored card: a graphic with words on it, where a picture should be. Run #1
came back with a third of its slots as text cards and schematics, and a
twenty-minute film carried by text cards is a slideshow with narration.

THE OWNER'S RULING, 2026-12-17: an unfilled sourced slot is routed to the
ILLUSTRATION class rather than to an authored card, up to twenty per film, so
that a thin-imagery topic gets pictures rather than text.

TWO WAYS TO KNOW A SLOT HAS NO PICTURE, and they arrive at different times:

  * THE ASSETS STAGE RECORDS IT UNFILLED. Measured, after the search.
    `unfilled_reason` or `needs_authoring` on the slot.
  * THE BACKLOG RATES THE TOPIC'S IMAGERY Fair OR Poor. Known before a line
    is written — the Hammarskjöld crash is rated Poor, which is why the
    routing exists at all. On such a film a slot whose fill status is not
    yet known is ALSO a candidate, because the pack has already said the
    pictures are not there. A slot the assets stage has positively FILLED is
    never a candidate, whatever the pack says.

THE CAP IS TWENTY AND THE PRIORITY ORDER IS WHAT SURVIVES IT. Twenty of forty
candidates get pictures; the other twenty get the card they would have got
anyway. The order is the owner's:

  1. HERO MOMENTS FIRST. A hero slot is the one shot in its act the film is
     built around. A text card there is the film apologising.
  2. THEN TIME ON SCREEN. A nine-second hold on a text card is nine seconds
     of reading; a two-second one is a beat.
  3. THEN CARRIES-THE-SENTENCE. A slot with a `claim_id` or `claim_refs` is
     a picture the narration is pointing at, which a card can only describe.

WHAT THIS DOES NOT DECIDE. Whether an illustration is ALLOWED at all is
lib/illustration_spec.allowed() and is asked first: a slot tagged `evidence`
or `stills_of_record` is making a claim about what something looked like, and
no priority order may route a picture into it. The monthly 600-image cap is
lib/pixazo_quota.py and is asked at generation time, not here — this module
plans, and a plan that assumed the quota would answer is a plan that lies.
"""
from __future__ import annotations

from typing import Any, Iterable

import illustration_spec

#: How many illustrations one film may hold. The owner's figure.
#:
#: WHY A PER-FILM CAP AT ALL, given there is a monthly one. A film carried by
#: drawings is a different kind of film and not this one — the scene director
#: says so — and the monthly cap would permit a single film to spend the
#: whole month. Twenty of roughly 150 slots is about an eighth of the
#: picture, which is a film with some illustrations in it.
PER_FILM_CAP = 20

#: What the pack has to say for a slot's unknown fill status to count as
#: unfilled. Anything this does not recognise is thin — see
#: lib/backlog.thin_imagery for why the unknown case fails that way.
THIN_RATINGS = ("fair", "poor")


def is_sourced(slot: dict[str, Any]) -> bool:
    """Does this slot want a real picture?

    A `graphic` slot — a schematic, a timeline, a stat card — was never going
    to hold a photograph, so it is not unfilled; it is finished. Only a slot
    that asked the archive for something can have been refused by it.
    """
    return slot.get("treatment") == "still"


def fill_state(slot: dict[str, Any]) -> str:
    """'unfilled', 'filled' or 'unknown'."""
    if slot.get("unfilled_reason") or slot.get("needs_authoring"):
        return "unfilled"
    if slot.get("path") or slot.get("asset_id"):
        return "filled"
    return "unknown"


def candidate(slot: dict[str, Any], thin_imagery: bool = False
              ) -> tuple[bool, str]:
    """(is this slot a candidate, why / why not)."""
    if not is_sourced(slot):
        return False, "not a sourced slot — a graphic is not unfilled"
    ok, why = illustration_spec.allowed(slot)
    if not ok:
        return False, why
    state = fill_state(slot)
    if state == "filled":
        return False, "the assets stage filled it"
    if state == "unfilled":
        return True, "the assets stage recorded it unfilled"
    if thin_imagery:
        return True, "fill status unknown and the pack rates the imagery thin"
    return False, "fill status unknown and the pack does not rate the "\
                  "imagery thin"


def priority(slot: dict[str, Any]) -> tuple[int, float, int, str]:
    """The sort key. Lower sorts first, so each term is negated.

    `slot_id` last and ascending, so two slots that tie everywhere else come
    out in the order the film plays them rather than in whatever order the
    dict happened to be built.
    """
    carries = bool(slot.get("claim_id") or slot.get("claim_refs"))
    return (0 if slot.get("hero") else 1,
            -float(slot.get("target_hold_seconds") or 0.0),
            0 if carries else 1,
            str(slot.get("slot_id") or ""))


def route(slots: Iterable[dict[str, Any]], thin_imagery: bool = False,
          cap: int = PER_FILM_CAP) -> dict[str, Any]:
    """Which slots become illustrations and which become authored cards."""
    slots = list(slots)
    candidates, passed = [], []
    for slot in slots:
        ok, why = candidate(slot, thin_imagery)
        (candidates if ok else passed).append({"slot_id": slot.get("slot_id"),
                                               "why": why, "slot": slot})
    candidates.sort(key=lambda row: priority(row["slot"]))
    chosen = candidates[:cap]
    overflow = candidates[cap:]
    return {
        "cap": cap,
        "thin_imagery": thin_imagery,
        "candidates": len(candidates),
        "illustration": [row["slot_id"] for row in chosen],
        "authored_card": [row["slot_id"] for row in overflow],
        "not_a_candidate": [{"slot_id": row["slot_id"], "why": row["why"]}
                            for row in passed],
        "why_chosen": [{"slot_id": row["slot_id"], "why": row["why"],
                        "hero": bool(row["slot"].get("hero")),
                        "hold_seconds": row["slot"].get("target_hold_seconds"),
                        "carries": bool(row["slot"].get("claim_id")
                                        or row["slot"].get("claim_refs"))}
                       for row in chosen],
        # NAMED, not inferred from an empty list. A film where the cap bit
        # and a film where nothing was unfilled both produce twenty
        # illustrations and no overflow only in the second case, and the
        # difference matters when somebody asks why a card is on screen.
        "cap_bit": len(overflow) > 0,
    }
