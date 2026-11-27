"""Run with: python test_event.py"""
import json

import config
from description import render, values_for

raw = json.load(open('config.example.json', encoding='utf-8'))
cfg = config.parse(raw)
assert list(cfg['leads']) == ['Example Lead', 'Another Lead']

# A broken sheet is reported by name, not rendered half-empty
for tab, broken, expect in [
    ('text', [['key', 'value'], ['description', 'x']], 'strava_blurb'),
    ('leads', [['name'], ['A']], 'email'),
    ('leads', [['name', 'email'], ['A', 'not-an-address']], 'A'),
    ('fields', [], 'fields'),
]:
    try:
        config.parse({**raw, tab: broken})
        raise AssertionError(f'{tab} should have been rejected')
    except config.ConfigError as e:
        assert expect in str(e), e

full = {'file': '20km | +129m | Area | Trail | EC12.9 | Hill.gpx', 'distance_km': 20,
        'elevation_m': 129, 'komoot': '111', 'strava': None}
exit_ = {'file': '15km | +102m | Area | Trail | EC13.3 | Hill early exit.gpx', 'distance_km': 15,
         'elevation_m': 102, 'komoot': None, 'strava': '222'}
fields = {f['key']: f.get('default', '') for f in cfg['fields']} | {'start': 'Station', 'finish': 'Station'}
args = ('2026-12-06T09:30', fields, 'club/routes', 'main', 'routes')

with_exit = render(cfg['text']['description'], values_for(full, exit_, *args))
assert 'Early exit option of 15km available.' in with_exit
assert '(with 15km early exit option)' in with_exit
assert 'Sunday, 6 December 2026, 09:30 at Station' in with_exit
assert 'https://www.komoot.com/tour/111' in with_exit
assert 'https://www.strava.com/routes/222' in with_exit
assert with_exit.count('strava.com/routes') == 1  # the full route has no Strava link
assert 'routes/20km%20%7C%20%2B129m' in with_exit
assert 'Post-run' not in with_exit  # both post-run fields are empty

without = render(cfg['text']['description'], values_for(full, None, *args))
assert 'EARLY EXIT' not in without and 'early exit' not in without.lower()
assert without.endswith('Hill.gpx'), without[-80:]
assert '[' not in without and '{' not in without and '\n\n\n' not in without

try:
    render('Hello {nope}', {})
    raise AssertionError('unknown placeholder should fail')
except ValueError as e:
    assert '{nope}' in str(e)

print('ok')
