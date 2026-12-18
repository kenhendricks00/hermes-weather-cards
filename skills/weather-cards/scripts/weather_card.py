#!/usr/bin/env python3
"""Fetch once from Open-Meteo (or opt-in Pirate Weather), validate, and render a self-contained forecast card."""
import argparse
from datetime import datetime, timezone
import html
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

HOSTS = {'api.open-meteo.com', 'geocoding-api.open-meteo.com'}
CURRENT = ('temperature_2m', 'apparent_temperature', 'relative_humidity_2m', 'is_day', 'weather_code', 'wind_speed_10m')
DAILY = ('weather_code', 'temperature_2m_max', 'temperature_2m_min', 'precipitation_probability_max', 'sunrise', 'sunset')
HOURLY = ('temperature_2m', 'weather_code', 'is_day', 'precipitation_probability')
CODES = {0: 'Clear', 1: 'Mostly clear', 2: 'Partly cloudy', 3: 'Overcast', 45: 'Fog', 48: 'Rime fog', 51: 'Light drizzle', 53: 'Drizzle', 55: 'Heavy drizzle', 56: 'Freezing drizzle', 57: 'Freezing drizzle', 61: 'Light rain', 63: 'Rain', 65: 'Heavy rain', 66: 'Freezing rain', 67: 'Freezing rain', 71: 'Light snow', 73: 'Snow', 75: 'Heavy snow', 77: 'Snow grains', 80: 'Rain showers', 81: 'Rain showers', 82: 'Heavy showers', 85: 'Snow showers', 86: 'Snow showers', 95: 'Thunderstorm', 96: 'Thunderstorm with hail', 99: 'Thunderstorm with hail'}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def condition(code):
    return CODES.get(code, 'Unknown conditions')


def temperature(value, unit='C'):
    return None if value is None else value * 9 / 5 + 32 if unit == 'F' else value


def wind(value, unit='C'):
    return None if value is None else value / 1.609344 if unit == 'F' else value


def range_bar(low, high, scale_low, scale_high):
    if any(v is None for v in (low, high, scale_low, scale_high)):
        return None
    if low > high or scale_low > low or scale_high < high:
        raise ValueError('Invalid temperature range')
    span = scale_high - scale_low
    return (0, 100) if span == 0 else ((low - scale_low) / span * 100, (high - low) / span * 100)


def validate_url(url):
    p = urlsplit(url)
    if p.scheme != 'https' or p.hostname not in HOSTS or p.username or p.password or p.port not in (None, 443) or p.fragment:
        raise ValueError('Only HTTPS Open-Meteo API URLs are allowed')
    if (p.hostname, p.path) not in {('api.open-meteo.com', '/v1/forecast'), ('geocoding-api.open-meteo.com', '/v1/search')}:
        raise ValueError('Unsupported API path')
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('API redirect refused')


def fetch_json(url):
    validate_url(url)
    req = Request(url, headers={'User-Agent': 'hermes-weather-cards/1.0 (personal forecast card)', 'Accept': 'application/json'})
    with build_opener(NoRedirect).open(req, timeout=30) as response:
        data = response.read(4_000_001)
    if len(data) > 4_000_000:
        raise ValueError('API response too large')
    result = json.loads(data)
    if not isinstance(result, dict) or result.get('error'):
        raise ValueError('Open-Meteo error: ' + str(result.get('reason', 'invalid response')) if isinstance(result, dict) else 'Invalid API response')
    return result


def locate(city, latitude, longitude):
    if (latitude is None) != (longitude is None):
        raise ValueError('Provide both latitude and longitude')
    if latitude is not None:
        return None, latitude, longitude
    geo = fetch_json('https://geocoding-api.open-meteo.com/v1/search?' + urlencode({'name': city, 'count': 5, 'language': 'en', 'format': 'json'}))
    places = geo.get('results', [])
    if not places:
        raise ValueError('Location not found. Supply explicit coordinates.')
    return places[0], places[0]['latitude'], places[0]['longitude']


def fetch(city, latitude=None, longitude=None, days=10):
    if not 1 <= days <= 14:
        raise ValueError('Forecast days must be 1 through 14')
    location, latitude, longitude = locate(city, latitude, longitude)
    if not number(latitude) or not number(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError('Invalid coordinates')
    query = {'latitude': latitude, 'longitude': longitude, 'current': ','.join(CURRENT), 'daily': ','.join(DAILY), 'hourly': ','.join(HOURLY), 'timezone': 'auto', 'timeformat': 'unixtime', 'forecast_days': days, 'temperature_unit': 'celsius', 'wind_speed_unit': 'kmh'}
    data = fetch_json('https://api.open-meteo.com/v1/forecast?' + urlencode(query))
    return {'city': city, 'resolved_location': location, 'retrieved_at': datetime.now(timezone.utc).isoformat(), 'forecast': data}


def normalize(raw, city=None):
    if not isinstance(raw, dict):
        raise ValueError('Expected JSON object')
    data = raw.get('forecast', raw.get('results', raw))
    if not isinstance(data, dict) or data.get('error') or raw.get('error'):
        raise ValueError('Provider returned an error')
    if raw.get('provider') == 'pirate' or 'currently' in data or 'flags' in data:
        return normalize_pirate(raw, data, city)
    tz = data.get('timezone')
    if not isinstance(tz, str) or not tz or len(tz) > 100:
        raise ValueError('Missing location timezone')
    current = data.get('current') or {}
    if not isinstance(current, dict) or not number(current.get('time')):
        raise ValueError('Source current.time must be Unix seconds. Request timeformat=unixtime; ISO wall times are ambiguous at DST.')
    if not 0 <= current['time'] <= 253402214400:
        raise ValueError('Source timestamp out of range')
    for section, fields in (('current', CURRENT), ('hourly', HOURLY), ('daily', DAILY)):
        values = data.get(section) or {}
        units = data.get(section + '_units') or {}
        if not isinstance(values, dict) or not isinstance(units, dict):
            raise ValueError('Invalid section: ' + section)
        for field in fields:
            if field.startswith('temperature') or field == 'apparent_temperature':
                expected = '°C'
            elif field == 'wind_speed_10m':
                expected = 'km/h'
            elif 'probability' in field or field == 'relative_humidity_2m':
                expected = '%'
            else:
                continue
            if field in values and units.get(field) != expected:
                raise ValueError('Expected canonical units for ' + field)
    def validate_value(field, value):
        if value is None:
            return
        if not number(value):
            raise ValueError('Non-numeric value: ' + field)
        if field == 'is_day' and value not in (0, 1):
            raise ValueError('is_day must be 0 or 1')
        if field == 'weather_code' and value != int(value):
            raise ValueError('Weather code must be an integer')
        if field == 'wind_speed_10m' and value < 0:
            raise ValueError('Wind speed cannot be negative')
    clean = {}
    for field in CURRENT:
        v = current.get(field)
        validate_value(field, v)
        clean[field] = v
    def rows(section, fields):
        group = data.get(section) or {}
        times = group.get('time', [])
        if not isinstance(times, list) or any(not number(t) for t in times):
            raise ValueError('Expected Unix timestamp array: ' + section)
        if any(b <= a for a, b in zip(times, times[1:])):
            raise ValueError('Timestamps must be strictly chronological')
        for field in fields:
            if field in group and (not isinstance(group[field], list) or len(group[field]) != len(times)):
                raise ValueError('Mismatched array length: ' + section + '.' + field)
        result = []
        for i, t in enumerate(times):
            row = {'time': t}
            for f in fields:
                v = group[f][i] if f in group else None
                validate_value(f, v)
                if 'probability' in f and v is not None and not 0 <= v <= 100:
                    raise ValueError('Precipitation outside 0 to 100')
                row[f] = v
            if section == 'daily' and row['temperature_2m_min'] is not None and row['temperature_2m_max'] is not None and row['temperature_2m_min'] > row['temperature_2m_max']:
                raise ValueError('Low exceeds high')
            result.append(row)
        return result
    daily, hourly = rows('daily', DAILY), rows('hourly', HOURLY)
    if clean['relative_humidity_2m'] is not None and not 0 <= clean['relative_humidity_2m'] <= 100:
        raise ValueError('Humidity outside 0 to 100')
    return {'city': city_name(raw, city), 'timezone': tz, 'source_time': current['time'], 'retrieved_at': raw.get('retrieved_at'), 'current': clean, 'daily': daily[:14], 'hourly': hourly,
            'provider': PROVIDERS['open-meteo'], 'fallback': fallback_label(raw.get('fallback')), 'minutely': None, 'alerts': None, 'models': None, 'ai': None}


def city_name(raw, city):
    name = city if city is not None else raw.get('city', 'Forecast')
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError('City must be 1 to 200 characters')
    return name


PROVIDERS = {'open-meteo': {'id': 'open-meteo', 'name': 'Open-Meteo', 'url': 'https://open-meteo.com/'},
             'pirate': {'id': 'pirate', 'name': 'Pirate Weather', 'url': 'https://pirateweather.net/'}}
FALLBACK_REASONS = ('missing_key', 'cooldown', 'quota', 'unauthorized', 'http_error', 'network', 'invalid_response')


def fallback_label(fb):
    if fb is None:
        return None
    if not isinstance(fb, dict):
        raise ValueError('Invalid fallback label')
    reason = fb.get('reason') if fb.get('reason') in FALLBACK_REASONS else 'invalid_response'
    detail = fb.get('detail') if isinstance(fb.get('detail'), str) else ''
    return {'requested': 'pirate', 'used': 'open-meteo', 'reason': reason, 'detail': detail[:200], 'retry_after': fb.get('retry_after') if number(fb.get('retry_after')) else None}


# --- Pirate Weather (opt-in) ---------------------------------------------------------------
PIRATE_HOST = 'api.pirateweather.net'
PIRATE_ENV = 'PIRATE_WEATHER_API_KEY'
PIRATE_QUERY = {'units': {'ca'}, 'version': {'2'}, 'extend': {'hourly'}, 'include': {'aimodels'}}
PIRATE_PATH = re.compile(r'/forecast/header/-?\d{1,3}(\.\d{1,4})?,-?\d{1,3}(\.\d{1,4})?')
ICON_CODES = {'clear': 0, 'mostly-clear': 1, 'partly-cloudy': 2, 'mostly-cloudy': 2, 'cloudy': 3, 'fog': 45, 'haze': 45, 'smoke': 45, 'drizzle': 53, 'light-rain': 61, 'rain': 63, 'heavy-rain': 65,
              'sleet': 66, 'freezing-rain': 66, 'flurries': 71, 'light-snow': 71, 'snow': 73, 'heavy-snow': 75, 'thunderstorm': 95, 'hail': 96}
PTYPE_CODES = {'rain': 63, 'snow': 73, 'sleet': 66, 'ice': 66, 'hail': 96}
ICON_LABELS = {'clear': 'Clear', 'mostly-clear': 'Mostly clear', 'partly-cloudy': 'Partly cloudy', 'mostly-cloudy': 'Mostly cloudy', 'cloudy': 'Cloudy', 'fog': 'Fog', 'haze': 'Haze', 'smoke': 'Smoke',
               'drizzle': 'Drizzle', 'light-rain': 'Light rain', 'rain': 'Rain', 'heavy-rain': 'Heavy rain', 'sleet': 'Sleet', 'freezing-rain': 'Freezing rain', 'flurries': 'Flurries',
               'light-snow': 'Light snow', 'snow': 'Snow', 'heavy-snow': 'Heavy snow', 'thunderstorm': 'Thunderstorm', 'hail': 'Hail', 'wind': 'Windy', 'breezy': 'Breezy'}
MODEL_LABELS = {'hrrr_subh': 'HRRR sub-hourly', 'hrrr_0-18': 'HRRR 0-18 h', 'hrrr_18-48': 'HRRR 18-48 h', 'rtma_ru': 'RTMA rapid update', 'nbm': 'NBM', 'nbm_fire': 'NBM fire', 'gfs': 'GFS', 'gefs': 'GEFS',
                'ecmwf_ifs': 'ECMWF IFS', 'ecmwf_aifs': 'ECMWF AIFS', 'aigfs': 'AIGFS', 'aigefs': 'AIGEFS', 'dwd_mosmix': 'DWD MOSMIX', 'hrdps': 'HRDPS', 'gdps': 'GDPS', 'rdps': 'RDPS', 'reps': 'REPS',
                'geps': 'GEPS', 'cmc': 'CMC', 'raqdps': 'RAQDPS', 'silam': 'SILAM', 'era5': 'ERA5'}


AI_SOURCE = re.compile(r'(^|[_-])ai', re.I)
# Per Pirate's OpenAPI spec, include=aimodels prefers supported AI values and excludes the Canadian models.
AI_NOTE = "Experimental: this forecast prefers Pirate Weather's AI model values (AIGFS, AIGEFS, ECMWF AIFS where supported) and excludes Canadian models."


class PirateError(Exception):
    """Sanitized Pirate failure: fixed wording only, never the URL, key or upstream body."""
    def __init__(self, reason, detail, retry_after=None):
        super().__init__(detail)
        self.reason, self.detail, self.retry_after = reason, detail[:200], retry_after


def pirate_url(latitude, longitude, ai=False):
    if not number(latitude) or not number(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError('Invalid coordinates')
    coord = lambda v: ('%.4f' % (round(v, 4) + 0.0)).rstrip('0').rstrip('.')  # +0.0 turns -0.0 into 0.0
    query = [('units', 'ca'), ('version', 2), ('extend', 'hourly')] + ([('include', 'aimodels')] if ai else [])
    # The key travels only in the `apikey` header; `header` is the documented dummy path segment.
    return validate_pirate_url('https://%s/forecast/header/%s,%s?%s' % (PIRATE_HOST, coord(latitude), coord(longitude), urlencode(query)))


def validate_pirate_url(url):
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc != PIRATE_HOST or p.fragment or not PIRATE_PATH.fullmatch(p.path):
        raise ValueError('Only the fixed HTTPS Pirate Weather forecast URL is allowed')
    try:
        pairs = parse_qsl(p.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise ValueError('Unsupported Pirate Weather query') from None
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)) or not {'units', 'version', 'extend'} <= set(keys) or any(v not in PIRATE_QUERY.get(k, ()) for k, v in pairs):
        raise ValueError('Unsupported Pirate Weather query')
    return url


def pirate_quota(headers):
    def num(name):
        v = headers.get(name) if headers is not None else None
        return int(v) if isinstance(v, str) and v.strip().isdigit() else None
    q = {'limit': num('Ratelimit-Limit'), 'remaining': num('Ratelimit-Remaining'), 'reset_seconds': num('Ratelimit-Reset')}
    return q if any(v is not None for v in q.values()) else None


def fetch_pirate(city, latitude, longitude, key, ai=False):
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9._~+/=-]{8,200}', key):
        raise PirateError('missing_key', PIRATE_ENV + ' is not set or is not a plausible key')
    location, latitude, longitude = locate(city, latitude, longitude)
    url = pirate_url(latitude, longitude, ai)
    req = Request(url, headers={'User-Agent': 'hermes-weather-cards/1.0 (personal forecast card)', 'Accept': 'application/json', 'apikey': key})
    failure = None
    try:
        with build_opener(NoRedirect).open(req, timeout=30) as response:
            body, headers = response.read(4_000_001), response.headers
    except HTTPError as e:  # str(e) and e.url carry the request URL; read only the code and headers
        failure = pirate_http_failure(e.code, e.headers)
        try:
            e.close()  # release the socket now; a GC-time ResourceWarning would print the error's repr
        except Exception:
            pass
    except ValueError as e:
        failure = PirateError('network', 'Pirate Weather redirect refused.' if 'redirect' in str(e) else 'Pirate Weather request failed.')
    except Exception as e:  # URLError, timeouts, resets, IncompleteRead: report the type only
        failure = PirateError('network', 'Could not reach Pirate Weather (%s).' % type(e).__name__)
    if failure:
        raise failure
    env = {'provider': 'pirate', 'city': city, 'resolved_location': location, 'retrieved_at': datetime.now(timezone.utc).isoformat(),
           'request': {'units': 'ca', 'version': 2, 'extend': 'hourly', 'include': ['aimodels'] if ai else [], 'exclude': []}}
    quota = pirate_quota(headers)
    if quota:
        env['quota'] = quota
    problem = None
    try:
        if len(body) > 4_000_000:
            raise ValueError('response too large')
        env['forecast'] = json.loads(body)
        normalize(env, city or 'Forecast')
    except json.JSONDecodeError:
        problem = 'not JSON'
    except ValueError as e:  # our own fixed validation messages
        problem = str(e)
    except (TypeError, KeyError, AttributeError) as e:  # malformed shapes; never echo upstream content
        problem = 'unexpected ' + type(e).__name__
    if problem is not None:
        raise PirateError('invalid_response', ('Pirate Weather returned an invalid forecast: ' + problem)[:200])
    return env


def pirate_http_failure(code, headers):
    code = code if isinstance(code, int) else 0
    if code == 429:
        reset = (pirate_quota(headers) or {}).get('reset_seconds')
        wait = min(reset if reset is not None else 3600, 31 * 86400)
        return PirateError('quota', 'Pirate Weather monthly quota reached (HTTP 429).', int(time.time()) + wait)
    if code in (401, 403):
        return PirateError('unauthorized', 'Pirate Weather rejected the API key (HTTP %d). Check %s and the subscription.' % (code, PIRATE_ENV))
    text = {400: 'rejected the coordinates', 404: 'route not found'}.get(code, 'server error; retry later' if code >= 500 else 'request failed')
    return PirateError('http_error', 'Pirate Weather %s (HTTP %d).' % (text, code))


def pirate_time(value):
    """Strict flags.sourceTimes parser: 'YYYY-MM-DD HHZ' or 'YYYY-MM-DD HH:MMZ' (UTC) -> Unix, else None."""
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2}) (\d{2})(?::(\d{2}))?Z', value) if isinstance(value, str) else None
    try:
        return int(datetime(*(int(g or 0) for g in m.groups()), tzinfo=timezone.utc).timestamp()) if m else None
    except ValueError:
        return None


def normalize_pirate(raw, data, city):
    flags = data.get('flags') or {}
    if not isinstance(flags, dict):
        raise ValueError('Invalid Pirate flags')
    units = flags.get('units')
    if units not in ('ca', 'si'):
        raise ValueError('Pirate Weather units must be ca or si; us/uk are not supported')
    tz = data.get('timezone')
    if not isinstance(tz, str) or not tz or len(tz) > 100:
        raise ValueError('Missing location timezone')

    def val(row, key, low=None, high=None, scale=1):
        v = row.get(key)
        if v is None or v == -999:
            return None
        if not number(v):
            raise ValueError('Non-numeric value: ' + key)
        if (low is not None and v < low) or (high is not None and v > high):
            raise ValueError('Value out of range: ' + key)
        return v * scale

    def extra(row, key, low=0, high=None):
        # Optional extras (smoke, fire index, storm, accumulations): out of range -> null, not a failed forecast.
        try:
            return val(row, key, low, high)
        except ValueError:
            if number(row.get(key)):
                return None
            raise

    def stamp(row, key):
        v = val(row, key)
        if v is not None and not 0 <= v <= 253402214400:
            raise ValueError('Source timestamp out of range')
        return v

    def pct(row, key):
        v = val(row, key, 0, 1)
        return None if v is None else round(v * 100)

    def text(v, limit=200):
        return v.strip()[:limit] if isinstance(v, str) and v.strip() else None

    def ptype(row):
        v = row.get('precipType')
        return v if isinstance(v, str) and v != 'none' and re.fullmatch(r'[a-z-]{1,20}', v) else None

    def block(name):
        b = data.get(name)
        if b is None:
            return None, []
        rows = b.get('data') if isinstance(b, dict) else None
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError('Invalid Pirate block: ' + name)
        times = [stamp(r, 'time') for r in rows]
        if any(t is None for t in times) or any(b2 <= a for a, b2 in zip(times, times[1:])):
            raise ValueError('Timestamps must be strictly chronological')
        return b, rows

    wind_scale = 3.6 if units == 'si' else 1
    current = data.get('currently')
    if not isinstance(current, dict) or not number(current.get('time')):
        raise ValueError('Pirate currently.time must be Unix seconds')
    now = stamp(current, 'time')
    _, daily_rows = block('daily')
    suns = [(r['time'], (daily_rows[i + 1]['time'] if i + 1 < len(daily_rows) else r['time'] + 86400), stamp(r, 'sunriseTime'), stamp(r, 'sunsetTime')) for i, r in enumerate(daily_rows)]

    def base(icon):
        return re.sub(r'-(day|night)$', '', icon) if isinstance(icon, str) else None

    def is_day(t, icon):
        for start, end, rise, sset in suns:
            if start <= t < end and rise is not None and sset is not None:
                return 1 if rise <= t < sset else 0
        return 1 if isinstance(icon, str) and icon.endswith('-day') else 0 if isinstance(icon, str) and icon.endswith('-night') else None

    def code(row):
        icon, kind, cloud = base(row.get('icon')), ptype(row), val(row, 'cloudCover', 0, 1)
        if icon in ICON_CODES:
            return ICON_CODES[icon]
        if kind in PTYPE_CODES:
            return PTYPE_CODES[kind]
        return None if cloud is None else 0 if cloud < 0.125 else 1 if cloud < 0.375 else 2 if cloud < 0.75 else 3

    def common(row):
        return {'temperature_2m': val(row, 'temperature'), 'weather_code': code(row), 'is_day': is_day(row['time'], row.get('icon')), 'condition': text(row.get('summary')),
                'precip_intensity_mm_h': extra(row, 'precipIntensity'), 'precip_type': ptype(row), 'smoke_ugm3': extra(row, 'smoke'), 'fire_index': extra(row, 'fireIndex')}

    cur = common(current)
    storm = extra(current, 'nearestStormDistance')
    cur.update(apparent_temperature=val(current, 'apparentTemperature'), relative_humidity_2m=pct(current, 'humidity'), wind_speed_10m=val(current, 'windSpeed', 0, scale=wind_scale),
               storm=None if storm is None else {'distance_km': storm, 'bearing_deg': extra(current, 'nearestStormBearing', 0, 360)})
    pct(current, 'precipProbability')
    _, hourly_rows = block('hourly')
    hourly = []
    for r in hourly_rows:
        if r['time'] + 3600 <= now:
            continue  # keep the hour containing currently.time and everything after it
        row = dict(common(r), time=r['time'], precipitation_probability=pct(r, 'precipProbability'), snow_cm=extra(r, 'snowAccumulation'), ice_cm=extra(r, 'iceAccumulation'),
                   storm_distance_km=extra(r, 'nearestStormDistance'), storm_bearing_deg=extra(r, 'nearestStormBearing', 0, 360))
        hourly.append(row)
    daily = []
    for r in daily_rows[:8]:
        low, high = val(r, 'temperatureMin'), val(r, 'temperatureMax')
        if low is not None and high is not None and low > high:
            raise ValueError('Low exceeds high')
        daily.append({'time': r['time'], 'weather_code': code(r), 'temperature_2m_max': high, 'temperature_2m_min': low, 'precipitation_probability_max': pct(r, 'precipProbability'),
                      'sunrise': stamp(r, 'sunriseTime'), 'sunset': stamp(r, 'sunsetTime'), 'condition': ICON_LABELS.get(base(r.get('icon'))), 'summary': text(r.get('summary'), 500),
                      'precip_type': ptype(r), 'snow_cm': extra(r, 'snowAccumulation'), 'ice_cm': extra(r, 'iceAccumulation'), 'liquid_cm': extra(r, 'liquidAccumulation'),
                      'smoke_max_ugm3': extra(r, 'smokeMax'), 'fire_index_max': extra(r, 'fireIndexMax')})
    m_block, m_rows = block('minutely')
    minutely = {'summary': text(m_block.get('summary')), 'data': [{'time': r['time'], 'intensity_mm_h': extra(r, 'precipIntensity'), 'probability': pct(r, 'precipProbability'),
                'type': ptype(r), 'error_mm_h': extra(r, 'precipIntensityError')} for r in m_rows]} if m_rows else None
    alerts = data.get('alerts')
    if alerts is not None:
        if not isinstance(alerts, list) or any(not isinstance(a, dict) for a in alerts):
            raise ValueError('Invalid Pirate alerts')
        def https(u):
            p = urlsplit(u) if isinstance(u, str) and len(u) <= 2000 else None
            return u if p and p.scheme == 'https' and p.hostname and not p.username and not p.password else None
        def regions(v):
            v = [v] if isinstance(v, str) else v if isinstance(v, list) else []
            return [x.strip()[:200] for x in v if isinstance(x, str) and x.strip()][:50]
        # Rank before capping so a long list of statements cannot hide a warning.
        # Expiry is relative to this snapshot, not the wall clock on offline replay.
        as_of = now
        fetched = raw.get('retrieved_at')
        if isinstance(fetched, str):
            try:
                ts = datetime.fromisoformat(fetched.replace('Z', '+00:00'))
                if ts.tzinfo:
                    as_of = max(now, ts.timestamp())
            except (ValueError, OSError, OverflowError):
                pass
        ranks = {'extreme': 0, 'severe': 1, 'moderate': 2, 'minor': 3}

        def warning(a):
            title = text(a.get('title')) or ''
            return bool(re.search(r'\b(?:warning|emergency)\b', title, re.I))

        def priority(a):
            severity = (text(a.get('severity'), 40) or '').casefold()
            return not warning(a), ranks.get(severity, 4)

        current_alerts = (a for a in alerts if (end := stamp(a, 'expires')) is None or end > as_of)
        alerts = [{'title': text(a.get('title')), 'warning': warning(a), 'severity': text(a.get('severity'), 40), 'regions': regions(a.get('regions')),
                   'time': stamp(a, 'time'), 'expires': stamp(a, 'expires'), 'description': text(a.get('description'), 5000), 'uri': https(a.get('uri'))}
                  for a in sorted(current_alerts, key=priority)[:20]]
    times = flags.get('sourceTimes')
    sources = [{'id': k, 'label': MODEL_LABELS.get(k, k.upper()), 'run_time': pirate_time(v), 'ai': bool(AI_SOURCE.search(k))}
               for k, v in (times.items() if isinstance(times, dict) else []) if isinstance(k, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,40}', k)][:40]
    models = {'version': text(flags.get('version'), 40), 'sources': sources} if sources or text(flags.get('version')) else None
    request = raw.get('request') if raw is not data and isinstance(raw.get('request'), dict) else {}
    ai = None
    if isinstance(request.get('include'), list) and 'aimodels' in request['include']:
        found = [{k: s[k] for k in ('id', 'label', 'run_time')} for s in sources if s['ai']]
        ai = {'requested': True, 'affects_forecast': True, 'models': found, 'note': AI_NOTE + ('' if found else ' No AI model sources were reported.')}
    return {'city': city_name(raw, city), 'timezone': tz, 'source_time': now, 'retrieved_at': raw.get('retrieved_at'), 'current': cur, 'daily': daily, 'hourly': hourly,
            'provider': PROVIDERS['pirate'], 'fallback': None, 'minutely': minutely, 'alerts': alerts, 'models': models, 'ai': ai}


def hour_events(data, limit=24):
    start = data['source_time']
    future = [dict(r, kind='hour') for r in data['hourly'] if r['time'] > start][:limit]
    now = dict(data['current'], time=start, kind='now', precipitation_probability=None)
    # Probability is hourly, not an instantaneous observation. Use only the matching hour.
    matching = [r for r in data['hourly'] if r['time'] <= start < r['time'] + 3600]
    if matching:
        now['precipitation_probability'] = matching[-1]['precipitation_probability']
    end = future[-1]['time'] if future else start
    events = [now] + future
    for row in data['daily']:
        for kind in ('sunrise', 'sunset'):
            t = row[kind]
            if t is not None and start < t <= end:
                events.append({'time': t, 'kind': kind})
    return sorted(events, key=lambda r: (r['time'], r['kind']))


def render(data, unit='F', theme='auto'):
    if unit not in ('F', 'C') or theme not in ('auto', 'light', 'dark'):
        raise ValueError('Unsupported unit or theme')
    model = dict(data, events=hour_events(data), initial_unit=unit)
    payload = json.dumps(model, ensure_ascii=True, allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    template = Path(__file__).with_name('card.html').read_text(encoding='utf-8')
    return template.replace('__TITLE__', html.escape(data['city'], quote=True)).replace('__THEME__', theme).replace('__DATA__', payload)


def error_html(error):
    return '<!doctype html><meta charset="utf-8"><title>Weather unavailable</title><body style="font:16px system-ui;padding:24px"><h2>Weather unavailable</h2><p role="alert">' + html.escape(str(error)) + '</p><p>No previous forecast was substituted. Retry explicitly when ready.</p></body>'


def read_cooldown(path):
    """Return the active cooldown end (Unix) from an explicit --cooldown-file, or None. Corrupt/expired -> None."""
    try:
        until = json.loads(Path(path).read_text(encoding='utf-8')).get('until')
    except (OSError, ValueError, AttributeError):
        return None
    now = time.time()
    return until if number(until) and now < until <= now + 32 * 86400 else None


def write_cooldown(path, until):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'provider': 'pirate', 'reason': 'quota', 'until': int(until)}), encoding='utf-8')


def acquire(a, warn):
    key = os.environ.get(PIRATE_ENV)
    provider = a.provider
    if provider == 'auto':
        provider = 'pirate' if key else 'open-meteo'
        warn('Provider auto: using %s (%s %s).' % ('Pirate Weather' if key else 'Open-Meteo', PIRATE_ENV, 'set' if key else 'not set'))
    if provider == 'open-meteo':
        if a.ai_models:
            warn('--ai-models ignored: Open-Meteo has no AI model option.')
        return fetch(a.city, a.latitude, a.longitude, a.days)
    # Resolve once so a fallback reuses the same coordinates (no second geocoding request).
    location, latitude, longitude = locate(a.city, a.latitude, a.longitude)
    try:
        until = read_cooldown(a.cooldown_file) if a.cooldown_file else None
        if until:
            raise PirateError('cooldown', 'Pirate Weather quota cooldown is active; no request was made.', int(until))
        raw = fetch_pirate(a.city, latitude, longitude, key, a.ai_models)
        raw['resolved_location'] = location
    except PirateError as e:
        if e.reason == 'quota' and a.cooldown_file:
            try:
                write_cooldown(a.cooldown_file, e.retry_after)
            except OSError as err:
                warn('Could not write cooldown file (%s).' % type(err).__name__)
        warn('Pirate Weather unavailable (%s): %s' % (e.reason, e.detail))
        if a.fallback == 'none':
            raise ValueError(e.detail) from None
        warn('Falling back to Open-Meteo; the card is labeled as a fallback.')
        raw = fetch(a.city, latitude, longitude, a.days)
        raw['resolved_location'] = location
        raw['fallback'] = {'requested': 'pirate', 'used': 'open-meteo', 'reason': e.reason, 'detail': e.detail, 'retry_after': e.retry_after}
        return raw
    q = raw.get('quota')
    if q:
        warn('Pirate Weather quota: %s of %s calls remaining; resets in %s s.' % tuple('?' if q[k] is None else q[k] for k in ('remaining', 'limit', 'reset_seconds')))
    return raw


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Never echo raw argument values: a key pasted on the command line must not reach stderr or logs.
        known = {o for act in self._actions for o in act.option_strings} | {str(c) for act in self._actions for c in act.choices or ()}
        parts = set()
        for token in getattr(self, 'argv', []):
            parts.add(token)
            if token.startswith('-') and '=' in token:
                parts.add(token.split('=', 1)[1])  # --opt=VALUE
            elif token.startswith('-') and not token.startswith('--') and len(token) > 2:
                parts.add(token[2:])  # glued short option, -oVALUE
        for part in sorted(parts - known, key=len, reverse=True):
            if len(part) >= 4:
                message = message.replace(part, '<redacted>')
        message = re.sub(r"'([^']*)'", lambda m: m.group(0) if m.group(1) in known else "'<redacted>'", message)
        self.print_usage(sys.stderr)
        self.exit(2, '%s: error: %s\n' % (self.prog, message))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    p = Parser(description=__doc__)
    p.argv = argv
    p.add_argument('--city', help='Display city; geocoding selects first match, inspect resolved_location in raw JSON')
    p.add_argument('--latitude', type=float)
    p.add_argument('--longitude', type=float)
    p.add_argument('--days', type=int, default=10, help='Open-Meteo days (Pirate Weather returns up to 8)')
    p.add_argument('--input', type=Path, help='Offline saved Open-Meteo or Pirate Weather JSON (envelope or bare response)')
    p.add_argument('--raw-output', type=Path)
    p.add_argument('--output', '-o', required=True, type=Path)
    p.add_argument('--unit', choices=('F', 'C'), default='F')
    p.add_argument('--theme', choices=('auto', 'light', 'dark'), default='auto')
    p.add_argument('--provider', choices=('open-meteo', 'pirate', 'auto'), default='open-meteo', help='Opt-in Pirate Weather reads its key only from ' + PIRATE_ENV + '; auto = pirate if set')
    p.add_argument('--fallback', choices=('open-meteo', 'none'), default='open-meteo', help='On Pirate failure, fetch Open-Meteo and label the card, or show the error')
    p.add_argument('--cooldown-file', type=Path, help='Optional state file: after HTTP 429, skip Pirate requests until the quota resets')
    p.add_argument('--ai-models', action='store_true', help='Pirate only, experimental: include=aimodels, which changes the forecast blend (prefers AI model values, excludes Canadian models)')
    key = os.environ.get(PIRATE_ENV)
    if key and len(key) >= 8 and any(key in arg for arg in argv):  # before parsing, so no argparse message can echo it
        p.error('the Pirate Weather key must come only from ' + PIRATE_ENV + ', never the command line')
    a = p.parse_args(argv)
    if a.ai_models and a.provider == 'open-meteo':
        p.error('--ai-models requires --provider pirate or auto')
    warn = lambda msg: print(msg, file=sys.stderr)
    try:
        if not a.input and not a.city:
            raise ValueError('Provide --city or --input')
        raw = json.loads(a.input.read_text(encoding='utf-8')) if a.input else acquire(a, warn)
        if a.raw_output:
            a.raw_output.parent.mkdir(parents=True, exist_ok=True)
            a.raw_output.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding='utf-8')
        page = render(normalize(raw, a.city), a.unit, a.theme)
        status = 0
    except Exception as exc:
        page, status = error_html(exc), 1
        print('Weather error: ' + str(exc), file=sys.stderr)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(page, encoding='utf-8')
    print(str(a.output.resolve()))
    return status


if __name__ == '__main__':
    raise SystemExit(main())
