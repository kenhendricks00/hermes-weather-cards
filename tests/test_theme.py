"""Theme structure and palette contrast for card.html. Stdlib only; the browser matrix is tests/browser_theme.py."""
from pathlib import Path
import re
import unittest

CARD = Path(__file__).resolve().parents[1] / 'skills/weather-cards/scripts/card.html'
TOKENS = ('--wc-card', '--wc-fg', '--wc-muted', '--wc-line', '--wc-selected', '--wc-track', '--wc-blue', '--wc-button')


def lum(hexcolor):
    h = hexcolor.lstrip('#')
    h = ''.join(c * 2 for c in h) if len(h) == 3 else h
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def ratio(a, b):
    x, y = lum(a), lum(b)
    return (max(x, y) + .05) / (min(x, y) + .05)


class ThemeTests(unittest.TestCase):
    def setUp(self):
        self.text = CARD.read_text(encoding='utf-8')
        self.head = self.text[:self.text.index('<body>')]
        self.css = ''.join(re.findall(r'<style>(.*?)</style>', self.head, re.S))

    def palette(self, selector):
        start = self.css.find(selector)
        self.assertGreaterEqual(start, 0, selector)
        body = self.css[start:self.css.index('}', start)]
        return dict(re.findall(r'(--wc-[a-z]+):(#[0-9a-fA-F]{3,6})', body))

    def test_card_styles_never_read_host_tokens_directly(self):
        # Host tokens are folded into --wc-* by the theme script only when they suit the resolved tone.
        for token in ('var(--card', 'var(--foreground', 'var(--muted-foreground', 'var(--border', '--card-foreground', 'var(--background'):
            self.assertNotIn(token, self.css)
        self.assertIn('html,body{background:transparent}', self.css)

    def test_light_and_dark_palettes_meet_wcag_aa(self):
        for name, selector in (('light', ':root{color-scheme:light dark;'), ('dark', ':root[data-theme=dark],:root[data-tone=dark]{')):
            p = self.palette(selector)
            self.assertLessEqual(set(TOKENS), set(p), name)
            for text in ('--wc-fg', '--wc-muted', '--wc-blue'):
                for bg in ('--wc-card', '--wc-selected'):
                    self.assertGreaterEqual(ratio(p[text], p[bg]), 4.5, (name, text, bg))
            self.assertGreaterEqual(ratio(p['--wc-fg'], p['--wc-button']), 4.5, name)
            self.assertGreaterEqual(ratio(p['--wc-selected'], p['--wc-card']), 1.15, (name, 'selected row must show'))
            self.assertGreaterEqual(ratio(p['--wc-track'], p['--wc-card']), 1.1, (name, 'track must show'))
            self.assertGreaterEqual(ratio(p['--wc-button'], p['--wc-card']), 1.1, (name, 'pressed unit must show'))

    def test_tone_follows_host_card_then_os_and_explicit_theme_wins(self):
        script = re.search(r'<script>(.*?)</script>', self.head, re.S)
        self.assertIsNotNone(script, 'theme script must run in <head>, before the card paints')
        js = script.group(1)
        for needle in ("'--card'", "'--foreground'", "'--muted-foreground'", 'data-tone', 'data-theme', "matchMedia('(prefers-color-scheme: dark)')", "'change'", 'colorScheme'):
            self.assertIn(needle, js)
        self.assertNotIn("'--card-foreground'", js)
        # No-JS fallback: OS dark applies the dark palette unless light is forced.
        self.assertRegex(self.css, r'@media\(prefers-color-scheme:dark\)\{:root:not\(\[data-theme=light\]\):not\(\[data-tone=light\]\)\{[^}]*--wc-card')
        self.assertIn(':root[data-theme=dark],:root[data-tone=dark]{', self.css)

    def test_theme_script_is_inert(self):
        js = re.search(r'<script>(.*?)</script>', self.head, re.S).group(1)
        for token in ('fetch(', 'XMLHttpRequest', 'postMessage', 'setInterval(', 'setTimeout(', 'localStorage', 'innerHTML'):
            self.assertNotIn(token, js)


if __name__ == '__main__':
    unittest.main()
