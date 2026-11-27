"""Run with: python test_app.py  (access gate, who can be emailed, link saving)"""
import base64
import os
from unittest import mock

os.environ.update(PASSPHRASE='test-pass', SECRET_KEY='k', CONFIG_FILE='config.example.json',
                  GITHUB_REPO='o/r', GITHUB_TOKEN='t', SMTP_USER='club@example.com', SMTP_PASSWORD='x')
with mock.patch('dotenv.load_dotenv'):  # a developer's .env must not leak into the test
    import app

ROUTES = [{'file': 'a.gpx', 'name': 'A', 'komoot': None, 'strava': None}]
app.load_routes = lambda: ROUTES
c = app.app.test_client()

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
    assert sent[0]['To'] == 'lead@example.com' and '\n' not in sent[0]['Subject']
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
