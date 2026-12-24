"""Measure static SVGs in an isolated local browser. The public server only reads caches."""

import base64
import json
import math
import os
import secrets
import shutil
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from catalog import Entry, digest, read_entry, read_file
from svg_preview import extract_svg


SCRIPT = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")
GEOMETRY = Path(__file__).with_name("geometry.js").read_text(encoding="utf-8")
MAX_RESULT = 1_000_000


def browser_path():
    for name in ("chromium", "chromium-browser", "google-chrome", "msedge", "chrome"):
        if path := shutil.which(name):
            return path
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if folder := os.getenv(root):
            for name in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                if (Path(folder) / name).is_file():
                    return str(Path(folder) / name)
    raise RuntimeError("Offline measurements and visual reviews require a local installation of Edge, Chrome or Chromium.")


def validate(data, layout=False):
    """Bound even manually edited cache files before using them in score calculations."""
    labels, pads = data["labels"], data["pads"]
    if not isinstance(labels, list) or not isinstance(pads, list) or len(labels) > 512 or len(pads) > 2048:
        raise ValueError("Invalid measurement counts.")
    for row in labels:
        if (not isinstance(row, list) or len(row) != 8 or not isinstance(row[0], str)
                or not 1 <= len(row[0]) <= 512 or not _numbers(row[1:6])
                or min(row[3:5]) <= 0 or row[5] < 0 or type(row[6]) != int
                or type(row[7]) != int or not 0 <= row[7] <= row[6] <= 1800 * 1200):
            raise ValueError("Invalid label measurements.")
    for rect in pads:
        if (not isinstance(rect, list) or len(rect) != 4 or not _numbers(rect)
                or min(rect) < 0 or min(rect[2:]) < 2 or max(rect[2:]) > 160
                or rect[0] + rect[2] > 1800 or rect[1] + rect[3] > 1200):
            raise ValueError("Invalid pad measurements.")
    result = {"labels": labels, "pads": pads}
    if layout:
        contours = data.get("contours")
        if not isinstance(contours, list) or len(contours) != len(labels):
            raise ValueError("Missing label contours.")
        for row in contours:
            if (not isinstance(row, list) or len(row) != 3 or any(type(n) != int for n in row)
                    or not 0 <= row[2] <= row[1] <= row[0] <= 4 * 1800 * 1200):
                raise ValueError("Invalid contour counts.")
        result["contours"] = contours
        for key, size, limit in (("terminals", 4, 4096), ("ends", 2, 8192)):
            shapes = data[key]
            if not isinstance(shapes, list) or len(shapes) > limit:
                raise ValueError("Invalid geometry count.")
            for shape in shapes:
                if (not isinstance(shape, list) or len(shape) != size
                        or any(type(n) is not int or n < 0 for n in shape)
                        or shape[0] > 1800 or shape[1] > 1200
                        or size == 4 and (min(shape[2:]) < 8 or max(shape[2:]) > 120
                                         or shape[0]+shape[2] > 1801 or shape[1]+shape[3] > 1201)):
                    raise ValueError("Invalid geometry.")
            result[key] = shapes
    return result


def _numbers(values):
    return all(type(n) in (float, int) and abs(n) <= 1e7 and math.isfinite(n) for n in values)


def measurement_key(entry):
    if entry.batch:
        return digest(entry.key, SCRIPT, GEOMETRY, "1800x1200-v3")
    return digest(entry.key, SCRIPT, "1800x1200-v1")


def measurement_for(entry: Entry):
    try:
        data = json.loads(read_file(entry.folder / "measurements.json", MAX_RESULT))
        if data["input"] == measurement_key(entry):
            return validate(data, bool(entry.batch))
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return None


def measure_svg(svg, browser, *, layout=False):
    """Use a private, disposable loopback page since Edge may detach from stdout."""
    picture = base64.b64encode(extract_svg(svg).encode()).decode()
    token, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    extra = GEOMETRY if layout else ""
    collect = "Object.assign(result, await geometry(encoded, result.labels));" if layout else ""
    page = (
        '<!doctype html><meta charset="utf-8"><style>body{margin:0}</style><div id="sheet"></div>'
        f'<script nonce="{nonce}">{SCRIPT}\n{extra}\n'
        f'const encoded="{picture}";\n'
        f'measure(encoded).then(async result => {{ {collect} return result; }})'
        '.catch(() => null).then(result => '
        'fetch(location.href, {method: "POST", body: JSON.stringify(result)}))</script>'
    ).encode()
    result = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def allowed(self):
            return self.path == "/" + token and self.headers.get("Host") == host

        def do_GET(self):
            if not self.allowed():
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Security-Policy", "default-src 'none'; "
                             f"script-src 'nonce-{nonce}'; connect-src 'self'; style-src 'unsafe-inline'; "
                             "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self):
            size = self.headers.get("Content-Length", "")
            if (not self.allowed() or self.headers.get("Origin") != "http://" + host or result
                    or not size.isascii() or not size.isdecimal() or len(size) > 7 or not 0 < int(size) <= MAX_RESULT):
                self.send_error(403)
                return
            body = self.rfile.read(int(size))
            self.send_response(204)
            self.end_headers()
            result.append(body)

    with tempfile.TemporaryDirectory(prefix="pelican-measure-", ignore_cleanup_errors=True) as work, \
            ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        host = f"127.0.0.1:{server.server_port}"
        server.timeout = 0.1
        command = [
            browser, "--headless=new", "--disable-background-networking", "--disable-sync",
            "--disable-extensions", "--disable-component-update", "--no-first-run",
            "--no-default-browser-check", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            "--no-proxy-server", "--hide-scrollbars", "--force-device-scale-factor=1",
            "--window-size=1800,1200", "--virtual-time-budget=5000", f"--user-data-dir={work}/profile",
            "--dump-dom", f"http://{host}/{token}",
        ]
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as job:
            deadline = time.monotonic() + 30
            while not result and time.monotonic() < deadline:
                server.handle_request()
            try:
                job.wait(timeout=5)
            except subprocess.TimeoutExpired:
                job.kill()
        if not result:
            raise RuntimeError("The offline SVG measurement timed out.")
        try:
            return validate(json.loads(result[0]), layout)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise RuntimeError("The offline browser could not measure this SVG.") from None


def ensure_measured(entry: Entry):
    saved = measurement_for(entry)
    if saved is not None:
        return saved
    measured = measure_svg(entry.svg, browser_path(), layout=bool(entry.batch))
    if read_entry(entry.folder)[1].key != entry.key:
        raise RuntimeError("The drawing changed during measurement.")
    raw = json.dumps({"input": measurement_key(entry), **measured}, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_RESULT:
        raise ValueError("Measurement file exceeds the size limit.")
    with tempfile.NamedTemporaryFile(dir=entry.folder, delete=False) as tmp:
        tmp.write(raw)
    Path(tmp.name).replace(entry.folder / "measurements.json")
    return measured
