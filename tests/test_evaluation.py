"""No provider, DNS or socket access is required, even for the online-path tests."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import evaluate
import openrouter
from svg_preview import extract_response_svg, extract_svg


ROOT = evaluate.ROOT
FIXTURE = (ROOT / "examples/flybuck.svg").read_text(encoding="utf-8")
ENV = """OPENROUTER_BASE_URL=https://openrouter.ai/api/v1/
OPENROUTER_API_KEY=test-key-not-real
OPENROUTER_MODEL="test/model"
"""


def svg(body, size='viewBox="0 0 90 60"'):
    return f'<svg xmlns="http://www.w3.org/2000/svg" {size}>{body}</svg>'


class ExtractionTests(unittest.TestCase):
    def test_sample_and_markdown(self):
        self.assertEqual(extract_svg(FIXTURE), FIXTURE.strip())
        wrapped = "\x60\x60\x60svg\n" + FIXTURE + "\n\x60\x60\x60"
        self.assertEqual(extract_svg(wrapped), FIXTURE.strip())

    def test_one_fenced_drawing_with_commentary_keeps_static_checks(self):
        drawing = svg("<circle/>")
        block = "```svg\r\n" + drawing + "\r\n```"
        self.assertEqual(extract_response_svg("Design notes\r\n" + block + "\r\nAssumptions."), drawing)
        for invalid in (block + "\n" + block, drawing + "\n" + block,
                        "Intro\n" + block.replace("<circle/>", "<script>unsafe()</script>")):
            with self.assertRaises(ValueError):
                extract_response_svg(invalid)

    def test_extraction_is_independent_of_subject(self):
        drawing = svg("<text>Any text</text>")
        self.assertEqual(extract_svg(drawing), drawing)
        drawing = svg('<style>/* pad */ .p {fill:url(#gold)}</style><path class="p"/>')
        self.assertEqual(extract_svg(drawing), drawing)

    def test_unfenced_svg_with_separate_prose_keeps_exact_xml(self):
        drawing = '<?xml version="1.0" encoding="UTF-8"?>\r\n' + svg("<text>µF</text>")
        for before, after in (("", "\n\n**Notes**\nPinout to verify."),
                              ("Illustration below.\r\n", ""),
                              ("Notes.\n\n", "\nAssumptions.")):
            self.assertEqual(extract_response_svg(before + drawing + after), drawing)
        with self.assertRaises(ValueError):
            extract_svg(drawing + "\nExtra text.")

    def test_unfenced_extraction_never_repairs_or_replaces_markup(self):
        drawing = svg("<circle/>")
        for invalid in (drawing + "\n" + drawing, "<!DOCTYPE svg>\n" + drawing,
                        "<?xml-stylesheet href='file:///example'?>\n" + drawing,
                        "<html>\n" + drawing + "\n</html>", drawing + "\n<script/>",
                        "Here it is\n" + svg("<script/>") + "\nNotes.", drawing[:-6] + "\nNotes."):
            with self.subTest(source=invalid[:45]), self.assertRaises(ValueError):
                extract_response_svg(invalid)

    def test_reject_invalid_documents(self):
        for source in ("", "Here is the artwork\n" + FIXTURE, FIXTURE + FIXTURE, FIXTURE[:-15],
                       '<svg><rect/></svg>', svg("<svg><rect/></svg>"), "<!DOCTYPE svg>" + FIXTURE,
                       '<?xml-stylesheet href="file:///example"?>' + FIXTURE):
            with self.subTest(source=source[:30]), self.assertRaises(ValueError):
                extract_svg(source)

    def test_static_subset(self):
        shadow = svg('<filter id="shadow"><feComponentTransfer><feFuncA type="linear" slope=".6"/>'
                     '</feComponentTransfer></filter>')
        self.assertEqual(extract_svg(shadow), shadow)
        for content in (
            '<filter><feComponentTransfer><feFuncA onload="bad()"/></feComponentTransfer></filter>',
            "<script>alert(1)</script>", '<image href="data:image/png;base64,abc"/>',
            '<foreignObject/>', '<animate/>', '<rect onload="bad()"/>',
            '<g xml:base="https://invalid/"/>', '<use href="file:///example"/>',
            '<use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="//invalid/x"/>',
            '<rect fill="url(https://invalid)"/>', '<style>@import "bad.css"</style>',
            '<rect style="fill:u&#114;l(//invalid)"/>',
        ):
            with self.subTest(content=content), self.assertRaises(ValueError):
                extract_svg(svg("<circle/>" + content))


class RunTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.env = self.work / ".env"
        self.env.write_text(ENV, encoding="utf-8-sig")
        self.config = openrouter.read_config(self.env)
        self.out = self.work / "results"
        for target in ("socket.getaddrinfo", "socket.socket.connect"):
            blocker = patch(target, side_effect=AssertionError("unexpected network access"))
            blocker.start()
            self.addCleanup(blocker.stop)

    def invoke(self, *args):
        console = io.StringIO()
        with redirect_stdout(console), redirect_stderr(console):
            status = evaluate.main([*map(str, args), "--output", str(self.out)])
        self.assertNotIn("test-key-not-real", console.getvalue())
        return status

    def test_offline_never_reads_env_or_calls_provider(self):
        with patch("evaluate.read_config", side_effect=AssertionError), \
             patch("evaluate.complete", side_effect=AssertionError):
            self.assertEqual(self.invoke(), 0)
            self.assertEqual(self.invoke("--offline"), 0)
            self.assertEqual(self.invoke("--input", ROOT / "examples/flybuck.svg"), 0)
        folders = list(self.out.iterdir())
        self.assertEqual(len(folders), 3)
        for folder in folders:
            data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(set(data), {"mode", "time", "prompt", "sha256", "model", "file", "error"})
            self.assertIsNone(data["model"])
            self.assertIsNone(data["error"])
            self.assertEqual((folder / "answer.svg").read_text(encoding="utf-8"), FIXTURE.strip())
            self.assertEqual({p.name for p in folder.iterdir()},
                             {"prompt.txt", "response.txt", "report.json", "answer.svg"})

    def test_rejected_answer_preserved_without_active_svg(self):
        path = self.work / "unsafe response.txt"
        path.write_bytes(b"<script>alert(1)</script>\r\n")
        self.assertEqual(self.invoke("--input", path), 2)
        folder, = self.out.iterdir()
        self.assertEqual((folder / "response.txt").read_bytes(), path.read_bytes())
        self.assertFalse((folder / "answer.svg").exists())
        self.assertNotIn("alert(1)", (folder / "report.json").read_text(encoding="utf-8"))
        self.assertFalse(list(folder.glob("*.html")))

    def test_menu_default_saves_offline_without_launching_a_viewer(self):
        with patch("builtins.input", return_value=""), \
             patch("evaluate.read_config", side_effect=AssertionError), \
             patch("os.startfile", create=True) as launch:
            self.assertEqual(self.invoke("--menu"), 0)
            folder, = self.out.iterdir()
            self.assertTrue(folder.name.endswith("-offline"))
            self.assertFalse(list(folder.glob("*.html")))
            launch.assert_not_called()

    def test_default_example_output_is_separate_from_real_results(self):
        sample = self.work / "examples" / "flybuck.svg"
        sample.parent.mkdir()
        sample.write_text(FIXTURE, encoding="utf-8")
        (self.work / "prompt.txt").write_text("Draw a PCB.", encoding="utf-8")
        with patch("evaluate.ROOT", self.work), patch("builtins.input", return_value="1"), \
             patch("evaluate.read_config", side_effect=AssertionError), redirect_stdout(io.StringIO()):
            self.assertEqual(evaluate.main(["--menu"]), 0)
            self.assertFalse(self.out.exists())
            example, = (self.work / ".arena" / "offline").iterdir()
            self.assertEqual((example / "answer.svg").read_text(encoding="utf-8"), FIXTURE.strip())
            self.assertEqual(evaluate.main(["--input", str(sample)]), 0)
            replay, = self.out.iterdir()
            self.assertTrue(replay.name.endswith("-file"))

    def test_menu_rejects_other_modes_before_reading_credentials(self):
        with patch("builtins.input", return_value="3"), \
             patch("evaluate.read_config", side_effect=AssertionError), \
             patch("evaluate.complete", side_effect=AssertionError):
            self.assertEqual(self.invoke("--menu"), 1)
            self.assertFalse(self.out.exists())

    def test_three_independent_requests_and_editable_prompt(self):
        prompt = self.work / "test prompt.txt"
        message = "Draw an SVG with a 10 µF capacitor."
        prompt.write_text(message, encoding="utf-8-sig")
        response = {"model": "actual/model", "usage": {"total_tokens": 777},
                    "choices": [{"message": {"content": FIXTURE}, "finish_reason": "stop"}]}
        with patch("evaluate.read_config", return_value=self.config), \
             patch("openrouter.build_opener") as opener:
            send = opener.return_value.open
            send.side_effect = [io.BytesIO(json.dumps(response).encode()) for _ in range(3)]
            self.assertEqual(self.invoke("--online", "--prompt", prompt), 0)
            self.assertEqual(send.call_count, 3)
            request, = send.call_args.args
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-key-not-real")
            self.assertEqual(json.loads(request.data), {
                "model": "test/model", "messages": [{"role": "user", "content": message}], "stream": False,
            })
        folders = sorted(self.out.iterdir())
        self.assertEqual(len(folders), 3)
        reports = [json.loads((f / "report.json").read_text(encoding="utf-8")) for f in folders]
        self.assertEqual([r["attempt"] for r in reports], [1, 2, 3])
        self.assertEqual(len({r["batch"] for r in reports}), 1)
        folder = folders[0]
        data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "actual/model")
        self.assertEqual(data["usage"]["total_tokens"], 777)
        self.assertEqual(data["prompt"], message)
        self.assertEqual(set(data), {"mode", "time", "prompt", "sha256", "requested_model",
                                     "model", "finish_reason", "usage", "error", "batch", "attempt"})
        self.assertTrue(folder.name.endswith("-01-test--model-try1"))
        self.assertFalse(list(folder.glob("*.html")))
        for path in folder.iterdir():
            self.assertNotIn(b"test-key-not-real", path.read_bytes())

    def test_batch_is_ordered_deduplicated_and_keeps_each_response_separate(self):
        # The first two IDs deliberately map to the same Windows filename.
        models = ["vendor/chip:free", "vendor/chip-free", "other/chip"]
        ids = "vendor/chip:free, vendor/chip-free, vendor/chip:free , other/chip"
        self.env.write_text(ENV.replace("test/model", ids), encoding="utf-8")
        config = openrouter.read_config(self.env)
        self.assertEqual(config.models, tuple(models))
        self.assertNotIn("test-key-not-real", repr(config))
        answers = [svg(f"<text>{model}</text>") for model in models]
        responses = [
            io.BytesIO(json.dumps({"choices": [{"message": {"content": answer}}],
                                   "usage": {"total_tokens": i + 1}}).encode())
            for i, answer in enumerate(answers)
        ]
        with patch("evaluate.read_config", return_value=config), \
             patch("openrouter.build_opener") as opener, \
             patch("builtins.input", return_value="2"), \
             patch("os.startfile", create=True) as launch:
            send = opener.return_value.open
            send.side_effect = [io.BytesIO(item.getvalue()) for _ in range(3) for item in responses]
            self.assertEqual(self.invoke("--menu"), 0)
            launch.assert_not_called()
        payloads = [json.loads(call.args[0].data) for call in send.call_args_list]
        self.assertEqual([p["model"] for p in payloads], models * 3)
        self.assertEqual(len({p["messages"][0]["content"] for p in payloads}), 1)
        folders = sorted(self.out.iterdir())
        self.assertEqual(len(folders), 3 * len(models))
        suffixes = ["01-vendor--chip-free", "02-vendor--chip-free", "03-other--chip"]
        stamps = set()
        for index, folder in enumerate(folders):
            i, trial = divmod(index, 3)
            suffix = f"{suffixes[i]}-try{trial+1}"
            self.assertTrue(folder.name.endswith(suffix))
            stamps.add(folder.name.removesuffix(suffix))
            self.assertEqual({p.name for p in folder.iterdir()},
                             {"prompt.txt", "response.txt", "answer.svg", "report.json"})
            data = json.loads((folder / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(data["requested_model"], models[i])
            self.assertEqual(data["usage"]["total_tokens"], i + 1)
            self.assertEqual((folder / "response.txt").read_bytes(), answers[i].encode())
            self.assertEqual((folder / "answer.svg").read_bytes(), answers[i].encode())
        self.assertEqual(len(stamps), 1)

    def test_provider_and_svg_errors_do_not_cancel_the_rest_of_a_batch(self):
        ids = "test/good,test/limited,test/invalid,test/last"
        self.env.write_text(ENV.replace("test/model", ids), encoding="utf-8")
        config = openrouter.read_config(self.env)
        with patch("evaluate.read_config", return_value=config), \
             patch("openrouter.build_opener") as opener:
            send = opener.return_value.open
            def batch():
                return [
                    io.BytesIO(json.dumps({"choices": [{"message": {"content": FIXTURE}}]}).encode()),
                    HTTPError("test", 429, "test-key-not-real", {}, None),
                    io.BytesIO(b'{"choices":[{"message":{"content":"<svg"}}]}'),
                    io.BytesIO(json.dumps({"choices": [{"message": {"content": FIXTURE}}]}).encode()),
                ]
            send.side_effect = batch() + batch() + batch()
            self.assertEqual(self.invoke("--online"), 1)
            self.assertEqual(send.call_count, 12)
        good, limited, invalid, last = sorted(self.out.glob("*-try1"))
        self.assertTrue((good / "answer.svg").exists())
        self.assertEqual({f.name for f in limited.iterdir()}, {"prompt.txt", "report.json"})
        failure = json.loads((limited / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(failure["requested_model"], "test/limited")
        self.assertIn("429", failure["error"])
        self.assertNotIn("test-key-not-real", str(failure))
        self.assertEqual((invalid / "response.txt").read_bytes(), b"<svg")
        self.assertFalse((invalid / "answer.svg").exists())
        self.assertTrue((last / "answer.svg").exists())
        self.assertFalse(list(self.out.rglob("*.html")))

    def test_invalid_batch_is_rejected_before_billing(self):
        for ids in ("test/one,,test/two", "test/one,", "test/one, ../bad", "test/one, test/t wo"):
            with self.subTest(ids=ids):
                self.env.write_text(ENV.replace("test/model", ids), encoding="utf-8")
                with patch("evaluate.ROOT", self.work), patch("evaluate.complete") as send:
                    self.assertEqual(self.invoke("--online", "--prompt", ROOT / "prompt.txt"), 1)
                    send.assert_not_called()
                self.assertFalse(self.out.exists())

    def test_missing_or_unusable_settings(self):
        for value in ("", ENV.replace("test-key-not-real", ""), ENV.replace("test/model", ""),
                      ENV.replace("https:", "http:"), ENV + "OPENROUTER_MODEL=two\n"):
            self.env.write_text(value, encoding="utf-8")
            with self.assertRaises(ValueError):
                openrouter.read_config(self.env)
        with patch("evaluate.read_config", side_effect=ValueError("Set the API key.")), \
             patch("evaluate.complete", side_effect=AssertionError):
            self.assertEqual(self.invoke("--online"), 1)
        self.assertFalse(self.out.exists())

    def test_explicit_reasoning_effort_passes_through(self):
        with patch("openrouter.build_opener") as opener:
            send = opener.return_value.open
            send.return_value = io.BytesIO(json.dumps({"choices": [{"message": {"content": FIXTURE}}]}).encode())
            messages = [{"role": "user", "content": "Draw a PCB."}]
            openrouter.chat(messages, self.config, "test/model", effort="xhigh", timeout=900)
            self.assertEqual(json.loads(send.call_args.args[0].data)["reasoning"], {"effort": "xhigh"})
            self.assertEqual(send.call_args.kwargs["timeout"], 900)

    def test_http_and_provider_errors_do_not_retry_or_echo(self):
        for error in (HTTPError("test", 401, "test-key-not-real", {}, None),
                      URLError("test-key-not-real"), TimeoutError()):
            with patch("openrouter.build_opener") as opener:
                send = opener.return_value.open
                send.side_effect = error
                with self.assertRaises(RuntimeError) as caught:
                    openrouter.complete("draw", self.config, "test/model")
                self.assertNotIn("test-key-not-real", str(caught.exception))
                send.assert_called_once()
        for body in (b"not JSON", b'{"error":{"message":"test-key-not-real"}}',
                     b'{"choices":[]}', b'{"choices":[{"message":{"content":""}}]}'):
            with patch("openrouter.build_opener") as opener:
                opener.return_value.open.return_value = io.BytesIO(body)
                with self.assertRaises(RuntimeError) as caught:
                    openrouter.complete("draw", self.config, "test/model")
                self.assertNotIn("test-key-not-real", str(caught.exception))
