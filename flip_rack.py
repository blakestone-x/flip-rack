"""Plan a small two-sided card batch that shares a drying rack."""

import argparse
from dataclasses import dataclass, replace
from functools import lru_cache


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


def schedule(batch):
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
    return solve(Rack(batch.cards))


def by_deadline(batch, deadline):
    """Return the largest complete batch and its earliest-finish recipe."""
    low, high = 1, batch.cards
    best = replace(batch, cards=0), 0, ()
    while low <= high:
        count = (low + high) // 2
        candidate = replace(batch, cards=count)
        finish, recipe = schedule(candidate)
        if finish <= deadline:
            best = candidate, finish, recipe
            low = count + 1
        else:
            high = count - 1
    return best


def greedy(batch, preferred):
    """Baseline: work whenever possible, favor one side if both are ready."""
    rack, elapsed = Rack(batch.cards), 0
    while rack.blanks or rack.fronts:
        options = list(choices(batch, rack))
        _, duration, rack = min(options, key=lambda c: (c[0] == WAIT, c[0] != preferred))
        elapsed += duration
    return elapsed + max(rack.backs, default=0)


def print_plan(batch, finish, recipe):
    print(f"All cards dry by minute {finish} in this model.")
    print(f"Simple rule baselines: fronts first {greedy(batch, FRONT)} min; "
          f"flip ready cards first {greedy(batch, BACK)} min.")
    print("  MINUTES  ACTION")
    rack = {}
    next_card = 1
    now = 0
    release = []

    def line(start, end, action):
        print(f"  {start:>3}–{end:<3}  {action}")

    for action, elapsed in recipe:
        # The model treats completed cards as immediately removable. Before
        # reusing a slot, set aside any card shown as dry in the release list.
        rack = {pos: row for pos, row in rack.items()
                if row[1] == FRONT or row[2] > now}
        end = now + elapsed
        if action == FRONT:
            slot = next(i for i in range(1, batch.slots + 1) if i not in rack)
            rack[slot] = (next_card, FRONT, end + batch.front_hold)
            line(now, end, f"Front of card {next_card} → slot {slot}")
            next_card += 1
        elif action == BACK:
            slot = min(pos for pos, (_, side, available) in rack.items()
                       if side == FRONT and available <= now)
            card = rack[slot][0]
            rack[slot] = (card, BACK, end + batch.back_hold)
            release.append((end + batch.back_hold, card, slot))
            line(now, end, f"Flip and stamp card {card} back → same slot {slot}")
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
    ap.add_argument("--cards", type=bounded(1, 8), required=True,
                    help="batch size, or available card count with --deadline")
    ap.add_argument("--slots", type=bounded(1, 3), required=True)
    ap.add_argument("--front-work", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--front-hold", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--back-work", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--back-hold", type=bounded(1, 60), required=True, metavar="MIN")
    ap.add_argument("--deadline", type=int, metavar="MIN",
                    help="plan as many available cards as can be dry by this elapsed minute")
    args = ap.parse_args()
    opts = vars(args)
    deadline = opts.pop("deadline")
    if deadline is not None and deadline < 0:
        ap.error("--deadline must be a nonnegative whole minute")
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
