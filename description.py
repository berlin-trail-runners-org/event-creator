"""Turn a template from the config sheet into event text."""

import re
from datetime import datetime
from urllib.parse import quote

PLACEHOLDER = re.compile(r'\{(\w+)\}')
OPTIONAL = re.compile(r'\[([^\[\]]*)\]')


def render(template, values):
    """Fill {placeholders}. A [bracketed part] is dropped when a placeholder inside it is empty."""
    unknown = sorted(set(PLACEHOLDER.findall(template)) - values.keys())
    if unknown:
        raise ValueError('The template uses unknown placeholder(s): '
                         + ', '.join('{%s}' % u for u in unknown))

    def optional(match):
        return match[1] if all(values[k] for k in PLACEHOLDER.findall(match[1])) else ''

    text = PLACEHOLDER.sub(lambda m: str(values[m[1]]), OPTIONAL.sub(optional, template))
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def links(route, repo, branch, folder):
    """The route's title followed by whichever of its three links exist."""
    if not route:
        return ''
    path = f"{folder}/{route['file']}" if folder else route['file']
    urls = [
        route.get('strava') and f"https://www.strava.com/routes/{route['strava']}",
        route.get('komoot') and f"https://www.komoot.com/tour/{route['komoot']}",
        f"https://github.com/{repo}/blob/{branch}/{quote(path)}",
    ]
    return '\n'.join([route['file'].removesuffix('.gpx')] + [f'•\n{u}' for u in urls if u])


def values_for(route, early_exit, when, fields, repo, branch, folder):
    """Everything a template may reference: the lead's answers plus what the route gives us."""
    start = datetime.fromisoformat(when)
    return {
        **{k: str(v).strip() for k, v in fields.items()},
        'date': f"{start:%A}, {start.day} {start:%B %Y}",
        'meeting_time': f"{start:%H:%M}",
        'distance': f"{route['distance_km']}km",
        'ascent': f"+{route['elevation_m']}",
        'route_links': links(route, repo, branch, folder),
        'early_exit_distance': f"{early_exit['distance_km']}km" if early_exit else '',
        'early_exit_links': links(early_exit, repo, branch, folder),
    }
