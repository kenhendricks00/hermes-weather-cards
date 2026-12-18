"""Optional local theme/contrast matrix in a real browser. Runtime remains dependency-free.

Simulates the Hermes Desktop inline preview (theme prelude prepended to a sandboxed srcdoc iframe whose
color-scheme follows the app) and standalone files, across OS color schemes, explicit --theme and phone
widths. Contrast is computed in-page from computed colors with backgrounds composited through ancestors.
Run: PYTHONPATH= uv run --no-project --with playwright python tests/browser_theme.py
Set WEATHER_CARDS_BROWSER_CHANNEL=msedge (etc.) to use an installed browser instead of bundled Chromium.
"""
import argparse
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, str(Path(__file__).parent))
from test_weather import fixture, w  # noqa: E402

# The exact Hermes tokens from the reported repro (app dark, OS light); no --card-foreground is provided.
DARK_HOST = {'--foreground': '#eeeeff', '--muted-foreground': '#c3c4d4', '--accent': '#8b8cf6', '--border': '#36364b', '--card': '#35364b'}
LIGHT_HOST = {'--foreground': '#1f2328', '--muted-foreground': '#59636e', '--accent': '#0969da', '--border': '#d1d9e0', '--card': '#ffffff'}
SURFACE = {'dark': '#24253a', 'light': '#eef0f4'}  # chat surface behind the frame; must show through around the card
WIDTHS = (320, 344, 360, 390, 412, 600, 673, 768, 960)


def prelude(tokens):
    """Mirror Hermes themePrelude(): injected FIRST so the page's own styles win."""
    return ('<style>:root{' + ';'.join(k + ':' + v for k, v in tokens.items()) + '}'
            'html,body{margin:0;padding:0;background:transparent;color:var(--foreground,inherit);font-family:Inter, system-ui, sans-serif;}</style>')


SIZE = ('<script>(function(){var t="tok-theme";var lastH=0;function post(){var h=document.documentElement.scrollHeight;'
        'if(Math.abs(h-lastH)>1){lastH=h;parent.postMessage({type:"hermes-inline-preview-size",token:t,height:h},"*")}}'
        'addEventListener("load",post);post()})()</' + 'script>')


def host_page(card, tokens, scheme):
    doc = card.replace('</body>', SIZE + '</body>', 1)
    src = json.dumps(prelude(tokens) + doc).replace('</', '<\\/')
    return ('<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            '<body style="margin:0;background:' + SURFACE[scheme] + '"><iframe id="f" sandbox="allow-scripts" '
            'style="display:block;width:100%;height:1500px;border:0;color-scheme:' + scheme + '"></iframe>'
            '<script>document.getElementById("f").srcdoc=' + src + '</script></body></html>')


# Independent oracle: resolve any computed color (rgb, color(srgb), oklab from color-mix...) by painting it
# on a 1x1 canvas, then composite backgrounds through ancestors.
PROBE = r'''([base])=>{
 const cx=Object.assign(document.createElement('canvas'),{width:1,height:1}).getContext('2d',{willReadFrequently:true});
 const parse=s=>{let m=/^rgba?\(([^)]+)\)$/.exec(s);if(m){const p=m[1].split(/[ ,\/]+/).filter(Boolean).map(Number);return [p[0],p[1],p[2],p.length>3?p[3]:1]}
  cx.clearRect(0,0,1,1);cx.fillStyle='#000';cx.fillStyle=s;cx.fillRect(0,0,1,1);const d=cx.getImageData(0,0,1,1).data;
  return d[3]?[d[0],d[1],d[2],d[3]/255]:[0,0,0,0]};
 const over=(top,under)=>{const a=top[3];return [0,1,2].map(i=>top[i]*a+under[i]*(1-a)).concat(1)};
 const lum=c=>{const v=c.slice(0,3).map(x=>(x/=255)<=.04045?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2]};
 const ratio=(a,b)=>{const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)};
 const B=parse(base);
 const bg=el=>{const layers=[];for(let e=el;e&&e.nodeType===1;e=e.parentElement)layers.push(parse(getComputedStyle(e).backgroundColor));let c=B;for(const l of layers.reverse())c=over(l,c);return c};
 const shown=e=>e.getClientRects().length>0&&(e.textContent||'').trim()!=='';
 const out={fails:[],min:{},card:null};
 const card=bg(document.querySelector('.card'));out.card=card.slice(0,3).map(Math.round);out.cardLum=lum(card);
 const need=(name,val,min,detail)=>{out.min[name]=Math.min(out.min[name]??99,+val.toFixed(2));if(val<min)out.fails.push(name+' '+val.toFixed(2)+'<'+min+' '+(detail||''))};
 const text=(sel,min,name)=>{const els=[...document.querySelectorAll(sel)].filter(shown);if(!els.length)out.fails.push('missing '+sel);
  for(const e of els){const b=bg(e),c=over(parse(getComputedStyle(e).color),b);need(name||sel,ratio(c,b),min,(e.className||e.id)+' fg='+getComputedStyle(e).color+' bg='+b.slice(0,3).map(Math.round))}};
 text('#city',4.5);text('#cond',4.5);text('#hero .temp',3);text('#feels',4.5);text('#wind',4.5);text('.label',4.5);
 text('.hour-time',4.5);text('.hour .pop',4.5);text('.hour-temp',4.5);
 text('.day .day-name',4.5);text('.day .low',4.5);text('.day .high',4.5);text('.day .pop',4.5);
 text('.day.selected .day-name',4.5,'selected day-name');text('.day.selected .low',4.5,'selected low');text('.day.selected .high',4.5,'selected high');text('.day.selected .pop',4.5,'selected pop');
 text('.units [aria-pressed=true]',4.5,'unit pressed');text('.units [aria-pressed=false]',4.5,'unit unpressed');
 text('#more',4.5);text('.footer a',4.5,'footer link');text('#valid',4.5);
 const nav=document.querySelector('#hours-next'),nb=bg(nav);need('hour-nav arrow',ratio(over(parse(getComputedStyle(nav).color),nb),nb),3);
 const selRow=document.querySelector('.day.selected');if(selRow)need('selected fill vs card',ratio(bg(selRow),card),1.15);
 const pressed=document.querySelector('.units [aria-pressed=true]'),unpressed=document.querySelector('.units [aria-pressed=false]');
 need('pressed vs unpressed unit fill',ratio(bg(pressed),bg(unpressed)),1.1);
 const track=document.querySelector('.day:not(.selected) .track');if(track)need('track vs card',ratio(bg(track),card),1.1);
 // Token contract for other UI: every --wc-* token must work for the resolved tone.
 const probe=document.createElement('div');document.querySelector('.card').append(probe);
 const tok=k=>{probe.style.color='var('+k+')';return over(parse(getComputedStyle(probe).color),card)};
 const T={};for(const k of ['--wc-card','--wc-fg','--wc-muted','--wc-line','--wc-selected','--wc-track','--wc-blue','--wc-button'])T[k]=tok(k);probe.remove();
 need('token --wc-card == card',ratio(T['--wc-card'],card)<1.01?99:0,1,'');
 need('token fg/card',ratio(T['--wc-fg'],card),4.5);need('token fg/selected',ratio(T['--wc-fg'],T['--wc-selected']),4.5);need('token fg/button',ratio(T['--wc-fg'],T['--wc-button']),4.5);
 need('token muted/card',ratio(T['--wc-muted'],card),4.5);need('token muted/selected',ratio(T['--wc-muted'],T['--wc-selected']),4.5);
 need('token blue/card',ratio(T['--wc-blue'],card),4.5);need('token blue/selected',ratio(T['--wc-blue'],T['--wc-selected']),4.5);
 need('token selected/card',ratio(T['--wc-selected'],card),1.15);need('token track/card',ratio(T['--wc-track'],card),1.1);
 out.overflow=document.documentElement.scrollWidth>innerWidth;return out}'''


def pixel(png):
    """RGB of a 1x1 PNG screenshot (any filter on a single pixel reduces to the raw bytes)."""
    i, data = 8, b''
    while i < len(png):
        n, kind = struct.unpack('>I4s', png[i:i + 8])
        if kind == b'IDAT':
            data += png[i + 8:i + 8 + n]
        i += 12 + n
    return tuple(zlib.decompress(data)[1:4])


def hexrgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


SCENARIOS = [
    # name, host tokens (None = standalone file), iframe color-scheme, OS scheme, --theme, expected tone, widths
    ('repro host dark + OS light', DARK_HOST, 'dark', 'light', 'auto', 'dark', WIDTHS),
    ('host light + OS dark', LIGHT_HOST, 'light', 'dark', 'auto', 'light', (320, 344, 360, 412, 673, 960)),
    ('host dark + OS dark', DARK_HOST, 'dark', 'dark', 'auto', 'dark', (344, 390, 768)),
    ('host light + OS light', LIGHT_HOST, 'light', 'light', 'auto', 'light', (344, 390, 768)),
    ('standalone OS light', None, None, 'light', 'auto', 'light', (320, 390, 600, 960)),
    ('standalone OS dark', None, None, 'dark', 'auto', 'dark', (320, 390, 600, 960)),
    ('explicit light on dark host', DARK_HOST, 'dark', 'dark', 'light', 'light', (344, 673)),
    ('explicit dark on light host', LIGHT_HOST, 'light', 'light', 'dark', 'dark', (344, 673)),
]


def tone_of(lum):
    return 'dark' if lum < .2 else 'light' if lum > .4 else 'mid'


class Run:
    def __init__(self, browser, tmp):
        self.browser, self.tmp, self.fails, self.checks = browser, Path(tmp), [], 0
        self.cards = {t: w.render(w.normalize(fixture()), theme=t) for t in ('auto', 'light', 'dark')}

    def open(self, tokens, scheme, os_scheme, theme, width, touch=False):
        ctx = self.browser.new_context(viewport={'width': width, 'height': 1600}, color_scheme=os_scheme,
                                       has_touch=touch, is_mobile=touch, device_scale_factor=1)
        page = ctx.new_page()
        page.requests, page.errors = [], []
        page.on('request', lambda r: page.requests.append(r.url) if r.url.startswith(('http:', 'https:')) else None)
        page.on('pageerror', lambda e: page.errors.append(str(e)))
        name = 'card-%s.html' % theme if tokens is None else 'host-%s-%s.html' % (theme, scheme)
        f = self.tmp / name
        f.write_text(self.cards[theme] if tokens is None else host_page(self.cards[theme], tokens, scheme), encoding='utf-8')
        page.goto(f.as_uri())
        frame = page.main_frame if tokens is None else page.main_frame.child_frames[0]
        frame.wait_for_selector('.day'); page.wait_for_timeout(120)
        return ctx, page, frame

    def verify(self, label, page, frame, tokens, scheme, expect, hover=True):
        base = SURFACE[scheme] if tokens else ('#ffffff' if expect == 'light' else '#121212')
        res = [frame.evaluate(PROBE, ['rgb(%d, %d, %d)' % hexrgb(base)])]
        if hover:  # Show more hover pill and the hovered (not selected) day row must stay readable
            frame.locator('#more').hover(); page.wait_for_timeout(250)
            r = frame.evaluate(PROBE, ['rgb(%d, %d, %d)' % hexrgb(base)]); r['fails'] = [x for x in r['fails'] if x.startswith('#more')]; res.append(r)
            page.mouse.move(0, 0); page.wait_for_timeout(200)
        out = res[0]
        self.checks += 1
        problems = [x for r in res for x in r['fails']]
        if out['overflow']:
            problems.append('horizontal overflow')
        tone = tone_of(out['cardLum'])
        if tone != expect:
            problems.append('card tone %s (rgb %s) expected %s' % (tone, out['card'], expect))
        if tokens:  # the page must stay transparent: the host surface shows around the rounded corner
            got = pixel(page.screenshot(clip={'x': 3, 'y': 3, 'width': 1, 'height': 1}))
            want = hexrgb(SURFACE[scheme])
            if max(abs(a - b) for a, b in zip(got, want)) > 3:
                problems.append('frame not transparent: corner %s, host surface %s' % (got, want))
        if page.requests:
            problems.append('network %s' % page.requests)
        if page.errors:
            problems.append('page errors %s' % page.errors)
        for p in problems:
            self.fails.append('%s: %s' % (label, p))
        return out

    def scenario(self, name, tokens, scheme, os_scheme, theme, expect, widths):
        for i, width in enumerate(widths):
            for touch in ((False, True) if i == 0 else (False,)):
                label = '%s @%d%s' % (name, width, ' touch' if touch else '')
                ctx, page, frame = self.open(tokens, scheme, os_scheme, theme, width, touch)
                self.verify(label, page, frame, tokens, scheme, expect, hover=not touch)
                if i == 0 and not touch:  # a selected non-today day row too
                    frame.locator('#days .day').nth(1).click(); page.wait_for_timeout(100)
                    self.verify(label + ' day2', page, frame, tokens, scheme, expect, hover=False)
                ctx.close()

    def live(self):
        """OS scheme flips while the card is open: standalone follows, Hermes-hosted keeps the host tone."""
        for width in (390, 344):
            ctx, page, frame = self.open(None, None, 'light', 'auto', width)
            self.verify('live standalone light @%d' % width, page, frame, None, None, 'light', hover=False)
            page.emulate_media(color_scheme='dark'); page.wait_for_timeout(150)
            self.verify('live standalone ->dark @%d' % width, page, frame, None, None, 'dark', hover=False)
            page.emulate_media(color_scheme='light'); page.wait_for_timeout(150)
            self.verify('live standalone ->light @%d' % width, page, frame, None, None, 'light', hover=False)
            ctx.close()
        ctx, page, frame = self.open(DARK_HOST, 'dark', 'light', 'auto', 344)
        page.emulate_media(color_scheme='dark'); page.wait_for_timeout(150)
        self.verify('live repro OS ->dark @344', page, frame, DARK_HOST, 'dark', 'dark', hover=False)
        page.emulate_media(color_scheme='light'); page.wait_for_timeout(150)
        self.verify('live repro OS ->light @344', page, frame, DARK_HOST, 'dark', 'dark', hover=False)
        # Host restyles in place (app theme switch without remount): new prelude tokens + frame color-scheme.
        frame.evaluate('css=>{document.head.querySelector("style").textContent=css}', prelude(LIGHT_HOST)[7:-8])
        page.evaluate('s=>{document.body.style.background=s;document.getElementById("f").style.colorScheme="light"}', SURFACE['light'])
        page.wait_for_timeout(150)
        self.verify('live host tokens dark->light @344', page, frame, LIGHT_HOST, 'light', 'light', hover=False)
        ctx.close()

    def shots(self, folder, prefix):
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for width in (344, 673):
            ctx, page, frame = self.open(DARK_HOST, 'dark', 'light', 'auto', width)
            h = frame.locator('.card').evaluate('e=>Math.ceil(e.getBoundingClientRect().bottom)+4')
            p = folder / ('%s-repro-%d.png' % (prefix, width)); page.screenshot(path=str(p), clip={'x': 0, 'y': 0, 'width': width, 'height': h})
            paths.append(str(p)); ctx.close()
        return paths


def main():
    p = argparse.ArgumentParser(); p.add_argument('--shots', type=Path); p.add_argument('--shots-prefix', default='after'); a = p.parse_args()
    from playwright.sync_api import sync_playwright
    channel = os.environ.get('WEATHER_CARDS_BROWSER_CHANNEL') or None
    with tempfile.TemporaryDirectory(dir=os.environ.get('HERMES_TEST_TMPDIR')) as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **({'channel': channel} if channel else {}))
        run = Run(browser, tmp)
        if a.shots:
            for path in run.shots(a.shots, a.shots_prefix):
                print('screenshot: ' + path)
        for s in SCENARIOS:
            run.scenario(*s)
        run.live()
        browser.close()
    hit = sorted({wd for s in SCENARIOS for wd in s[6]})
    if run.fails:
        print('FAIL: %d problems in %d checks' % (len(run.fails), run.checks))
        for f in run.fails:
            print('  ' + f)
        sys.exit(1)
    print('PASS: theme matrix %d checks (%d scenarios + live OS flips) at widths %s; WCAG AA text, '
          'non-text indicators, --wc-* tokens, transparent frame, no overflow, no network, no page errors' % (run.checks, len(SCENARIOS), hit))


if __name__ == '__main__':
    main()
