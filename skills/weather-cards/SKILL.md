---
name: weather-cards
description: "Use for weather requests. Fetch real forecasts as cards."
license: MIT
version: "1.1.0"
author: Kenneth Hendricks
---

# Weather Cards

Use this skill for current weather and forecast requests. Generate a real, static forecast snapshot and show it inline. This is a skill-generated HTML component, not a native Hermes-enforced tool. Fahrenheit/Celsius and Show more work locally without another model turn or network request.

## Procedure

1. Resolve the requested location. Ask only if ambiguous and no location context is available. Prefer explicit coordinates when known. Geocoding otherwise selects the first result; inspect the saved `resolved_location` before claiming it is the intended city. A city name is disclosed to Open-Meteo geocoding; coordinates are disclosed to its forecast API. Do not fetch a sensitive location without the user's intent.
2. Run the script in this skill's `scripts/` directory using Python 3.10+. Runtime is standard library only. Choose a writable output directory, preferably the active Hermes scratch directory. Example:

   ```bash
   python scripts/weather_card.py --city Philadelphia --latitude 39.97 --longitude -75.13 --days 10 --raw-output /chosen/scratch/forecast.json --output /chosen/scratch/forecast.html
   ```

   Replace paths for the actual skill directory and OS. Pirate Weather is opt-in; see below. For Pirate runs, always add `--cooldown-file` under a chosen state directory so a used-up quota is not hit again. Do not assume the working directory is the skill directory. Default unit is F; use `--unit C` if preferred. Theme defaults to system, `--theme light|dark` is available. Fetch once per explicit request. No polling, automatic refresh, stale cache fallback, CLI install, upload or hosting; the default Open-Meteo path needs no API key.
3. Check exit status. On failure show the error card and explain the failure. Never reuse old weather silently. Inspect saved JSON and its provider timestamp; do not invent readings, fill missing fields with zero or call retrieval/render time the provider update time. The footer shows **Updated** with the fetch time (falling back to **Valid** with the provider time if the input has no fetch time). Model-run update time is unavailable for Open-Meteo; Pirate cards list `flags.sourceTimes` run times. Forecasts are not guarantees or severe-weather alerts.
4. Return a brief answer plus this on its own line using the actual absolute path:

   `::preview{file="/actual/absolute/path/forecast.html"}`

   If the surface cannot show previews, give the local file link and concise text from the same data. Do not claim native Desktop or phone integration was tested from a browser screenshot alone.

## Pirate Weather (opt-in)

Use only when the user asks for Pirate Weather or has set it up. Add `--provider pirate` (or `--provider auto`, which uses Pirate only when `PIRATE_WEATHER_API_KEY` is set). The key comes only from that environment variable; never put it on the command line, in files, chat, the card or saved JSON, and never print the environment. Pass coordinates when known; with only `--city`, Open-Meteo geocodes the name first. `api.pirateweather.net` sees the coordinates and key. Add `--cooldown-file /chosen/state/pirate-cooldown.json` so a 429 quota error stops further Pirate requests until the reset; nothing is written without it. On missing key, rejection, quota or failure the default `--fallback open-meteo` renders an Open-Meteo card with a labeled fallback banner: tell the user which provider answered and why. `--fallback none` shows the error instead. Quota counts appear on stderr and in raw JSON only. Pirate daily rows stop at 8 days. Optional sections (next-hour precipitation, alerts, snow/ice, smoke, Fosberg weather-only fire index, modeled nearest storm, model run times) are hidden when missing; describe storms as modeled, not observed. `--ai-models` is opt-in and experimental, and it alters the forecast blend: Pirate prefers AI model values (AIGFS, AIGEFS, ECMWF AIFS where supported) and excludes Canadian models. Use it only when asked, and say so when presenting that forecast. Pirate data follows [its terms](https://pirateweather.net/).

## Saved input

`--input /path/forecast.json` renders offline. It must be a real previously fetched response when answering a weather request. Clearly label age and never present a frozen fixture as live. The script accepts direct Open-Meteo objects, its saved `{city, retrieved_at, forecast}` envelope, or Printing Press `{meta, results}` envelopes containing the same fields, and Pirate Weather responses (bare or the saved envelope, units `ca` or `si`). Numeric Unix timestamps and explicit C/kmh units are required. ISO wall times are rejected rather than guessed across DST. Missing fields display as a dash.

For the existing pp-weather-goat skill, no new installation is needed or authorized here. Its forecasts can be used only if they provide the required fields, canonical units and Unix timestamps. If they do not, use this script's direct Open-Meteo fetch for a complete card. Weather GOAT remains useful for NWS alerts and activity advice, which this card does not implement. Ignore any old claim that Open-Meteo is unlimited; follow current provider terms.

## Appearance and limits

Rounded theme-following card with a transparent page background, current conditions, hourly forecast with chronological sunrise/sunset (hover arrows on desktop, swipe on touch, no visible scrollbar), daily bars on a common scale, and 5-to-10/14-day expansion. Selecting a day shows that day's fetched high, low, condition, precipitation chance and hours; Today returns to current conditions. The card reports its height to the Hermes inline preview frame so it never clips or leaves a gap. Original SVG icons, not Apple artwork; appearance differs from Apple Weather. Unit conversion happens in the browser from canonical C/kmh. UTC epochs are sorted without DST wall-time guessing; display uses the location's IANA timezone through browser Intl. The page makes no network calls. Attribution links navigate only when clicked.

## Disclosure

Explicit fetches contact `geocoding-api.open-meteo.com/v1/search` and `api.open-meteo.com/v1/forecast` over HTTPS, and with `--provider pirate|auto` and a key, `api.pirateweather.net/forecast` (coordinates and the key in a header). City-only Pirate requests still geocode through Open-Meteo first. `PIRATE_WEATHER_API_KEY` is read from the environment only with `--provider pirate` or `auto`. The services see your query or coordinates and network metadata. No telemetry, cookies, token stores, credentials, paid cloud browser or background process. Reads only the template, the chosen saved input and the optional cooldown file; writes only chosen HTML, optional raw JSON and, after a Pirate 429, the optional `--cooldown-file` (reset time only, no key). Free no-key API use is for non-commercial purposes and subject to rate limits and upstream terms, not an unlimited or commercial hosting promise. See [Terms and privacy](https://open-meteo.com/en/terms), [data licence and attribution](https://open-meteo.com/en/licence), and [commercial plans](https://open-meteo.com/en/pricing). MIT covers this code, not provider data. Do not remove Open-Meteo attribution.
