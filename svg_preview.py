"""Extract a single static SVG from a text response."""

import re
import xml.etree.ElementTree as ET


SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}href"
XML = "{http://www.w3.org/XML/1998/namespace}"
ELEMENTS = set("""
    rect circle ellipse line polyline polygon path use
    svg g defs title desc style text tspan textPath symbol clipPath mask
    linearGradient radialGradient stop pattern marker filter feGaussianBlur
    feOffset feColorMatrix feBlend feMerge feMergeNode feComposite feDropShadow
    feFlood feComponentTransfer feFuncA feFuncR feFuncG feFuncB
""".split())


def check_value(value: str):
    # Limit styles and paint references to a static subset, including local url(#id).
    value = re.sub(r"/\*.*?\*/", "", value, flags=re.S)
    value = re.sub(r"""url\(\s*(['"]?)#[\w.:-]+\1\s*\)""", "", value, flags=re.I)
    if re.search(r"@|\\|/\*|(?:url|src|image-set|expression)\s*\(|(?:javascript|data|https?|file):", value, re.I):
        raise ValueError("External resources, embedded content and unsupported styles are blocked.")


def extract_response_svg(answer: str) -> str:
    """Extract one complete drawing, allowing surrounding prose in the response."""
    fences = list(re.finditer(r"^[ \t]*`{3}([^\r\n]*)\r?$", answer, re.M))
    if len(fences) == 2:
        start, end = fences
        if (start[1].strip().lower() in ("", "svg", "xml", "html") and not end[1].strip()
                and not re.search(r"<svg\b", answer[:start.start()] + answer[end.end():], re.I)):
            return extract_svg(answer[start.end():end.start()])
    if not fences:
        # A model may put its notes on separate lines after an unfenced SVG.
        # Keep the whole XML region, including any declaration. Other markup
        # outside it, multiple drawings and partial documents remain invalid.
        drawing = re.fullmatch(
            r"(?:[^<]*\n)?[ \t]*((?:<\?xml\s+[^?]*\?>\s*)?<svg\b.*</svg\s*>)(?:[ \t]*\r?\n[^<]*)?",
            answer.strip(), re.S,
        )
        if drawing:
            return extract_svg(drawing[1])
    return extract_svg(answer)


def extract_svg(answer: str) -> str:
    source = answer.strip().removeprefix("\ufeff").strip()
    fence = re.fullmatch(r"\x60{3}(?:svg|xml|html)?[ \t]*\r?\n(.*?)\r?\n\x60{3}", source, re.I | re.S)
    if fence:
        source = fence[1].strip()
    if len(source.encode("utf-8")) > 2_000_000:
        raise ValueError("The SVG exceeds the 2 MB extraction limit.")
    if re.search(r"<!DOCTYPE|<!ENTITY|<\?(?!xml\s)", source, re.I):
        raise ValueError("DTDs, entity declarations and processing instructions are blocked.")
    declaration = re.match(r"<\?xml\s+.*?\?>", source, re.S)
    if declaration and re.search(r"""encoding\s*=\s*['"](?!utf-8['"])""", declaration[0], re.I):
        raise ValueError("The SVG must use UTF-8.")
    try:
        root = ET.fromstring(source)
    except (ET.ParseError, LookupError, ValueError) as exc:
        raise ValueError("Expected a single complete XML document. Check response.txt.") from exc
    if root.tag != SVG + "svg":
        raise ValueError('Expected an svg root with xmlns="http://www.w3.org/2000/svg".')

    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        tag = node.tag.removeprefix(SVG)
        if depth > 80:
            raise ValueError("SVG nesting exceeds the depth limit of 80.")
        if not node.tag.startswith(SVG) or tag not in ELEMENTS or (tag == "svg" and depth):
            raise ValueError("The SVG contains active content, nested SVGs or unsupported elements.")
        for key, value in node.attrib.items():
            if key in ("href", XLINK):
                if not re.fullmatch(r"#[\w.:-]+", value):
                    raise ValueError("An href can only reference a local #id.")
            elif key in (XML + "lang", XML + "space"):
                continue
            elif key.startswith("{") or key.lower().startswith("on"):
                raise ValueError("Event handlers and unsupported namespaced attributes are blocked.")
            else:
                check_value(value)
        if tag == "style":
            if len(node):
                raise ValueError("A style element can only contain static CSS.")
            check_value(node.text or "")

        stack.extend((child, depth + 1) for child in node)
    return source
