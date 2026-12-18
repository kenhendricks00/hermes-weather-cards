"""Synthetic Pirate Weather fixtures (version=2 shapes). Not real data; never used by live fetch."""
import copy

TZ = 'America/New_York'  # Nov 3-10 2025 is EST (UTC-5) throughout
DAY0 = 1762146000  # 2025-11-03 00:00 local = 05:00 UTC
HOUR0 = DAY0 + 10 * 3600  # 2025-11-03 15:00 UTC, hour containing `now`
NOW = HOUR0 + 49 * 60  # currently.time, 49 minutes into the first hourly row
SUNRISE, SUNSET = 7 * 3600 + 40 * 60, 17 * 3600  # local offsets from midnight
RAIN_ONSET = 20  # minutely row where rain starts


def _is_day(t):
    off = (t - DAY0) % 86400
    return SUNRISE <= off < SUNSET


def _hour(i):
    t = HOUR0 + i * 3600
    day = _is_day(t)
    row = {'time': t, 'summary': 'Partly Cloudy', 'icon': 'partly-cloudy-day' if day else 'partly-cloudy-night',
           'precipIntensity': 0, 'precipProbability': 0.05, 'precipIntensityError': 0, 'precipAccumulation': 0,
           'precipType': 'none', 'temperature': 8 + (i % 24) / 4, 'apparentTemperature': 6 + (i % 24) / 4,
           'dewPoint': 2, 'humidity': 0.65, 'pressure': 1015, 'windSpeed': 18, 'windGust': 30, 'windBearing': 250,
           'cloudCover': 0.45, 'uvIndex': 1, 'visibility': 16, 'ozone': 290, 'smoke': 2.5, 'fireIndex': 9.5,
           'liquidAccumulation': 0, 'snowAccumulation': 0, 'iceAccumulation': 0,
           'nearestStormDistance': 120 - i % 60, 'nearestStormBearing': 200, 'airQualityIndex': -999, 'liftedIndex': -999}
    if 1 <= i <= 5:
        row.update(summary='Light Rain', icon='rain', precipIntensity=1.2, precipProbability=0.8, precipType='rain', liquidAccumulation=0.12, precipAccumulation=0.12, cloudCover=0.95)
    elif 30 <= i <= 34:
        row.update(summary='Snow', icon='snow', precipIntensity=1.5, precipProbability=0.7, precipType='snow', snowAccumulation=0.9, precipAccumulation=0.9, temperature=-1, apparentTemperature=-5, cloudCover=1)
        if i == 33:
            row.update(summary='Sleet', icon='sleet', precipType='sleet', iceAccumulation=0.1, snowAccumulation=0)
    elif i == 12:
        row.update(summary='Foggy', icon='fog', visibility=0.8, cloudCover=1)
    elif i == 20:
        row.update(summary='Windy', icon='wind', windSpeed=45, windGust=70, cloudCover=0.2)
    elif i == 40:
        row.update(summary='Clear', icon='clear-day' if day else 'clear-night', cloudCover=0.02)
    elif i == 44:
        row.update(summary='Cloudy', icon='cloudy', cloudCover=0.98)
    if i >= 72:
        row.update(smoke=-999)  # smoke horizon shorter than forecast
    if i >= 120:
        row.update(fireIndex=-999, nearestStormDistance=-999, nearestStormBearing=-999)
    return row


def _day(i):
    t = DAY0 + i * 86400
    row = {'time': t, 'summary': 'Partly cloudy throughout the day.', 'icon': 'partly-cloudy-day',
           'sunriseTime': t + SUNRISE, 'sunsetTime': t + SUNSET, 'dawnTime': t + SUNRISE - 1800, 'duskTime': t + SUNSET + 1800,
           'moonPhase': 0.4, 'precipIntensity': 0, 'precipIntensityMax': 0, 'precipProbability': 0.1, 'precipType': 'none',
           'precipAccumulation': 0, 'liquidAccumulation': 0, 'snowAccumulation': 0, 'iceAccumulation': 0,
           'temperatureMin': 2 + i, 'temperatureMinTime': t + 6 * 3600, 'temperatureMax': 9 + i, 'temperatureMaxTime': t + 14 * 3600,
           'temperatureHigh': 9 + i, 'temperatureLow': 2 + i, 'apparentTemperatureMin': i, 'apparentTemperatureMax': 7 + i,
           'humidity': 0.7, 'windSpeed': 15, 'windGust': 28, 'windBearing': 240, 'cloudCover': 0.5, 'uvIndex': 2,
           'visibility': 16, 'smokeMax': 4.5, 'smokeMaxTime': t + 15 * 3600, 'fireIndexMax': 14.5, 'fireIndexMaxTime': t + 15 * 3600,
           'airQualityIndexMax': -999}
    if i == 0:
        row.update(summary='Light rain until afternoon.', icon='rain', precipProbability=0.8, precipType='rain', liquidAccumulation=0.6, precipAccumulation=0.6)
    elif i == 1:
        row.update(summary='Snow and sleet in the evening.', icon='snow', precipProbability=0.75, precipType='snow',
                   snowAccumulation=3.5, iceAccumulation=0.1, liquidAccumulation=0.4, precipAccumulation=3.9, temperatureMin=-3, temperatureMax=2)
    elif i == 3:
        row.update(summary='Clear throughout the day.', icon='clear-day', cloudCover=0.05)
    if i >= 6:
        row.update(smokeMax=-999, smokeMaxTime=-999, fireIndexMax=-999, fireIndexMaxTime=-999)
    return row


def _minute(i):
    rain = i >= RAIN_ONSET
    return {'time': NOW + i * 60, 'precipIntensity': round(0.3 + (i - RAIN_ONSET) * 0.05, 2) if rain else 0,
            'precipProbability': 0.85 if rain else 0.1, 'precipIntensityError': 0.2 if rain else 0,
            'precipType': 'rain' if rain else 'none', 'rainIntensity': 0.5 if rain else 0, 'snowIntensity': 0, 'sleetIntensity': 0}


def pirate_fixture(ai=False):
    """Synthetic Pirate Weather units=ca, version=2, extend=hourly response (168 hourly, 8 daily, 61 minutely)."""
    times = {'hrrr_subh': '2025-11-03 14:30Z', 'rtma_ru': '2025-11-03 14:45Z', 'hrrr_0-18': '2025-11-03 13Z',
             'nbm': '2025-11-03 12Z', 'hrrr_18-48': '2025-11-03 12Z', 'gfs': '2025-11-03 06Z', 'gefs': '2025-11-03 06Z'}
    sources = ['ETOPO1', 'hrrrsubh', 'rtma_ru', 'hrrr_0-18', 'nbm', 'hrrr_18-48', 'gfs', 'gefs']
    if ai:
        times.update({'aigfs': '2025-11-03 00Z', 'ecmwf_aifs': '2025-11-03 00Z'})
        sources += ['aigfs', 'ecmwf_aifs']
    current = {'time': NOW, 'summary': 'Mostly Cloudy', 'icon': 'partly-cloudy-day', 'nearestStormDistance': 42.5,
               'nearestStormBearing': 225, 'precipIntensity': 0, 'precipProbability': 0.1, 'precipIntensityError': -999,
               'precipType': 'none', 'temperature': 10.4, 'apparentTemperature': 8.1, 'dewPoint': 3.2, 'humidity': 0.62,
               'pressure': 1014.6, 'windSpeed': 18, 'windGust': 31, 'windBearing': 250, 'cloudCover': 0.7, 'uvIndex': 1.2,
               'visibility': 16.1, 'ozone': 291, 'smoke': 3.2, 'fireIndex': 11.5, 'feelsLike': 8.1,
               'currentDaySnow': 0, 'currentDayIce': 0, 'currentDayLiquid': 0.2, 'airQualityIndex': -999, 'liftedIndex': -999}
    return {'latitude': 40.0, 'longitude': -75.0, 'timezone': TZ, 'offset': -5.0, 'elevation': 20,
            'currently': current,
            'minutely': {'summary': 'Light rain starting in 20 min.', 'icon': 'rain', 'data': [_minute(i) for i in range(61)]},
            'hourly': {'summary': 'Rain this afternoon, snow tomorrow night.', 'icon': 'rain', 'data': [_hour(i) for i in range(168)]},
            'daily': {'summary': 'Mixed precipitation early in the week.', 'icon': 'snow', 'data': [_day(i) for i in range(8)]},
            'alerts': [{'title': 'Synthetic Wind Advisory', 'regions': ['Synthetic County', 'Example Valley'], 'severity': 'Moderate',
                        'time': NOW - 3600, 'expires': NOW + 6 * 3600, 'description': 'Synthetic test alert. Not a real warning.',
                        'uri': 'https://example.com/synthetic-alert'}],
            'flags': {'sources': sources, 'sourceTimes': times, 'nearest-station': 0, 'units': 'ca', 'version': 'V2.9.0',
                      'processTime': 1234, 'ingestVersion': 'v-synthetic', 'nearestCity': 'Synthetic City',
                      'nearestCountry': 'Synthetic Country', 'nearestSubNational': 'Synthetic State'}}


def pirate_fixture_si(ai=False):
    """Same synthetic forecast in units=si: winds in m/s (18 km/h == 5 m/s); everything else identical."""
    f = copy.deepcopy(pirate_fixture(ai))
    f['flags']['units'] = 'si'
    for row in [f['currently']] + f['hourly']['data'] + f['daily']['data']:
        for k in ('windSpeed', 'windGust'):
            if row.get(k, -999) != -999:
                row[k] = row[k] / 3.6
    return f


def pirate_envelope(ai=False, si=False):
    """The script's saved --raw-output envelope for a Pirate fetch (quota is raw-only, never rendered)."""
    return {'provider': 'pirate', 'city': 'Synthetic Pirate city', 'resolved_location': None,
            'retrieved_at': '2025-11-03T15:50:00+00:00',
            'request': {'units': 'si' if si else 'ca', 'version': 2, 'extend': 'hourly', 'include': ['aimodels'] if ai else [], 'exclude': []},
            'quota': {'limit': 10000, 'remaining': 9876, 'reset_seconds': 123456},
            'forecast': pirate_fixture_si(ai) if si else pirate_fixture(ai)}
