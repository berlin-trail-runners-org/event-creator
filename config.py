"""Club config: a private Google Sheet in production, a JSON file of the same shape locally.

Each tab is a list of rows, the first row being the header. See config.example.json.
"""

import json
import os
import time

import requests

TABS = ('leads', 'text', 'fields', 'routes')
REQUIRED_TEXT = ('description', 'strava_blurb')
CACHE_SECONDS = 300

_cached_at, _cached = 0, None


class ConfigError(Exception):
    """The sheet is unreachable or missing something the app needs."""


_creds = {}


def google_token(scope):
    """An access token for the app's own Google account, reused until it expires."""
    import google.auth
    from google.auth.transport.requests import Request
    if scope not in _creds:
        _creds[scope], _ = google.auth.default(scopes=[scope])
    if not _creds[scope].valid:
        _creds[scope].refresh(Request())
    return _creds[scope].token


def google_reason(response):
    """Google's own words for a failed request, e.g. "Unable to parse range: leads" for a missing tab."""
    try:
        return response.json()['error']['message']
    except (ValueError, KeyError, TypeError):
        return ''


def _fetch():
    if os.environ.get('CONFIG_FILE'):
        with open(os.environ['CONFIG_FILE'], encoding='utf-8') as f:
            return json.load(f)
    sheet_id = os.environ.get('CONFIG_SHEET_ID')
    if not sheet_id:
        raise ConfigError('Set CONFIG_SHEET_ID (or CONFIG_FILE for local work)')

    response = requests.get(
        f'https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchGet',
        params={'ranges': TABS},
        headers={'Authorization': 'Bearer ' + google_token('https://www.googleapis.com/auth/spreadsheets.readonly')},
        timeout=10,
    )
    if not response.ok:
        raise ConfigError(f'Could not read the config sheet ({response.status_code}). {google_reason(response)} '
                          'Is it shared with the app, and does it have these tabs: '
                          + ', '.join(TABS) + '?')
    return {tab: block.get('values', []) for tab, block in zip(TABS, response.json()['valueRanges'])}


def _rows(raw, tab, required):
    values = raw.get(tab) or []
    if not values:
        raise ConfigError(f'Config sheet: the "{tab}" tab is missing or empty')
    header = [str(h).strip() for h in values[0]]
    missing = [c for c in required if c not in header]
    if missing:
        raise ConfigError(f'Config sheet: the "{tab}" tab is missing the column(s) {", ".join(missing)}')
    # Sheets drops trailing empty cells, so short rows are normal
    rows = [dict(zip(header, (str(c).strip() for c in row))) for row in values[1:]]
    return [r for r in rows if r.get(required[0])]


def parse(raw):
    """Validate the raw tabs and return them keyed the way the app uses them."""
    leads = {r['name']: r for r in _rows(raw, 'leads', ('name', 'email'))}
    if not leads:
        raise ConfigError('Config sheet: the "leads" tab has no leads')
    no_email = [name for name, r in leads.items() if '@' not in r.get('email', '')]
    if no_email:
        raise ConfigError(f'Config sheet: no valid email for {", ".join(no_email)}')

    text = {r['key']: r.get('value', '') for r in _rows(raw, 'text', ('key', 'value'))}
    missing = [k for k in REQUIRED_TEXT if not text.get(k)]
    if missing:
        raise ConfigError(f'Config sheet: the "text" tab is missing {", ".join(missing)}')

    return {
        'leads': leads,
        'text': text,
        'fields': _rows(raw, 'fields', ('key', 'label')),
        'routes': {r['file']: r for r in _rows(raw, 'routes', ('file',))},
    }


def load():
    global _cached_at, _cached
    if _cached is None or time.time() - _cached_at > CACHE_SECONDS:
        _cached, _cached_at = parse(_fetch()), time.time()
    return _cached
