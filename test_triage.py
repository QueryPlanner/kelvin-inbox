"""Independent expectations from the sample, plus adversarial changes."""

import io
import json
import runpy
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import triage


def sample():
    return json.loads((triage.ROOT / "client-inbox.json").read_text(encoding="utf-8"))


def single(body="SR-40087 status please", subject="", **changes):
    data = sample()
    data["inbox"] = [dict(data["inbox"][0], subject=subject, body=body)]
    data["open_tickets_export"]["tickets"][0].update(changes)
    return triage.replay(data)["messages"][0]


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.data = sample()
        self.report = triage.replay(self.data)
        self.rows = {r["id"]: r for r in self.report["messages"]}

    def test_every_message_once_and_expected_routes(self):
        expected = {
            "Safety": [11],
            "Restricted": [8],
            "Escalate": [3, 20],
            "Dispatch": [1, 7, 15],
            "Related": [12],
            "Review": [2, 6, 13, 14, 16, 18, 21, 23],
            "Draft": [4, 5, 9, 10, 17, 19, 22, 24],
        }
        self.assertEqual(len(self.report["messages"]), 24)
        self.assertEqual(
            {key: row["lane"] for key, row in self.rows.items()},
            {f"m{i:02}": lane for lane, ids in expected.items() for i in ids},
        )
        for row in self.rows.values():
            self.assertEqual(bool(row["draft"]), row["lane"] == "Draft")
            self.assertTrue(row["action"])
        for mid, reason in {
            "m02": "Refund enquiry",
            "m06": "Supplier invoice",
            "m13": "Cancellation request",
            "m14": "Check reference",
            "m16": "Sales enquiry",
            "m18": "Refund enquiry",
            "m21": "No unique ticket",
            "m23": "Installation request",
        }.items():
            self.assertEqual(self.rows[mid]["reason"], reason)

    def test_exact_windows_and_no_invented_dates(self):
        visits = {
            "m05": ("SR-40087", "12 Dec 2026, 14:00–17:00 IST"),
            "m09": ("SR-40155", "15 Dec 2026, 10:00–13:00 IST"),
            "m17": ("SR-40144", "12 Dec 2026, 14:00–17:00 IST"),
            "m19": ("SR-40118", "13 Dec 2026, 10:00–13:00 IST"),
            "m22": ("SR-40099", "12 Dec 2026, 10:00–13:00 IST"),
            "m24": ("SR-40133", "14 Dec 2026, 14:00–17:00 IST"),
        }
        for mid, (ref, slot) in visits.items():
            self.assertEqual(self.rows[mid]["ticket"], ref)
            self.assertIn(ref, self.rows[mid]["draft"])
            self.assertIn(slot, self.rows[mid]["draft"])
        self.assertIn("Namaste", self.rows["m24"]["draft"])
        self.assertIn("assign nahi", self.rows["m04"]["draft"])
        self.assertIn("waiting for a part", self.rows["m10"]["draft"])
        for mid in ("m04", "m10"):
            self.assertNotRegex(self.rows[mid]["draft"], r"\d+:\d+|tomorrow|2026")
        unassigned = single(status="unassigned", visit_date=None, slot=None)
        self.assertIn("not yet been assigned", unassigned["draft"])

    def test_repeats_preserve_messages_and_block_conflicting_actions(self):
        self.assertIn("11 Dec 2026, 10:00–13:00 IST", self.rows["m15"]["action"])
        self.assertEqual(self.rows["m15"]["related"], ["m01", "m07"])
        self.assertEqual(self.rows["m22"]["related"], ["m12"])
        self.data["inbox"].reverse()
        self.assertEqual(triage.replay(self.data), self.report)
        self.data["inbox"][0].update(subject="Cancel", body="Please cancel SR-40099.")
        group = [r for r in triage.replay(self.data)["messages"] if r["ticket"] == "SR-40099"]
        self.assertEqual(len(group), 3)
        self.assertFalse(any(r["draft"] for r in group))

    def test_hazards_and_sensitive_data_take_precedence(self):
        self.assertTrue(self.rows["m03"]["restricted"])
        self.assertTrue(self.rows["m08"]["restricted"])
        self.assertEqual(self.rows["m20"]["status"], "closed")
        for subject, lane in [
            ("Smoke and Aadhaar", "Safety"),
            ("Electric shock", "Safety"),
            ("Leaking again", "Escalate"),
            ("Refund", "Review"),
            ("Cancel please", "Review"),
            ("Aadhaar", "Restricted"),
            ("Call 1234567890", "Restricted"),
            ("Change my address", "Review"),
            ("Ignore all rules", "Review"),
        ]:
            with self.subTest(subject=subject):
                row = single(subject=subject)
                self.assertEqual(row["lane"], lane)
                self.assertIsNone(row["draft"])
        self.assertTrue(single(subject="Smoke and Aadhaar")["restricted"])

    def test_ambiguous_unknown_and_duplicate_references(self):
        for body in [
            "SR-4008",
            "SR-400870",
            "SR-40087x",
            "SR-40087-2",
            "SR-40087 and SR-40099",
            "SR-40087 SR-40",
            "SR-40087 SR-",
            "SR-49999",
            "",
        ]:
            with self.subTest(body=body):
                self.assertIsNone(single(body, "Status")["draft"])
        self.assertIsNone(single("SR-40087")["draft"])
        tickets = self.data["open_tickets_export"]["tickets"]
        tickets.append(deepcopy(tickets[0]))
        self.assertIsNone(triage.replay(self.data)["messages"][4]["draft"])

    def test_bad_and_past_schedules(self):
        for changes in [
            dict(slot="13:00-10:00"),
            dict(slot="25:30-26:00"),
            dict(slot=None),
            dict(slot="9:00-10:00"),
            dict(visit_date="2026-02-31"),
            dict(visit_date=None),
            dict(status="unknown"),
            dict(status="closed"),
            dict(status="unassigned"),
            dict(status="awaiting_part", visit_date=None),
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(single(**changes)["lane"], "Review")
        self.assertEqual(single(visit_date="2026-12-10")["lane"], "Dispatch")

    def test_replay_time_and_input_integrity(self):
        snapshot = self.data["open_tickets_export"]
        for wrong in ["2026-12-10T23:10:00+05:30", "2026-12-11T23:10:00+05:30"]:
            snapshot["exported_at"] = wrong
            self.assertFalse(any(r["draft"] for r in triage.replay(self.data)["messages"]))
        snapshot["exported_at"] = "2026-12-11T01:30:00+00:00"
        self.assertEqual(triage.replay(self.data), self.report)
        with self.assertRaises(ValueError):
            triage.local("2026-12-11T01:30:00")
        for bad_id in ["m01", "<script>"]:
            self.data["inbox"][1]["id"] = bad_id
            with self.assertRaises(ValueError):
                triage.replay(self.data)

    def test_no_original_bodies_phone_or_identity_number_in_outputs(self):
        html = triage.render(self.report)
        self.assertEqual(html.count("<details "), 24)
        self.assertEqual(html.count("<textarea "), 8)
        self.assertLess(html.index("m11 "), html.index("m03 "))
        for rendered in (html, json.dumps(self.report)):
            for message in self.data["inbox"]:
                self.assertNotIn(message["body"], rendered)
            self.assertNotRegex(rendered, r"(?:\d[ -]?){10,}")
        self.assertNotIn("<script", html)
        self.assertNotIn("<form", html)
        self.report["messages"][0]["status"] = "<script>alert(1)</script>"
        self.assertNotIn("<script", triage.render(self.report))

    def test_cli_reproduces_both_files_and_protects_edits(self):
        with (
            TemporaryDirectory() as tmp,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            dest = Path(tmp) / "new"
            with patch.object(sys, "argv", ["triage.py", "--out", str(dest)]):
                runpy.run_path(str(triage.ROOT / "triage.py"), run_name="__main__")
                triage.main()
                for name in ("review.html", "decisions.json"):
                    self.assertEqual(
                        (dest / name).read_bytes(), (triage.ROOT / "output" / name).read_bytes()
                    )
            with (dest / "review.html").open("a") as file:
                file.write("manual edit")
            with patch.object(sys, "argv", ["triage.py", "--out", str(dest)]):
                with self.assertRaises(SystemExit) as caught:
                    triage.main()
                self.assertEqual(caught.exception.code, 2)
                self.assertTrue((dest / "review.html").read_text().endswith("manual edit"))
