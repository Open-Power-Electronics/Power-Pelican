"""Offline checks for trial selection and evidence-based layout scoring."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import judge
import measure
import score
from arena import gallery
from catalog import discover, read_entry
from export_site import public_data
from test_score import label, pad_pair


def layout(labels=(), pads=(), terminals=(), ends=()):
    return {"labels": list(labels), "pads": list(pads), "terminals": list(terminals), "ends": list(ends),
            "contours": [[100, 95, 85] for _ in labels]}


class LayoutTests(unittest.TestCase):
    def test_solid_text_blobs_cannot_earn_size_contrast_or_label_points(self):
        labels = [label(s, 100+i*120, ink=1100, contrast=1100)
                  for i, s in enumerate(["LMR71915", "VIN", "GND", "VOUT1", "VOUT2", "D1", "T1", "Top Cu"])]
        measured = layout(labels, pad_pair())
        measured["contours"] = [[200, 8, 8] for _ in labels]
        self.assertEqual(score.score_trial(measured)["score"], 0)
        self.assertEqual(score.score_measurements(measured)["groups"][2]["score"], 20)
        measured["contours"] = [[0, 0, 0] for _ in labels]
        self.assertEqual(score.score_trial(measured)["score"], 0)

    def test_thresholds_use_all_labels_and_ignore_clipped_and_tiny_text(self):
        measured = layout([label("U"+str(i), x=20+i*100) for i in range(8)])
        rows = measured["labels"]
        rows[0][1] = -1
        rows[1][5] = 7
        rows[2][5] = 13
        measured["contours"][3:7] = [[100,49,49], [100,50,45], [100,75,59], [100,75,60]]
        readable, checks = score.trial_text(rows, measured["contours"])
        self.assertEqual([r[0] for r in readable], ["U2", "U4", "U5", "U6", "U7"])
        self.assertEqual([c["score"] for c in checks], [2.5, 1.9, 2.5, 3.1])

    def test_overlapping_labels_cannot_borrow_their_neighbors_ink(self):
        labels = [label("LMR71915"), label("VIN"), label("GND", 500), label("D1", 545)]
        readable, checks = score.trial_text(labels, layout(labels)["contours"])
        self.assertEqual([r[0] for r in readable], ["GND", "D1"])
        self.assertEqual(checks[-1]["score"], 0)

    def test_contour_cache_must_correspond_one_to_one_and_have_ordered_counts(self):
        for bad in [None, [], [[1,1]], [[2,3,1]], [[12,1,2]], [[12,1,True]], [[12,1,-1]]]:
            data = layout([label("U1")])
            data["contours"] = bad
            with self.assertRaises(ValueError):
                measure.validate(data, True)

    def test_complete_board_needs_no_package_keyword(self):
        names = ["LMR71915", "VIN", "GND", "VOUT", "VOUT_ISO", "T1", "D1", "Top Cu", "Bottom Cu",
                 "U1 pins 1-8: GND VIN EN RT FB PGOOD BST SW"]
        labels = [label(s, 100+i*120, 220) for i, s in enumerate(names)]
        labels.append(label("U1", 525, 515))
        lands = [[120+i*120, 260, 20, 20] for i in range(6)]
        ends = [[x+10, y+10] for x,y,w,h in lands]
        result = score.score_trial(layout(labels, pad_pair(), lands, ends))
        self.assertEqual([g["score"] for g in result["groups"]], [20, 30, 20])
        self.assertEqual(result["score"], 70)
        self.assertEqual(score.score_trial(layout())["score"], 0)

    def test_missing_pins_get_no_points_and_extra_pad_disqualifies_pair(self):
        labels = [label("LMR71915 HSOP-8", 525, 515)]
        checks = score.score_trial(layout(labels))["groups"][1]["checks"]
        self.assertEqual([c["score"] for c in checks], [0, 0, 0, 0])
        pads = pad_pair() + [[600, 620, 30, 14]]
        self.assertEqual(score.pad_rows(pads, labels, strict=True)[0], 0)
        self.assertEqual(score.pad_rows(pads[:-2], labels, strict=True)[0], 3)
        labels.append(label("U1 pins 1-8: GND VIN EN RT FB PGOOD BST SS"))
        check = score.score_trial(layout(labels))["groups"][1]["checks"][1]
        self.assertEqual(check["score"], 6)
        self.assertIn("1 conflicting", check["detail"])

    def test_separate_terminals_and_unambiguous_outputs(self):
        for a,b in [("VOUT", "VOUT_ISO"), ("+V1", "+V2"), ("VOUT+", "VOUT-"),
                    ("J2 OUT A", "J3 OUT B"), ("VOUT1", "J3 · 5V ISO"), ("VO1", "VO2")]:
            labels = [label(a, 100), label(b, 600), label("VIN", 900)]
            lands = [[125, 140, 16, 16], [620, 140, 20, 20], [920, 140, 16, 16]]
            self.assertEqual(score.terminal_evidence(labels, lands), (True, [a,b], 3))
            self.assertEqual(score.terminal_evidence(labels, [])[2], 0)
        self.assertEqual(score.terminal_evidence([label("VOUT1"), label("VOUT2", 175)],
                                               [[150, 100, 30, 30]])[2], 1)
        for text in ["VOUT1 / VOUT2", "VOUT1_SENSE", "COUT1", "TP2 VOUT2", "VOUT2 FB"]:
            self.assertIsNone(score.rail_id(text))
        self.assertEqual(len(score.terminal_evidence([label("VOUT1"), label("OUT1", 700)], [])[1]), 1)

    def test_signed_voltages_require_distinct_lands_and_connector_evidence(self):
        pads = [[110, 125, 18, 18], [310, 125, 18, 18]]
        def rails(*texts, lands=pads):
            rows = [label(s, x) for s, x in zip(texts, [100, 300, 160, 370])]
            return score.terminal_evidence(rows, lands)[1]
        self.assertEqual(rails("+12V", "−12 V", "J2 OUT"), ["+12V", "−12 V"])
        self.assertEqual(rails("J2 +5V", "J3 +12V"), ["J2 +5V", "J3 +12V"])
        self.assertEqual(rails("J2 +5V", "J3 +5.0V"), [])
        self.assertEqual(rails("J2 +12V", "J3 -12V", lands=pads[:1]), [])
        self.assertEqual(rails("+12V", "-12V"), [])
        self.assertEqual(rails("50V", "25V", "J2", "J3"), [])
        self.assertEqual(rails("+12V", "-12V", "VIN", "J3"), [])

    def test_endpoints_exclude_duplicates_and_reward_coverage(self):
        lands = [[x, 600, 20, 20] for x in range(0, 600, 100)]
        ends = [[x+21, y] for x,y,w,h in lands]
        self.assertEqual(score.endpoint_check(ends, lands)["score"], 6)
        self.assertEqual(score.endpoint_check(ends + ends, lands)["score"], 6)
        self.assertEqual(score.endpoint_check([ends[0]]*50, lands)["score"], 1)
        self.assertLess(score.endpoint_check(ends + [[950, 100], [140, 400]], lands)["score"], 6)
        self.assertEqual(score.endpoint_check([[1100, 1]], lands)["score"], 0)

    def test_invalid_cached_geometry(self):
        for bad in [layout(ends=[[1, 2000]]), layout(terminals=[[1,1,1,1]]),
                    layout(ends=[[True, 1]]), layout(ends=[[15, 20]] * 8193)]:
            with self.assertRaises(ValueError):
                measure.validate(bad, True)


class RoundTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target in ("judge.chat", "measure.measure_svg", "socket.socket.connect"):
            guard = patch(target, side_effect=AssertionError("unexpected external operation"))
            guard.start()
            self.addCleanup(guard.stop)

    def add(self, n, raw, *, batch="20261224-010101-111111", body=None, label_count=0):
        folder = self.root / f"{batch}-{n}"
        folder.mkdir()
        (folder/"report.json").write_text(json.dumps({
            "model":"p/model", "mode":"online", "time":f"2026-01-03T10:00:0{n}Z",
            "prompt":"Draw", "batch":batch, "attempt":n,
        }), encoding="utf-8")
        svg = f'<svg xmlns="http://www.w3.org/2000/svg"><text>{body or n}</text></svg>'
        (folder/"answer.svg").write_text(svg, encoding="utf-8")
        entry = read_entry(folder)[1]
        data = layout([label("R", 100+i*100) for i in range(label_count)])
        data["input"] = measure.measurement_key(entry)
        (folder/"measurements.json").write_text(json.dumps(data), encoding="utf-8")
        if raw is not None:
            review = {"input":judge._key(entry,judge.criteria()), "score":raw, "points":[raw,0,0],
                      "judge":"p/visual", "requested_judge":"p/visual", "comment":f"Review {n}"}
            (folder/"judge.json").write_text(json.dumps(review), encoding="utf-8")
        return folder

    def test_winner_is_best_combined_not_latest_or_best_visual(self):
        first = self.add(1, 40)
        second = self.add(2, 20, label_count=8)
        third = self.add(3, 35)
        data = public_data(self.root)
        row, = data["rows"]
        self.assertEqual(row["scores"], [12,26,10.5])
        self.assertEqual((row["attempt"], row["rank"], row["score"]), (2,1,26))
        self.assertEqual(row["review"]["comment"], "Review 2")
        self.assertEqual(base64.b64decode(row["image"]), (second/"answer.svg").read_bytes())
        self.assertEqual({n: base64.b64decode(svg) for n, svg in row["other_images"].items()},
                         {"1": (first/"answer.svg").read_bytes(), "3": (third/"answer.svg").read_bytes()})
        self.assertEqual(gallery(self.root)["rows"][0]["other_images"], row["other_images"])
        self.assertNotIn("Review 1", json.dumps(data))
        self.assertNotIn("Review 3", json.dumps(data))
        self.assertEqual(data["sets"][0]["count"], 1)
        self.assertEqual(data["sets"][0]["attempts"], 3)
        (second/"measurements.json").unlink()
        current, = gallery(self.root)["rows"]
        self.assertEqual(current["attempt"], 1)
        self.assertEqual(set(current["other_images"]), {"2", "3"})
        self.assertEqual(current["scores"], [12, None, 10.5])

    def test_partial_round_keeps_original_run_numbers(self):
        self.add(2, 0)
        third = self.add(3, None)
        row, = gallery(self.root)["rows"]
        self.assertEqual(row["scores"], [None, 0, None])
        self.assertEqual(row["attempt"], 2)
        self.assertEqual(set(row["other_images"]), {"3"})
        self.assertEqual(base64.b64decode(row["other_images"]["3"]), (third/"answer.svg").read_bytes())

    def test_new_contours_can_change_winner_without_another_review(self):
        first = self.add(1, 40, label_count=8)
        self.add(2, 35, label_count=8)
        self.assertEqual(gallery(self.root)["rows"][0]["attempt"], 1)
        cache = first/"measurements.json"
        data = json.loads(cache.read_bytes())
        del data["contours"]
        cache.write_text(json.dumps(data), encoding="utf-8")
        self.assertIsNone(gallery(self.root)["rows"][0]["scores"][0])
        data["contours"] = [[100, 0, 0] for _ in range(8)]
        cache.write_text(json.dumps(data), encoding="utf-8")
        row, = gallery(self.root)["rows"]
        self.assertEqual(row["scores"], [12, 30.5, None])
        self.assertEqual((row["attempt"], row["review"]["comment"]), (2, "Review 2"))

    def test_export_reports_missing_drawings_and_unscored_runs(self):
        self.add(1, 0)
        self.add(2, None)
        with self.assertRaisesRegex(ValueError, r"p/model .*runs 2, 3"):
            public_data(self.root)
        self.add(3, 5)
        with self.assertRaisesRegex(ValueError, r"p/model .*runs 2"):
            public_data(self.root)
        self.assertEqual(gallery(self.root)["rows"][0]["scores"], [0, None, 1.5])

    def test_export_accepts_three_completed_zero_scores(self):
        for i in [1, 2, 3]:
            self.add(i, 0)
        row, = public_data(self.root)["rows"]
        self.assertEqual(row["scores"], [0, 0, 0])
        self.assertEqual(row["attempt"], 1)

    def test_export_includes_wholly_failed_models_only_in_their_batch(self):
        for i in [1, 2, 3]:
            self.add(i, 20)
        folder = self.root / "failed"
        folder.mkdir()
        report = {"mode": "online", "requested_model": "p/absent", "error": "No response",
                  "batch": "20261224-010101-111111", "prompt": "Draw", "model": None, "attempt": 1}
        record = folder / "report.json"
        record.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "p/absent .*runs 1, 2, 3"):
            public_data(self.root)
        self.assertEqual(len(gallery(self.root)["rows"]), 1)
        report["batch"] = "20261224-010101-222222"
        record.write_text(json.dumps(report), encoding="utf-8")
        self.assertEqual(len(public_data(self.root)["rows"]), 1)

    def test_earliest_tie_wins_zero_beats_pending_and_duplicate_art_counts(self):
        self.add(1, None, body="identical")
        self.add(2, 0, body="identical")
        self.add(3, 0, body="identical")
        row, = gallery(self.root)["rows"]
        self.assertEqual(row["scores"], [None,0,0])
        self.assertEqual(row["attempt"], 2)

    def test_batches_do_not_pool_even_with_identical_prompt(self):
        self.add(1, 40)
        key = gallery(self.root)["set"]
        self.add(2, 10, batch="20261224-010102-111111")
        self.assertEqual(len(discover(self.root)), 2)
        self.assertEqual(gallery(self.root)["rows"][0]["scores"], [None,3,None])
        self.assertEqual(gallery(self.root,key)["rows"][0]["scores"], [12,None,None])

    def test_bad_attempt_metadata_cannot_enter_round(self):
        for n in (0, 4, True):
            with self.assertRaises(ValueError):
                self.add(n, 12)
        self.assertEqual(discover(self.root), {})
