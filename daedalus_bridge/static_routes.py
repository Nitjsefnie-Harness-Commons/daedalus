"""Dashboard static serving behind `GET /dashboard[/<asset>]`."""
from daedalus_bridge.route_answer import BytesAnswer
from daedalus_bridge import path_safety


# The page holds the bridge token and drives the browser, so another origin
# framing it would overlay those controls. frame-ancestors governs;
# X-Frame-Options is for anything that predates CSP. Sent on assets too.
DASHBOARD_HEADERS = (
    ('Content-Security-Policy', "frame-ancestors 'none'"),
    ('X-Frame-Options', 'DENY'),
)

_MIME_MAP = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.woff2': 'font/woff2',
}


def dashboard_asset(dashboard_dir, path):
    rel = path[len('/dashboard'):].lstrip('/')
    if not rel:
        rel = 'index.html'
    if any(path_safety.unsafe_component(part) for part in rel.split('/')):
        return 400, {'error': 'bad path'}
    try:
        target = path_safety.under(dashboard_dir, *rel.split('/'))
    except (ValueError, OSError):
        return 400, {'error': 'bad path'}
    if not target.is_file():
        return 404, {'error': 'not found'}
    mime = _MIME_MAP.get(target.suffix.lower(), 'application/octet-stream')
    try:
        data = target.read_bytes()
    except OSError:
        return 500, {'error': 'dashboard storage failure'}
    return BytesAnswer(data, mime, DASHBOARD_HEADERS)
