"""
Berlin Trail Runners - Event Creator
Walks a running lead from route and photo to a ready-to-paste event pack.
"""

import base64
import json
import os
import hmac
import re
import smtplib
import tempfile
import time
from datetime import timedelta
from email.message import EmailMessage
from dotenv import load_dotenv
from flask import Flask, Response, render_template, request, jsonify, redirect, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename
import requests
from route_utils import RouteNameGenerator
import config
from description import render, values_for
from datetime import datetime

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)  # Cloud Run: limit per lead, not per proxy
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size
app.config['UPLOAD_FOLDER'] = tempfile.gettempdir()

# Rate limiting to prevent abuse and control costs
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["1000 per day", "200 per hour"],
    storage_uri="memory://"
)

# Initialize the route name generator
generator = RouteNameGenerator(use_geocoding=True, smooth_gps=True)

# Load .env, overriding any stale values already in the environment
load_dotenv(override=True)

# GitHub configuration (set via environment variables)
GITHUB_TOKEN = os.environ.get('GITHUB_TOKEN')
GITHUB_REPO = os.environ.get('GITHUB_REPO')  # format: "username/repo" or "org/repo"
GITHUB_BRANCH = os.environ.get('GITHUB_BRANCH', 'main')
ROUTES_FOLDER = os.environ.get('ROUTES_FOLDER', '')  # folder in repo for GPX files (empty = root)

# Access and mail (set via environment variables, never in the config sheet)
PASSPHRASE = os.environ.get('PASSPHRASE')
SMTP_USER = os.environ.get('SMTP_USER')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD')
# The address people see and reminders go to, when it differs from the mailbox that sends
SMTP_FROM = os.environ.get('SMTP_FROM') or SMTP_USER
app.secret_key = os.environ.get('SECRET_KEY')
app.permanent_session_lifetime = timedelta(days=30)
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = 'K_SERVICE' in os.environ  # set by Cloud Run

ALLOWED_EXTENSIONS = {'gpx'}
PHOTO_PREFIX = 'data:image/jpeg;base64,'


@app.before_request
def gate():
    """Everything except the health check sits behind the shared passphrase."""
    if request.endpoint in ('health', 'login', 'static'):
        return None
    if not PASSPHRASE or not app.secret_key:
        return 'PASSPHRASE and SECRET_KEY must be set', 503
    if session.get('ok'):
        return None
    if request.method == 'GET':
        return redirect('/login')
    return jsonify({'error': 'Please log in again'}), 401


@app.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per hour", methods=['POST'])
def login():
    wrong = False
    if request.method == 'POST':
        given = request.form.get('passphrase', '')
        if PASSPHRASE and hmac.compare_digest(given.encode(), PASSPHRASE.encode()):
            session.permanent = True
            session['ok'] = True
            return redirect('/')
        wrong = True
    return render_template('login.html', wrong=wrong), 401 if wrong else 200


@app.errorhandler(config.ConfigError)
def config_error(e):
    return jsonify({'error': str(e)}), 503


_routes_at, _routes = 0, None


def load_routes():
    """The route list from the routes repository, refreshed every minute."""
    global _routes_at, _routes
    if _routes is None or time.time() - _routes_at > 60:
        r = requests.get(
            f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/routes.json", timeout=10)
        r.raise_for_status()
        _routes, _routes_at = r.json(), time.time()
    return _routes


PHOTO_CAP = 300
BROWSER_IMAGES = {'image/jpeg', 'image/png', 'image/webp', 'image/gif'}
_photos_at, _photos = 0, None


def folder_id(value):
    """The id from a pasted Drive folder link, or from a bare id; None for anything else."""
    m = re.search(r'/folders/([\w-]+)|^\s*([\w-]+)\s*$', str(value or ''))
    return (m[1] or m[2]) if m else None


def drive_auth(scope='drive.readonly'):
    return {'Authorization': 'Bearer ' + config.google_token(f'https://www.googleapis.com/auth/{scope}')}


def load_photos(max_age=300):
    """(folder id, {file id: file}, more exist) for the images in the club's photo folder, newest first."""
    global _photos_at, _photos
    folder = folder_id(config.load()['text'].get('photo_folder'))
    if not folder:
        raise config.ConfigError('Config sheet: "photo_folder" in the "text" tab is empty or not a Drive folder link')
    if _photos is None or _photos[0] != folder or time.time() - _photos_at > max_age:
        files, page = [], None
        # shortcut: stops at the PHOTO_CAP newest photos; add paging in the wizard if the folder outgrows it
        while len(files) < PHOTO_CAP:
            r = requests.get('https://www.googleapis.com/drive/v3/files', headers=drive_auth(), timeout=10, params={
                'q': f"'{folder}' in parents and mimeType contains 'image/' and trashed = false",
                'orderBy': 'createdTime desc', 'pageSize': 100, 'pageToken': page,
                'fields': 'nextPageToken,files(id,name,mimeType,size,thumbnailLink)',
                'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true'})  # folders in shared drives
            if not r.ok:
                raise config.ConfigError(f'Could not list the photo folder ({r.status_code}). '
                                         f'{config.google_reason(r)} Is the folder shared with the app?')
            files += r.json().get('files', [])
            page = r.json().get('nextPageToken')
            if not page:
                break
        _photos, _photos_at = (folder, {f['id']: f for f in files[:PHOTO_CAP]}, bool(page)), time.time()
    return _photos


def allowed_file(filename):
    """Check if file has allowed extension."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def route_entry(route_name):
    """Build the routes.json entry for a generated route name, or None if it doesn't parse."""
    m = re.fullmatch(r'(\d+)km \| \+(\d+)m \| (.+?) \| (.+?) \| EC([\d.]+) \| (.+)', route_name)
    if not m:
        return None
    return {
        'file': f"{route_name}.gpx",
        'name': m[6],
        'area': m[3],
        'surface': m[4],
        'distance_km': int(m[1]),
        'elevation_m': int(m[2]),
        'ec': float(m[5]),
    }


def link_id(value):
    """The id from a pasted Komoot or Strava link, or from a bare id; None for anything else."""
    m = re.search(r'/(?:tour|routes)/(\d+)|^\s*(\d+)\s*$', str(value or ''))
    return (m[1] or m[2]) if m else None


def merge_into_index(routes, entry):
    """Update the entry for this file in place, or append it with empty links."""
    for i, r in enumerate(routes):
        if r['file'] == entry['file']:
            return routes[:i] + [{**r, **entry}] + routes[i + 1:]
    # leading **entry only fixes key order to match the rest of the file
    return routes + [{**entry, 'komoot': None, 'strava': None, **entry}]


def add_to_index(entry, headers, message):
    """Write the entry to routes.json, which the route table and pickers are built from."""
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/routes.json"
    current = requests.get(url, headers=headers, params={'ref': GITHUB_BRANCH})
    current.raise_for_status()
    routes = merge_into_index(json.loads(base64.b64decode(current.json()['content'])), entry)
    body = json.dumps(routes, indent=2, ensure_ascii=False) + '\n'
    requests.put(url, headers=headers, json={
        'message': message,
        'content': base64.b64encode(body.encode()).decode(),
        'sha': current.json()['sha'],
        'branch': GITHUB_BRANCH,
    }).raise_for_status()


def send_mail(msg):
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=20) as smtp:
        smtp.login(SMTP_USER, SMTP_PASSWORD)
        smtp.send_message(msg)


_token_checked = 0


def warn_if_token_expiring():
    """Email the club address when the GitHub token has 30 days or less left, or has stopped working."""
    global _token_checked
    if time.time() - _token_checked < 86400 or not (GITHUB_TOKEN and SMTP_USER and SMTP_PASSWORD):
        return
    # shortcut: the daily limit is per running instance, so a restart can repeat the email
    # the same day; move the timestamp to shared storage if that becomes a nuisance
    _token_checked = time.time()
    try:
        r = requests.get('https://api.github.com/rate_limit',
                         headers={'Authorization': f'token {GITHUB_TOKEN}'}, timeout=5)
        # GitHub sends e.g. "2027-11-29 10:00:00 UTC"; tokens that never expire have no such header
        expires = r.headers.get('github-authentication-token-expiration', '')[:10]
        if r.status_code == 401:
            state = 'has expired or been revoked. Saving routes does not work'
        elif expires and (datetime.strptime(expires, '%Y-%m-%d') - datetime.now()).days < 30:
            state = f'expires on {expires}. After that, saving routes stops working'
        else:
            return
        msg = EmailMessage()
        msg['From'] = msg['To'] = SMTP_FROM
        msg['Subject'] = 'Event creator: the GitHub token needs renewing'
        msg.set_content(
            f"The GitHub token the event creator saves routes with {state}.\n\n"
            "To renew: regenerate the token on GitHub, replace GITHUB_TOKEN in .env, "
            "and run ./deploy.sh again.\n")
        send_mail(msg)
    except (requests.RequestException, smtplib.SMTPException, OSError, ValueError):
        pass  # a reminder must never get in a lead's way


@app.route('/')
def index():
    """The event wizard."""
    return render_template('index.html')


@app.route('/namer')
def namer():
    """Add a new route: name a GPX file and save it to the routes repository."""
    return render_template('namer.html')


@app.route('/api/setup')
def setup():
    """What the wizard needs to draw itself. Lead emails stay on the server."""
    warn_if_token_expiring()
    cfg = config.load()
    folder = f"{ROUTES_FOLDER}/" if ROUTES_FOLDER else ''
    return jsonify({
        'photo_folder': bool(folder_id(cfg['text'].get('photo_folder'))),
        'leads': list(cfg['leads']),
        'fields': cfg['fields'],
        'route_defaults': cfg['routes'],
        'default_meeting_time': cfg['text'].get('default_meeting_time', '09:30'),
        'routes': load_routes(),
        'gpx_base': f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{folder}",
    })


@app.route('/api/photos')
def photos():
    """The club folder's photos for the picker. Only ids and names go to the browser."""
    _, files, capped = load_photos()
    return jsonify({'photos': [{'id': f['id'], 'name': f['name']} for f in files.values()],
                    'capped': capped})


@app.route('/api/photo/<file_id>')
@limiter.limit("3000 per hour")  # a full grid of thumbnails is one request each
def photo(file_id):
    """One photo from the club folder, or its thumbnail with ?thumb. Passed through, never stored."""
    # Only files listed in the club folder are served, so nothing else shared with the app can be read.
    # Another instance may have listed a photo this one has not seen yet, hence one fresh look.
    f = load_photos()[1].get(file_id) or load_photos(max_age=30)[1].get(file_id)
    thumb = 'thumb' in request.args
    if not f or (thumb and not f.get('thumbnailLink')):
        return jsonify({'error': 'No such photo in the club folder'}), 404
    if thumb:
        url = f['thumbnailLink']
    elif f['mimeType'] in BROWSER_IMAGES or not f.get('thumbnailLink'):
        url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true"
    else:
        # e.g. HEIC from an iPhone, which most browsers cannot show: take Drive's JPEG thumbnail, enlarged.
        # The size suffix is not documented by Google; without it this stays the small thumbnail.
        url = re.sub(r'=s\d+$', '=s2000', f['thumbnailLink'])
    r = requests.get(url, headers=drive_auth(), stream=True, timeout=30)
    if not r.ok:
        return jsonify({'error': f'Could not fetch the photo ({r.status_code}). {config.google_reason(r)}'}), 502
    return Response(r.iter_content(65536), content_type=r.headers.get('Content-Type', f['mimeType']),
                    headers={'Cache-Control': 'private, max-age=3600'})


@app.route('/api/photo/<file_id>/used', methods=['POST'])
def photo_used(file_id):
    """Move a photo that went out with an event into the used folder, so it is not offered again."""
    folder, files, _ = load_photos()
    used = folder_id(config.load()['text'].get('photo_used_folder'))
    # Not in the list means not ours to move, or already moved (downloaded, then emailed)
    if not used or used == folder or file_id not in files:
        return jsonify({'moved': False})
    r = requests.patch(f'https://www.googleapis.com/drive/v3/files/{file_id}', headers=drive_auth('drive'), json={},
                       params={'addParents': used, 'removeParents': folder, 'supportsAllDrives': 'true'}, timeout=10)
    if not r.ok:
        return jsonify({'error': f'The photo could not be moved to the used folder ({r.status_code}). '
                                 f'{config.google_reason(r)} Is the app an Editor on both folders?'}), 502
    files.pop(file_id, None)
    return jsonify({'moved': True})


@app.route('/api/describe', methods=['POST'])
def describe():
    """Draft the event description and the short blurb for the chosen route."""
    data = request.get_json()
    by_file = {r['file']: r for r in load_routes()}
    route = by_file.get(data.get('route'))
    if not route:
        return jsonify({'error': 'Unknown route'}), 400
    text = config.load()['text']
    try:
        values = values_for(route, by_file.get(data.get('early_exit')), data.get('when', ''),
                            data.get('fields') or {}, GITHUB_REPO, GITHUB_BRANCH, ROUTES_FOLDER)
        return jsonify({
            'description': render(text['description'], values),
            'strava_blurb': render(text['strava_blurb'], values),
        })
    except ValueError as e:  # bad date or a placeholder the sheet does not define
        return jsonify({'error': str(e)}), 400


@app.route('/api/send', methods=['POST'])
@limiter.limit("10 per hour")
def send():
    """Email the finished pack to the lead, so it is there when they get to posting it."""
    data = request.get_json()
    # The address comes from the sheet, never from the browser, so this cannot mail strangers
    lead = config.load()['leads'].get(data.get('lead'))
    photo = data.get('photo', '')
    if not lead or not data.get('description') or not photo.startswith(PHOTO_PREFIX):
        return jsonify({'error': 'Missing lead, description or photo'}), 400
    if not SMTP_USER or not SMTP_PASSWORD:
        return jsonify({'error': 'Email is not configured'}), 500

    msg = EmailMessage()
    msg['From'] = SMTP_FROM
    msg['To'] = lead['email']
    msg['Subject'] = 'Event pack: ' + ' '.join(str(data.get('event_name', '')).split())[:120]
    msg.set_content(
        f"{data['description']}\n\n\n===== SHORT VERSION =====\n\n{data.get('strava_blurb', '')}\n")
    msg.add_attachment(base64.b64decode(photo[len(PHOTO_PREFIX):]),
                       maintype='image', subtype='jpeg', filename='event.jpg')
    try:
        send_mail(msg)
    except (smtplib.SMTPException, OSError) as e:
        return jsonify({'error': f'Could not send the email: {e}'}), 502

    if lead.get('ntfy_topic'):
        try:  # a ping only; the pack itself is in the email
            requests.post(f"https://ntfy.sh/{lead['ntfy_topic']}",
                          data='Your event pack is in your inbox.', timeout=5)
        except requests.RequestException:
            pass
    return jsonify({'success': True, 'to': lead['name']})


@app.route('/process', methods=['POST'])
@limiter.limit("10 per hour")  # Strict limit on actual processing
def process_gpx():
    """Process uploaded GPX file and return suggested route name."""
    try:
        # Check if file was uploaded
        if 'gpx_file' not in request.files:
            return jsonify({'error': 'No file uploaded'}), 400

        file = request.files['gpx_file']

        if file.filename == '':
            return jsonify({'error': 'No file selected'}), 400

        if not allowed_file(file.filename):
            return jsonify({'error': 'Only GPX files are allowed'}), 400

        # Save file temporarily
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)

        try:
            # Get form parameters
            key_feature = request.form.get('key_feature', 'Route')
            manual_area = request.form.get('manual_area', None) or None
            manual_surface = request.form.get('manual_surface', None) or None
            manual_ascent = request.form.get('manual_ascent', None)

            if manual_ascent:
                try:
                    manual_ascent = float(manual_ascent)
                except ValueError:
                    manual_ascent = None

            # Generate route name
            route_name = generator.generate_name(
                filepath,
                key_feature=key_feature,
                manual_area=manual_area,
                manual_surface=manual_surface,
                manual_ascent_m=manual_ascent,
                verbose=False
            )

            # Get metrics for display
            metrics = generator.get_metrics(filepath)

            return jsonify({
                'success': True,
                'route_name': route_name,
                'metrics': {
                    'distance_km': round(metrics.distance_km, 2),
                    'elevation_ascent_m': round(metrics.elevation_ascent_m, 1),
                    'elevation_descent_m': round(metrics.elevation_descent_m, 1),
                    'elevation_coefficient': round(metrics.elevation_coefficient, 1),
                    'start_coords': metrics.start_coordinates,
                    'end_coords': metrics.end_coordinates
                }
            })

        finally:
            # Clean up temporary file
            if os.path.exists(filepath):
                os.remove(filepath)

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/save', methods=['POST'])
@limiter.limit("5 per hour")  # Even stricter limit on GitHub commits
def save_to_github():
    """Save route to GitHub repository."""
    try:
        if not GITHUB_TOKEN or not GITHUB_REPO:
            return jsonify({'error': 'GitHub integration not configured'}), 500

        # Get data from request
        data = request.get_json()
        route_name = data.get('route_name')
        gpx_content = data.get('gpx_content')

        if not route_name or not gpx_content:
            return jsonify({'error': 'Missing route name or GPX content'}), 400

        # Create filename from route name
        filename = f"{route_name}.gpx"
        file_path = f"{ROUTES_FOLDER}/{filename}" if ROUTES_FOLDER else filename

        # Check if file already exists
        check_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{file_path}"
        headers = {
            'Authorization': f'token {GITHUB_TOKEN}',
            'Accept': 'application/vnd.github.v3+json'
        }

        response = requests.get(check_url, headers=headers)

        if response.status_code == 200:
            # File exists - update it
            sha = response.json()['sha']
            message = f"Update route: {route_name}"
        else:
            # File doesn't exist - create it
            sha = None
            message = f"Add route: {route_name}"

        # Prepare commit
        content_encoded = base64.b64encode(gpx_content.encode()).decode()

        commit_data = {
            'message': message,
            'content': content_encoded,
            'branch': GITHUB_BRANCH
        }

        if sha:
            commit_data['sha'] = sha

        # Push to GitHub
        response = requests.put(check_url, json=commit_data, headers=headers)

        if response.status_code in [200, 201]:
            # Build GitHub blob URL (human-readable, not raw)
            blob_url = f"https://github.com/{GITHUB_REPO}/blob/{GITHUB_BRANCH}/{file_path}"
            result = {
                'success': True,
                'message': f'Route saved to GitHub: {filename}',
                'url': blob_url
            }
            # The GPX is already saved, so an index failure is a warning, not an error
            entry = route_entry(route_name)
            for key in ('komoot', 'strava'):
                if entry and link_id(data.get(key)):
                    entry[key] = link_id(data.get(key))
            if entry and data.get('early_exit_of'):
                entry['early_exit_of'] = data['early_exit_of']
            try:
                if not entry:
                    raise ValueError('route name does not follow the naming convention')
                add_to_index(entry, headers, f"List route: {entry['name']}")
            except Exception as e:
                result['warning'] = f'Saved, but not added to the route list: {e}'
            return jsonify(result)
        else:
            return jsonify({
                'error': f'GitHub API error: {response.status_code}',
                'details': response.json()
            }), 500

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/links', methods=['POST'])
@limiter.limit("20 per hour")
def set_links():
    """Record the Komoot or Strava link of a route that is already listed."""
    data = request.get_json()
    route = next((r for r in load_routes() if r['file'] == data.get('file')), None)
    links = {k: link_id(data.get(k)) for k in ('komoot', 'strava') if link_id(data.get(k))}
    if not route or not links:
        return jsonify({'error': 'Pick a route and paste at least one link'}), 400
    try:
        add_to_index({'file': route['file'], **links},
                     {'Authorization': f'token {GITHUB_TOKEN}', 'Accept': 'application/vnd.github.v3+json'},
                     f"Link route: {route['name'].strip()}")
    except requests.RequestException as e:
        return jsonify({'error': f'Could not save the links: {e}'}), 502
    return jsonify({'success': True, 'saved': sorted(links)})


@app.errorhandler(429)
def too_many(e):
    return jsonify({'error': 'Too many requests. Please try again in a while.'}), 429


@app.route('/health')
def health():
    """Health check endpoint for Cloud Run."""
    return jsonify({'status': 'healthy', 'timestamp': datetime.utcnow().isoformat()})


if __name__ == '__main__':
    # For local development
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 8080)), debug=True)
