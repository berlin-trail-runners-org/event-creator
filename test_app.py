"""Run with: python test_app.py  (access gate, who can be emailed, link saving)"""
import base64
import os
from unittest import mock

os.environ.update(PASSPHRASE='test-pass', SECRET_KEY='k', CONFIG_FILE='config.example.json',
                  GITHUB_REPO='o/r', GITHUB_TOKEN='t', SMTP_USER='club@example.com', SMTP_PASSWORD='x', SMTP_FROM='hello@example.com')
with mock.patch('dotenv.load_dotenv'):  # a developer's .env must not leak into the test
    import app

ROUTES = [{'file': 'a.gpx', 'name': 'A', 'komoot': None, 'strava': None}]
app.load_routes = lambda: ROUTES
c = app.app.test_client()

# The club address is warned when the GitHub token is close to expiry, at most once a day
def token_reply(days, status=200):
    until = (app.datetime.now() + app.timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S UTC')
    return mock.Mock(status_code=status, headers={'github-authentication-token-expiration': until})
warned = []
with mock.patch.object(app, 'send_mail', warned.append):
    for reply, mails in ((token_reply(200), 0), (token_reply(10), 1), (token_reply(-1, 401), 1),
                         (mock.Mock(status_code=200, headers={}), 0)):  # last: a token that never expires
        app._token_checked, before = 0, len(warned)
        with mock.patch.object(app.requests, 'get', return_value=reply):
            app.warn_if_token_expiring()
            app.warn_if_token_expiring()  # second call the same day stays quiet
        assert len(warned) - before == mails, reply.headers
assert warned[0]['To'] == 'hello@example.com' and 'expires on' in warned[0].get_content()
app._token_checked = app.time.time()  # keep the rest of this test off the network

# Nothing but the health check and the login page is reachable without the passphrase
assert c.get('/health').status_code == 200
assert c.get('/').headers['Location'] == '/login'
for path in ('/api/describe', '/api/send', '/api/links', '/save', '/process'):
    assert c.post(path, json={}).status_code == 401, path
assert c.get('/api/setup').status_code == 302
assert c.post('/login', data={'passphrase': 'wrong'}).status_code == 401
assert c.post('/login', data={'passphrase': 'test-pass'}).status_code == 302
setup = c.get('/api/setup').get_json()
assert setup['leads'] == ['Example Lead', 'Another Lead']
assert 'example.com' not in str({k: v for k, v in setup.items() if k != 'routes'})  # no addresses in the browser

# A pack only goes to a lead from the sheet, and only with a JPEG
photo = 'data:image/jpeg;base64,' + base64.b64encode(b'jpeg').decode()
sent = []
smtp = mock.MagicMock()
smtp.return_value.__enter__.return_value.send_message = sent.append
with mock.patch.object(app.smtplib, 'SMTP_SSL', smtp), mock.patch.object(app.requests, 'post'):
    ok = {'lead': 'Example Lead', 'event_name': 'Run\nBcc: x@y.z', 'description': 'd', 'photo': photo}
    assert c.post('/api/send', json=ok).status_code == 200
    assert sent[0]['From'] == 'hello@example.com' and sent[0]['To'] == 'lead@example.com' and '\n' not in sent[0]['Subject']
    assert c.post('/api/send', json={**ok, 'lead': 'stranger@example.org'}).status_code == 400
    assert c.post('/api/send', json={**ok, 'photo': 'data:text/html,x'}).status_code == 400
    assert len(sent) == 1
    # ...and the hourly limit answers in JSON the wizard can show
    codes = [c.post('/api/send', json=ok) for _ in range(10)]
    assert codes[-1].status_code == 429 and 'error' in codes[-1].get_json()

# Links can be added to a listed route, and only to a listed route
with mock.patch.object(app, 'add_to_index') as add:
    assert c.post('/api/links', json={'file': 'nope.gpx', 'komoot': '1'}).status_code == 400
    assert c.post('/api/links', json={'file': 'a.gpx', 'komoot': 'hello'}).status_code == 400
    r = c.post('/api/links', json={'file': 'a.gpx', 'komoot': 'https://www.komoot.com/tour/42?x=7'})
    assert r.get_json() == {'success': True, 'saved': ['komoot']}
    assert add.call_args[0][0] == {'file': 'a.gpx', 'komoot': '42'}

print('ok')
