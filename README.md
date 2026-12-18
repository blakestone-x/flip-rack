# Flip Rack

Plan a small run of two-sided hand-stamped cards when there are only a few
drying spots. Flip Rack tells you when to start a front, flip a ready card,
or wait for a slot. Sometimes neither “do all the fronts” nor “always flip
the next card” is the fastest way to finish.

## Try it

Python 3.10+; no packages or network.

```sh
python3 flip_rack.py --cards 5 --slots 2 --front-work 1 --front-hold 2 --back-work 2 --back-hold 1
```

```text
All cards dry by minute 19 in this model.
Simple rule baselines: fronts first 20 min; flip ready cards first 20 min.
```

The full output is a numbered-slot work card, with a separate list of when
each finished card is removable. In this invented example, at minute 12
card 4 is already eligible to flip. The faster plan waits one minute to
free slot 1 and stamp card 5's front, then flips card 4 while card 5 waits.

## Start from a deadline

Add `--deadline 18` to the example to find the most cards that can complete
both drying holds by minute 18. It plans 4 of the 5 available cards and
leaves the fifth unstarted. At `--deadline 19` all 5 fit.

With this option, `--cards` is the stock limit and the deadline is a
nonnegative whole minute counted from the start. Finishing exactly at that
minute qualifies. A plan of zero cards is valid and prints no work steps.
The tool checks the largest feasible count and uses its earliest-finishing
schedule. Removing work from a feasible batch can only free time and slots,
so if a count cannot make the deadline, no larger count can either.

## Pick up after an interruption

If the plan slips, wait until no stamping operation is in progress, then
record what's on the rack and how much hold time each card has left:

```json
{
  "blank_cards": 1,
  "slots": [
    {"id": "C3", "side": "back", "remaining": 1},
    {"id": "C4", "side": "front", "remaining": 0}
  ]
}
```

```sh
python3 flip_rack.py --resume examples/resume.json --front-work 1 --front-hold 2 --back-work 2 --back-hold 1
```

In this fictional snapshot, C4 can be turned now, but the fastest plan
waits one minute for C3's slot, starts the last blank, then turns C4.
The batch is done in 7 modeled minutes from the snapshot, rather than
8 if you always work on the first available side.

- Minute zero is the time of the snapshot, not the start of the job.
  The operator must be idle. Include only unfinished work.
- List physical rack slots in order (1 to 3), using `null` for empty spots.
  Give each occupied position a distinct, case-sensitive card ID. Use
  1 to 24 ASCII letters, digits, hyphens or underscores, starting with a
  letter or digit. IDs starting with `new-` are reserved for the remaining
  blanks.
- Enter whole minutes remaining, not total elapsed time. A front with
  zero remaining is ready to turn. If a back is ready to remove, unload
  it before taking the snapshot and record that slot as empty. Check
  the actual card first; the timer doesn't detect dryness.
- The four work/hold flags apply to future stamping and holds. A current
  hold uses its given remaining time. Blank cards plus occupied slots
  cannot exceed eight cards.
- Don't use `--cards` or `--slots` with `--resume`. Without a deadline,
  the plan finishes all unfinished cards in the snapshot.
- Add `--deadline` to leave some remaining blanks unstarted while still
  finishing every occupied card. Count the deadline from the snapshot.
  In the example, `--deadline 6` finishes C3 and C4, but starts no blank.
  If the occupied cards alone cannot make the deadline, the tool says so
  and shows their earliest completion plan without starting any blanks.

## What the model assumes

- **One maker** does one front or flip-and-back operation at a time. All
  future operations use the same supplied durations. In a fresh batch all
  cards start blank; in a resumed batch the snapshot describes the rack
  at minute zero.
- A card reserves its slot when front work **starts**, even though you
  haven't placed it yet. It holds that slot through front work, front
  dwell, flip and back work, and back dwell. There is no overflow surface.
- An operation can't be interrupted. The front timer starts at the **end**
  of front work; the back timer starts at the **end** of back work.
- A card is eligible to unload after its back hold. Unloading is modeled
  as taking **zero time**; clear the slot before reusing it. If that takes
  meaningful effort, this model is not an exact fit for your process.
- Limits: 1–8 cards, 1–3 slots, and each time is 1–60 whole minutes.
  Valid runs exit 0. Invalid or out-of-scope inputs exit 2 without a plan.

The tool does not estimate drying, inspect materials, or claim that a card
is actually dry. The numbers above are fictional, not recommended drying
times. Supply your own observed work times and suitable dwell times, and
check each face is ready before touching it. Setup, cleanup, changeovers,
and physical drying variability are outside the model.

## Why the schedule is exact here

For each state, the solver tries stamping a front, flipping a ready card,
or waiting for the next change in the rack. Between rack changes, starting
an eligible operation earlier cannot make the rack finish later: no other
operation happens during that idle gap, and any hold it starts ends
earlier. That means the search can skip idle times that aren't rack changes.
Equivalent slots are interchangeable during the search; the printed plan
assigns the lowest eligible slot number. Exact ties prefer an immediate
front, then an immediate back, then a wait.

## Test

```sh
python3 -m unittest -v
```

Tests replay plans and compare the exact finish with a separate,
minute-by-minute search across 96 small batches.

MIT licensed.
