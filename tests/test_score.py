"""Deterministic checks for image evidence, scales and the offline cache."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import measure
import score
from arena import gallery
from catalog import read_entry


def label(text, x=100, y=100, w=60, h=20, font=16, ink=120, contrast=90):
    return [text, x, y, w, h, font, ink, contrast]


def pad_pair():
    return [[x, 500 + i*30, 30, 14] for x in (480, 600) for i in range(4)]


class RubricTests(unittest.TestCase):
    def test_complete_illustration_and_empty_drawing(self):
        names = ["LMR71915", "HSOP-8", "VIN", "GND", "VOUT1", "VOUT2", "T1", "D1",
                 "Top copper", "Bottom Cu", "U1 pins 1–8: GND VIN EN RT FB PGOOD BST SW"]
        labels = [label(s, 100+i*100, 220) for i, s in enumerate(names)]
        labels.append(label("U1", 525, 515))
        result = score.score_measurements({"labels": labels, "pads": pad_pair()})
        self.assertEqual([g["score"] for g in result["groups"]], [24, 26, 20])
        self.assertEqual(result["score"], 70)
        self.assertEqual(score.combined(result, {"score": 100})["score"], 100)
        self.assertEqual(score.score_measurements({"labels": [], "pads": []})["score"], 0)

    def test_blending_uses_both_parts_and_preserves_explicit_zero(self):
        self.assertEqual(score.combined({"score": 54.2}, {"score": 71})["score"], 75.5)
        self.assertEqual(score.combined({"score": 0}, {"score": 0})["score"], 0)
        self.assertIsNone(score.combined(None, {"score": 100})["score"])
        self.assertIsNone(score.combined({"score": 70}, None)["score"])

    def test_pin_aliases_unknowns_conflicts_and_unrelated_transformer(self):
        parts = [label("1 GND 2 VIN 3 EN/UVLO 4 RON"), label("5 FB 6 PG 7 BOOT 8 SW"),
                 label("1 SW"), label("2 VOUT1"), label("3 D1-A"), label("4 GND")]
        self.assertEqual(score.controller_checks(parts, [], True)[-1]["score"], 16)
        parts.append(label("U1 pin 8 SS"))
        check = score.controller_checks(parts, [], True)[-1]
        self.assertEqual(check["score"], 14)
        self.assertIn("1 conflicting", check["detail"])
        self.assertEqual(score.controller_checks([], [], True)[-1]["score"], 8)
        self.assertEqual(score.controller_checks(parts, [], False)[-1]["score"], 0)
        self.assertFalse(score.pin_map([label("1 VIN"), label("2 GND"), label("4.7 uH")]))

    def test_left_and_right_pin_text_and_numeric_range(self):
        split = [label("1", 10, 10, w=8), label("GND", 24, 10),
                 label("2 VIN"), label("3:EN"), label("SW 8")]
        self.assertEqual(score.controller_checks(split, [], True)[-1]["score"], 12)
        explicit = [label("U1 pins 1–8: BOOT VIN EN RT FB SS GND SW; EP GND")]
        self.assertEqual(score.controller_checks(explicit, [], True)[-1]["score"], 10)

    def test_pad_geometry_handles_rotations_rounding_and_duplicate_bounds(self):
        pads = pad_pair()
        pads[3][3] += 1
        pads[7][0] -= 1
        anchor = [label("U1", 525, 515)]
        repeated = pads + [[x+0.6,y-0.8,w-1,h] for x,y,w,h in pads]
        self.assertEqual(score.pad_rows(repeated, anchor), (4, "Vertical"))
        self.assertEqual(score.pad_rows([[y,x,h,w] for x,y,w,h in pads], anchor), (4, "Horizontal"))
        self.assertEqual(score.pad_rows(pads[:-1], anchor), (3, "Vertical"))
        self.assertEqual(score.pad_rows(pads[:-2], anchor), (0, None))
        self.assertEqual(score.pad_rows(pads, [label("U1", 1300, 1000)]), (0, None))
        self.assertEqual(score.pad_rows(pads, [label("T1", 525, 515)]), (0, None))
        longer = pads + [[x, 620, 30, 14] for x in (480, 600)]
        self.assertEqual(score.pad_rows(longer, anchor), (0, None))

    def test_board_checks_require_separate_rails_and_exclude_headings(self):
        for text in ("VOUT1 VOUT2", "VOUT1: 5 V | VOUT2: 12 V", "COUT1", "TP1 VOUT1"):
            self.assertEqual(score.output_labels([label(text)]), [])
        self.assertEqual(len(score.output_labels([label("VOUT1"), label("VOUT2", 120)])), 1)
        self.assertEqual(len(score.output_labels([label("VOUT1"), label("OUT1", 500)])), 1)
        for left, right in (("+VOUT", "-VOUT"), ("VOUT_A", "VOUT_B"), ("+ISO1", "+ISO2"),
                            ("J2 OUT 1", "VISO"), ("VOUT1", "5 V ISO")):
            self.assertEqual(len(score.output_labels([label(left), label(right, 500)])), 2)
        board, _ = score.board_checks([label("1 VIN"), label("2 GND"), label("Bottom copper omitted")])
        self.assertEqual(board[1]["score"], 0)
        self.assertEqual(board[-1]["score"], 0)

    def test_transparent_clipped_tiny_and_overlapping_labels(self):
        invisible = [label("LMR71915", ink=0, contrast=0)] * 8
        self.assertEqual(score.score_measurements({"labels": invisible, "pads": []})["score"], 0)
        labels = [label("T1", 100+i*100) for i in range(8)]
        labels[0][1] = -12
        labels[1][5] = 9
        labels[2][1] = labels[3][1]
        labels[6][7] = 0
        self.assertEqual([r["score"] for r in score.legibility_checks(labels)], [4.4, 4.4, 3.8, 4.4])
        self.assertFalse(score.visible(label("HSOP-8", font=1)))
        self.assertLess(sum(r["score"] for r in score.legibility_checks([label("T1")])), 3)


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "example"
        self.folder.mkdir()
        (self.folder / "report.json").write_text(json.dumps({
            "mode": "online", "model": "maker/art", "time": "2026-01-01T10:00:00+00:00",
            "prompt": "The original prompt.",
        }), encoding="utf-8")
        self.svg = self.folder / "answer.svg"
        self.svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>U1</text></svg>', encoding="utf-8")
        self.entry = read_entry(self.folder)[1]
        self.cache = self.folder / "measurements.json"

    def test_offline_cli_reuses_bound_cache_and_gallery_never_starts_browser(self):
        data = {"labels": [label("U1")], "pads": pad_pair()}
        with patch("openrouter.chat", side_effect=AssertionError), patch("openrouter.read_config", side_effect=AssertionError), \
             patch("measure.browser_path", return_value="offline"), patch("measure.measure_svg", return_value=data) as render, \
             patch("socket.socket.connect", side_effect=AssertionError), redirect_stdout(io.StringIO()):
            for _ in range(2):
                self.assertEqual(score.main(["--results", str(self.root)]), 0)
            render.assert_called_once()
            row, = gallery(self.root)["rows"]
            self.assertIsNotNone(row["code"])
            self.assertIsNone(row["rank"])
            self.assertIsNone(row["score"])
            self.assertFalse((self.folder / "judge.json").exists())
            with patch.object(measure, "SCRIPT", "revised"):
                self.assertIsNone(score.code_for(self.entry))
            self.svg.write_text(self.entry.svg.replace("U1", "U2"), encoding="utf-8")
            self.assertIsNone(gallery(self.root)["rows"][0]["code"])
            render.assert_called_once()
            self.assertFalse((self.folder / "judge.json").exists())

    def test_invalid_cached_measurements_never_hide_art(self):
        for bad in ([label("A", font=float("nan"))], [label("A", ink=-1)], [], [label("A")]*513):
            data = {"input": measure.measurement_key(self.entry), "labels": bad,
                    "pads": [] if bad else [[1800, 200, 80, 20]]}
            self.cache.write_text(json.dumps(data), encoding="utf-8")
            row, = gallery(self.root)["rows"]
            self.assertIsNone(row["code"])
            self.assertIsNone(row["rank"])
            self.assertTrue(row["image"])

    def test_scripts_are_rejected_before_render(self):
        with patch("measure.subprocess.Popen", side_effect=AssertionError), self.assertRaises(ValueError):
            measure.measure_svg('<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', "unused")
