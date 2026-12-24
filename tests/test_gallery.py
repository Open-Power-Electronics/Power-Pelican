"""Offline gallery and judge checks with a temporary results directory."""

import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

import evaluate
import judge
from arena import Gallery, gallery
from catalog import discover, read_entry
from openrouter import Config


ORIGIN = "https://arena.example"
PROMPT = "Draw the circuit."
SVG = '<svg xmlns="http://www.w3.org/2000/svg"><text>{}</text></svg>'


CONFIG = Config("https://openrouter.ai/api/v1", "test-token", ("p/draw",), "p/vision")
PNG = b"mock-image"


class GalleryTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name) / "results"
        self.app = Gallery(self.root, ORIGIN)
        self.counter = 0
        browser = patch("measure.browser_path", return_value="offline-test")
        browser.start()
        self.addCleanup(browser.stop)
        measurements = patch("measure.measure_svg", return_value={
            "labels": [], "pads": [], "terminals": [], "ends": [], "contours": [],
        })
        self.measure = measurements.start()
        self.addCleanup(measurements.stop)
        for target in ("socket.getaddrinfo", "socket.socket.connect"):
            blocker = patch(target, side_effect=AssertionError("unexpected network access"))
            blocker.start()
            self.addCleanup(blocker.stop)

    def add(self, model, text, *, prompt=PROMPT, mode="online", error=None):
        self.counter += 1
        folder = self.root / f"private-run-{self.counter}"
        folder.mkdir(parents=True)
        data = {"mode": mode, "model": model, "requested_model": "different/alias",
                "time": f"2026-01-01T10:00:{self.counter:02d}+00:00",
                "prompt": prompt, "error": error, "usage": {"cost": 123.45}}
        (folder / "report.json").write_text(json.dumps(data), encoding="utf-8")
        (folder / "response.txt").write_text("private response", encoding="utf-8")
        (folder / "answer.svg").write_text(SVG.format(text), encoding="utf-8")
        return folder

    def call(self, path="/api/gallery", query="", host="arena.example", method="GET", expected=200):
        env = {"PATH_INFO": path, "QUERY_STRING": query, "HTTP_HOST": host, "REQUEST_METHOD": method}
        response = {}

        def start(status, headers):
            response.update(status=int(status.split()[0]), headers=dict(headers))

        result = b"".join(self.app(env, start))
        self.assertEqual(response["status"], expected, result[:200])
        self.assertEqual(response["headers"]["Cache-Control"], "no-store")
        self.assertIn("Content-Security-Policy", response["headers"])
        self.assertNotIn("Set-Cookie", response["headers"])
        return json.loads(result)

    def review(self, folder, points):
        task, entry = read_entry(folder)
        reply = json.dumps({"points": points, "comment": "Readable component labels."})
        metadata = {"finish_reason": "stop", "model": "p/vision-1"}
        with patch("judge.render", return_value=PNG), patch("judge.chat", return_value=(reply, metadata)) as send, \
             redirect_stdout(io.StringIO()):
            judge.judge_entry(entry, task, judge.criteria(), CONFIG)
        return send

    def test_only_latest_valid_online_svg_per_model(self):
        self.assertFalse(self.call()["sets"])
        self.add("p/sample", "local", mode="offline")
        self.add("p/replay", "file", mode="file")
        self.add("p/error", "failed", error="failed")
        self.add("p/draw", "old")
        self.add("p/draw", "new")
        self.add("p/draw", "<script>unsafe()</script>")
        incomplete = self.add("p/other", "incomplete")
        (incomplete / "report.json").write_text("{", encoding="utf-8")
        state = self.call()
        self.assertEqual(state["criteria"], judge.criteria())
        row, = state["rows"]
        self.assertEqual(row["model"], "p/draw")
        self.assertIsNone(row["review"])
        self.assertIsNone(row["rank"])
        self.assertEqual(base64.b64decode(row["image"]).decode(), SVG.format("new"))
        for secret in ("private response", "private-run", "usage", "different/alias"):
            self.assertNotIn(secret, json.dumps(state))

    def test_prompt_groups_and_gallery_is_read_only(self):
        self.add("p/one", "first")
        group = self.call()["set"]
        self.add("p/two", "second", prompt="Other task")
        with patch("judge.chat", side_effect=AssertionError), patch("judge.read_config", side_effect=AssertionError):
            data = self.call()
            self.assertEqual(len(data["sets"]), 2)
            self.assertEqual(len(discover(self.root)), 2)
            self.assertEqual(data["rows"][0]["model"], "p/two")
            self.assertEqual(self.call(query="set=" + group)["rows"][0]["model"], "p/one")
            self.call(query="set=unknown", expected=404)
            self.call(method="POST", expected=405)
            self.call(host="other.example", expected=403)
            for path in ("/.env", "/results/", "/../.arena/", "/response.txt", "/judge.json",
                         "/measurements.json", "/measure.js"):
                self.call(path, expected=404)

    def test_guide_previews_are_distinct_local_images_and_not_results(self):
        images = set()
        for figure in ("4-2", "4-3", "4-4", "4-5", "4-6"):
            response = {}
            env = {"PATH_INFO": f"/snvu936a-fig-{figure}.png", "HTTP_HOST": "arena.example", "REQUEST_METHOD": "GET"}
            image = b"".join(self.app(env, lambda status, headers: response.update(status=status, headers=dict(headers))))
            self.assertEqual(response["status"], "200 OK")
            self.assertEqual(response["headers"]["Content-Type"], "image/png")
            self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
            images.add(image)
        self.assertEqual(len(images), 5)
        self.assertEqual(self.call()["rows"], [])

    def test_scores_ties_zero_and_unscored(self):
        self.add("p/unrated", "pending")
        for model, points in (("p/low", [0, 0, 0]), ("p/winner", [39, 32, 21]), ("p/equal", [38, 31, 23])):
            self.review(self.add(model, model), points)
        rows = self.call()["rows"]
        self.assertEqual([r["rank"] for r in rows], [1, 1, 3, None])
        self.assertEqual([r["model"] for r in rows], ["p/equal", "p/winner", "p/low", "p/unrated"])
        self.assertEqual(rows[0]["review"]["judge"], "p/vision-1")
        self.assertEqual(rows[2]["review"]["score"], 0)
        self.assertEqual(rows[0]["review"]["score"], 92)
        self.assertEqual(rows[0]["visual"], 27.6)
        self.assertEqual(rows[0]["score"], 27.6)
        self.assertEqual(rows[2]["score"], 0)
        self.assertIsNone(rows[3]["score"])
        self.assertEqual(rows[0]["review"]["points"], [38, 31, 23])
        for private in ("usage", "image_sha256", "requested_judge"):
            self.assertNotIn(private, rows[0]["review"])

    def test_code_can_outweigh_visual_review_and_missing_cache_removes_rank(self):
        strong_art = self.add("p/strong", "board")
        self.measure.return_value = {
            "labels": [[word, 50+i*100, 100, 50, 20, 16, 110, 75] for i, word in enumerate(
                ["LMR71915", "HSOP-8", "VIN", "GND", "VOUT1", "VOUT2", "T1", "D1"])],
            "pads": [],
        }
        self.review(strong_art, [10, 5, 5])
        self.measure.return_value = {"labels": [], "pads": []}
        self.review(self.add("p/empty", "empty"), [40, 35, 25])
        state = self.call()
        self.assertEqual(state["weights"], {"code": 70, "visual": 30})
        first, second = state["rows"]
        self.assertEqual((first["model"], first["rank"], first["score"]), ("p/strong", 1, 57))
        self.assertEqual((second["model"], second["rank"], second["score"]), ("p/empty", 2, 30))
        self.assertNotIn('"pads"', json.dumps(state))
        (strong_art / "measurements.json").unlink()
        pending = self.call()["rows"][-1]
        self.assertEqual(pending["visual"], 6)
        self.assertIsNone(pending["rank"])
        self.assertIsNone(pending["score"])
        self.review(strong_art, [10, 5, 5]).assert_not_called()
        self.assertEqual(self.measure.call_count, 3)

    def test_image_and_task_sent_without_author_and_cached(self):
        folder = self.add("p/artist", "visible")
        send = self.review(folder, [32, 28, 20])
        send.assert_called_once()
        messages, config, model = send.call_args.args
        self.assertEqual(model, CONFIG.judge_model)
        for part in judge.criteria():
            self.assertIn(part["description"], messages[0]["content"])
            self.assertIn(part["label"], messages[0]["content"])
        self.assertIn(PROMPT, messages[1]["content"][0]["text"])
        self.assertNotIn("p/artist", json.dumps(messages))
        self.assertNotIn("test-token", json.dumps(messages))
        self.assertEqual(messages[1]["content"][1]["image_url"]["url"],
                         "data:image/png;base64," + base64.b64encode(PNG).decode())
        self.review(folder, [10, 10, 10]).assert_not_called()
        self.assertEqual(self.call()["rows"][0]["review"]["score"], 80)
        changed = judge.criteria()
        changed[0]["description"] = "New instructions"
        with patch("arena.criteria", return_value=changed):
            self.assertIsNone(self.call()["rows"][0]["review"])
        (folder / "answer.svg").write_text(SVG.format("changed"), encoding="utf-8")
        self.assertIsNone(self.call()["rows"][0]["review"])

    def test_invalid_reviews_never_create_scores(self):
        folder = self.add("p/a", "ok")
        for score in (None, "99", True, 80, [4, 5], [1, 1, 1, 1], [41, 5, 0], [1, 36, 0],
                      [2, 1, 26], [0, -1, 0], [True, 1, 1], [1, 0.5, 0]):
            with self.subTest(score=score), self.assertRaises(RuntimeError):
                self.review(folder, score)
        self.assertFalse((folder / "judge.json").exists())
        (folder / "judge.json").write_text("bad", encoding="utf-8")
        self.assertIsNone(self.call()["rows"][0]["review"])

    def test_bad_rubric_is_rejected_before_render_or_request(self):
        for text in ("", "One (100 points)\nFull", "One (40 points)\nA\n\nTwo (59 points)\nB",
                     "One (40 points)\nA\n\nTwo (35 points)\nB\n\nThree (26 points)\nC"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                judge.parse_rubric(text)

    def test_inconsistent_total_is_excluded_without_hiding_drawing(self):
        folder = self.add("p/a", "ok")
        self.review(folder, [30, 20, 10])
        path = folder / "judge.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["score"] = 99
        path.write_text(json.dumps(data), encoding="utf-8")
        row, = self.call()["rows"]
        self.assertIsNone(row["review"])
        self.assertIsNone(row["rank"])
        self.assertTrue(row["image"])

    def test_editing_rubric_preserves_art_and_only_restores_matching_scores(self):
        folder = self.add("p/sample", "test art")
        rubric_file = self.root.parent / "judge_prompt.txt"
        text = "Layout (52 points)\nCheck placement.\n\nRouting (47 points)\nCheck traces.\n\nKey (1 point)\nCheck key."
        with patch.object(judge, "ROOT", rubric_file.parent):
            rubric_file.write_text(text, encoding="utf-8-sig")
            send = self.review(folder, [52, 47, 1])
            state = self.call()
            self.assertEqual([x["max"] for x in state["criteria"]], [52, 47, 1])
            self.assertIn("3. Key (1 point)\nCheck key.", send.call_args.args[0][0]["content"])
            self.assertEqual(state["rows"][0]["review"]["score"], 100)
            for invalid in ("Unfinished edit", None):
                if invalid is None:
                    rubric_file.unlink()
                else:
                    rubric_file.write_text(invalid, encoding="utf-8")
                data = self.call()
                self.assertEqual(data["criteria"], [])
                row, = data["rows"]
                self.assertEqual(row["image"], state["rows"][0]["image"])
                self.assertIsNone(row["review"])
                self.assertIsNone(row["rank"])
            rubric_file.write_text(text.replace("Check key.", "Check legend."), encoding="utf-8")
            self.assertIsNone(self.call()["rows"][0]["review"])
            rubric_file.write_text(text, encoding="utf-8")
            self.assertEqual(self.call(), state)

    def test_scores_do_not_cross_prompts_for_the_same_model(self):
        folder = self.add("provider/model", "same drawing", prompt="First task")
        self.review(folder, [30, 25, 20])
        first = self.call()["set"]
        second = self.add("provider/model", "same drawing", prompt="Second task")
        (second / "judge.json").write_bytes((folder / "judge.json").read_bytes())
        self.assertIsNone(self.call()["rows"][0]["rank"])
        self.review(second, [20, 15, 10])
        self.assertEqual(self.call()["rows"][0]["review"]["score"], 45)
        original = self.call(query="set=" + first)["rows"][0]
        self.assertEqual(original["review"]["score"], 75)
        self.assertEqual(original["rank"], 1)

    def test_default_check_never_reads_env_or_scores(self):
        folder = self.add("p/a", "original")
        with patch("judge.read_config", side_effect=AssertionError), patch("judge.chat", side_effect=AssertionError), \
             patch("judge.render", return_value=PNG) as render, redirect_stdout(io.StringIO()):
            self.assertEqual(judge.main(["--results", str(self.root)]), 0)
            render.assert_called_once()
        self.assertFalse((folder / "judge.json").exists())

    def test_judge_configuration_and_review_failure_preserve_art(self):
        path = self.root.parent / ".env"
        env = "OPENROUTER_BASE_URL=https://openrouter.ai/api/v1\nOPENROUTER_API_KEY=test-token\nOPENROUTER_MODEL=p/draw\n"
        path.write_text(env + "OPENROUTER_JUDGE_MODEL=p/one,p/two", encoding="utf-8")
        with self.assertRaises(ValueError):
            judge.read_config(path)
        path.write_text(env + "OPENROUTER_JUDGE_MODEL=p/vision", encoding="utf-8")
        self.assertEqual(judge.read_config(path), CONFIG)
        with patch("evaluate.read_config", return_value=CONFIG), patch("evaluate.browser_path"), \
             patch("evaluate.complete", return_value=(SVG.format("ok"), {"model": "p/draw"})), \
             patch("judge.render", return_value=PNG), patch("judge.chat", side_effect=RuntimeError("failed")) as send, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(evaluate.main(["--online", "--output", str(self.root)]), 1)
            self.assertEqual(send.call_count, 3)
        self.assertIsNone(gallery(self.root)["rows"][0]["review"])
        folder = sorted(self.root.iterdir())[0]
        self.assertEqual((folder / "answer.svg").read_text(encoding="utf-8"), SVG.format("ok"))

    def test_existing_result_review_online_path_uses_one_image_request(self):
        folder = self.add("p/sample", "ok")
        response = {"model": "p/vision", "choices": [{
            "message": {"content": json.dumps({"points": [32, 30, 20], "comment": "Clear labels."})},
            "finish_reason": "stop",
        }]}
        with patch("judge.read_config", return_value=CONFIG), patch("judge.render", return_value=PNG), \
             patch("openrouter.build_opener") as client, redirect_stdout(io.StringIO()):
            send = client.return_value.open
            send.return_value = io.BytesIO(json.dumps(response).encode())
            for _ in range(2):
                self.assertEqual(judge.main(["--online", "--results", str(self.root)]), 0)
            send.assert_called_once()
            payload = json.loads(send.call_args.args[0].data)
            self.assertEqual(payload["model"], CONFIG.judge_model)
            self.assertEqual(payload["messages"][1]["content"][1]["type"], "image_url")
            self.assertEqual(payload["response_format"]["type"], "json_schema")
            self.assertNotIn("tools", payload)
            self.assertNotIn("plugins", payload)
        self.assertTrue((folder / "judge.json").exists())
        self.assertEqual(self.call()["rows"][0]["review"]["score"], 82)
