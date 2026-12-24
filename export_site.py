"""Build the read-only Power-Pelican page in an OpenPE landing site checkout."""

import argparse
import hashlib
import json
import stat
import sys
import tempfile
from pathlib import Path

from arena import GUIDE_IMAGES, WEB, gallery
from catalog import batch_models, discover, read_file


ROOT = Path(__file__).resolve().parent
CANONICAL = "https://open-power-electronics.github.io/power-pelican/"
MARKER = '<meta name="generator" content="Power-Pelican">'
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
          "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'")
LICENSES = ("Inter-OFL.txt", "JetBrains-Mono-OFL.txt", "OpenPE-Apache-2.0.txt")


def public_data(root: Path, selected=None):
    """Export a single reviewed prompt, with no information about other local rounds."""
    if selected is None:
        groups = discover(root)
        if len(groups) != 1:
            raise ValueError("Select exactly one saved prompt with --round and its ID.")
        selected = next(iter(groups))
    state = gallery(root, selected)
    if not state or not state["rows"]:
        raise ValueError("A complete round with code checks and visual reviews is required.")
    group = next(item for item in state["sets"] if item["id"] == selected)
    # Local browsing may show work in progress. Never publish unequal trial counts.
    totals = {row["model"]: row.get("scores", [row["score"]]) for row in state["rows"]}
    if "attempts" in group:
        for model in sorted(batch_models(root, selected) - totals.keys()):
            totals[model] = [None] * group["attempts"]
    missing = []
    for model, scores in totals.items():
        gaps = [str(i) for i, score in enumerate(scores, 1) if score is None]
        if gaps:
            missing.append(f"{model} (runs {', '.join(gaps)})")
    if missing:
        raise ValueError("Missing scored drawings for " + ", ".join(missing) + ".")
    rows = []
    for row in state["rows"]:
        review = row["review"]
        rows.append({
            **{name: row[name] for name in ("model", "rank", "score", "visual", "code", "image")},
            **{name: row[name] for name in ("attempt", "scores", "other_images") if name in row},
            "review": {name: review[name] for name in ("judge", "points", "comment", "score")},
        })
    return {
        "sets": [group], "set": selected, "weights": state["weights"], "rows": rows,
        **{key: [{"label": item["label"], "max": item["max"]} for item in state[key]]
           for key in ("code_criteria", "criteria")},
    }


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def versioned(name, content):
    return name + "?v=" + hashlib.sha256(content).hexdigest()[:12]


def gallery_files(data):
    """Keep rankings small and serve drawings as inert JSON, never as same-origin SVG documents."""
    files = {}
    rows = [dict(row) for row in data["rows"]]

    def pack(name, drawings):
        # A stale pack from a different deployment must never show a different model's drawing.
        keys = {svg: hashlib.sha256(svg.encode("ascii")).hexdigest()[:24] for svg in drawings}
        if not keys:
            return {}
        files[name] = json_bytes({key: svg for svg, key in keys.items()})
        url = versioned(name, files[name])
        return {svg: {"url": url, "key": key} for svg, key in keys.items()}

    # Group nearby rows so scrolling needs only a few requests. Keep other runs off the
    # critical path even when every winning drawing is visible.
    for i, start in enumerate(range(0, len(rows), 4), 1):
        group = rows[start:start + 4]
        best = pack(f"best-{i}.json", (row["image"] for row in group))
        runs = pack(f"runs-{i}.json", (svg for row in group for svg in row.get("other_images", {}).values()))
        for row in group:
            row["image"] = best[row["image"]]
            if "other_images" in row:
                row["other_images"] = {run: runs[svg] for run, svg in row["other_images"].items()}
    files["gallery.json"] = json_bytes({**data, "rows": rows})
    return files


def assets(data):
    """Keep the live server and static page on the same HTML, JS and CSS."""
    files = {
        **gallery_files(data),
        "app.js": (WEB / "app.js").read_text(encoding="utf-8").encode(),
        "site.css": (WEB / "site.css").read_text(encoding="utf-8").encode(),
        "power-pelican.svg": (WEB / "power-pelican.svg").read_bytes(),
        **{name: (WEB / name).read_bytes() for name in GUIDE_IMAGES},
        "inter.woff2": (WEB / "inter-latin-opsz-normal.woff2").read_bytes(),
        "mono.woff2": (WEB / "jetbrains-mono-latin-wght-normal.woff2").read_bytes(),
        "NOTICE.txt": "\n\n".join(
            name + "\n\n" + (ROOT / "notices" / name).read_text(encoding="utf-8").strip()
            for name in LICENSES).encode() + b"\n\n" + (
                "snvu936a-fig-4-2.png\nFigure 4-2, Top Layer Silkscreen (Top View), SNVU936A, page 12.\n"
                "snvu936a-fig-4-3.png\nFigure 4-3, Top Layer Layout (Top View), SNVU936A, page 12.\n"
                "snvu936a-fig-4-4.png\nFigure 4-4, Mid Layer 1 Layout (Top View), SNVU936A, page 12.\n"
                "snvu936a-fig-4-5.png\nFigure 4-5, Mid Layer 2 Layout (Top View), SNVU936A, page 13.\n"
                "snvu936a-fig-4-6.png\nFigure 4-6, Bottom Layer Layout (Bottom View), SNVU936A, page 13.\n"
                "© 2026 Texas Instruments Incorporated.\n"
                "https://www.ti.com/lit/ug/snvu936a/snvu936a.pdf#page=12\n"
            ).encode(),
    }
    page = (WEB / "index.html").read_text(encoding="utf-8")
    page = page.replace('<meta charset="utf-8">', f'''<meta charset="utf-8">
  {MARKER}
  <meta http-equiv="Content-Security-Policy" content="{POLICY}">
  <meta name="referrer" content="no-referrer">
  <link rel="canonical" href="{CANONICAL}">''')
    page = page.replace('data-gallery="api/gallery"', 'data-gallery="gallery.json"')
    page = page.replace('href="https://open-power-electronics.github.io/"', 'href="/"')
    page = page.replace('"openpe-mark.svg"', '"/brand/openpe-mark.svg"')
    for name in ("gallery.json", "site.css", "app.js", *GUIDE_IMAGES):
        if page.count(f'"{name}"') != 1:
            raise ValueError(f"Expected a single reference to {name}.")
        page = page.replace(f'"{name}"', f'"{versioned(name, files[name])}"')
    # Match fetch()'s CORS mode so the browser can reuse this request.
    manifest = versioned("gallery.json", files["gallery.json"])
    page = page.replace('<link rel="stylesheet"', f'<link rel="preload" href="{manifest}" '
                         'as="fetch" crossorigin>\n  <link rel="stylesheet"')
    if MARKER not in page or 'class="wordmark" href="/"' not in page:
        raise ValueError("Missing OpenPE navigation or export metadata.")
    files["index.html"] = page.encode()
    return files


def linked(path):
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def export(site: Path, files: dict, check=False):
    """Only update known files inside the dedicated static directory. Never prune user files."""
    public = site.resolve(strict=True) / "public"
    if not public.is_dir() or linked(public):
        raise ValueError("Expected the OpenPE site public directory.")
    mark = public / "brand" / "openpe-mark.svg"
    if read_file(mark, 100_000).splitlines() != read_file(WEB / "openpe-mark.svg", 100_000).splitlines():
        raise ValueError("The OpenPE site and gallery marks differ.")
    dest = public / "power-pelican"
    if dest.is_symlink() or (dest.exists() and (linked(dest) or not dest.is_dir())):
        raise ValueError("Expected a regular Power-Pelican directory.")
    if dest.exists():
        existing = list(dest.iterdir())
        if any(linked(p) or not p.is_file() or p.name not in files for p in existing):
            raise ValueError("Unexpected content in public/power-pelican. Review it before exporting.")
        index = dest / "index.html"
        if existing and (not index.is_file() or MARKER not in read_file(index, 100_000)):
            raise ValueError("Refusing to overwrite an unrelated site.")
    changed = [name for name, content in files.items()
               if not (dest / name).exists() or (dest / name).read_bytes() != content]
    if changed and check:
        raise ValueError("Outdated site files: " + ", ".join(changed))
    if changed:
        dest.mkdir(exist_ok=True)
        for name in changed:
            with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
                tmp.write(files[name])
            Path(tmp.name).replace(dest / name)
    return dest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--site", type=Path, required=True, help="Local OpenPE landing site root")
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--round", dest="selected", help="Exact prompt ID when there are multiple rounds")
    parser.add_argument("--check", action="store_true", help="Check the exported files without writing")
    args = parser.parse_args(argv)
    try:
        data = public_data(args.results, args.selected)
        dest = export(args.site, assets(data), args.check)
        drawings = sum(1 + len(row.get("other_images", {})) for row in data["rows"])
        print(f"{len(data['rows'])} models, {drawings} reviewed drawings. "
              f"{'Verified' if args.check else 'Prepared'} {dest}")
        return 0
    except (OSError, ValueError) as exc:
        print("Site export failed.", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
