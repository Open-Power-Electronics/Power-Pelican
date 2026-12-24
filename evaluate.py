"""Generate three attempts per model or extract an SVG from a local response."""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from catalog import ATTEMPTS, read_entry
from judge import browser_path, criteria, judge_entry
from openrouter import complete, read_config
from svg_preview import extract_response_svg


ROOT = Path(__file__).resolve().parent


def model_folder(model: str) -> str:
    """Keep the provider and model readable on Windows. The batch index ensures uniqueness."""
    return re.sub(r"[^a-zA-Z0-9._-]", "-", model.replace("/", "--"))[:100].rstrip(".")


def prepare_result(folder: Path, mode: str, prompt: str) -> dict:
    # Confirm that the prompt can be saved before spending any credits.
    folder.mkdir(parents=True)
    (folder / "prompt.txt").write_text(prompt, encoding="utf-8", newline="")
    return {
        "mode": mode, "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "prompt": prompt, "model": None, "error": None,
    }


def save_result(folder: Path, report: dict, answer: str | None) -> int:
    if answer is not None:
        raw = answer.encode("utf-8")
        (folder / "response.txt").write_bytes(raw)
        report["sha256"] = hashlib.sha256(raw).hexdigest()
        try:
            svg = extract_response_svg(answer)
        except ValueError as exc:
            report["error"] = str(exc)
        else:
            (folder / "answer.svg").write_bytes(svg.encode("utf-8"))

    data = json.dumps(report, ensure_ascii=False, indent=2)
    (folder / "report.json").write_text(data + "\n", encoding="utf-8")
    if report.get("finish_reason") == "length":
        print("The response reached the model's length limit and may be incomplete.")
    if report["error"]:
        print(f"{report['error']} See {folder}", file=sys.stderr)
        return 1 if answer is None else 2
    print(f"Saved {folder / 'answer.svg'}")
    return 0


def run(args) -> int:
    prompt = args.prompt.read_text(encoding="utf-8-sig").strip()
    if not prompt:
        raise ValueError("The prompt file is empty.")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if not args.online:
        source = args.input or ROOT / "examples" / "flybuck.svg"
        answer = source.read_bytes().decode("utf-8-sig")
        mode = "file" if args.input else "offline"
        folder = args.output / f"{stamp}-{mode}"
        report = prepare_result(folder, mode, prompt)
        report["file"] = source.name
        if not args.input:
            print("Offline example. Using a fixed SVG without calling OpenRouter.")
        return save_result(folder, report, answer)

    config = read_config(ROOT / ".env")
    count = len(config.models)
    if config.judge_model:
        rubric = criteria()
        browser_path()
        print(f"Judge: {config.judge_model}. One additional request per valid SVG.")
    print(f"Selected models: {count}. {ATTEMPTS} attempts each. Charges may apply. No retries.")
    statuses = []
    review_failed = False
    for attempt in range(1, ATTEMPTS + 1):
        for index, model in enumerate(config.models, 1):
            folder = args.output / f"{stamp}-{index:02d}-{model_folder(model)}-try{attempt}"
            report = prepare_result(folder, "online", prompt)
            report.update(requested_model=model, batch=stamp, attempt=attempt)
            print(f"[{index}/{count}] {model} · attempt {attempt}/{ATTEMPTS}", flush=True)
            try:
                answer, metadata = complete(prompt, config, model)
                report.update(metadata)
            except RuntimeError as exc:
                answer = None
                report["error"] = str(exc)
            statuses.append(save_result(folder, report, answer))
            if not statuses[-1] and config.judge_model:
                try:
                    task, entry = read_entry(folder)
                    judge_entry(entry, task, rubric, config)
                except (OSError, ValueError, RuntimeError) as exc:
                    review_failed = True
                    print(f"SVG saved. Review failed. {exc}", file=sys.stderr)

    print(f"Saved {statuses.count(0)} of {count * ATTEMPTS} SVGs in {args.output}.")
    return 1 if review_failed or 1 in statuses else max(statuses)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Power-Pelican | SVG generation and extraction",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Save the offline example (default)")
    mode.add_argument("--input", type=Path, help="Extract an SVG from a local file without using the API")
    mode.add_argument("--online", action="store_true", help="Request three SVGs per model (charges may apply)")
    mode.add_argument("--menu", action="store_true", help="Show the interactive menu")
    parser.add_argument("--prompt", type=Path, default=ROOT / "prompt.txt", help="Read a UTF-8 prompt file")
    parser.add_argument("--output", type=Path, help="Override results/ or .arena/offline/ for the fixed example")
    args = parser.parse_args(argv)
    try:
        if args.menu:
            print("\n  Power-Pelican  /  LMR71915 Fly-Buck\n")
            print("  1  Offline example (default, no API calls)")
            print("  2  Live test via OpenRouter (3 attempts per model and optional reviews, charges apply)")
            selection = input("\nChoose [1/2] or press Enter for the offline example > ").strip()
            if selection not in ("", "1", "2"):
                raise ValueError("Choose 1 or 2.")
            args.online = selection == "2"
        if args.output is None:
            args.output = ROOT / "results" if args.online or args.input else ROOT / ".arena" / "offline"
        return run(args)
    except (ValueError, RuntimeError, OSError, EOFError) as exc:
        print("Failed.", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
