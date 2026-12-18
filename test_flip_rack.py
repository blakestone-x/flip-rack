from dataclasses import replace
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from flip_rack import Batch, Rack, FRONT, BACK, WAIT, by_deadline, schedule


ROOT = Path(__file__).resolve().parent
DEMO = Batch(5, 2, 1, 2, 2, 1)


def oracle(batch, occupied=None):
    """Enumerate minute ticks, tracking the worker and every physical rack slot."""
    initial = (None,) * batch.slots if occupied is None else occupied
    states = {(batch.cards, 0, initial)}
    serial = (batch.cards + sum(r is not None for r in initial)) * (
        batch.front_work + batch.front_hold + batch.back_work + batch.back_hold
    ) + max((r[1] for r in initial if r is not None), default=0)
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

    def test_deadline_caps_plan_and_includes_exact_finish(self):
        args = ("--cards", "5", "--slots", "2", "--front-work", "1", "--front-hold", "2",
                "--back-work", "2", "--back-hold", "1")
        for deadline, count in ((0, 0), (5, 0), (6, 1), (18, 4), (19, 5), (2000, 5)):
            with self.subTest(deadline=deadline):
                out = self.cli(0, *args, "--deadline", str(deadline)).stdout
                header = f"Deadline: minute {deadline} | Plan {count} of 5 available cards.\n"
                self.assertTrue(out.startswith(header))
                if count:
                    self.assertEqual(out.removeprefix(header),
                                     self.cli(0, "--cards", str(count), *args[2:]).stdout)
                else:
                    self.assertIn("no work scheduled", out)
                    self.assertNotIn("Front of card", out)

    def test_invalid_deadline_produces_no_plan(self):
        args = ("--cards", "2", "--slots", "1", "--front-work", "1", "--front-hold", "1",
                "--back-work", "1", "--back-hold", "1")
        for value in ("-1", "1.5"):
            self.assertEqual(self.cli(2, *args, "--deadline", value).stdout, "")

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
    def test_deadline_matches_minute_oracle_per_candidate_size(self):
        for slots, fw, fh, bw, bh in product((1, 2), *([(1, 2)] * 4)):
            batch = Batch(4, slots, fw, fh, bw, bh)
            ends = [0] + [oracle(replace(batch, cards=n)) for n in range(1, 5)]
            for deadline in range(ends[-1] + 2):
                with self.subTest(batch=batch, deadline=deadline):
                    n = max(i for i, end in enumerate(ends) if end <= deadline)
                    planned, finish, recipe = by_deadline(batch, deadline)
                    self.assertEqual((planned, finish), (replace(batch, cards=n), ends[n]))
                    if n:
                        check_recipe(self, planned, finish, recipe)
                    else:
                        self.assertEqual(recipe, ())

    def test_all_96_small_batches_match_independent_minute_oracle(self):
        for limits in product((1, 2, 3), *([(1, 2)] * 5)):
            batch = Batch(*limits)
            with self.subTest(batch=batch):
                total, actions = schedule(batch)
                self.assertEqual(total, oracle(batch))
                check_recipe(self, batch, total, actions)


class ResumeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "snap.json"

    def cli(self, *args, path=None, encoding="utf-8"):
        if path is None:
            path = ROOT / "examples" / "resume.json"
        return subprocess.run(
            [sys.executable, ROOT / "flip_rack.py", "--resume", path,
             "--front-work", "1", "--front-hold", "2", "--back-work", "2", "--back-hold", "1", *args],
            cwd=self.path.parent, capture_output=True, timeout=10,
            env={**os.environ, "PYTHONIOENCODING": encoding + ":strict"},
        )

    def test_example_keeps_occupied_slot_identity_and_beats_greedy(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stderr, b"")
        text = result.stdout.decode()
        self.assertIn("Remaining batch dry by minute 7 from snapshot (modeled).", text)
        self.assertIn("fronts first 8 min; flip ready cards first 8 min", text)
        self.assertIn("0–1    Wait for the rack", text)
        self.assertIn("Front of card new-1 → slot 1", text)
        self.assertIn("Flip and stamp card C4 back → same slot 2", text)
        self.assertIn("minute 1 card C3 (slot 1); minute 5 card C4 (slot 2)", text)
        self.assertEqual(oracle(Batch(1, 2, 1, 2, 2, 1), (("done", 1), ("turn", 0))), 7)

    def test_resume_deadline_keeps_occupied_cards_and_only_drops_blanks(self):
        for deadline, blanks, finish in ((2, 0, 3), (3, 0, 3), (6, 0, 3), (7, 1, 7)):
            with self.subTest(deadline=deadline):
                result = self.cli("--deadline", str(deadline))
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stderr, b"")
                text = result.stdout.decode()
                self.assertIn(f"Start {blanks} of 1 remaining blanks; finish all 2 occupied cards.", text)
                self.assertIn(f"Remaining batch dry by minute {finish} from snapshot (modeled).", text)
                self.assertIn("card C3 (slot 1)", text)
                self.assertIn("card C4 (slot 2)", text)
                self.assertEqual("Front of card new-1" in text, bool(blanks))
                self.assertEqual("cannot all finish by the deadline" in text, finish > deadline)

    def test_resume_deadline_rejects_negative_without_a_plan(self):
        result = self.cli("--deadline", "-1")
        self.assertEqual(result.returncode, 2, result)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"nonnegative", result.stderr)

    def test_resume_deadline_matches_minute_oracle(self):
        options = (None, ("turn", 0), ("turn", 1), ("done", 2))
        for slots in product(options, repeat=2):
            batch = Batch(2, 2, 1, 2, 2, 1)
            initial = Rack(2, tuple(sorted(r[1] for r in slots if r and r[0] == "turn")),
                           tuple(sorted(r[1] for r in slots if r and r[0] == "done")))
            ends = [oracle(replace(batch, cards=n), slots) for n in range(3)]
            for deadline in range(ends[-1] + 2):
                with self.subTest(slots=slots, deadline=deadline):
                    feasible = [n for n, end in enumerate(ends) if end <= deadline]
                    count = max(feasible, default=0)
                    planned, finish, recipe = by_deadline(batch, deadline, initial)
                    self.assertEqual((planned.cards, finish), (count, ends[count]))
                    self.assertEqual(recipe, schedule(planned, replace(initial, blanks=count))[1])

    def test_strict_ascii_pipe_falls_back_without_losing_actions(self):
        result = self.cli(encoding="ascii")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stderr, b"")
        text = result.stdout.decode("ascii")
        self.assertIn("0-1    Wait for the rack", text)
        self.assertIn("Front of card new-1 -> slot 1", text)

    def test_release_only_and_finished_snapshots(self):
        for remaining, expected in ((1, b"minute 1 card A (slot 1)"), (None, b"No unfinished cards")):
            row = None if remaining is None else {"id": "A", "side": "back", "remaining": remaining}
            self.path.write_text(json.dumps({"blank_cards": 0, "slots": [row]}))
            result = self.cli(path=self.path)
            self.assertEqual(result.returncode, 0, result)
            self.assertIn(expected, result.stdout)
            self.assertNotIn(b"Front of card", result.stdout)

    def test_malformed_and_mixed_modes_fail_without_a_plan(self):
        row = {"id": "A", "side": "front", "remaining": 0}
        invalid = [
            {"blank_cards": True, "slots": [None]},
            {"blank_cards": 8, "slots": [row]},
            {"blank_cards": 0, "slots": []},
            {"blank_cards": 0, "slots": [row, row]},
            {"blank_cards": 0, "slots": [{**row, "remaining": True}]},
            {"blank_cards": 0, "slots": [{**row, "remaining": 0.0}]},
            {"blank_cards": 0, "slots": [{**row, "remaining": 61}]},
            {"blank_cards": 0, "slots": [{**row, "side": "back"}]},
            {"blank_cards": 0, "slots": [{**row, "side": "working"}]},
            {"blank_cards": 0, "slots": [{**row, "id": "new-1"}]},
            {"blank_cards": 0, "slots": [{**row, "id": "not ascii \u00e9"}]},
        ]
        for item in invalid:
            with self.subTest(item=item):
                self.path.write_text(json.dumps(item))
                result = self.cli(path=self.path)
                self.assertEqual(result.returncode, 2, result)
                self.assertEqual(result.stdout, b"")
                self.assertNotIn(b"Traceback", result.stderr)
        self.path.write_text('{"blank_cards":0,"blank_cards":1,"slots":[null]}')
        self.assertEqual(self.cli(path=self.path).returncode, 2)
        for flag in ("--cards", "--slots"):
            result = self.cli(flag, "1")
            self.assertEqual(result.returncode, 2, result)
            self.assertIn(b"cannot be combined", result.stderr)
            self.assertEqual(result.stdout, b"")

    def test_150_restarts_match_minute_expansion_with_physical_slots(self):
        options = (None, ("turn", 0), ("turn", 1), ("done", 1), ("done", 2))
        for left, right in product(options, repeat=2):
            for blanks, back_work in product(range(3), (1, 2)):
                slots = (left, right)
                rack = Rack(blanks, tuple(sorted(r[1] for r in slots if r and r[0] == "turn")),
                            tuple(sorted(r[1] for r in slots if r and r[0] == "done")))
                batch = Batch(blanks, 2, 1, 2, back_work, 1)
                with self.subTest(batch=batch, slots=slots):
                    self.assertEqual(schedule(batch, rack)[0], oracle(batch, slots))
