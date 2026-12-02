"""Two-step sign-in (TOTP) on a STIR deployment with STIR_MFA_ENABLED=true (DEPLOYMENT.md, "Two-step sign-in").

Real HTTP against the Shell's public contracts. A workspace that requires it makes its members set up an
authenticator on their next sign-in (with one-time recovery codes), then asks for a code every time; a wrong code
is refused. The platform superuser is exempt from the forced setup (an IDAX Core rule). Requiring it for the
synthetic workspace is one SQL update of its mfa_required flag, as no public API sets it.

STIR_TEST_URL (smoke.BASE), STIR_COMPOSE_PROJECT (multitenant.sql). Exit code 1 on failure.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
import uuid

from multitenant import sql
from smoke import ROOT, request

SHELL = '/api/shell/v1'


def totp(secret, at=None):
    key = base64.b32decode(secret.upper() + '=' * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack('>Q', int((at or time.time()) // 30)), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f'{(struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff) % 1000000:06d}'


def fresh_code(secret, used):
    """The Core refuses a time step already used: wait for the next one when needed."""
    while True:
        code = totp(secret)
        if code not in used:
            used.add(code)
            return code
        time.sleep(2)


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print('PASS: ' + name, flush=True)


def main():
    admin_password = (ROOT / '.local/secrets/login_password').read_text().strip()
    admin = request(SHELL + '/auth/login', 'POST', {'email': 'admin@stir.test', 'password': admin_password})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    email, password = f'owner-{suffix}@stir.test', secrets.token_urlsafe(18)
    tenant = request(SHELL + '/platform/tenants', 'POST', {'tenantCode': 'mfa-' + suffix, 'tenantName': 'Two-step ' + suffix,
        'adminEmail': email, 'adminDisplayName': 'Owner', 'adminPassword': password}, admin, 201)['id']
    login = lambda: request(SHELL + '/auth/login', 'POST', {'email': email, 'password': password})
    check('without the requirement, signing in gives a session directly', 'accessToken' in login())

    sql(f"update idax_core.tenant set mfa_required=true where tenant_id='{tenant}';")
    body = login()
    check('once the workspace requires it, the next sign-in asks to set up an authenticator (no session yet)',
          'accessToken' not in body and body.get('setupToken'))
    setup = request(SHELL + '/auth/mfa/setup-required/start', 'POST', {'setupToken': body['setupToken']})
    check('setup gives the secret once, for an authenticator app', setup['otpauthUri'].startswith('otpauth://totp/'))
    used = set()
    activated = request(SHELL + '/auth/mfa/setup-required/activate', 'POST', {'setupToken': body['setupToken'], 'code': fresh_code(setup['secret'], used)})
    check('a correct code activates it and shows the one-time recovery codes',
          len(activated['recoveryCodes']) >= 8 and activated['session']['accessToken'])

    challenge = login()
    check('from then on every sign-in asks for a code', 'accessToken' not in challenge and challenge.get('challengeToken'))
    refused = request(SHELL + '/auth/mfa/verify', 'POST', {'challengeToken': challenge['challengeToken'], 'code': '000000'}, expected=(400, 401))
    check('a wrong code is refused', refused.get('code') == 'INVALID_TOTP')
    session = request(SHELL + '/auth/mfa/verify', 'POST', {'challengeToken': challenge['challengeToken'], 'code': fresh_code(setup['secret'], used)})
    check('the right code completes the sign-in', session.get('accessToken'))

    check('the platform superuser is exempt from the forced setup (IDAX Core rule)',
          'accessToken' in request(SHELL + '/auth/login', 'POST', {'email': 'admin@stir.test', 'password': admin_password}))
    print('TWO-STEP SIGN-IN E2E: PASS')


if __name__ == '__main__':
    main()
