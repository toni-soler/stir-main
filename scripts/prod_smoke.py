"""Read-only post-deploy check for a production site.

smoke.py creates a role, a participant and a listing: right for a disposable development stack, wrong for a real
community. This check signs no one in and writes nothing; it only confirms that the deployed site answers the way a
healthy one does: the services are ready, the page and the module bundles load, and protected routes refuse callers
without a valid session.

Target: STIR_TEST_URL, or STIR_PUBLIC_BASE_URL from .env.

Usage: python scripts/prod_smoke.py
"""
from pathlib import Path
import os
import re
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def env_value(key):
    env = ROOT / '.env'
    if not env.exists():
        return ''
    for line in env.read_text(encoding='utf-8').splitlines():
        if line.startswith(key + '='):
            return line.split('=', 1)[1].strip().strip('"').strip("'")
    return ''


def base_url():
    base = os.environ.get('STIR_TEST_URL') or env_value('STIR_PUBLIC_BASE_URL')
    if not base:
        raise SystemExit('Set STIR_TEST_URL or STIR_PUBLIC_BASE_URL in .env.')
    return base.rstrip('/')


def get(base, path, token=None):
    """GET only: this check never sends a body or any other method."""
    headers = {'Accept': '*/*'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    request = urllib.request.Request(base + path, headers=headers, method='GET')
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def expect(base, path, statuses, token=None):
    status, body = get(base, path, token)
    if status not in statuses:
        raise AssertionError(f'GET {path}: expected {statuses}, got {status}; {body[:200]!r}')
    return body


def main():
    base = base_url()
    expect(base, '/actuator/health/readiness', (200,))
    page = expect(base, '/', (200,)).decode('utf-8', 'replace')
    bundles = re.findall(r'/assets/[^"\']+\.js', page)
    if not bundles:
        raise AssertionError('GET /: no application bundle referenced')
    for bundle in bundles:
        expect(base, bundle, (200,))
    expect(base, '/logo-horizontal-sidebar.svg', (200,))
    # A browser reload of any page (Shell or STIR) gets the application, never a 403.
    for path in ('/users', '/roles', '/alerts', '/modules', '/account', '/stir'):
        if b'/assets/' not in expect(base, path, (200,)):
            raise AssertionError(f'GET {path}: reload did not return the application page')
    # Protected routes refuse anonymous and forged callers.
    # The Shell answers 403 to a caller without a session (no login entry point); STIR's API answers 401.
    tenant = '00000000-0000-0000-0000-000000000000'
    for path, refused in (('/api/shell/v1/me/mfa', (401, 403)), ('/api/shell/v1/tenants', (401, 403)),
                          (f'/api/stir/tenants/{tenant}/listings', (401,))):
        expect(base, path, refused)
        expect(base, path, refused, token='not-a-session')
    print(f'PASS (read-only): {base} ready, page and {len(bundles)} bundle(s) load, page reloads work, protected routes refuse anonymous and forged callers.')


if __name__ == '__main__':
    main()
