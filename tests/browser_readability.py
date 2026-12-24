"""Opt-in local browser regression for rendered text. No external API or credentials."""

import unittest

from measure import browser_path, measure_svg
from score import trial_text


class RenderedTextTests(unittest.TestCase):
    def test_letter_edges_on_dark_root_and_light_board(self):
        examples = [
            '<text>Normal</text>',
            '<text font-weight="bold">Bold</text>',
            '<text stroke="currentColor" stroke-width="1">Thin outline</text>',
            '<text stroke="{background}" stroke-width="4" paint-order="stroke">Halo</text>',
            '<text transform="rotate(-20)">Rotated</text>',
            '<g stroke="currentColor" stroke-width="30"><text>Filled counters</text></g>',
            '<text><tspan style="stroke:currentColor;stroke-width:30">Merged</tspan></text>',
            '<text fill="none">Unpainted</text>',
            '<text>Covered</text><rect x="-5" y="-50" width="300" height="65" fill="orange"/>',
            '<text opacity="0.03">Faint</text>',
        ]
        items = "".join(f'<g transform="translate(200 {120+i*105})">{item}</g>'
                        for i, item in enumerate(examples))
        for background, ink in [("#1A1E24", "white"), ("white", "#1A1E24")]:
            with self.subTest(background=background):
                svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1800 1200" '
                       f'style="background:{background} !important;color:{ink}">'
                       f'<g font-family="Arial" font-size="36" fill="currentColor">'
                       f'{items.format(background=background)}</g></svg>')
                data = measure_svg(svg, browser_path(), layout=True)
                self.assertEqual(len(data["contours"]), len(examples))
                self.assertTrue(all(n > 0 for n, _, _ in data["contours"]))
                usable, _ = trial_text(data["labels"], data["contours"])
                self.assertEqual([row[0] for row in usable], ["Normal", "Bold", "Thin outline", "Halo", "Rotated"])
                self.assertTrue(all(4*clear >= 3*n for n, clear, _ in data["contours"][:5]))
                self.assertTrue(all(2*clear < n for n, clear, _ in data["contours"][5:]))
