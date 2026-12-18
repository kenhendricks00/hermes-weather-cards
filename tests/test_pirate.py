"""Offline Pirate Weather adapter tests. Synthetic fixtures, mocked HTTP, dummy key only."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit

from pirate_fixtures import pirate_envelope, pirate_fixture, pirate_fixture_si
from test_weather import fixture as open_meteo_fixture

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'skills/weather-cards/scripts/weather_card.py'
spec = importlib.util.spec_from_file_location('weather_card_pirate', SCRIPT)
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

KEY = 'test-key-DO-NOT-USE'
ENV = 'PIRATE_WEATHER_API_KEY'
HOUR0 = 1762182000  # 2025-11-03 15:00 UTC
NOW = 1762184940  # 15:49 UTC
DAY0 = 1762146000  # 2025-11-03 05:00 UTC = local midnight EST


def response(payload, headers=None):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    r = MagicMock(); inner = r.__enter__.return_value
    inner.read.return_value = body; inner.headers = headers or {}
    return r


def opener_for(*results):
    """Opener whose .open returns/raises results in order; records Request objects."""
    op = MagicMock(); op.open.side_effect = list(results)
    return op


def http_error(code, headers=None):
    # urllib puts the full URL in HTTPError; include the key to prove it never surfaces.
    return HTTPError('https://api.pirateweather.net/forecast/' + KEY + '/1,2', code, 'msg ' + KEY, headers or {}, None)


class PirateNormalize(unittest.TestCase):
    def test_ca_current(self):
        d = w.normalize(pirate_envelope())
        self.assertEqual(d['provider'], {'id': 'pirate', 'name': 'Pirate Weather', 'url': 'https://pirateweather.net/'})
        self.assertIsNone(d['fallback'])
        self.assertEqual((d['city'], d['timezone'], d['source_time']), ('Synthetic Pirate city', 'America/New_York', NOW))
        self.assertEqual(d['retrieved_at'], '2025-11-03T15:50:00+00:00')
        c = d['current']
        self.assertEqual((c['temperature_2m'], c['apparent_temperature'], c['relative_humidity_2m'], c['wind_speed_10m']), (10.4, 8.1, 62, 18))
        self.assertEqual((c['weather_code'], c['is_day'], c['condition']), (2, 1, 'Mostly Cloudy'))
        self.assertEqual(c['storm'], {'distance_km': 42.5, 'bearing_deg': 225})
        self.assertEqual((c['smoke_ugm3'], c['fire_index'], c['precip_intensity_mm_h']), (3.2, 11.5, 0))
        self.assertIsNone(c['precip_type'])  # 'none' is not a type; never rendered as text

    def test_si_wind_converted(self):
        for raw in (pirate_fixture_si(), pirate_envelope(si=True)):
            d = w.normalize(raw)
            self.assertAlmostEqual(d['current']['wind_speed_10m'], 18, places=6)
            self.assertEqual(d['current']['temperature_2m'], 10.4)

    def test_us_uk_rejected(self):
        for units in ('us', 'uk', None, 'xx'):
            f = pirate_fixture(); f['flags']['units'] = units
            with self.subTest(units=units), self.assertRaisesRegex(ValueError, 'units'):
                w.normalize(f)

    def test_sentinels_and_missing_are_none(self):
        f = pirate_fixture(); del f['currently']['smoke']; f['currently']['fireIndex'] = -999
        f['currently']['nearestStormDistance'] = -999
        d = w.normalize(f)
        self.assertIsNone(d['current']['smoke_ugm3']); self.assertIsNone(d['current']['fire_index']); self.assertIsNone(d['current']['storm'])
        h = d['hourly']
        self.assertEqual(h[71]['smoke_ugm3'], 2.5); self.assertIsNone(h[72]['smoke_ugm3'])
        self.assertEqual(h[119]['fire_index'], 9.5)
        for k in ('fire_index', 'storm_distance_km', 'storm_bearing_deg'):
            self.assertIsNone(h[120][k])
        self.assertEqual(d['daily'][5]['smoke_max_ugm3'], 4.5)
        self.assertIsNone(d['daily'][6]['smoke_max_ugm3']); self.assertIsNone(d['daily'][6]['fire_index_max'])

    def test_out_of_range_extras_become_null(self):
        f = pirate_fixture()
        f['currently'].update(nearestStormBearing=400, smoke=-3, fireIndex=-5)
        f['hourly']['data'][4].update(nearestStormDistance=-2, nearestStormBearing=361, smoke=-1, fireIndex=-0.5, snowAccumulation=-1, iceAccumulation=-1)
        f['daily']['data'][2].update(smokeMax=-1, fireIndexMax=-2, snowAccumulation=-1, liquidAccumulation=-1)
        d = w.normalize(f)
        self.assertEqual(d['current']['storm'], {'distance_km': 42.5, 'bearing_deg': None})
        self.assertIsNone(d['current']['smoke_ugm3']); self.assertIsNone(d['current']['fire_index'])
        for k in ('storm_distance_km', 'storm_bearing_deg', 'smoke_ugm3', 'fire_index', 'snow_cm', 'ice_cm'):
            self.assertIsNone(d['hourly'][4][k], k)
        for k in ('smoke_max_ugm3', 'fire_index_max', 'snow_cm', 'liquid_cm'):
            self.assertIsNone(d['daily'][2][k], k)
        self.assertEqual(d['hourly'][3]['fire_index'], 9.5)
        f = pirate_fixture(); f['currently']['nearestStormDistance'] = -4
        self.assertIsNone(w.normalize(f)['current']['storm'])
        for mutate in (lambda f: f['currently'].update(humidity=2), lambda f: f['hourly']['data'][0].update(precipProbability=3),
                       lambda f: f['currently'].update(temperature='x'), lambda f: f['currently'].update(smoke='x')):
            f = pirate_fixture(); mutate(f)
            with self.assertRaises(ValueError): w.normalize(f)

    def test_hour_alignment_and_horizon(self):
        d = w.normalize(pirate_fixture())
        self.assertEqual(len(d['hourly']), 168)
        self.assertEqual(d['hourly'][0]['time'], HOUR0)
        f = pirate_fixture(); past = dict(f['hourly']['data'][0], time=HOUR0 - 3600)
        f['hourly']['data'].insert(0, past)
        self.assertEqual(w.normalize(f)['hourly'][0]['time'], HOUR0)
        ev = w.hour_events(d)
        self.assertEqual((ev[0]['kind'], ev[0]['precipitation_probability']), ('now', 5))
        self.assertEqual(len([e for e in ev if e['kind'] == 'hour']), 24)

    def test_fractions_to_percent(self):
        d = w.normalize(pirate_fixture())
        self.assertEqual(d['hourly'][1]['precipitation_probability'], 80)
        self.assertEqual(d['daily'][0]['precipitation_probability_max'], 80)
        for path in (('currently', 'humidity'), ('currently', 'precipProbability')):
            f = pirate_fixture(); f[path[0]][path[1]] = 1.5
            with self.assertRaises(ValueError): w.normalize(f)
        f = pirate_fixture(); f['hourly']['data'][3]['precipProbability'] = -0.1
        with self.assertRaises(ValueError): w.normalize(f)

    def test_icons_map_to_existing_codes(self):
        h = w.normalize(pirate_fixture())['hourly']
        expect = {1: 63, 30: 73, 33: 66, 12: 45, 20: 1, 40: 0, 44: 3, 0: 2}
        for i, code in expect.items():
            self.assertEqual(h[i]['weather_code'], code, i)
        self.assertEqual((h[0]['is_day'], h[10]['is_day']), (1, 0))  # 10:00 vs 20:00 EST
        self.assertEqual((h[1]['condition'], h[1]['precip_type']), ('Light Rain', 'rain'))
        f = pirate_fixture(); r = f['hourly']['data'][2]; r.update(icon='mystery', precipType='snow')
        r2 = f['hourly']['data'][11]; r2.update(icon='partly-cloudy-day', precipType='none'); r2.pop('cloudCover')
        r3 = f['hourly']['data'][13]; r3.update(icon=None, precipType='none'); r3.pop('cloudCover')
        h = w.normalize(f)['hourly']
        self.assertEqual(h[2]['weather_code'], 73)
        self.assertIsNone(h[13]['weather_code'])
        self.assertEqual(h[11]['is_day'], 0)  # 21:00 local: daily sunrise/sunset wins over the icon suffix
        f['daily']['data'] = []
        self.assertEqual(w.normalize(f)['hourly'][11]['is_day'], 1)  # no sun times: icon suffix
        self.assertIsNone(w.normalize(f)['hourly'][13]['is_day'])

    def test_daily(self):
        d = w.normalize(pirate_fixture())['daily']
        self.assertEqual(len(d), 8)
        self.assertEqual((d[0]['time'], d[0]['sunrise'], d[0]['sunset']), (DAY0, DAY0 + 27600, DAY0 + 61200))  # 07:40, 17:00 EST
        self.assertEqual((d[1]['temperature_2m_min'], d[1]['temperature_2m_max'], d[1]['weather_code']), (-3, 2, 73))
        self.assertEqual((d[1]['snow_cm'], d[1]['ice_cm'], d[1]['liquid_cm'], d[1]['precip_type']), (3.5, 0.1, 0.4, 'snow'))
        self.assertEqual((d[1]['summary'], d[1]['condition']), ('Snow and sleet in the evening.', 'Snow'))
        self.assertEqual((d[0]['smoke_max_ugm3'], d[0]['fire_index_max']), (4.5, 14.5))
        f = pirate_fixture(); f['daily']['data'] += [dict(f['daily']['data'][-1], time=DAY0 + 86400 * (8 + i)) for i in range(2)]
        self.assertEqual(len(w.normalize(f)['daily']), 8)

    def test_models_source_times(self):
        m = w.normalize(pirate_fixture())['models']
        self.assertEqual(m['version'], 'V2.9.0')
        s = {x['id']: x for x in m['sources']}
        self.assertEqual(s['hrrr_0-18']['run_time'], 1762174800)  # 2025-11-03 13Z
        self.assertEqual(s['hrrr_subh']['run_time'], 1762180200)  # 2025-11-03 14:30Z
        self.assertEqual(s['gfs']['label'], 'GFS')
        f = pirate_fixture(); f['flags']['sourceTimes'].update(a='2025-11-03T13:00Z', b='2025-13-03 13Z', c='2025-11-03 13', d=7, e='2025-11-03 24Z')
        s = {x['id']: x for x in w.normalize(f)['models']['sources']}
        for k in 'abcde':
            self.assertIsNone(s[k]['run_time'], k)

    def test_alerts_prioritize_warnings_before_display_limit(self):
        f = pirate_fixture()
        f['alerts'] = [{'title': 'Special Weather Statement', 'severity': 'Minor'} for _ in range(20)]
        f['alerts'] += [{'title': 'Ice Storm Warning', 'severity': 'Severe'},
                        {'title': 'Expired Warning', 'severity': 'Extreme', 'expires': NOW},
                        {'title': 'Flash Flood WARNING', 'severity': 'extreme'},
                        {'title': 'Flood Warning', 'severity': 'Severe'}]
        alerts = w.normalize(f)['alerts']
        self.assertEqual(len(alerts), 20)
        self.assertEqual([a['title'] for a in alerts[:4]],
                         ['Flash Flood WARNING', 'Ice Storm Warning', 'Flood Warning', 'Special Weather Statement'])
        self.assertNotIn('Expired Warning', [a['title'] for a in alerts])

    def test_alerts_at_snapshot_time(self):
        raw = pirate_envelope()
        raw['forecast']['alerts'] = [
            {'title': 'Old Warning', 'expires': NOW + 60},
            {'title': 'Winter Storm Warning issued by Test Office', 'expires': NOW + 300},
            {'title': 'Local Emergency', 'expires': -999},
            {'title': 'Severe Weather Statement', 'severity': 'Unknown'}]
        alerts = w.normalize(raw)['alerts']
        self.assertEqual([(a['title'], a['warning']) for a in alerts], [
            ('Winter Storm Warning issued by Test Office', True), ('Local Emergency', True),
            ('Severe Weather Statement', False)])

    def test_alerts(self):
        a = w.normalize(pirate_fixture())['alerts']
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0], {'title': 'Synthetic Wind Advisory', 'warning': False, 'severity': 'Moderate', 'regions': ['Synthetic County', 'Example Valley'],
                                'time': NOW - 3600, 'expires': NOW + 6 * 3600, 'description': 'Synthetic test alert. Not a real warning.',
                                'uri': 'https://example.com/synthetic-alert'})
        for uri in ('http://example.com/x', 'javascript:alert(1)', 'https://', 5):
            f = pirate_fixture(); f['alerts'][0].update(uri=uri, expires=-999)
            al = w.normalize(f)['alerts'][0]
            self.assertIsNone(al['uri'], uri); self.assertIsNone(al['expires'])
        for regions, expect in (('Erie County', ['Erie County']), (5, []), (None, []), ([1, 'a'], ['a']), ({'x': 1}, [])):
            f = pirate_fixture(); f['alerts'][0]['regions'] = regions
            self.assertEqual(w.normalize(f)['alerts'][0]['regions'], expect, regions)
        f = pirate_fixture(); f['alerts'] = []
        self.assertEqual(w.normalize(f)['alerts'], [])
        del f['alerts']
        self.assertIsNone(w.normalize(f)['alerts'])

    def test_minutely(self):
        m = w.normalize(pirate_fixture())['minutely']
        self.assertEqual(m['summary'], 'Light rain starting in 20 min.')
        self.assertEqual(len(m['data']), 61)
        self.assertEqual(m['data'][0], {'time': NOW, 'intensity_mm_h': 0, 'probability': 10, 'type': None, 'error_mm_h': 0})
        self.assertEqual(m['data'][20], {'time': NOW + 1200, 'intensity_mm_h': 0.3, 'probability': 85, 'type': 'rain', 'error_mm_h': 0.2})
        f = pirate_fixture(); f['minutely']['data'] = []
        self.assertIsNone(w.normalize(f)['minutely'])
        del f['minutely']
        self.assertIsNone(w.normalize(f)['minutely'])

    def test_ai_only_when_requested(self):
        self.assertIsNone(w.normalize(pirate_envelope())['ai'])
        self.assertIsNone(w.normalize(pirate_fixture(ai=True))['ai'])  # bare response: request unknown
        ai = w.normalize(pirate_envelope(ai=True))['ai']
        self.assertEqual((ai['requested'], ai['affects_forecast']), (True, True))
        self.assertEqual(ai['note'], "Experimental: this forecast prefers Pirate Weather's AI model values (AIGFS, AIGEFS, ECMWF AIFS where supported) and excludes Canadian models.")
        self.assertEqual({m['id']: m['run_time'] for m in ai['models']}, {'aigfs': 1762128000, 'ecmwf_aifs': 1762128000})
        self.assertNotIn('daily', ai)
        env = pirate_envelope(); env['request']['include'] = ['aimodels']
        ai = w.normalize(env)['ai']
        self.assertEqual(ai['models'], []); self.assertTrue(ai['note'].endswith(' No AI model sources were reported.'))
        self.assertTrue(ai['affects_forecast'])
        for note in (ai['note'], w.normalize(pirate_envelope(ai=True))['ai']['note']):
            for bad in ('unchanged', 'never replace', 'not shown'):
                self.assertNotIn(bad, note)

    def test_sources_tag_ai_without_request(self):
        for raw in (pirate_fixture(ai=True), pirate_envelope(ai=True)):
            s = {x['id']: x['ai'] for x in w.normalize(raw)['models']['sources']}
            self.assertEqual((s['aigfs'], s['ecmwf_aifs'], s['gfs'], s['gefs'], s['hrrr_0-18']), (True, True, False, False, False))
        f = pirate_fixture(); f['flags']['sourceTimes'].update(aigefs='2025-11-03 00Z', rtma_ru='2025-11-03 14Z', ai_x='2025-11-03 00Z')
        s = {x['id']: x['ai'] for x in w.normalize(f)['models']['sources']}
        self.assertEqual((s['aigefs'], s['ai_x'], s['rtma_ru']), (True, True, False))

    def test_docs_do_not_claim_ai_leaves_forecast_unchanged(self):
        texts = [(ROOT / 'README.md').read_text(encoding='utf-8'), (ROOT / 'skills/weather-cards/SKILL.md').read_text(encoding='utf-8'), SCRIPT.read_text(encoding='utf-8')]
        for text in texts:
            low = ' '.join(text.lower().split())
            for bad in ('main forecast is unchanged', 'never replaces the main forecast', 'main forecast unchanged'):
                self.assertNotIn(bad, low)
        for text in texts[:2]:
            self.assertIn('excludes canadian models', ' '.join(text.lower().split()))

    def test_quota_never_in_render(self):
        d = w.normalize(pirate_envelope())
        text = json.dumps(d)
        for token in ('9876', 'quota', 'reset_seconds', 'Ratelimit', 'remaining'):
            self.assertNotIn(token, text)
        self.assertIn('Synthetic Pirate city', w.render(d, 'C'))

    def test_validation(self):
        cases = [lambda f: f['hourly']['data'].__setitem__(5, dict(f['hourly']['data'][5], time=HOUR0 + 3600)),
                 lambda f: f['daily']['data'][0].update(temperatureMin=50),
                 lambda f: f['currently'].update(windSpeed=-1), lambda f: f['currently'].update(temperature='10'),
                 lambda f: f['currently'].update(temperature=float('nan')), lambda f: f['currently'].pop('time'),
                 lambda f: f.pop('timezone'), lambda f: f['hourly'].update(data={}), lambda f: f['hourly']['data'].__setitem__(2, 'x'),
                 lambda f: f['currently'].update(time=10 ** 13)]
        for i, mutate in enumerate(cases):
            f = pirate_fixture(); mutate(f)
            with self.subTest(case=i), self.assertRaises(ValueError): w.normalize(f)

    def test_city_escaped(self):
        page = w.render(w.normalize(pirate_fixture(), '</script><img src=x onerror=alert(1)>'))
        self.assertNotIn('<img src=x', page)

    def test_open_meteo_provider_and_fallback_label(self):
        d = w.normalize(open_meteo_fixture())
        self.assertEqual(d['provider']['id'], 'open-meteo')
        for k in ('fallback', 'minutely', 'alerts', 'models', 'ai'):
            self.assertIsNone(d[k])
        raw = open_meteo_fixture(); raw['fallback'] = {'requested': 'pirate', 'used': 'open-meteo', 'reason': 'quota', 'detail': 'x' * 500, 'retry_after': 5}
        fb = w.normalize(raw)['fallback']
        self.assertEqual((fb['reason'], fb['retry_after'], len(fb['detail'])), ('quota', 5, 200))
        raw['fallback']['reason'] = 'bogus'
        self.assertEqual(w.normalize(raw)['fallback']['reason'], 'invalid_response')


class PirateFetch(unittest.TestCase):
    def test_url_allowlist(self):
        url = w.pirate_url(40.123456, -75.5)
        self.assertEqual(url, 'https://api.pirateweather.net/forecast/header/40.1235,-75.5?units=ca&version=2&extend=hourly')
        self.assertEqual(w.validate_pirate_url(url), url)
        self.assertTrue(w.pirate_url(1, 2, ai=True).endswith('&include=aimodels'))
        bad = ['http://api.pirateweather.net/forecast/header/1,2?units=ca', 'https://api.pirateweather.net.evil.test/forecast/header/1,2',
               'https://u:p@api.pirateweather.net/forecast/header/1,2', 'https://evil.test@api.pirateweather.net.evil/forecast/header/1,2',
               'https://api.pirateweather.net:8443/forecast/header/1,2', 'https://api.pirateweather.net/forecast/' + KEY + '/1,2',
               'https://api.pirateweather.net/forecast/header/1,2#x', 'https://api.pirateweather.net/forecast/header/1,2?apikey=' + KEY,
               'https://api.pirateweather.net/forecast/header/1,2?units=us', 'https://api.pirateweather.net/forecast/header/1,2?units=ca&units=si',
               'https://api.pirateweather.net/forecast/header/1,2,1700000000', 'https://api.pirateweather.net/forecast/header/../x',
               'https://timemachine.pirateweather.net/forecast/header/1,2', 'https://api.open-meteo.com/v1/forecast', 'javascript:alert(1)']
        for u in bad:
            with self.subTest(url=u), self.assertRaises(ValueError): w.validate_pirate_url(u)
        with self.assertRaises(ValueError): w.validate_url('https://api.pirateweather.net/forecast/header/1,2')
        for lat, lon in ((91, 0), (0, 181), (float('nan'), 0), ('1', 2), (True, 2)):
            with self.assertRaises(ValueError): w.pirate_url(lat, lon)

    def test_key_only_in_header(self):
        op = opener_for(response(pirate_fixture(), {'Ratelimit-Limit': '10000', 'Ratelimit-Remaining': '9000', 'Ratelimit-Reset': '3600'}))
        with patch.object(w, 'build_opener', return_value=op) as bo:
            env = w.fetch_pirate('Display', 40.123456, -75.5, KEY, ai=True)
        req = op.open.call_args.args[0]
        self.assertEqual(op.open.call_args.kwargs.get('timeout'), 30)
        self.assertIs(bo.call_args.args[0], w.NoRedirect)
        self.assertEqual(req.get_header('Apikey'), KEY)
        self.assertNotIn(KEY, req.full_url)
        p = urlsplit(req.full_url)
        self.assertEqual((p.scheme, p.hostname, p.path), ('https', 'api.pirateweather.net', '/forecast/header/40.1235,-75.5'))
        self.assertEqual(dict(parse_qsl(p.query)), {'units': 'ca', 'version': '2', 'extend': 'hourly', 'include': 'aimodels'})
        self.assertIn('hermes-weather-cards', req.get_header('User-agent'))
        self.assertEqual(env['provider'], 'pirate')
        self.assertEqual(env['request'], {'units': 'ca', 'version': 2, 'extend': 'hourly', 'include': ['aimodels'], 'exclude': []})
        self.assertEqual(env['quota'], {'limit': 10000, 'remaining': 9000, 'reset_seconds': 3600})
        self.assertNotIn(KEY, json.dumps(env))
        self.assertEqual(w.normalize(env)['provider']['id'], 'pirate')

    def test_city_only_geocodes_with_open_meteo(self):
        geo = {'results': [{'name': 'Synthetic', 'latitude': 12.5, 'longitude': 20.25}]}
        op = opener_for(response(pirate_fixture()))
        with patch.object(w, 'fetch_json', return_value=geo) as fj, patch.object(w, 'build_opener', return_value=op):
            env = w.fetch_pirate('Synthetic', None, None, KEY)
        self.assertIn('geocoding-api.open-meteo.com', fj.call_args.args[0])
        self.assertEqual(fj.call_count, 1)
        self.assertTrue(op.open.call_args.args[0].full_url.startswith('https://api.pirateweather.net/forecast/header/12.5,20.25?'))
        self.assertEqual(env['resolved_location']['name'], 'Synthetic')

    def assertSanitized(self, err):
        text = ' '.join([str(err), repr(err), err.detail, repr(err.__dict__)])
        self.assertNotIn(KEY, text)
        self.assertNotIn('api.pirateweather.net/forecast/', text)
        self.assertIsNone(err.__cause__); self.assertIsNone(err.__context__)  # HTTPError (holds URL) not chained
        self.assertLessEqual(len(err.detail), 200)

    def fail_with(self, exc_or_resp):
        with patch.object(w, 'build_opener', return_value=opener_for(exc_or_resp)), self.assertRaises(w.PirateError) as cm:
            w.fetch_pirate('X', 1, 2, KEY)
        self.assertSanitized(cm.exception)
        return cm.exception

    def test_http_errors_mapped(self):
        for code, reason in ((400, 'http_error'), (401, 'unauthorized'), (403, 'unauthorized'), (404, 'http_error'), (500, 'http_error'), (503, 'http_error')):
            with self.subTest(code=code):
                e = self.fail_with(http_error(code))
                self.assertEqual(e.reason, reason); self.assertIn(str(code), e.detail); self.assertIsNone(e.retry_after)

    def test_429_quota_retry_after(self):
        t = time.time()
        e = self.fail_with(http_error(429, {'Ratelimit-Reset': '7200', 'Ratelimit-Remaining': '0'}))
        self.assertEqual(e.reason, 'quota'); self.assertAlmostEqual(e.retry_after, t + 7200, delta=5)
        e = self.fail_with(http_error(429))
        self.assertAlmostEqual(e.retry_after, t + 3600, delta=5)
        e = self.fail_with(http_error(429, {'Ratelimit-Reset': str(10 ** 9)}))
        self.assertAlmostEqual(e.retry_after, t + 31 * 86400, delta=5)
        e = self.fail_with(http_error(429, {'Ratelimit-Reset': 'soon'}))
        self.assertAlmostEqual(e.retry_after, t + 3600, delta=5)

    def test_transport_and_payload_failures(self):
        for exc in (URLError('offline ' + KEY), TimeoutError('slow ' + KEY), OSError('reset ' + KEY)):
            self.assertEqual(self.fail_with(exc).reason, 'network')
        self.assertIn('redirect', self.fail_with(ValueError('API redirect refused')).detail)
        for body in (b'x' * 4_000_001, b'not JSON', b'[]', b'{"flags": {}}', json.dumps({'error': KEY}).encode()):
            self.assertEqual(self.fail_with(response(body)).reason, 'invalid_response')
        muts = (lambda f: f.update(flags=[]), lambda f: f.update(alerts={}), lambda f: f.update(currently=[]), lambda f: f['hourly']['data'][0].pop('time'),
                lambda f: f['currently'].update(temperature=True), lambda f: f.update(minutely=[]))
        for mutate in muts:
            f = pirate_fixture(); mutate(f)
            self.assertEqual(self.fail_with(response(f)).reason, 'invalid_response')

    def test_unexpected_exception_types_in_normalize_are_labeled(self):
        for exc in (TypeError('t'), KeyError('k'), AttributeError('a'), ValueError('v')):
            with self.subTest(exc=type(exc).__name__), patch.object(w, 'normalize_pirate', side_effect=exc):
                self.assertEqual(self.fail_with(response(pirate_fixture())).reason, 'invalid_response')

    def test_malformed_regions_do_not_escape(self):
        f = pirate_fixture()
        # The mock fetch uses the real clock; keep this malformed-region notice unexpired.
        f['alerts'][0].update(regions=5, expires=-999)
        with patch.object(w, 'build_opener', return_value=opener_for(response(f))):
            env = w.fetch_pirate('X', 1, 2, KEY)
        self.assertEqual(w.normalize(env)['alerts'][0]['regions'], [])

    def test_redirect_handler_refuses(self):
        with self.assertRaisesRegex(ValueError, 'redirect'):
            w.NoRedirect().redirect_request(None, None, 302, 'found', {}, 'https://evil.test/')

    def test_bad_keys_rejected_before_request(self):
        for key in ('', '  ', 'a\nb', 'a b', 'x' * 300, None):
            with patch.object(w, 'build_opener', side_effect=AssertionError('no request')), self.assertRaises(w.PirateError) as cm:
                w.fetch_pirate('X', 1, 2, key)
            self.assertEqual(cm.exception.reason, 'missing_key')


class PirateCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('HERMES_TEST_TMPDIR'))
        self.dir = Path(self.tmp.name); self.out = self.dir / 'card.html'; self.raw = self.dir / 'raw.json'

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, argv, key=None, opener=None, meteo=None):
        env = {k: v for k, v in os.environ.items() if k != ENV}
        if key is not None: env[ENV] = key
        err, out = io.StringIO(), io.StringIO()
        meteo_env = dict(open_meteo_fixture(), city='X', resolved_location=None, retrieved_at='2025-11-01T12:00:00+00:00')
        fetch = patch.object(w, 'fetch', side_effect=meteo) if isinstance(meteo, Exception) else patch.object(w, 'fetch', return_value=copy.deepcopy(meteo or meteo_env))
        bo = patch.object(w, 'build_opener', return_value=opener) if opener else patch.object(w, 'build_opener', side_effect=AssertionError('no Pirate request'))
        with patch.dict(os.environ, env, clear=True), fetch as f, bo, contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            try:
                code = w.main([str(a) for a in argv])
            except SystemExit as e:
                code = e.code
        self.fetch_calls = f.call_count
        self.stderr = err.getvalue()
        self.page = self.out.read_text(encoding='utf-8') if self.out.exists() else ''
        self.rawtext = self.raw.read_text(encoding='utf-8') if self.raw.exists() else ''
        for text in (self.stderr, out.getvalue(), self.page, self.rawtext):
            self.assertNotIn(KEY, text)
        return code

    def base(self, *extra):
        return ['--provider', 'pirate', '--city', 'X', '--latitude', '40', '--longitude', '-75', '-o', self.out, '--raw-output', self.raw, *extra]

    def payload(self):
        start = self.page.index('<script id="weather-data"')
        return self.page[start:self.page.index('</script>', start)]

    def test_default_is_open_meteo_without_pirate(self):
        self.assertEqual(self.run_cli(['--city', 'X', '--latitude', '40', '--longitude', '-75', '-o', self.out], key=KEY), 0)
        self.assertEqual(self.fetch_calls, 1)
        self.assertIn('"id": "open-meteo"', self.page)
        self.assertIn('"fallback": null', self.page)

    def test_success_quota_raw_only(self):
        headers = {'Ratelimit-Limit': '10000', 'Ratelimit-Remaining': '9123', 'Ratelimit-Reset': '4567'}
        op = opener_for(response(pirate_fixture(), headers))
        self.assertEqual(self.run_cli(self.base(), key=KEY, opener=op), 0)
        self.assertEqual((op.open.call_count, self.fetch_calls), (1, 0))
        self.assertIn('"id": "pirate"', self.page)
        self.assertNotIn('9123', self.page); self.assertNotIn('4567', self.page)
        raw = json.loads(self.rawtext)
        self.assertEqual(raw['quota'], {'limit': 10000, 'remaining': 9123, 'reset_seconds': 4567})
        self.assertIn('9123', self.stderr)

    def test_missing_key_falls_back_labeled(self):
        self.assertEqual(self.run_cli(self.base()), 0)
        self.assertEqual(self.fetch_calls, 1)
        self.assertIn('"reason": "missing_key"', self.payload())
        self.assertIn('"used": "open-meteo"', self.payload())
        self.assertEqual(json.loads(self.rawtext)['fallback']['reason'], 'missing_key')
        self.assertIn('fallback', self.stderr.lower())

    def test_missing_key_no_fallback_is_error(self):
        self.assertEqual(self.run_cli(self.base('--fallback', 'none')), 1)
        self.assertEqual(self.fetch_calls, 0)
        self.assertIn('Weather unavailable', self.page); self.assertIn('PIRATE_WEATHER_API_KEY', self.page)

    def test_errors_no_fallback_never_leak(self):
        for exc in (http_error(401), http_error(500), URLError('down ' + KEY)):
            with self.subTest(exc=type(exc).__name__):
                self.assertEqual(self.run_cli(self.base('--fallback', 'none'), key=KEY, opener=opener_for(exc)), 1)
                self.assertIn('Weather unavailable', self.page)

    def test_unauthorized_falls_back(self):
        self.assertEqual(self.run_cli(self.base(), key=KEY, opener=opener_for(http_error(401))), 0)
        self.assertIn('"reason": "unauthorized"', self.payload())

    def test_quota_cooldown_cycle(self):
        cool = self.dir / 'state' / 'pirate-cooldown.json'
        t = time.time()
        self.assertEqual(self.run_cli(self.base('--cooldown-file', cool), key=KEY, opener=opener_for(http_error(429, {'Ratelimit-Reset': '7200'}))), 0)
        state = json.loads(cool.read_text(encoding='utf-8'))
        self.assertAlmostEqual(state['until'], t + 7200, delta=5)
        self.assertNotIn(KEY, cool.read_text(encoding='utf-8'))
        self.assertIn('"reason": "quota"', self.payload())
        # Second run: cooldown active -> zero Pirate requests, labeled fallback.
        self.assertEqual(self.run_cli(self.base('--cooldown-file', cool), key=KEY), 0)
        self.assertIn('"reason": "cooldown"', self.payload())
        self.assertEqual(json.loads(self.rawtext)['fallback']['retry_after'], state['until'])
        # Expired cooldown allows a request.
        cool.write_text(json.dumps({'until': t - 10}), encoding='utf-8')
        op = opener_for(response(pirate_fixture()))
        self.assertEqual(self.run_cli(self.base('--cooldown-file', cool), key=KEY, opener=op), 0)
        self.assertEqual(op.open.call_count, 1)
        self.assertIn('"id": "pirate"', self.page)

    def test_429_without_cooldown_file_writes_nothing(self):
        self.assertEqual(self.run_cli(self.base(), key=KEY, opener=opener_for(http_error(429))), 0)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['card.html', 'raw.json'])

    def test_corrupt_cooldown_file_ignored(self):
        cool = self.dir / 'c.json'; cool.write_text('nope', encoding='utf-8')
        op = opener_for(response(pirate_fixture()))
        self.assertEqual(self.run_cli(self.base('--cooldown-file', cool), key=KEY, opener=op), 0)
        self.assertEqual(op.open.call_count, 1)

    def test_city_only_fallback_reuses_geocode(self):
        geo = {'results': [{'name': 'Synthetic', 'latitude': 12.5, 'longitude': 20.25}]}
        meteo = dict(open_meteo_fixture()['forecast'])
        calls = []
        def fake_json(url):
            calls.append(urlsplit(url).hostname)
            return geo if 'geocoding' in url else copy.deepcopy(meteo)
        env = {k: v for k, v in os.environ.items() if k != ENV}; env[ENV] = KEY
        argv = ['--provider', 'pirate', '--city', 'Synthetic', '-o', str(self.out), '--raw-output', str(self.raw)]
        with patch.dict(os.environ, env, clear=True), patch.object(w, 'fetch_json', side_effect=fake_json), \
                patch.object(w, 'build_opener', return_value=opener_for(http_error(500))), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(w.main(argv), 0)
        self.assertEqual(calls, ['geocoding-api.open-meteo.com', 'api.open-meteo.com'])
        raw = json.loads(self.raw.read_text(encoding='utf-8'))
        self.assertEqual((raw['fallback']['reason'], raw['resolved_location']['name']), ('http_error', 'Synthetic'))
        self.assertNotIn(KEY, self.raw.read_text(encoding='utf-8'))

    def test_fallback_also_fails(self):
        self.assertEqual(self.run_cli(self.base(), key=KEY, opener=opener_for(http_error(500)), meteo=URLError('down')), 1)
        self.assertIn('Weather unavailable', self.page)

    def test_auto_provider(self):
        self.assertEqual(self.run_cli(['--provider', 'auto', *self.base()[2:]]), 0)
        self.assertEqual(self.fetch_calls, 1); self.assertIn('"fallback": null', self.page)
        op = opener_for(response(pirate_fixture()))
        self.assertEqual(self.run_cli(['--provider', 'auto', *self.base()[2:]], key=KEY, opener=op), 0)
        self.assertEqual(op.open.call_count, 1); self.assertIn('"id": "pirate"', self.page)

    def test_ai_models_flag(self):
        op = opener_for(response(pirate_fixture(ai=True)))
        self.assertEqual(self.run_cli(self.base('--ai-models'), key=KEY, opener=op), 0)
        self.assertIn('include=aimodels', op.open.call_args.args[0].full_url)
        self.assertIn('"requested": true', self.page)
        self.assertEqual(self.run_cli(['--city', 'X', '--ai-models', '-o', self.out]), 2)

    def test_key_on_argv_refused(self):
        o = str(self.out)
        cases = [['--api-key', KEY, '--city', 'X', '-o', o], ['--apikey=' + KEY, '-o', o], ['--city', 'X', '-o', o, '--bogus', KEY],
                 ['--latitude=' + KEY, '-o', o], ['--unit=' + KEY, '-o', o], ['--provider=' + KEY, '-o', o], ['--days=' + KEY, '-o', o],
                 ['--latitude', KEY, '-o', o], ['--theme', KEY, '-o', o], ['--latitude=1', '--longitude=' + KEY, '-o', o],
                 ['--ai-models=' + KEY, '-o', o], ['--fallback=x' + KEY, '-o', o], ['--theme=' + KEY + 'y', '-o', o],
                 ['-o', o, '--unit=C', '-x' + KEY], ['--city', 'X', '-o' + o, '--days', 'z' + KEY], ['--output=' + o, '--fallback', KEY]]
        for key in (None, KEY):
            for argv in cases:
                with self.subTest(argv=argv[0][:12], key=bool(key)):
                    self.assertEqual(self.run_cli(argv, key=key), 2)  # run_cli asserts KEY absent from all output
                    self.assertFalse(self.out.exists())
        # Key set: any argv containing it is refused before parsing, even if otherwise valid.
        for argv in (self.base()[:3] + [KEY] + self.base()[4:], ['--city=' + KEY, '-o', o], ['--input', KEY, '-o', o]):
            self.assertEqual(self.run_cli(argv, key=KEY), 2)
            self.assertIn('PIRATE_WEATHER_API_KEY', self.stderr)

    def test_offline_pirate_input(self):
        for raw in (pirate_envelope(), pirate_fixture(), pirate_envelope(si=True)):
            src = self.dir / 'in.json'; src.write_text(json.dumps(raw), encoding='utf-8')
            self.assertEqual(self.run_cli(['--input', src, '-o', self.out, '--unit', 'C'], key=KEY), 0)
            self.assertEqual(self.fetch_calls, 0)
            self.assertIn('"id": "pirate"', self.page)

    def test_offline_fallback_envelope_keeps_label(self):
        self.run_cli(self.base())
        src = self.dir / 'in.json'; src.write_text(self.rawtext, encoding='utf-8')
        self.assertEqual(self.run_cli(['--input', src, '-o', self.out]), 0)
        self.assertIn('"reason": "missing_key"', self.payload())


if __name__ == '__main__': unittest.main()
