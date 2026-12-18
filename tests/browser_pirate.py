"""Optional local UI verification for the Pirate Weather extras in card.html. Runtime remains dependency-free.
Run: PYTHONPATH= uv run --no-project --with playwright python tests/browser_pirate.py
     [--require-host-contrast] [--screenshots DIR] [--sample PIRATE_JSON]
Set WEATHER_CARDS_BROWSER_CHANNEL=msedge (or chrome) to use an installed browser; unset uses bundled Chromium.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).parent))
from test_weather import fixture, w  # noqa: E402
from pirate_fixtures import pirate_envelope  # noqa: E402

WIDTHS = (320, 344, 360, 390, 412, 600, 673, 768, 960)
NEW = '.wx-sec, #wx-fallback, #wx-daynote, #wx-ainote'
HOSTILE = '</script><img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>&amp;'
HOST_PRELUDE = ('<style>:root{--foreground:#eeeeff;--muted-foreground:#c3c4d4;--border:#36364b;--card:#35364b}'
                'html,body{margin:0;padding:0;background:transparent;color:var(--foreground,inherit)}</style>')
HOST = """<!doctype html><html><body style="margin:0;background:#141414">
<span id="w" style="display:block;position:relative;height:280px;width:560px"><iframe id="f" sandbox="allow-scripts" style="position:absolute;inset:0;width:100%;height:100%;border:0"></iframe></span>
<script>const T="tok123";document.getElementById('f').srcdoc=SRC;
addEventListener('message',e=>{const d=e.data;if(!d||d.type!=='hermes-inline-preview-size'||d.token!==T)return;document.getElementById('w').style.height=Math.min(1600,Math.max(120,Math.round(d.height)))+'px'});</script></body></html>"""
INJECT = ('<script>(function(){var t="tok123";var lastH=0;function post(){var d=document.documentElement;var h=d.scrollHeight;'
          'if(Math.abs(h-lastH)>1){lastH=h;parent.postMessage({type:"hermes-inline-preview-size",token:t,height:h},"*")}}'
          'addEventListener("load",post);post()})()</' + 'script>')

# Effective text contrast of every new text node against its composited background (WCAG 2.x).
CONTRAST_JS = r"""sel=>{
 const parse=s=>{let m=/^rgba?\(([^)]+)\)/.exec(s);if(m){const p=m[1].split(/[ ,/]+/).filter(Boolean).map(Number);return[p[0],p[1],p[2],p.length>3?p[3]:1]}
  m=/^color\(srgb ([^)]+)\)/.exec(s);if(m){const p=m[1].replace('/',' ').split(/\s+/).filter(Boolean).map(Number);return[p[0]*255,p[1]*255,p[2]*255,p.length>3?p[3]:1]}return null};
 const over=(top,bot)=>{const a=top[3];return[0,1,2].map(i=>top[i]*a+bot[i]*(1-a)).concat(1)};
 const bg=e=>{const layers=[];for(let n=e;n&&n.nodeType===1;n=n.parentElement){const c=parse(getComputedStyle(n).backgroundColor);if(c&&c[3]>0){layers.push(c);if(c[3]>=1)break}}
  let out=[255,255,255,1];if(!layers.length||layers[layers.length-1][3]<1)out=matchMedia('(prefers-color-scheme: dark)').matches?[0,0,0,1]:[255,255,255,1];
  for(const l of layers.reverse())out=over(l,out);return out};
 const lum=c=>{const f=v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4};return .2126*f(c[0])+.7152*f(c[1])+.0722*f(c[2])};
 let worst=99,who='';
 for(const root of document.querySelectorAll(sel))for(const e of [root,...root.querySelectorAll('*')]){
  if(!e.getClientRects().length||![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()))continue;
  const b=bg(e),fg=over(parse(getComputedStyle(e).color),b),L=[lum(fg),lum(b)].sort((x,y)=>y-x),r=(L[0]+.05)/(L[1]+.05);
  if(r<worst){worst=r;who=e.tagName+'.'+e.className+': '+e.textContent.slice(0,40)}}
 return [worst,who]}"""


def norm(s):
    return (s or '').replace('\u202f', ' ').replace('\xa0', ' ')


def pirate(ai=True):
    return w.normalize(pirate_envelope(ai=ai))


def om():
    return w.normalize(fixture())


class Card:
    """One page; records every outside request and page error across loads."""
    def __init__(self, browser, tmp, **kw):
        self.page = browser.new_page(**kw)
        self.file = Path(tmp) / 'card.html'
        self.requests, self.errors = [], []
        self.page.on('request', lambda r: self.requests.append(r.url) if not r.url.startswith(('file:', 'data:', 'about:')) else None)
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.page.on('console', lambda m: self.errors.append(m.text) if m.type == 'error' else None)

    def load(self, data, unit='C', prelude=''):
        self.file.write_text(prelude + w.render(data, unit), encoding='utf-8')
        self.page.goto(self.file.as_uri()); self.page.wait_for_selector('.day')
        return self.page

    def text(self, sel):
        loc = self.page.locator(sel)
        return norm(loc.first.text_content()) if loc.count() else None

    def clean(self):
        assert not self.requests, self.requests
        assert not self.errors, self.errors


def check_open_meteo(c):
    """Open-Meteo payloads show none of the new UI and keep their attribution."""
    p = c.load(om(), 'F')
    assert p.locator(NEW).count() == 0
    a = p.locator('.footer a')
    assert (a.text_content(), a.get_attribute('href')) == ('Open-Meteo', 'https://open-meteo.com/')
    legacy = om()
    for k in ('provider', 'fallback', 'minutely', 'alerts', 'models', 'ai'):
        legacy.pop(k, None)
    p = c.load(legacy, 'F')  # an older payload without the new keys
    assert p.locator(NEW).count() == 0 and p.locator('.footer a').text_content() == 'Open-Meteo'
    d = om(); d['retrieved_at'] = '2025-11-01T12:00:00+00:00'
    p = c.load(d)
    assert 'Fetched from Open-Meteo' in p.locator('#valid').get_attribute('title')
    print('PASS: Open-Meteo card unchanged (no new sections, Open-Meteo attribution, legacy payload)')


def check_pirate(c):
    d = pirate()
    p = c.load(d, 'C')
    a = p.locator('.footer a')
    assert (a.text_content(), a.get_attribute('href')) == ('Pirate Weather', 'https://pirateweather.net/')
    assert 'Fetched from Pirate Weather' in p.locator('#valid').get_attribute('title')
    assert p.locator('#wx-fallback').count() == 0
    assert c.text('#cond') == d['current']['condition']
    assert p.locator('.hour[data-kind=hour]').count() == 24
    # Minutely: open because rain is coming; units follow the toggle.
    m = p.locator('#wx-minutely')
    assert m.evaluate('e=>e.open') and c.text('#wx-minutely summary') == 'Next hour: ' + d['minutely']['summary']
    assert p.locator('#wx-minutely .wx-bar').count() == 61
    assert norm(p.locator('#wx-minutely .wx-axis').inner_text()).split() == ['Now', '+15', '+30', '+45', '+60', 'min']
    assert 'Rain · peak 2.3 mm/h (light) in 60 min' == c.text('#wx-minutely .wx-body > .wx-small'), c.text('#wx-minutely .wx-body > .wx-small')
    assert 'light' in p.locator('#wx-minutely .wx-scale').inner_text() and 'heavy' in p.locator('#wx-minutely .wx-scale').inner_text()
    label = p.locator('#wx-minutely [role=img]').get_attribute('aria-label')
    assert 'next 60 minutes' in label and '2.3 mm/h' in label
    heights = p.locator('#wx-minutely .wx-bar').evaluate_all('xs=>xs.map(x=>parseFloat(x.style.height)||0)')
    assert heights[0] == 0 and heights[-1] > heights[25] > 0 and max(heights) <= 100
    # Alerts: collapsible, honest label, https link with safe rel.
    al = p.locator('#wx-alerts')
    assert not al.evaluate('e=>e.open') and 'Synthetic Wind Advisory' in c.text('#wx-alerts summary')
    al.locator('summary').click()
    body = norm(al.inner_text())
    for s in ('Severity: Moderate', 'Synthetic County, Example Valley', 'Effective Mon, Nov 3, 9:49 AM', 'expires Mon, Nov 3, 4:49 PM', 'not an official warning service'):
        assert s in body, (s, body)
    link = al.locator('a')
    assert link.count() == 1 and link.get_attribute('href') == 'https://example.com/synthetic-alert'
    assert link.get_attribute('target') == '_blank' and link.get_attribute('rel') == 'noopener noreferrer'
    assert p.locator('#wx-alerts .wx-desc').evaluate('e=>getComputedStyle(e).whiteSpace') == 'pre-line'
    # Details: modeled storm, smoke, fire; km->mi.
    det = p.locator('#wx-details')
    assert not det.evaluate('e=>e.open')
    det.locator('summary').click()
    t = norm(det.inner_text())
    for s in ('Nearest modeled precipitation', '~43 km SW', 'model estimate', '3.2 µg/m³', '11.5 / 100', 'Fosberg; weather only', 'Snow/ice next 24 h', 'None modeled'):
        assert s in t, (s, t)
    # Models and AI.
    mo = p.locator('#wx-models'); mo.locator('summary').click()
    t = norm(mo.inner_text())
    assert c.text('#wx-models summary') == 'Forecast models (9)' and p.locator('#wx-models li').count() == 9
    for s in ('HRRR sub-hourly', 'run 80 min before fetch', 'GFS', 'run 10 h before fetch', 'Nov 3, 06:00 UTC', '1:00 AM local', 'Nov 3, 00:00 UTC · Sun, Nov 2, 7:00 PM local', 'V2.9.0'):
        assert s in t, (s, t)
    ai = p.locator('#wx-ai')
    assert c.text('#wx-ai summary') == 'AI models (experimental)' and not ai.evaluate('e=>e.open')
    ai.locator('summary').click()
    assert 'Experimental' in ai.inner_text() and ai.locator('li').count() == 2
    assert p.locator('#wx-ainote').is_visible() and c.text('#wx-ainote') == 'Experimental AI blend: prefers AI model values; Canadian models excluded'
    assert p.locator('#wx-ainote').evaluate('e=>!e.closest("details")'), 'AI blend note must be visible outside collapsed sections'
    assert 'AIGFS (AI)' in t and 'ECMWF AIFS (AI)' in t and 'GFS (AI)' not in t.replace('AIGFS (AI)', '')
    assert 'unchanged' not in p.content()
    # Unit toggle: mm/h->in/h, km->mi.
    p.click('#fahrenheit')
    assert c.text('#wx-minutely .wx-body > .wx-small') == 'Rain · peak 0.09 in/h (light) in 60 min'
    assert 'in/h' in p.locator('#wx-minutely [role=img]').get_attribute('aria-label')
    assert '~26 mi SW' in norm(det.inner_text()) and 'mm/h' not in norm(p.locator('#wx-minutely').inner_text())
    assert det.evaluate('e=>e.open') and m.evaluate('e=>e.open'), 'repaint must keep sections open'
    # Selected day: summary and per-day snow/ice, cm->in; horizon of 8 days, no fake rows.
    p.click('#celsius')
    p.locator('#days .day').nth(1).click()
    note = c.text('#wx-daynote')
    assert note == 'Snow and sleet in the evening. Modeled snow 3.5 cm · ice 0.1 cm.', note
    assert c.text('#cond') == 'Snow'
    p.click('#fahrenheit')
    assert c.text('#wx-daynote') == 'Snow and sleet in the evening. Modeled snow 1.4 in · ice <0.1 in.', c.text('#wx-daynote')
    p.locator('#days .day').first.click()
    assert p.locator('#wx-daynote').is_hidden()
    p.click('#more'); assert p.locator('#days .day').count() == 8 == len(d['daily'])
    print('PASS: Pirate attribution, minutely chart (61 bars, axis, legend, aria), alerts, details, models (AI tags), visible AI-blend note + AI section, day summaries, 8-day horizon, unit toggles')


def check_alert_priority(c):
    raw = pirate_envelope()
    events = [('Special Weather Statement', 'Minor'), ('Winter Storm Watch', 'Severe'),
              ('Ice Storm Warning', 'SEVERE'), ('Snow Squall Warning', 'Extreme'),
              ('Wind Advisory', 'Moderate'), ('Flood Warning', None)]
    raw['forecast']['alerts'] = [dict(title=t, severity=s, description='Test notice only.') for t, s in events]
    p = c.load(w.normalize(raw))
    alerts = p.locator('#wx-alerts')
    assert 'Snow Squall Warning' in c.text('#wx-alerts > summary')
    assert '3 priority alerts' in alerts.locator(':scope > summary').inner_text()
    assert alerts.evaluate('e=>e.open'), 'warning did not expand on load'
    assert alerts.locator('.wx-alert-title:visible').all_text_contents() == [
        'Snow Squall Warning', 'Ice Storm Warning', 'Flood Warning']
    alerts.locator('details > summary').press('Enter')
    assert alerts.locator('.wx-alert-title:visible').all_text_contents()[3:] == [
        'Winter Storm Watch', 'Wind Advisory', 'Special Weather Statement']
    colors = alerts.locator('.wx-alert').evaluate_all(
        "xs=>xs.map(x=>getComputedStyle(x.querySelector('.wx-severity')||x).backgroundColor)")
    assert len(set(colors)) == 5 and colors[1] == colors[3], colors
    for label in ('Extreme', 'SEVERE', 'Unknown', 'Severe', 'Moderate', 'Minor'):
        assert 'Severity: ' + label in alerts.inner_text()
    for mode in ('light', 'dark'):
        p.emulate_media(color_scheme=mode)
        ratio, who = p.evaluate(CONTRAST_JS, '#wx-alerts')
        assert ratio >= 4.5, (mode, ratio, who)
    alerts.locator(':scope > summary').click()
    assert 'Snow Squall Warning' in alerts.locator(':scope > summary').inner_text()
    p.locator('#fahrenheit').click()
    assert not alerts.evaluate('e=>e.open'), 'manual close lost after changing units'
    p.emulate_media(color_scheme='light')
    raw['forecast']['alerts'] = raw['forecast']['alerts'][:2]
    p = c.load(w.normalize(raw))
    assert not p.locator('#wx-alerts').evaluate('e=>e.open'), 'watch or statement auto-opened'
    print('PASS: warnings first and open, lesser notices tucked away, manual close retained')


def check_snow_units(c):
    d = pirate(False)
    fut = [h for h in d['hourly'] if h['time'] > d['source_time']]
    fut[2]['snow_cm'] = 1.27; fut[3]['snow_cm'] = 1.27; fut[5]['ice_cm'] = 0.254
    cur = [h for h in d['hourly'] if h['time'] <= d['source_time'] < h['time'] + 3600]
    assert len(cur) == 1 and cur[0] is d['hourly'][0]
    cur[0]['snow_cm'] = 0.6  # the hour containing now counts...
    fut[23]['snow_cm'] = 9.0  # ...so the 24th later hour falls outside the window
    fut[22]['snow_cm'] = 0.6  # the 23rd later hour is the last one inside
    p = c.load(d, 'C'); p.locator('#wx-details summary').click()
    assert 'Snow 3.7 cm · ice 0.3 cm' in norm(p.locator('#wx-details').inner_text())
    p.click('#fahrenheit')
    assert 'Snow 1.5 in · ice 0.1 in' in norm(p.locator('#wx-details').inner_text())
    for h in d['hourly']:
        h['snow_cm'] = h['ice_cm'] = None
    p = c.load(d); p.locator('#wx-details summary').click()
    assert 'Snow/ice' not in p.locator('#wx-details').inner_text()
    d = pirate(False)
    for h in d['hourly'][12:]:
        h['snow_cm'] = h['ice_cm'] = None
    p = c.load(d); p.locator('#wx-details summary').click()
    assert 'only 12 h of data' in p.locator('#wx-details').inner_text(), p.locator('#wx-details').inner_text()
    print('PASS: snow/ice next 24 h = hour containing now + 23 later hours; cm->in, partial and missing hourly values')


def check_missing(c):
    """Every section hides when null; missing is never shown as zero."""
    d = pirate(False)
    for k in ('minutely', 'alerts', 'models', 'ai'):
        d[k] = None
    for k in ('storm', 'smoke_ugm3', 'fire_index', 'condition'):
        d['current'][k] = None
    for h in d['hourly']:
        h['snow_cm'] = h['ice_cm'] = None
    for r in d['daily']:
        r['summary'] = r['snow_cm'] = r['ice_cm'] = None
    p = c.load(d)
    assert p.locator(NEW).count() == 0, p.locator(NEW).evaluate_all('xs=>xs.map(x=>x.id)')
    assert c.text('#cond') == 'Partly cloudy'  # falls back to WMO name
    p.locator('#days .day').nth(1).click(); assert p.locator('#wx-daynote:visible').count() == 0
    d['alerts'] = []
    p = c.load(d); assert p.locator('#wx-alerts').count() == 0
    # Storm at the location, other rows hidden.
    d['current']['storm'] = {'distance_km': 0, 'bearing_deg': None}
    p = c.load(d)
    assert 'Precipitation modeled at your location' in p.locator('#wx-details').text_content()
    assert 'Fire' not in p.locator('#wx-details').text_content() and 'smoke' not in p.locator('#wx-details').text_content()
    d['current']['storm'] = {'distance_km': 12, 'bearing_deg': None}
    p = c.load(d); assert '~12 km' in p.locator('#wx-details').text_content() and 'SW' not in p.locator('#wx-details').text_content()
    # Minutely states.
    base = pirate(False)['minutely']
    dry = copy.deepcopy(base)
    for r in dry['data']:
        r['intensity_mm_h'] = 0
    d['minutely'] = dry; p = c.load(d)
    assert c.text('#wx-minutely summary') == 'No precipitation expected in the next hour' and not p.locator('#wx-minutely').evaluate('e=>e.open')
    gone = copy.deepcopy(base)
    for r in gone['data']:
        r['intensity_mm_h'] = None
    d['minutely'] = gone; p = c.load(d)
    assert c.text('#wx-minutely summary') == 'Minute data unavailable' and p.locator('#wx-minutely .wx-bar').count() == 0
    part = copy.deepcopy(dry)
    for r in part['data'][30:]:
        r['intensity_mm_h'] = None
    d['minutely'] = part; p = c.load(d)
    s = c.text('#wx-minutely summary')
    assert 'No precipitation' not in s and 'partly unavailable' in s, s
    assert p.locator('#wx-minutely .wx-bar.wx-gap').count() == 31
    trace = copy.deepcopy(dry); trace['data'][10]['intensity_mm_h'] = 0.05; trace['data'][10]['type'] = 'snow'
    d['minutely'] = trace; p = c.load(d)
    assert not p.locator('#wx-minutely').evaluate('e=>e.open') and 'trace' in c.text('#wx-minutely summary')
    p.locator('#wx-minutely summary').click(); assert 'Snow' in p.locator('#wx-minutely').inner_text()
    d['minutely'] = {'summary': None, 'data': []}; p = c.load(d)
    assert c.text('#wx-minutely summary') == 'Minute data unavailable'
    # Models with missing run time; AI requested without models.
    d['models'] = {'version': None, 'sources': [{'id': 'gfs', 'label': 'GFS', 'run_time': None}]}
    d['ai'] = {'requested': True, 'note': 'Experimental note.', 'models': []}  # no affects_forecast key: still disclosed
    p = c.load(d)
    assert 'run time not reported' in p.locator('#wx-models').text_content()
    assert 'Experimental note.' in p.locator('#wx-ai').text_content() and p.locator('#wx-ainote').is_visible()
    d['ai']['affects_forecast'] = False; p = c.load(d)
    assert p.locator('#wx-ainote').count() == 0 and p.locator('#wx-ai').count() == 1
    # Without the `ai` flag on sources, AI ids are recognised by name; ai:false wins over the name.
    d['models'] = {'version': None, 'sources': [{'id': 'gfs', 'label': 'GFS', 'run_time': None}, {'id': 'ecmwf_aifs', 'label': 'ECMWF AIFS', 'run_time': None},
                                                {'id': 'aigefs', 'label': 'AIGEFS', 'run_time': None}, {'id': 'aigfs', 'label': 'Flagged off', 'run_time': None, 'ai': False}]}
    p = c.load(d); labels = p.locator('#wx-models li .wx-row > span:first-child').all_text_contents()
    assert labels == ['GFS', 'ECMWF AIFS (AI)', 'AIGEFS (AI)', 'Flagged off'], labels
    d['ai'] = None; p = c.load(d)
    assert p.locator('#wx-ainote, #wx-ai').count() == 0
    print('PASS: absent/missing states (null sections hidden, dry/unknown/partial/trace minutely, storm at location, no-bearing, run time missing, AI flag present/absent/false)')


def check_fallback(c):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    reasons = {'missing_key': 'no API key configured', 'cooldown': 'cooling down after a rate limit', 'quota': 'quota reached',
               'unauthorized': 'API key rejected', 'http_error': 'service error', 'network': 'network error', 'invalid_response': 'unexpected response'}
    base = om()
    retry = base['source_time'] + 3 * 3600 + 40 * 60
    local = datetime.fromtimestamp(retry, ZoneInfo(base['timezone'])).strftime('%I:%M %p').lstrip('0')
    for reason, label in reasons.items():
        d = copy.deepcopy(base)
        d['fallback'] = {'requested': 'pirate', 'used': 'open-meteo', 'reason': reason, 'detail': 'Detail ' + reason, 'retry_after': retry if reason in ('quota', 'cooldown') else None}
        p = c.load(d)
        b = p.locator('#wx-fallback')
        assert b.get_attribute('role') == 'status' and b.is_visible()
        expect = 'Pirate Weather unavailable (' + label + (' · retry after ' + local if reason in ('quota', 'cooldown') else '') + ') — showing Open-Meteo'
        assert c.text('#wx-fallback > div') == expect, (c.text('#wx-fallback > div'), expect)
        assert c.text('#wx-fallback .wx-small') == 'Detail ' + reason
        assert p.locator('.day').count() == 5 and p.locator('.footer a').text_content() == 'Open-Meteo'
        assert p.locator('.card').evaluate('e=>e.firstElementChild.id') == 'wx-fallback'
    d['fallback'] = {'requested': 'pirate', 'used': 'open-meteo', 'reason': 'something_new', 'detail': None, 'retry_after': None}
    p = c.load(d); assert c.text('#wx-fallback > div') == 'Pirate Weather unavailable (error) — showing Open-Meteo'
    assert p.locator('#wx-fallback .wx-small').count() == 0
    print('PASS: fallback banner for all 7 reasons (+unknown), retry time in location tz, forecast still shown')


def check_hostile(c):
    d = pirate(True)
    d['city'] = HOSTILE
    d['current']['condition'] = HOSTILE
    d['minutely']['summary'] = HOSTILE
    d['daily'][1]['summary'] = d['daily'][1]['condition'] = HOSTILE
    d['models']['version'] = HOSTILE
    d['models']['sources'][0]['label'] = HOSTILE
    d['ai']['note'] = HOSTILE
    d['alerts'] = [{'title': HOSTILE, 'severity': HOSTILE, 'regions': [HOSTILE], 'time': None, 'expires': None, 'description': HOSTILE + '\n' * 6 + 'x' * 400, 'uri': 'javascript:window.__pwned=1'},
                   {'title': 'B', 'severity': None, 'regions': None, 'time': None, 'expires': None, 'description': None, 'uri': 'http://example.com/plain'},
                   {'title': 'C', 'severity': None, 'regions': [], 'time': None, 'expires': None, 'description': '', 'uri': 'https://example.com/ok'}]
    d['fallback'] = {'requested': 'pirate', 'used': 'pirate', 'reason': 'network', 'detail': HOSTILE, 'retry_after': None}
    d['provider'] = {'id': 'evil', 'name': HOSTILE, 'url': 'javascript:window.__pwned=1'}
    p = c.load(d)
    for s in ('#wx-alerts', '#wx-models', '#wx-ai', '#wx-details'):
        p.locator(s + ' summary').click()
    p.locator('#wx-alerts .wx-link[aria-expanded]').click()
    p.locator('#days .day').nth(1).click()
    scripts = (Path(__file__).resolve().parents[1] / 'skills/weather-cards/scripts/card.html').read_text(encoding='utf-8').count('<script')  # the template's own scripts only
    assert p.locator('img').count() == 0 and p.locator('script').count() == scripts
    assert p.evaluate('window.__pwned') is None
    assert c.text('#city') == HOSTILE and c.text('#wx-alerts .wx-alert-title') == HOSTILE and c.text('#wx-daynote').startswith(HOSTILE + ' Modeled snow')
    assert c.text('#cond') == HOSTILE
    hrefs = p.locator('#wx-alerts a').evaluate_all('xs=>xs.map(x=>x.href)')
    assert hrefs == ['https://example.com/ok'], hrefs
    assert p.locator('.footer a').get_attribute('href') == 'https://open-meteo.com/'  # unsafe provider url ignored
    assert c.text('#wx-alerts summary') == '3 alerts: ' + HOSTILE + ' and more'
    print('PASS: hostile strings in city/condition/summary/alerts/models/AI/fallback stay text; only https links')


def check_layout(c, require_host):
    """No horizontal overflow or clipped new UI at phone..desktop widths; readable new-section text."""
    d = pirate(True)
    d['fallback'] = {'requested': 'pirate', 'used': 'pirate', 'reason': 'quota', 'detail': 'Long detail ' * 12, 'retry_after': d['source_time'] + 3600}
    d['alerts'][0]['description'] = ('Long synthetic alert line. ' * 20 + '\n') * 3
    worst_host = 99
    for prelude, modes in (('', ('light', 'dark')), (HOST_PRELUDE, ('light',))):
        for mode in modes:
            c.page.emulate_media(color_scheme=mode)
            p = c.load(d, 'F', prelude)
            p.locator('details.wx-sec').evaluate_all('xs=>xs.forEach(x=>x.open=true)')
            for width in WIDTHS:
                p.set_viewport_size({'width': width, 'height': 1000}); p.wait_for_timeout(30)
                assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'), (mode, width, 'overflow')
                clipped = p.evaluate("""()=>{const c=document.querySelector('.card').getBoundingClientRect();return [...document.querySelectorAll('.wx-sec *,#wx-fallback *')].filter(e=>{const r=e.getBoundingClientRect();return r.width&&(r.right>c.right+.5||r.left<c.left-.5)}).map(e=>e.className+':'+e.textContent.slice(0,30))}""")
                assert not clipped, (mode, width, clipped[:3])
                ratio, who = p.evaluate(CONTRAST_JS, NEW)
                if prelude:
                    worst_host = min(worst_host, ratio)
                    if require_host:
                        assert ratio >= 4.5, ('host dark + OS light', width, round(ratio, 2), who)
                else:
                    assert ratio >= 4.5, (mode, width, round(ratio, 2), who)
    # Live OS theme change without reload keeps new text readable.
    c.page.emulate_media(color_scheme='light'); p = c.load(d, 'F')
    p.locator('details.wx-sec').evaluate_all('xs=>xs.forEach(x=>x.open=true)')
    c.page.emulate_media(color_scheme='dark'); p.wait_for_timeout(50)
    ratio, who = p.evaluate(CONTRAST_JS, NEW); assert ratio >= 4.5, ('live light->dark', round(ratio, 2), who)
    c.page.emulate_media(color_scheme='light'); p.wait_for_timeout(50)
    ratio, who = p.evaluate(CONTRAST_JS, NEW); assert ratio >= 4.5, ('live dark->light', round(ratio, 2), who)
    note = 'asserted' if require_host else 'measured only (pass --require-host-contrast with the theme fix)'
    print('PASS: no overflow/clipping at ' + '/'.join(map(str, WIDTHS)) + 'px in OS light/dark (incl. live switch) and dark Hermes host; new-section text contrast >=4.5 standalone; host-prelude min contrast %.2f %s' % (worst_host, note))


def check_keyboard(c):
    p = c.load(pirate(True))
    p.locator('#wx-models summary').focus(); p.keyboard.press('Enter')
    assert p.locator('#wx-models').evaluate('e=>e.open')
    p.keyboard.press('Space'); assert not p.locator('#wx-models').evaluate('e=>e.open')
    p.locator('#wx-alerts summary').focus(); p.keyboard.press('Enter'); p.keyboard.press('Tab')
    assert p.evaluate('document.activeElement.textContent') == 'More info'
    print('PASS: sections keyboard operable (Enter/Space on summary, links reachable by Tab)')


def check_host_sizing(browser, tmp):
    """Opening and closing a <details> section grows and shrinks the simulated Hermes inline frame."""
    card = w.render(pirate(True), 'C') + INJECT
    host = Path(tmp) / 'host.html'
    host.write_text(HOST.replace('SRC', json.dumps(card).replace('</', '<\\/')), encoding='utf-8')
    page = browser.new_page(viewport={'width': 600, 'height': 1800}); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(host.as_uri()); page.wait_for_timeout(1800)
    frame = page.frame_locator('#f')
    tall = lambda: page.locator('#w').evaluate('e=>e.getBoundingClientRect().height')
    card_h = lambda: frame.locator('.card').evaluate('e=>Math.ceil(e.getBoundingClientRect().bottom)')
    h1 = tall(); assert abs(h1 - min(1600, card_h() + 2)) <= 3, (h1, card_h())
    frame.locator('#wx-models summary').click(); page.wait_for_timeout(800); h2 = tall()
    assert h2 > h1 + 50, ('opening Forecast models did not grow the frame', h1, h2)
    frame.locator('#wx-models summary').click(); page.wait_for_timeout(800)
    assert abs(tall() - h1) <= 3, ('frame did not shrink back', h1, tall())
    frame.locator('#wx-ai').evaluate('e=>e.open=true'); page.wait_for_timeout(800)  # toggle without a click
    assert tall() > h1 + 20, ('programmatic toggle did not grow the frame', h1, tall())
    assert not errors, errors
    page.close()
    print('PASS: details toggles grow and shrink the inline frame (%dpx -> %dpx -> %dpx)' % (h1, h2, h1))


def screenshots(c, data, out, prefix):
    out.mkdir(parents=True, exist_ok=True)
    for mode in ('light', 'dark'):
        c.page.emulate_media(color_scheme=mode)
        for width in (344, 673):
            for state in ('', '-open'):
                c.page.set_viewport_size({'width': width, 'height': 1000}); p = c.load(data, 'F')
                p.locator('details.wx-sec').evaluate_all('(xs,o)=>xs.forEach(x=>{if(o)x.open=true})', bool(state))
                p.wait_for_timeout(50)
                box = p.locator('.card').bounding_box()
                p.screenshot(path=str(out / f'{prefix}-{width}-{mode}{state}.png'), clip={'x': 0, 'y': 0, 'width': width, 'height': box['y'] + box['height'] + 2}, full_page=True)
                assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'), (prefix, mode, width)
    c.page.emulate_media(color_scheme='light')


def main():
    from playwright.sync_api import sync_playwright
    ap = argparse.ArgumentParser()
    ap.add_argument('--require-host-contrast', action='store_true', help='assert new-section contrast on a dark Hermes host with OS light (needs the theme fix)')
    ap.add_argument('--screenshots', type=Path, help='directory for 344/673px light/dark screenshots (keep outside the repo)')
    ap.add_argument('--sample', type=Path, help='a local Pirate Weather JSON response to render (screenshots only with --screenshots)')
    a = ap.parse_args()
    channel = os.environ.get('WEATHER_CARDS_BROWSER_CHANNEL') or None
    with tempfile.TemporaryDirectory(dir=os.environ.get('HERMES_TEST_TMPDIR')) as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **({'channel': channel} if channel else {}))
        c = Card(browser, tmp, viewport={'width': 390, 'height': 1000}, device_scale_factor=1)
        check_open_meteo(c); check_pirate(c); check_snow_units(c); check_missing(c); check_fallback(c)
        check_alert_priority(c)
        check_hostile(c); check_keyboard(c); check_layout(c, a.require_host_contrast)
        check_host_sizing(browser, tmp)
        if a.screenshots:
            screenshots(c, pirate(True), a.screenshots, 'pirate')
            print('PASS: screenshots in ' + str(a.screenshots))
        if a.sample:
            raw = json.loads(a.sample.read_text(encoding='utf-8'))
            d = w.normalize(raw, 'Sample')
            p = c.load(d, 'F')
            for width in WIDTHS:
                p.set_viewport_size({'width': width, 'height': 1000})
                assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'), ('sample', width)
            if a.screenshots:
                screenshots(c, d, a.screenshots, 'sample')
            print('PASS: local sample renders (%d daily, %d hourly, minutely=%s) without overflow' % (len(d['daily']), len(d['hourly']), bool(d.get('minutely'))))
        c.clean()
        print('PASS: no browser network requests, no page or console errors')
        browser.close()


if __name__ == '__main__':
    main()
