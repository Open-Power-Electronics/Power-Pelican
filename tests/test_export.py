"""The static landing site gets only the reviewed, explicitly selected prompt."""

import base64
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import export_site
import judge
import measure
from catalog import discover, read_entry


class StaticSiteTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        root = Path(storage.name)
        self.results = root / "runs"
        self.site = root / "site"
        self.page = self.site / "public" / "power-pelican"
        brand = self.site / "public" / "brand"
        brand.mkdir(parents=True)
        shutil.copyfile(export_site.WEB / "openpe-mark.svg", brand / "openpe-mark.svg")
        self.add("active", "Public prompt", "p/sample")
        self.group = next(iter(discover(self.results)))
        for target in ("judge.chat", "judge.read_config", "measure.measure_svg", "socket.socket.connect"):
            blocker = patch(target, side_effect=AssertionError("unexpected online or browser operation"))
            blocker.start()
            self.addCleanup(blocker.stop)

    def add(self, name, prompt, model):
        folder = self.results / name
        folder.mkdir(parents=True)
        raw = {"model": model, "mode": "online", "time": "2026-01-03T10:00:00Z",
               "prompt": prompt, "usage": {"cost": 123.45}, "requested_model": "private/alias"}
        (folder / "report.json").write_text(json.dumps(raw), encoding="utf-8")
        (folder / "response.txt").write_text("private explanation", encoding="utf-8")
        (folder / "answer.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>U1</text></svg>', encoding="utf-8")
        entry = read_entry(folder)[1]
        review = {"input": judge._key(entry, judge.criteria()), "score": 60, "points": [25, 20, 15],
                  "comment": "Public review", "judge": "p/visual", "requested_judge": "private/judge",
                  "usage": {"cost": 42}, "image_sha256": "private-digest"}
        (folder / "judge.json").write_text(json.dumps(review), encoding="utf-8")
        record = {"input": measure.measurement_key(entry), "labels": [], "pads": []}
        (folder / "measurements.json").write_text(json.dumps(record), encoding="utf-8")

    def test_static_scope_and_private_files(self):
        self.add("other", "Other private task", "hidden/model")
        with self.assertRaises(ValueError):
            export_site.public_data(self.results)
        data = export_site.public_data(self.results, self.group)
        self.assertEqual(len(data["sets"]), 1)
        self.assertEqual(data["sets"][0]["prompt"], "Public prompt")
        row, = data["rows"]
        self.assertEqual(row["score"], 18)
        self.assertEqual(base64.b64decode(row["image"]), (self.results / "active" / "answer.svg").read_bytes())
        payload = json.dumps(data)
        for word in ("hidden/model", "private", "image_sha256", "requested_model", "usage", "cost", "labels.json"):
            self.assertNotIn(word, payload)

    def test_export_is_repeatable_and_check_does_not_write(self):
        files = export_site.assets(export_site.public_data(self.results))
        with self.assertRaises(ValueError):
            export_site.export(self.site, files, check=True)
        self.assertFalse(self.page.exists())
        export_site.export(self.site, files)
        figures = [f"snvu936a-fig-4-{number}.png" for number in range(2, 7)]
        self.assertEqual(set(files), {"index.html", "app.js", "site.css", "mono.woff2",
                                      "inter.woff2", "NOTICE.txt", "gallery.json", "best-1.json",
                                      "power-pelican.svg", *figures})
        page = files["index.html"].decode()
        url = export_site.versioned("gallery.json", files["gallery.json"])
        self.assertIn(f'data-gallery="{url}"', page)
        self.assertIn(f'rel="preload" href="{url}" as="fetch" crossorigin', page)
        self.assertNotIn("best-1.json", page)
        positions = [page.index(f'src="{name}?v=') for name in figures]
        self.assertEqual(positions, sorted(positions))
        notice = files["NOTICE.txt"].decode()
        for name in figures:
            self.assertIn(name, notice)
        self.assertIn("Figure 4-6, Bottom Layer Layout (Bottom View)", notice)
        self.assertIn('>REF</span>', page)
        self.assertNotIn("#00 REF", page)
        self.assertIn('href="https://www.ti.com/lit/ug/snvu936a/snvu936a.pdf#page=12"', page)
        main_site = page.index('class="wordmark" href="/" aria-label="OpenPE website"')
        self.assertLess(main_site, page.index('class="github"'))
        self.assertNotIn("Back to OpenPE", page)
        self.assertIn('class="product" href="#leaderboard"', page)
        self.assertIn('src="power-pelican.svg"', page)
        self.assertIn('rel="icon" href="power-pelican.svg"', page)
        self.assertEqual(files["power-pelican.svg"], (export_site.WEB / "power-pelican.svg").read_bytes())
        self.assertIn("Content-Security-Policy", page)
        self.assertIn(export_site.CANONICAL, page)
        self.assertNotIn("api/gallery", page)
        self.assertNotIn("127.0.0.1", page)
        export_site.export(self.site, files, check=True)
        path = self.page / "gallery.json"
        path.write_text("stale", encoding="utf-8")
        with self.assertRaises(ValueError):
            export_site.export(self.site, files, check=True)
        self.assertEqual(path.read_bytes(), b"stale")
        export_site.export(self.site, files)
        self.assertEqual(path.read_bytes(), files["gallery.json"])

    def test_drawings_load_separately_and_reconstruct_every_reviewed_row(self):
        data = export_site.public_data(self.results)
        sample, = data["rows"]
        rows = []
        for i in range(6):
            drawings = [base64.b64encode(f"<svg>{i}/{run}</svg>".encode()).decode() for run in (1, 2, 3)]
            rows.append({**sample, "model": f"p/test-{i}", "image": drawings[1], "attempt": 2,
                         "scores": [10, 18, 12], "other_images": {"1": drawings[0], "3": drawings[2]}})
        data["rows"] = rows
        files = export_site.assets(data)
        state = json.loads(files["gallery.json"])

        def drawing(ref, prefix):
            name, _ = ref["url"].split("?")
            self.assertTrue(name.startswith(prefix))
            self.assertEqual(ref["url"], export_site.versioned(name, files[name]))
            svg = json.loads(files[name])[ref["key"]]
            self.assertNotIn(svg.encode(), files["gallery.json"])
            return svg

        self.assertNotEqual(state["rows"][0]["image"]["url"], state["rows"][-1]["image"]["url"])
        for row in state["rows"]:
            row["image"] = drawing(row["image"], "best-")
            row["other_images"] = {run: drawing(ref, "runs-") for run, ref in row["other_images"].items()}
        self.assertEqual(state, data)
        self.assertEqual(export_site.assets(data), files)

    def test_incomplete_scores_and_unrelated_files_are_not_published(self):
        files = export_site.assets(export_site.public_data(self.results))
        (self.results / "active" / "judge.json").unlink()
        with self.assertRaises(ValueError):
            export_site.public_data(self.results)
        self.page.mkdir()
        unrelated = self.page / "notes.txt"
        unrelated.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            export_site.export(self.site, files)
        self.assertEqual(unrelated.read_bytes(), b"keep")
        self.assertFalse((self.page / "index.html").exists())
