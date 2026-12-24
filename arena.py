"""Read-only WSGI gallery with local measurements and optional visual reviews."""

import argparse
import base64
import json
import os
from http import HTTPStatus
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlsplit
from wsgiref.simple_server import WSGIServer, make_server

from catalog import discover
from judge import criteria, review_for
from score import CODE_CRITERIA, TRIAL_CRITERIA, CODE_MAX, PIN_NAMES, VISUAL_MAX, code_for, combined


ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
GUIDE_IMAGES = (
    "snvu936a-fig-4-2.png",
    "snvu936a-fig-4-3.png",
    "snvu936a-fig-4-4.png",
    "snvu936a-fig-4-5.png",
    "snvu936a-fig-4-6.png",
)
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/site.css": ("site.css", "text/css; charset=utf-8"),
    "/openpe-mark.svg": ("openpe-mark.svg", "image/svg+xml"),
    "/power-pelican.svg": ("power-pelican.svg", "image/svg+xml"),
    **{f"/{name}": (name, "image/png") for name in GUIDE_IMAGES},
    "/inter.woff2": ("inter-latin-opsz-normal.woff2", "font/woff2"),
    "/mono.woff2": ("jetbrains-mono-latin-wght-normal.woff2", "font/woff2"),
}


def best_rows(group, rubric):
    """Keep the winning entry together and index the other drawings by run number."""
    by_model = {}
    for entry in group.entries.values():
        review = review_for(entry, rubric) if rubric else None
        if review:
            del review["requested_judge"]
        row = {"model": entry.model, "review": review, **combined(code_for(entry), review)}
        by_model.setdefault(entry.model, []).append((entry, row))

    def priority(candidate):
        entry, row = candidate
        return (row["score"] if row["score"] is not None else -1, -entry.attempt)

    for candidates in by_model.values():
        winner, row = max(candidates, key=priority)
        if group.attempts > 1:
            scores = [None] * group.attempts
            other_images = {}
            for entry, result in candidates:
                scores[entry.attempt - 1] = result["score"]
                if entry.attempt != winner.attempt:
                    other_images[str(entry.attempt)] = base64.b64encode(entry.svg.encode()).decode("ascii")
            row.update(attempt=winner.attempt, scores=scores, other_images=other_images)
        row["image"] = base64.b64encode(winner.svg.encode()).decode("ascii")
        yield row


def gallery(root: Path, selected=None):
    groups = discover(root)
    if selected is None:
        selected = next(iter(groups), None)
    if selected and selected not in groups:
        return None
    # A missing or partially edited rubric must not take the gallery offline.
    # Withhold scores until we can verify them against the active criteria.
    try:
        rubric = criteria()
    except (OSError, ValueError):
        rubric = []
    options = [{"id": c.key, "count": len({e.model for e in c.entries.values()}),
                "prompt": c.prompt, **({"attempts": c.attempts} if c.attempts > 1 else {})} for c in groups.values()]
    group = groups.get(selected)
    rows = list(best_rows(group, rubric)) if group else []
    code_criteria = TRIAL_CRITERIA if group and group.attempts > 1 else CODE_CRITERIA

    def sort_key(row):
        return (row["score"] is None, -(row["score"] or 0), row["model"].lower())

    rows.sort(key=sort_key)
    rank = 0
    for i, row in enumerate(rows):
        if row["score"] is not None and (not i or row["score"] != rows[i - 1]["score"]):
            rank = i + 1
        row["rank"] = rank if row["score"] is not None else None
    return {"sets": options, "set": selected, "criteria": rubric, "rows": rows,
            "code_criteria": code_criteria, "pins": PIN_NAMES,
            "weights": {"code": CODE_MAX, "visual": VISUAL_MAX}}


class Gallery:
    def __init__(self, results: Path, origin: str):
        self.results = results
        url = urlsplit(origin.rstrip("/"))
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.path or url.query or url.fragment:
            raise ValueError("Set the public origin to a scheme and host, with an optional port.")
        self.host = url.netloc.lower()

    def __call__(self, env, start_response):
        headers = [
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
             "img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'none'; "
             "frame-ancestors 'none'; form-action 'none'"),
            ("Cache-Control", "no-store"),
        ]
        status = 200
        mime = "application/json; charset=utf-8"
        try:
            path = env["PATH_INFO"]
            if env.get("HTTP_HOST", "").lower() != self.host:
                status, data = 403, b'{"error":"Unexpected host."}'
            elif env["REQUEST_METHOD"] != "GET":
                status, data = 405, b'{"error":"This site is read-only."}'
            elif path in ASSETS:
                name, mime = ASSETS[path]
                data = (WEB / name).read_bytes()
            elif path == "/api/gallery":
                args = parse_qs(env.get("QUERY_STRING", ""))
                result = gallery(self.results, args.get("set", [None])[0])
                if result is None:
                    status, data = 404, b'{"error":"This prompt is no longer available."}'
                else:
                    data = json.dumps(result).encode()
            else:
                status, data = 404, b'{"error":"Not found."}'
        except (OSError, ValueError):
            status, mime = 503, "application/json; charset=utf-8"
            data = b'{"error":"The gallery is temporarily unavailable."}'
        start_response(f"{status} {HTTPStatus(status).phrase}",
                       headers + [("Content-Type", mime), ("Content-Length", str(len(data)))])
        return [data]


def create_app():
    """WSGI factory. Set PELICAN_ORIGIN to the external HTTPS origin behind a proxy."""
    return Gallery(Path(os.getenv("PELICAN_RESULTS", ROOT / "results")),
                   os.getenv("PELICAN_ORIGIN", "http://127.0.0.1:8765"))


class ThreadedServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Start the local Power-Pelican gallery.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    address = f"http://127.0.0.1:{args.port}"
    app = Gallery(args.results, address)
    with make_server("127.0.0.1", args.port, app, server_class=ThreadedServer) as server:
        print(f"Power-Pelican is running at {address}/  Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
