# Berlin Trail Runners - Event Creator

A small web app that walks a running lead from "I want to organise a run" to a
ready-to-paste event pack: description, short version and watermarked photo.

## What a lead does

1. Picks their name and a route. The route is drawn on a map, and its early
   exit is offered when one exists. New routes are added on the `/namer` page.
2. Enters the event name, date and time, and chooses a photo. The photo is
   cropped square and watermarked in the browser.
3. Fills in the details the route cannot know: meeting point, finish, post-run.
4. Checks and edits the drafted description.
5. Copies the text, downloads the photo, or has the whole pack emailed to them.

## Where things live

| What | Where |
|---|---|
| Routes and their links | `routes.json` and the GPX files in the routes repository |
| Leads, text templates, form fields, per-route defaults | A private Google Sheet |
| Passphrase, mail password, tokens | Environment variables, never the sheet |

### The config sheet

Four tabs, each with a header row. `config.example.json` shows every tab with
placeholder content and can be imported as a starting point.

| Tab | Columns | Purpose |
|---|---|---|
| `leads` | `name`, `email`, `ntfy_topic` | Who can receive a pack. `ntfy_topic` is optional. |
| `text` | `key`, `value` | Templates and defaults. `description` and `strava_blurb` are required. |
| `fields` | `key`, `label`, `default`, `hint` | The questions on the details step. |
| `routes` | `file`, then any field keys | Answers to prefill for a given route. |

Templates use `{placeholders}`. Any `key` from the `fields` tab works, plus
`{date}`, `{meeting_time}`, `{distance}`, `{ascent}`, `{route_links}`,
`{early_exit_distance}` and `{early_exit_links}`. Text in `[square brackets]`
is dropped when a placeholder inside it is empty, which is how the early-exit
and post-run lines disappear when they do not apply.

To let leads pick the event photo from a Google Drive folder, put the folder's
link in the `text` tab under the key `photo_folder` and share the folder
(Viewer) with the app's service account. The photos must sit directly in that
folder; the newest 300 are offered. Leave the value empty to offer upload only.

To avoid repeats, add a second folder's link under `photo_used_folder` and make
the service account an Editor on both folders. A photo from the club folder is
then moved there once a lead downloads it or has the pack emailed.

The app re-reads the sheet every five minutes. If the sheet is missing
something the app needs, the lead sees which tab or key is the problem.

## Running locally

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
cp .env.example .env    # then fill it in; CONFIG_FILE=config.example.json works without a sheet
venv/bin/python app.py  # http://localhost:8080
venv/bin/python test_event.py && venv/bin/python test_route_entry.py
```

## Deploying

`./deploy.sh` builds the app and deploys it to Cloud Run, using the settings in
`.env`. The passphrase, mail password and GitHub token go into Secret Manager;
the key that signs the login cookie is generated on the first deploy and kept.
After the first deploy, share the config sheet (Viewer) with the service
account address the script prints.

The GitHub token expires. From 30 days before, the app emails the club address
a reminder; to renew, regenerate the token, update `.env` and run the script again.

## Privacy

Photos are watermarked in the browser. An uploaded photo only reaches the
server when the lead asks for the pack by email. A photo picked from the club's
Drive folder is passed through the server on its way to the browser. Neither
is stored there. Lead email addresses stay on the server and are never sent to
the browser.

© 2026 Berlin Trail Runners
