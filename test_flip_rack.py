from itertools import product
from pathlib import Path
import subprocess
import sys
import unittest

from flip_rack import Batch, FRONT, BACK, WAIT, schedule


ROOT = Path(__file__).resolve().parent
DEMO = Batch(5, 2, 1, 2, 2, 1)


def oracle(batch):
    """Enumerate minute ticks, tracking the worker and every physical rack slot."""
    states = {(batch.cards, 0, (None,) * batch.slots)}
    serial = batch.cards * (batch.front_work + batch.front_hold + batch.back_work + batch.back_hold)
    for minute in range(serial + 1):
        following = set()
        for blanks, operator_free, slots in states:
            slots = tuple(None if r and r[0] == "done" and r[1] <= minute else r for r in slots)
            if not blanks and not any(slots):
                return minute
            following.add((blanks, operator_free, slots))
            if minute < operator_free:
                continue
            for position, occupant in enumerate(slots):
                updated = list(slots)
                if occupant is None and blanks:
                    free = minute + batch.front_work
                    updated[position] = ("turn", free + batch.front_hold)
                    following.add((blanks - 1, free, tuple(updated)))
                elif occupant and occupant[0] == "turn" and occupant[1] <= minute:
                    free = minute + batch.back_work
                    updated[position] = ("done", free + batch.back_hold)
                    following.add((blanks, free, tuple(updated)))
        states = following
    raise AssertionError("serial upper bound exhausted")


def check_recipe(test, batch, total, recipe):
    time = 0
    rack = [None] * batch.slots
    counts = {FRONT: 0, BACK: 0}
    finishes = []
    for action, elapsed in recipe:
        rack = [None if r and r[0] == BACK and r[1] <= time else r for r in rack]
        if action == FRONT:
            test.assertIn(None, rack)
            test.assertEqual(elapsed, batch.front_work)
            rack[rack.index(None)] = (FRONT, time + elapsed + batch.front_hold)
            counts[FRONT] += 1
        elif action == BACK:
            eligible = [i for i, r in enumerate(rack) if r and r[0] == FRONT and r[1] <= time]
            test.assertTrue(eligible)
            test.assertEqual(elapsed, batch.back_work)
            finish = time + elapsed + batch.back_hold
            rack[eligible[0]] = (BACK, finish)
            finishes.append(finish)
            counts[BACK] += 1
        else:
            test.assertEqual(action, WAIT)
            test.assertGreater(elapsed, 0)
        time += elapsed
    test.assertEqual(counts, {FRONT: batch.cards, BACK: batch.cards})
    test.assertEqual(total, time)
    test.assertEqual(total, max(finishes))


class EndToEnd(unittest.TestCase):
    def cli(self, code, *args):
        result = subprocess.run([sys.executable, "-X", "utf8", ROOT / "flip_rack.py", *args],
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, code, result)
        return result

    def test_demo_beats_both_greedy_policies(self):
        args = ("--cards", "5", "--slots", "2", "--front-work", "1", "--front-hold", "2",
                "--back-work", "2", "--back-hold", "1")
        out = self.cli(0, *args).stdout
        self.assertIn("All cards dry by minute 19", out)
        self.assertIn("fronts first 20 min; flip ready cards first 20 min", out)
        self.assertIn("Flip and stamp card 4 back → same slot 2", out)
        self.assertIn("minute 19 card 5 (slot 1)", out)
        self.assertEqual(self.cli(0, *args).stdout, out)
        self.assertEqual(oracle(DEMO), 19)
        check_recipe(self, DEMO, *schedule(DEMO))

    def test_one_slot_cannot_release_before_both_holds(self):
        args = ("--cards", "2", "--slots", "1", "--front-work", "2", "--front-hold", "3",
                "--back-work", "4", "--back-hold", "5")
        out = self.cli(0, *args).stdout
        self.assertIn("minute 28", out)
        self.assertIn("14–16   Front of card 2 → slot 1", out)
        self.assertIn("minute 14 card 1 (slot 1)", out)

    def test_bounds_and_missing_input_fail_without_result(self):
        args = ["--cards", "5", "--slots", "2", "--front-work", "1", "--front-hold", "2",
                "--back-work", "2", "--back-hold", "1"]
        for i, value in ((1, "9"), (3, "4"), (5, "0"), (7, "0"), (9, "1.5"), (11, "61")):
            updated = args.copy()
            updated[i] = value
            with self.subTest(args=updated):
                result = self.cli(2, *updated)
                self.assertEqual(result.stdout, "")
                self.assertIn("error:", result.stderr)
        self.assertEqual(self.cli(2, *args[:-2]).stdout, "")


class Correctness(unittest.TestCase):
    def test_all_96_small_batches_match_independent_minute_oracle(self):
        for limits in product((1, 2, 3), *([(1, 2)] * 5)):
            batch = Batch(*limits)
            with self.subTest(batch=batch):
                total, actions = schedule(batch)
                self.assertEqual(total, oracle(batch))
                check_recipe(self, batch, total, actions)
