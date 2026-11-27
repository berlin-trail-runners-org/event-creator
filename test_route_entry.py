"""Run with: python test_route_entry.py"""
from app import link_id, merge_into_index, route_entry

e = route_entry('11km | +90m | Grunewald | Trail | EC15.1 | Mostly Flat | Early Exit')
assert e == {
    'file': '11km | +90m | Grunewald | Trail | EC15.1 | Mostly Flat | Early Exit.gpx',
    'name': 'Mostly Flat | Early Exit',  # a pipe inside the key feature stays in the name
    'area': 'Grunewald', 'surface': 'Trail',
    'distance_km': 11, 'elevation_m': 90, 'ec': 15.1,
}, e
assert route_entry('just a name') is None

# New routes get empty links; re-saving a route keeps its place and the links it already had
other = {'file': 'x.gpx'}
assert merge_into_index([other], e) == [other, {**e, 'komoot': None, 'strava': None}]
linked = {**e, 'komoot': '123', 'early_exit_of': 'x.gpx'}
merged = merge_into_index([linked, other], e)
assert merged == [linked, other]
assert merge_into_index([linked, other], {'file': e['file'], 'strava': '9'})[0] == {**linked, 'strava': '9'}

# Pasted links: only the id after /tour/ or /routes/ counts, never digits from a share token
assert link_id('https://www.komoot.com/tour/2922818785?share_token=a1b2c3&ref=wtd9') == '2922818785'
assert link_id('https://www.strava.com/routes/3485210947782118748') == '3485210947782118748'
assert link_id(' 12345 ') == '12345'
assert link_id('see you at 9') is None and link_id('') is None and link_id(None) is None

print('ok')
