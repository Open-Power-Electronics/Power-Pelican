"""Read validated online entries. Three-attempt batches have separate round IDs."""

import hashlib
import json
import re
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from svg_preview import extract_svg


ATTEMPTS = 3
MODEL_ID = re.compile(r"[a-zA-Z0-9._~+:/-]{1,200}")
BATCH_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9]{6}")


@dataclass(frozen=True)
class Entry:
    key: str
    model: str
    svg: str
    timestamp: float
    folder: Path
    batch: str | None
    attempt: int


@dataclass
class Contest:
    key: str
    prompt: str
    entries: dict[tuple[str, int], Entry]
    attempts: int

    @property
    def latest(self):
        return max(entry.timestamp for entry in self.entries.values())


def _check_path(path: Path, directory=False):
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("Linked paths are excluded.")
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode):
        raise ValueError("Unexpected file type.")


def read_file(path: Path, limit: int):
    _check_path(path)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized input.")
    return raw.decode("utf-8-sig")


def digest(*parts):
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _online_report(folder: Path):
    _check_path(folder, directory=True)
    data = json.loads(read_file(folder / "report.json", 256_000))
    if not isinstance(data, dict) or data.get("mode") != "online":
        raise ValueError("Expected an online result.")
    return data


def batch_models(root: Path, selected: str) -> set[str]:
    """Include requested models even if all their drawings failed and discovery skipped them."""
    requested, resolved, returned = set(), set(), set()
    for folder in root.iterdir():
        try:
            data = _online_report(folder)
        except (OSError, ValueError, RecursionError):
            continue
        batch, prompt = data.get("batch"), data.get("prompt")
        if (not isinstance(batch, str) or not BATCH_ID.fullmatch(batch)
                or not isinstance(prompt, str) or digest(prompt, batch) != selected):
            continue
        name, model = data.get("requested_model"), data.get("model")
        if not isinstance(name, str) or not MODEL_ID.fullmatch(name):
            continue
        requested.add(name)
        if not data.get("error") and isinstance(model, str) and MODEL_ID.fullmatch(model):
            resolved.add(name)
            returned.add(model)
    return returned | (requested - resolved)


def read_entry(folder: Path) -> tuple[str, Entry]:
    data = _online_report(folder)
    if data.get("error"):
        raise ValueError("Expected a successful online result.")
    prompt, model = data["prompt"], data["model"]
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 16000:
        raise ValueError("Invalid prompt.")
    if not isinstance(model, str) or not MODEL_ID.fullmatch(model):
        raise ValueError("Invalid model.")
    batch, attempt = None, 1
    if "batch" in data or "attempt" in data:
        batch, attempt = data["batch"], data["attempt"]
        if (not isinstance(batch, str) or not BATCH_ID.fullmatch(batch)
                or type(attempt) is not int or not 1 <= attempt <= ATTEMPTS):
            raise ValueError("Invalid batch or attempt number.")
    timestamp = datetime.fromisoformat(data["time"].replace("Z", "+00:00")).timestamp()
    svg = extract_svg(read_file(folder / "answer.svg", 2_000_000))
    return prompt, Entry(digest(prompt, model, svg), model, svg, timestamp, folder, batch, attempt)


def discover(root: Path) -> dict[str, Contest]:
    """Keep each attempt, even if a model returned the same SVG twice."""
    if not root.exists():
        return {}
    _check_path(root, directory=True)
    rounds = {}
    for folder in sorted(root.iterdir()):
        try:
            prompt, entry = read_entry(folder)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            # Incomplete writes and unrelated results must not hide valid drawings.
            continue
        key = digest(prompt, entry.batch) if entry.batch else digest(prompt)
        group = rounds.setdefault(key, Contest(key, prompt, {}, ATTEMPTS if entry.batch else 1))
        slot = (entry.model, entry.attempt)
        if slot not in group.entries or group.entries[slot].timestamp <= entry.timestamp:
            group.entries[slot] = entry

    contests = sorted(rounds.values(), key=lambda c: c.latest, reverse=True)
    return {c.key: c for c in contests}
