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

# Photos come only from the club folder, and only once a folder is set
assert setup['photo_folder'] is False and c.get('/api/photos').status_code == 503
assert app.folder_id('https://drive.google.com/drive/folders/abc_-123?usp=sharing') == 'abc_-123'
assert app.folder_id("x' or name contains '") is None  # nothing that could alter the Drive query
app.config.load()['text']['photo_folder'] = 'https://drive.google.com/drive/folders/FOLDER'
asked = []
def drive(url, **kw):
    asked.append((url, (kw.get('params') or {}).get('pageToken')))
    reply = mock.Mock(ok=True, headers={'Content-Type': 'image/jpeg'}, iter_content=lambda n: [b'bytes of ' + url.encode()])
    if url.endswith('/drive/v3/files'):
        assert "'FOLDER' in parents" in kw['params']['q'] and kw['headers'] == {'Authorization': 'Bearer tok'}
        first = kw['params']['pageToken'] is None
        reply.json = lambda: {'files': [{'id': 'p1' if first else 'p2', 'name': 'One.jpg', 'mimeType': 'image/jpeg',
                                         **({'thumbnailLink': 'https://thumbs.example/p1'} if first else {})}],
                              **({'nextPageToken': 'next'} if first else {})}
    return reply
with mock.patch.object(app.config, 'google_token', return_value='tok'), mock.patch.object(app.requests, 'get', drive):
    assert c.get('/api/photos').get_json() == {  # both pages, and no Drive links in the browser
        'photos': [{'id': 'p1', 'name': 'One.jpg'}, {'id': 'p2', 'name': 'One.jpg'}], 'capped': False}
    full = c.get('/api/photo/p1')
    assert full.data.endswith(b'/drive/v3/files/p1?alt=media&supportsAllDrives=true') and 'private' in full.headers['Cache-Control']
    assert c.get('/api/photo/p1?thumb').data == b'bytes of https://thumbs.example/p1'
    assert c.get('/api/photo/p2?thumb').status_code == 404  # Drive gave no thumbnail for it
    # A format browsers cannot show (iPhone HEIC) is served as Drive's JPEG rendition, enlarged
    app._photos[1]['p1'].update(mimeType='image/heif', thumbnailLink='https://thumbs.example/p1=s220')
    assert c.get('/api/photo/p1').data == b'bytes of https://thumbs.example/p1=s2000'
    app._photos[1]['p1'].update(mimeType='image/jpeg', thumbnailLink='https://thumbs.example/p1')
    before = len(asked)
    assert c.get('/api/photo/SHEET_ID').status_code == 404  # shared with the app, but not in the folder
    assert not any('SHEET_ID' in url for url, _ in asked[before:])
    assert all(c.get('/api/photo/p1?thumb').status_code == 200 for _ in range(250))  # a grid fits the limit
    # A used photo is moved to the used folder once, and only if it is one of the folder's photos
    moves = []
    def patch(url, **kw):
        moves.append((url.rsplit('/', 1)[1], kw['params']['addParents'], kw['params']['removeParents']))
        return mock.Mock(ok=len(moves) > 1, status_code=403, json=lambda: {'error': {'message': 'Insufficient permissions'}})
    with mock.patch.object(app.requests, 'patch', patch):
        assert c.post('/api/photo/p1/used').get_json() == {'moved': False} and not moves  # no used folder set
        app.config.load()['text']['photo_used_folder'] = 'USED'
        assert c.post('/api/photo/SHEET_ID/used').get_json() == {'moved': False} and not moves
        refused = c.post('/api/photo/p1/used')  # Drive says no: the lead is told why, the photo stays listed
        assert refused.status_code == 502 and 'Insufficient permissions' in refused.get_json()['error']
        assert c.post('/api/photo/p1/used').get_json() == {'moved': True}
        assert c.post('/api/photo/p1/used').get_json() == {'moved': False}  # download, then email
        assert moves == [('p1', 'USED', 'FOLDER')] * 2
        assert [p['id'] for p in c.get('/api/photos').get_json()['photos']] == ['p2']
    del app.config.load()['text']['photo_used_folder']
logged_out = app.app.test_client()
assert logged_out.post('/api/photo/p1/used').status_code == 401
assert logged_out.get('/api/photos').status_code == 302 and logged_out.get('/api/photo/p1').status_code == 302
del app.config.load()['text']['photo_folder']

# Links can be added to a listed route, and only to a listed route
with mock.patch.object(app, 'add_to_index') as add:
    assert c.post('/api/links', json={'file': 'nope.gpx', 'komoot': '1'}).status_code == 400
    assert c.post('/api/links', json={'file': 'a.gpx', 'komoot': 'hello'}).status_code == 400
    r = c.post('/api/links', json={'file': 'a.gpx', 'komoot': 'https://www.komoot.com/tour/42?x=7'})
    assert r.get_json() == {'success': True, 'saved': ['komoot']}
    assert add.call_args[0][0] == {'file': 'a.gpx', 'komoot': '42'}

print('ok')
