"""Offline rubric for the LMR71915 dual-output Fly-Buck illustration."""

import argparse
import math
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

from catalog import discover
from measure import ensure_measured, measurement_for


ROOT = Path(__file__).resolve().parent
CODE_CRITERIA = [
    {"label": "Board labels", "max": 24,
     "description": "LMR71915 earns 4 points. Input and return earn 2 each. Two separate output labels "
                    "earn 3 each. Magnetics and rectification earn 3 each. Top and bottom copper labels earn 2 each."},
    {"label": "Package and pins", "max": 26,
     "description": "An HSOP-8 label earns 3 points. Aligned pads near the controller earn 7 for 4 + 4 or 3 for 4 + 3. "
                    "With LMR71915 identified, each pin earns 2 for a match, 1 for an unspecified function "
                    "or 0 for a conflict."},
    {"label": "Label readability", "max": 20,
     "description": "Four checks worth 5 points each measure the share of labels in frame, at least 14 px in size, "
                    "free of substantial overlap and visible at 3:1 contrast. We measure at 1,800 × 1,200 pixels."},
]
CODE_MAX = sum(part["max"] for part in CODE_CRITERIA)
VISUAL_MAX = 100 - CODE_MAX

TRIAL_CRITERIA = [
    {"label": "Board features", "max": 20,
     "description": "Visible controller, input, return, two separated outputs, power stage and copper layer names."},
    {"label": "Layout and pins", "max": 30,
     "description": "Check the pad rows, numbered pin functions, terminal positions and visible stroke endpoints."},
    {"label": "Label readability", "max": 20,
     "description": "Check letter contours, local contrast, size and spacing. Obscured or merged text earns no credit."},
]

# TI SNVSCT0A table 5-1. Aliases refer to the same named signal or on-time function.
PIN_NAMES = ("GND", "VIN", "EN/UVLO", "RT", "FB", "PGOOD", "BST", "SW")
ALIASES = {"EN": "EN/UVLO", "UVLO": "EN/UVLO", "PG": "PGOOD", "BOOT": "BST", "RON": "RT"}
FUNCTION = r"(?:EN/UVLO|RT/SYNC|AGND|PGND|GND|VIN|UVLO|EN|RON|RT|FB|PGOOD|PG|BOOT|BST|SW|COMP|SS|VCC|SYNC|NC)"
PIN_PAIR = re.compile(r"(?<![\w.])([1-8])(?:\s*[:=.-]\s*|\s+)(" + FUNCTION + r")\b")
REVERSED_PIN = re.compile(r"(" + FUNCTION + r")\s+([1-8])")
ANCHOR = re.compile(r"\b(?:U1|IC1|LMR\s*71915|LMR|HSOP[- ]?8)\b")
CHIP = re.compile(r"\bLMR\s*71915\b")


def clean(value):
    return unicodedata.normalize("NFKC", value).upper().translate(str.maketrans("−‐‑–—", "-----"))


def center(row):
    return row[1] + row[3] / 2, row[2] + row[4] / 2


def in_frame(row):
    _, x, y, w, h = row[:5]
    return x >= -0.5 and y >= -0.5 and x + w <= 1800.5 and y + h <= 1200.5


def visible(row):
    return row[5] >= 6 and row[6] >= max(3, row[3] * row[4] * 0.01)


def check(name, points, maximum, note):
    return {"label": name, "score": points, "max": maximum, "detail": note}


def output_labels(labels):
    """Count separated output terminals, never a title containing two rail names."""
    choices = []
    pattern = re.compile(r"(?<![A-Z0-9])([+-]?)(V?OUT(?:PUT)?|V?ISO)[_ -]?([12AB])?\b")
    for row in labels:
        text = clean(row[0])
        if len(text) > 40 or re.search(r"\b(?:TP\d+|DUAL|CONVERTER|FLY-BUCK)\b", text):
            continue
        found = []
        for sign, kind, suffix in pattern.findall(text):
            if suffix:
                key = "1" if suffix in "1A" else "2"
            elif kind == "VISO":
                key = "2"
            elif kind == "VOUT":
                key = "2" if sign == "-" else "1"
            else:
                continue
            found.append(key)
        if not found and re.fullmatch(r"[+]?\d+(?:\.\d+)?\s*V\s+ISO", text):
            found.append("2")
        if len(set(found)) == 1:
            choices.append((found[0], row))
    for a, first in choices:
        for b, second in choices:
            if a != b and math.dist(center(first), center(second)) >= 60:
                return [first[0], second[0]]
    return [choices[0][1][0]] if choices else []


def board_checks(labels, *, terminals=None):
    texts = [clean(row[0]) for row in labels]
    short = [s for s in texts if len(s) <= 40 and not PIN_PAIR.search(s) and not REVERSED_PIN.fullmatch(s)]

    def has(pattern, items=short):
        return any(re.search(pattern, s) for s in items)

    device = has(CHIP, texts) or any(
        math.dist(center(a), center(b)) <= 80 for a in labels if clean(a[0]) == "LMR"
        for b in labels if clean(b[0]) == "71915")
    if terminals is None:
        vin = has(r"\b(?:V[_ ]?IN|INPUT|DC IN|J1\s*.?\s*IN)\b")
        ground = has(r"(?<![A-Z0-9])(?:(?:P|S|A)?GND|RTN|RET|RETURN)\d?\b")
        outputs = output_labels(labels)
        stage_weight, layer_weight = 3, 2
    else:
        vin, outputs = terminals
        ground = has(r"\b(?:(?:ISO|[PSA])?GND|RTN|RET|RETURN)\d?\b", [s.replace("_", " ") for s in short])
        stage_weight, layer_weight = 2, 1
    signals = [
        ("Input", 2, vin), ("Return", 2, ground),
        ("Magnetics", stage_weight, has(r"\b(?:T[1-9]\d*|L1|COUPLED|XFMR|TRANSFORMER)\b")),
        ("Rectifier", stage_weight, has(r"\b(?:D[1-9]\d*|DSEC|RECTIFIER|SCHOTTKY)\b")),
    ]
    layers = [s for s in texts if not re.search(r"\b(?:NOT SHOWN|OMITTED|HIDDEN|NO COPPER)\b", s)]
    top = has(r"\b(?:TOP|FRONT)\s*[:/-]?\s*(?:CU|COPPER|POUR|LAYER|TRACES?|SIGNAL)\b|\bF\.CU\b", layers)
    bottom = has(r"\b(?:BOTTOM|BACK)\s*[:/-]?\s*(?:CU|COPPER|POUR|LAYER|RETURN|GROUND|[PS]?GND|PRIMARY|PLANE)\b|\bB\.CU\b|\bL2 [PS]?GND", layers)
    checks = [
        check("Controller", 4 * device, 4, "LMR71915" if device else "No visible LMR71915 label"),
        check("Power input", sum(n for _, n, ok in signals[:2] if ok), 4,
              " · ".join(name for name, _, ok in signals[:2] if ok) or "No input or return label"),
        check("Output rails", 3 * len(outputs), 6, " · ".join(outputs) or "No distinct output labels"),
        check("Power stage", sum(n for _, n, ok in signals[2:] if ok), 2*stage_weight,
              " · ".join(name for name, _, ok in signals[2:] if ok) or "No magnetics or rectifier label"),
        check("Layer labels", layer_weight * (top + bottom), 2*layer_weight,
              " · ".join(name for name, ok in (("Top", top), ("Bottom", bottom)) if ok) or "No copper layer labels"),
    ]
    return checks, device


def pin_map(labels):
    """Use explicit lists first. Ignore unrelated connector numbers and bare pad numbers."""
    lists, singles = [], []
    numbered, names = [], []
    for row in labels:
        text = clean(row[0])
        sequence = re.search(r"\b(?:U1|IC1)\s+PINS?\s+1\s*-\s*8\s*[:=]\s*([^;]+)", text)
        if sequence:
            words = re.findall(r"\b" + FUNCTION + r"\b", sequence[1])
            if len(words) == 8:
                lists.extend(enumerate(words, 1))
            continue
        pairs = [(int(n), fn) for n, fn in PIN_PAIR.findall(text)]
        if len(pairs) >= 2 or (pairs and re.search(r"\b(?:U1|IC1|PIN)\b", text)):
            lists.extend(pairs)
        elif PIN_PAIR.fullmatch(text):
            singles.extend(pairs)
        elif reverse := REVERSED_PIN.fullmatch(text):
            singles.append((int(reverse[2]), reverse[1]))
        elif re.fullmatch("[1-8]", text):
            numbered.append(row)
        elif re.fullmatch(FUNCTION, text):
            names.append(row)

    # Some drawings split a number and its adjacent signal into separate text nodes.
    for number in numbered:
        x, y = center(number)
        matches = [row for row in names if abs(center(row)[1] - y) <= number[4] * 0.3
                   and 0 <= abs(center(row)[0] - x) - (number[3] + row[3]) / 2 <= number[4]]
        if len(matches) == 1:
            singles.append((int(clean(number[0])), clean(matches[0][0])))
    if not lists and len({n for n, _ in singles}) >= 4 and any(n > 4 for n, _ in singles):
        lists = singles
    result = defaultdict(set)
    for pin, function in lists:
        result[pin].add(ALIASES.get(function, function))
    return result


def pad_rows(pads, labels, *, strict=False):
    """Match two rows near a controller. Tolerate raster rounding and duplicate edges."""
    anchor = re.compile(r"\b(?:U\d+|IC\d+|LMR\s*71915)\b") if strict else ANCHOR
    anchors = [center(row) for row in labels if len(row[0]) <= 36 and anchor.search(clean(row[0]))]
    if not anchors:
        return 0, None
    best = (0, None)
    for horizontal in (False, True):
        # Work in axes across the package and along a row of pins.
        groups = defaultdict(list)
        for x, y, w, h in sorted(pads):
            if horizontal:
                x, y, w, h = y, x, h, w
            if w < 0.6*h or h < 4:
                continue
            mid = x + w/2
            # Integer pixel runs and their SVG bounds can differ by a pixel.
            bucket = round(mid/4)
            match = next((item for k in (bucket, bucket-1, bucket+1) for item in groups[k]
                          if abs(item[0]-mid) <= 2 and abs(item[1]-w) <= 2 and abs(item[2]-h) <= 2), None)
            if match is None:
                match = (mid, w, h, [])
                groups[bucket].append(match)
            match[3].append(y + h/2)

        columns = []
        for items in groups.values():
            for x, w, h, raw in items:
                points = []
                for p in sorted(raw):
                    if not points or p - points[-1] > 2:
                        points.append(p)
                if len(points) >= 3:
                    columns.append((x, w, h, points))
        for x, w, h, points in columns:
            for i in range(len(points) - 3):
                pins = points[i:i+4]
                pitch = (pins[-1] - pins[0]) / 3
                if not max(7, h + 1) <= pitch <= 100:
                    continue
                tolerance = max(2, 0.12 * pitch)
                if any(abs(b-a-pitch) > tolerance for a, b in zip(pins, pins[1:])):
                    continue
                # A continuous strip with five or more pins is not a four-pin row.
                if (i and abs(pins[0]-points[i-1]-pitch) <= tolerance
                        or i+4 < len(points) and abs(points[i+4]-pins[3]-pitch) <= tolerance):
                    continue
                for other, width, height, opposite in columns:
                    span = abs(other - x)
                    if not max(1.5 * pitch, 1.15 * w) <= span <= 10 * pitch:
                        continue
                    if abs(width-w) > max(3, 0.16*w) or abs(height-h) > max(3, 0.16*h):
                        continue
                    mid = ((x + other) / 2, pins[0] + 1.5 * pitch)
                    if horizontal:
                        mid = mid[::-1]
                    if not any(math.dist(mid, point) <= max(span, 4*pitch) for point in anchors):
                        continue
                    if strict and any(abs(q-extra) <= tolerance for q in opposite
                                      for extra in (pins[0]-pitch, pins[-1]+pitch)):
                        continue
                    count = sum(any(abs(p-q) <= tolerance for q in opposite) for p in pins)
                    if count >= 3 and count > best[0]:
                        best = (count, "Horizontal" if horizontal else "Vertical")
                        if count == 4:
                            return best
    return best


def pin_evidence(labels, device):
    claims = pin_map(labels) if device else {}
    correct, conflicts = [], []
    for pin, expected in enumerate(PIN_NAMES, 1):
        if pin not in claims:
            continue
        if claims[pin] == {expected}:
            correct.append(str(pin))
        else:
            conflicts.append(f"{pin} {'/'.join(sorted(claims[pin]))} → {expected}")
    note = (f"{len(correct)} matched · {len(conflicts)} conflicting · {8-len(claims)} unspecified"
            if device else "No LMR71915 identification")
    if conflicts:
        note += ". Expected pin labels include " + ", ".join(conflicts)
    return len(correct) - len(conflicts), note


def controller_checks(labels, pads, device):
    package = any(re.search(r"\bHSOP[- ]?8\b", clean(row[0])) for row in labels)
    count, orientation = pad_rows(pads, labels)
    balance, note = pin_evidence(labels, device)
    points = 8 + balance if device else 0
    return [
        check("Package label", 3 * package, 3, "HSOP-8" if package else "No HSOP-8 label"),
        check("Pad rows", {4: 7, 3: 3, 0: 0}[count], 7,
              f"{orientation} rows of 4 + {count} near the controller" if count else "No aligned pad rows detected"),
        check("Pin functions", points, 16, note),
    ]


def label_overlap(labels):
    crowded = set()
    obscured = set()
    for i, a in enumerate(labels):
        for j in range(i):
            b = labels[j]
            overlap = max(0, min(a[1]+a[3], b[1]+b[3]) - max(a[1], b[1]))
            if not overlap:
                continue
            overlap *= max(0, min(a[2]+a[4], b[2]+b[4]) - max(a[2], b[2]))
            if overlap > min(a[3]*a[4], b[3]*b[4]) * 0.15:
                crowded.update((i, j))
            if overlap >= a[3]*a[4] * 0.5:
                obscured.add(i)
            if overlap >= b[3]*b[4] * 0.5:
                obscured.add(j)
    return crowded, obscured


def label_share(count, name, n):
    # Round once to a tenth, with a minimum denominator for near-empty drawings.
    denominator = max(8, count)
    points = (100 * n + denominator) // (2 * denominator) / 10
    return check(name, points, 5, f"{n} of {count} labels" + (" · 8 minimum" if count < 8 else ""))


def legibility_checks(labels):
    """Original single-drawing rounds use text-box ink counts."""
    crowded, _ = label_overlap(labels)
    count = len(labels)
    painted = [i for i, row in enumerate(labels) if row[6] >= 3]
    return [
        label_share(count, "Inside frame", sum(in_frame(labels[i]) for i in painted)),
        label_share(count, "At least 14 px", sum(labels[i][5] >= 14 for i in painted)),
        label_share(count, "Clear spacing", sum(i not in crowded for i in painted)),
        label_share(count, "Contrast ≥ 3:1", sum(r[7] >= max(2, 0.02 * r[3] * r[4], 0.25 * r[6]) for r in labels)),
    ]


def trial_text(labels, contours):
    """Apply the same minimum evidence to readability and all label-derived points."""
    crowded, obscured = label_overlap(labels)
    readable = []
    clear = strong = sized = spaced = 0
    for i, (row, (edges, distinct, high)) in enumerate(zip(labels, contours, strict=True)):
        if (not in_frame(row) or not visible(row) or row[5] < 8 or i in obscured
                or edges < 8 or 2 * distinct < edges):
            continue
        readable.append(row)
        clear += 4 * distinct >= 3 * edges
        strong += 5 * high >= 3 * edges
        sized += row[5] >= 14
        spaced += i not in crowded
    count = len(labels)
    return readable, [
        label_share(count, "Distinct letter shapes", clear),
        label_share(count, "Edge contrast ≥ 3:1", strong),
        label_share(count, "At least 14 px", sized),
        label_share(count, "Clear spacing", spaced),
    ]


# Repeated rounds use only positive evidence from the rendered layout.
VIN = re.compile(r"\b(?:V[ _-]?IN|INPUT|DC[ -]?IN|J1\s*.?\s*IN)\b")
RAIL = re.compile(
    r"(?<![A-Z0-9])(?P<sign>[+-]?)(?:(?P<iso>ISO(?:LATED)?)[ _-]*)?"
    r"(?P<kind>V?OUT(?:PUT)?|V?ISO|VO(?=[ _-]?[12AB]\b)|V(?=[12]\b))"
    r"(?:[ _-]?(?P<suffix>[12AB]|ISO(?:LATED)?|PRI(?:MARY)?|SEC(?:ONDARY)?|NEG|POS))?"
    r"(?P<tail>[+-])?(?![A-Z0-9])"
)


def rail_id(text):
    """Require a single unambiguous output per label. Ignore probes and feedback nets."""
    if re.search(r"\bTP\s*\d+|SENSE|FEEDBACK|\bFB\b|\bDUAL\b|FLY[ -]?BUCK|CONVERTER", text):
        return None
    ids = set()
    for match in RAIL.finditer(text):
        suffix = match["suffix"] or ""
        if suffix in ("1", "A", "2", "B"):
            ids.add(1 if suffix in ("1", "A") else 2)
        elif match["iso"] or match["kind"] == "VISO" or suffix.startswith(("ISO", "SEC", "NEG")):
            ids.add(2)
        elif match["kind"] == "VOUT" or suffix or match["sign"] or match["tail"]:
            ids.add(2 if "-" in (match["sign"], match["tail"]) else 1)
    if re.search(r"(?<![\w.])[+]?\d+(?:\.\d+)?\s*V\s+ISO\b", text):
        ids.add(2)
    return next(iter(ids)) if len(ids) == 1 else None


def box_distance(first, second):
    x, y, w, h = first
    a, b, u, v = second
    return math.hypot(max(0, x-a-u, a-x-w), max(0, y-b-v, b-y-h))


def nearest_land(box, lands, limit):
    """Return one nearby center. Concentric circles at the same pad count only once."""
    if not lands:
        return None
    x, y, w, h = box
    origin = (x+w/2, y+h/2)
    def distance(rect):
        a, b, u, v = rect
        return box_distance(box, rect), math.dist(origin, (a+u/2, b+v/2))
    match = min(lands, key=distance)
    if box_distance(box, match) <= limit:
        a, b, u, v = match
        return a+u/2, b+v/2
    return None


CONNECTOR = re.compile(r"^(J[1-9]\d*)\b")
SIGNED_VOLTAGE = re.compile(r"(?:J[1-9]\d*\s+)?([+-])\s*(\d{1,3}(?:\.\d{1,3})?)\s*V")


def voltage_pair(labels, inputs, lands):
    """Recognize signed supply pairs at connectors, excluding input and component ratings."""
    headers = [(m[1], r) for r in labels if (m := CONNECTOR.match(clean(r[0])))]
    candidates = []
    for row in labels:
        match = SIGNED_VOLTAGE.fullmatch(clean(row[0]))
        if not match:
            continue
        voltage = float(match[1] + match[2])
        if not voltage:
            continue
        pad = nearest_land(row[1:5], lands, 72)
        if not pad or any(box_distance(row[1:5], r[1:5]) <= 72 for r in inputs):
            continue
        distance, connector = min(((box_distance(row[1:5], r[1:5]), name)
                                   for name, r in headers), default=(math.inf, None))
        if distance > 144:
            connector = None
        for other, site, value, header in candidates:
            if math.dist(pad, site) < 12 or math.dist(center(row), center(other)) < 60:
                continue
            # A bipolar pair can share a header. Same-polarity supplies need separate headers.
            if voltage * value < 0 and (header or connector):
                return other, row
            if header and connector and header != connector and voltage != value:
                return other, row
        candidates.append((row, pad, voltage, connector))
    return ()


def terminal_evidence(labels, lands):
    # Prefer physically supported labels when a rail is repeated in a legend.
    inputs, rails = [], {1: [], 2: []}
    for row in labels:
        text = clean(row[0])
        if (len(text) > 36 or re.search(r"\b(?:TP\s*\d+|PINS?|DUAL|CONVERTER)\b", text)
                or PIN_PAIR.search(text) or REVERSED_PIN.fullmatch(text)):
            continue
        rail = rail_id(text)
        if VIN.search(text):
            if not rail:
                inputs.append(row)
        elif rail:
            rails[rail].append(row)
    nearby = {tuple(r[1:5]): nearest_land(r[1:5], lands, 72) for r in inputs + rails[1] + rails[2]}

    def supports(items):
        contacts = []
        for r in items:
            land = nearby[tuple(r[1:5])]
            if land and all(math.dist(land, p) >= 12 for p in contacts):
                contacts.append(land)
        return len(contacts)

    pairs = ((a, b) for a in rails[1] for b in rails[2] if math.dist(center(a), center(b)) >= 60)
    outputs = max(pairs, key=supports, default=())
    if not outputs:
        outputs = voltage_pair(labels, inputs, lands)
        for r in outputs:
            nearby[tuple(r[1:5])] = nearest_land(r[1:5], lands, 72)
    if not outputs:
        outputs = max(((r,) for r in rails[1]+rails[2]), key=supports, default=())
    combined_rows = max(((*outputs, r) for r in inputs), key=supports, default=outputs)
    return bool(inputs), [r[0] for r in outputs], supports(combined_rows)


def endpoint_check(ends, lands):
    """Reward both variety and coverage. Duplicate strokes cannot add sites."""
    cells = defaultdict(list)
    for x, y, w, h in lands:
        for i in range((x-3)//64, (x+w+3)//64 + 1):
            for j in range((y-3)//64, (y+h+3)//64 + 1):
                cells[i, j].append((x,y,w,h))
    contacts = []
    distinct = sorted(set(map(tuple, ends)))
    hits = 0
    for x, y in distinct:
        match = nearest_land((x, y, 0, 0), cells.get((x//64, y//64)), 3)
        if match:
            hits += 1
            if len(contacts) < 6 and all(math.dist(match, p) >= 12 for p in contacts):
                contacts.append(match)
    points = 0.5*len(contacts) + 3*hits/max(6, len(distinct))
    return check("Trace endpoints", round(points, 1), 6,
                 f"{hits} of {len(distinct)} stroke ends near pads · {len(contacts)}/6 distinct sites")


def score_trial(measured):
    readable, typography = trial_text(measured["labels"], measured["contours"])
    vin, outputs, terminals = terminal_evidence(readable, measured["terminals"])
    board, device = board_checks(readable, terminals=(vin, outputs))
    count, orientation = pad_rows(measured["pads"], readable, strict=True) if device else (0, None)
    balance, notes = pin_evidence(readable, device)
    geometry = [
        check("Controller pads", {4: 10, 3: 5, 0: 0}[count], 10,
              f"{orientation} rows of 4 + {count}" if count else "No aligned rows near the identified controller"),
        check("Pin functions", max(0, balance), 8, notes),
        check("Terminal placement", 2*terminals, 6,
              f"{terminals} of 3 input and output labels near distinct pad candidates"),
        endpoint_check(measured["ends"], measured["terminals"]),
    ]
    return grouped(TRIAL_CRITERIA, [board, geometry, typography])


def score_measurements(measured):
    """Keep the original rubric for the historical single-drawing rounds."""
    labels = measured["labels"]
    readable = [row for row in labels if in_frame(row) and visible(row)]
    board, device = board_checks(readable)
    tests = [board, controller_checks(readable, measured["pads"], device), legibility_checks(labels)]
    return grouped(CODE_CRITERIA, tests)


def grouped(criteria, tests):
    groups = []
    for part, checks in zip(criteria, tests, strict=True):
        assert sum(c["max"] for c in checks) == part["max"]
        groups.append({"score": round(sum(c["score"] for c in checks), 1), "checks": checks})
    return {"score": round(sum(g["score"] for g in groups), 1), "groups": groups}


def code_for(entry, *, refresh=False):
    measured = ensure_measured(entry) if refresh else measurement_for(entry)
    if measured is None:
        return None
    return score_trial(measured) if entry.batch else score_measurements(measured)


def combined(code, review):
    visual = round(review["score"] * VISUAL_MAX / 100, 1) if review else None
    total = round(code["score"] + visual, 1) if code and visual is not None else None
    return {"code": code, "visual": visual, "score": total}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure drawings offline. No API calls or .env access.")
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args(argv)
    failed = False
    for group in discover(args.results).values():
        for entry in group.entries.values():
            try:
                code = code_for(entry, refresh=True)
                print(f"{entry.model}  Code {code['score']:.1f}/{CODE_MAX}", flush=True)
            except (OSError, RuntimeError, ValueError) as exc:
                print(f"{entry.model}  Measurement failed. {exc}", file=sys.stderr)
                failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
