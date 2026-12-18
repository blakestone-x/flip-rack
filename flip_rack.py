"""Plan a small two-sided card batch that shares a drying rack."""

import argparse
from dataclasses import dataclass, replace
from functools import lru_cache
import json
from pathlib import Path
import re
import sys


FRONT, BACK, WAIT = "front", "back", "wait"


@dataclass(frozen=True)
class Batch:
    cards: int
    slots: int
    front_work: int
    front_hold: int
    back_work: int
    back_hold: int


@dataclass(frozen=True)
class Rack:
    blanks: int
    # Relative time to flip (front), or to release (back). Same-stage slots
    # are interchangeable in the solver; replay assigns numbered positions.
    fronts: tuple[int, ...] = ()
    backs: tuple[int, ...] = ()


def strict_object(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate JSON field in snapshot")
    return record


def read_snapshot(path):
    info = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=strict_object)
    if not isinstance(info, dict) or set(info) != {"blank_cards", "slots"}:
        raise ValueError("snapshot requires blank_cards and slots")
    blanks, slots = info["blank_cards"], info["slots"]
    if type(blanks) is not int or not 0 <= blanks <= 8:
        raise ValueError("snapshot blank_cards must be an integer from 0 to 8")
    if not isinstance(slots, list) or not 1 <= len(slots) <= 3:
        raise ValueError("snapshot slots must list 1 to 3 physical positions")
    occupied = {}
    identifiers = set()
    for number, row in enumerate(slots, 1):
        if row is None:
            continue
        if not isinstance(row, dict) or set(row) != {"id", "side", "remaining"}:
            raise ValueError(f"slot {number}: expected null or an object with id, side, remaining")
        label, side, remain = row["id"], row["side"], row["remaining"]
        if (not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,23}", label)
                or label.startswith("new-")):
            raise ValueError(f"slot {number}: invalid card ID; new- is reserved for blanks")
        if label in identifiers:
            raise ValueError(f"slot {number}: duplicate card ID")
        if side not in (FRONT, BACK) or type(remain) is not int or not 0 <= remain <= 60:
            raise ValueError(f"slot {number}: expected front/back and 0 to 60 whole minutes remaining")
        if side == BACK and remain == 0:
            raise ValueError(f"slot {number}: unload completed cards and mark the slot null")
        identifiers.add(label)
        occupied[number] = (label, side, remain)
    if blanks + len(occupied) > 8:
        raise ValueError("snapshot has more than 8 unfinished cards")
    rack = Rack(blanks, tuple(sorted(r for _, k, r in occupied.values() if k == FRONT)),
                tuple(sorted(r for _, k, r in occupied.values() if k == BACK)))
    return len(slots), rack, occupied


def elapse(blanks, fronts, backs, duration):
    return Rack(blanks, tuple(sorted(max(0, n - duration) for n in fronts)),
                tuple(sorted(n - duration for n in backs if n > duration)))


def choices(batch, rack):
    """Yield the actions available now, plus waiting for the next rack change."""
    if rack.blanks and len(rack.fronts) + len(rack.backs) < batch.slots:
        elapsed = batch.front_work
        yield FRONT, elapsed, elapse(rack.blanks - 1,
                                     (*rack.fronts, elapsed + batch.front_hold), rack.backs, elapsed)
    if rack.fronts and not rack.fronts[0]:
        elapsed = batch.back_work
        yield BACK, elapsed, elapse(rack.blanks, rack.fronts[1:],
                                   (*rack.backs, elapsed + batch.back_hold), elapsed)
    next_events = [n for n in (*rack.fronts, *rack.backs) if n]
    if next_events:
        elapsed = min(next_events)
        yield WAIT, elapsed, elapse(rack.blanks, rack.fronts, rack.backs, elapsed)


def schedule(batch, initial=None):
    """Return earliest finishing time and recipe, using an exact bounded search."""
    @lru_cache(maxsize=None)
    def solve(rack):
        if not rack.blanks and not rack.fronts:
            elapsed = max(rack.backs, default=0)
            return elapsed, ((WAIT, elapsed),) if elapsed else ()
        candidates = []
        for action, elapsed, next_rack in choices(batch, rack):
            rest, next_actions = solve(next_rack)
            candidates.append((elapsed + rest, ((action, elapsed), *next_actions)))
        # Stable ties keep the first emitted action: front, back, then wait.
        return min(candidates, key=lambda candidate: candidate[0])
    return solve(Rack(batch.cards) if initial is None else initial)


def by_deadline(batch, deadline, initial=None):
    """Maximize new blanks, retaining the earliest plan for mandatory work."""
    def plan(count):
        candidate = replace(batch, cards=count)
        rack = replace(initial, blanks=count) if initial is not None else None
        return candidate, *schedule(candidate, rack)

    best = plan(0)
    if best[1] > deadline:
        return best  # Existing cards alone are already too late.
    low, high = 1, initial.blanks if initial is not None else batch.cards
    while low <= high:
        count = (low + high) // 2
        result = plan(count)
        if result[1] <= deadline:
            best = result
            low = count + 1
        else:
            high = count - 1
    return best


def greedy(batch, preferred, initial=None):
    """Baseline: work whenever possible, favor one side if both are ready."""
    rack, elapsed = (Rack(batch.cards) if initial is None else initial), 0
    while rack.blanks or rack.fronts:
        options = list(choices(batch, rack))
        _, duration, rack = min(options, key=lambda c: (c[0] == WAIT, c[0] != preferred))
        elapsed += duration
    return elapsed + max(rack.backs, default=0)


def print_plan(batch, finish, recipe, initial=None, occupied=None):
    if initial is None:
        print(f"All cards dry by minute {finish} in this model.")
    elif not recipe:
        print("No unfinished cards in this snapshot.")
        return
    else:
        print(f"Remaining batch dry by minute {finish} from snapshot (modeled).")
    print(f"Simple rule baselines: fronts first {greedy(batch, FRONT, initial)} min; "
          f"flip ready cards first {greedy(batch, BACK, initial)} min.")
    print("  MINUTES  ACTION")
    rack = {} if occupied is None else occupied.copy()
    next_card = 1
    now = 0
    release = [(r, card, slot) for slot, (card, side, r) in rack.items() if side == BACK]

    dash, arrow = "–", "→"
    try:
        (dash + arrow).encode(sys.stdout.encoding or "ascii")
    except UnicodeEncodeError:
        dash, arrow = "-", "->"

    def line(start, end, action):
        print(f"  {start:>3}{dash}{end:<3}  {action}")

    for action, elapsed in recipe:
        # The model treats completed cards as immediately removable. Before
        # reusing a slot, set aside any card shown as dry in the release list.
        rack = {pos: row for pos, row in rack.items()
                if row[1] == FRONT or row[2] > now}
        end = now + elapsed
        if action == FRONT:
            slot = next(i for i in range(1, batch.slots + 1) if i not in rack)
            card = next_card if initial is None else f"new-{next_card}"
            rack[slot] = (card, FRONT, end + batch.front_hold)
            line(now, end, f"Front of card {card} {arrow} slot {slot}")
            next_card += 1
        elif action == BACK:
            slot = min(pos for pos, (_, side, available) in rack.items()
                       if side == FRONT and available <= now)
            card = rack[slot][0]
            rack[slot] = (card, BACK, end + batch.back_hold)
            release.append((end + batch.back_hold, card, slot))
            line(now, end, f"Flip and stamp card {card} back {arrow} same slot {slot}")
        else:
            line(now, end, "Wait for the rack")
        now = end
    print("Dry and removable: " + "; ".join(
        f"minute {t} card {card} (slot {slot})" for t, card, slot in sorted(release)) + ".")


def bounded(low, high):
    def check(raw):
        try:
            value = int(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("expected whole minutes or a whole count") from exc
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"expected {low} to {high}")
        return value
    return check


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--cards", type=bounded(1, 8),
                    help="batch size, or available card count with --deadline")
    ap.add_argument("--slots", type=bounded(1, 3))
    ap.add_argument("--front-work", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--front-hold", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--back-work", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--back-hold", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--deadline", type=int, metavar="MIN",
                    help="plan as many available cards as can be dry by this elapsed minute")
    ap.add_argument("--resume", type=Path, metavar="JSON",
                    help="resume an idle snapshot instead of starting an empty rack")
    args = ap.parse_args()
    opts = vars(args)
    deadline = opts.pop("deadline")
    resume = opts.pop("resume")
    if deadline is not None and deadline < 0:
        ap.error("--deadline must be a nonnegative whole minute")
    if resume is not None:
        if opts["cards"] is not None or opts["slots"] is not None:
            ap.error("--resume cannot be combined with --cards or --slots")
        try:
            opts["slots"], initial, occupied = read_snapshot(resume)
        except (OSError, ValueError, RecursionError) as exc:
            ap.error(str(exc))
        opts["cards"] = initial.blanks
        batch = Batch(**opts)
        if deadline is None:
            print_plan(batch, *schedule(batch, initial), initial, occupied)
            return
        planned, finish, recipe = by_deadline(batch, deadline, initial)
        print(f"Deadline: minute {deadline} from snapshot | Start {planned.cards} of "
              f"{initial.blanks} remaining blanks; finish all {len(occupied)} occupied cards.")
        if finish > deadline:
            print("Already occupied cards cannot all finish by the deadline; no new blanks scheduled.")
        print_plan(planned, finish, recipe, replace(initial, blanks=planned.cards), occupied)
        return
    if opts["cards"] is None or opts["slots"] is None:
        ap.error("--cards and --slots are required unless using --resume")
    batch = Batch(**opts)
    if deadline is None:
        print_plan(batch, *schedule(batch))
        return
    planned, finish, recipe = by_deadline(batch, deadline)
    print(f"Deadline: minute {deadline} | Plan {planned.cards} of {batch.cards} available cards.")
    if planned.cards:
        print_plan(planned, finish, recipe)
    else:
        print("No card can finish both holds by the deadline; no work scheduled.")


if __name__ == "__main__":
    main()
