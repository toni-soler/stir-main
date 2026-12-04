"""An administrator resets a member's two-step verification, confirming with their own password and code.

Runs against an isolated stack started with two-step sign-in on and the test-only mailbox overlay:
  STIR_MFA_ENABLED=true docker compose -p <project> -f compose.yml -f deploy/compose.mail-sink.yml up -d --build --wait
STIR_TEST_URL (smoke.BASE) is the stack; STIR_MAILPIT_URL (default http://127.0.0.1:8025) its Mailpit API.

1. HTTP: a workspace administrator (with their own two-step verification) and members who turned theirs on; the list
   says who has it. A reset is refused for one's own account, for the platform superuser, with a wrong password and
   with a wrong code; with the right password and a fresh code it goes through, the list shows it off, the member is
   told by email in their language (French) who did it, and signs in without a code.
2. HTTP: the membership type is Member, Administrator or Owner; anything else is refused. A workspace administrator
   who is not the platform superuser sees, sets and changes members' languages (row-level security on preferences).
3. Browser (Spanish): the administrator resets another member from the users list (the key on the row): the dialog
   asks for their password and code, the list then says it is off and the key is gone.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

from smoke import BASE, ROOT, request

SHELL = '/api/shell/v1'
MAILPIT = os.environ.get('STIR_MAILPIT_URL', 'http://127.0.0.1:8025').rstrip('/')
USED = {}


def totp(secret):
    key = base64.b32decode(secret.replace(' ', '').upper() + '=' * (-len(secret.replace(' ', '')) % 8))
    digest = hmac.new(key, struct.pack('>Q', int(time.time() // 30)), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f'{(struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff) % 1000000:06d}'


def fresh(secret):
    """A code not used yet for this secret: each time-step is accepted only once."""
    used = USED.setdefault(secret, set())
    while (code := totp(secret)) in used:
        time.sleep(2)
    used.add(code)
    return code


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print('PASS: ' + name, flush=True)


def sign_in(email, password, secret=None):
    body = request(SHELL + '/auth/login', 'POST', {'email': email, 'password': password})
    if 'accessToken' in body:
        return body
    assert secret and body.get('challengeToken'), f'unexpected sign-in step for {email}: {body.get("status")}'
    return request(SHELL + '/auth/mfa/verify', 'POST', {'challengeToken': body['challengeToken'], 'code': fresh(secret)})


def turn_on_two_step(token):
    setup = request(SHELL + '/me/mfa/setup', 'POST', None, token)
    request(SHELL + '/me/mfa/activate', 'POST', {'code': fresh(setup['secret'])}, token)
    return setup['secret']


def mailpit(path):
    with urllib.request.urlopen(MAILPIT + path, timeout=15) as response:
        return json.loads(response.read())


def email_to(address, subject_part, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for found in mailpit('/api/v1/search?query=' + urllib.request.quote(f'to:"{address}"')).get('messages', []):
            if subject_part in found.get('Subject', ''):
                return mailpit('/api/v1/message/' + found['ID'])
        time.sleep(2)
    raise AssertionError(f'no "{subject_part}" email reached {address}')


def main():
    root = sign_in('admin@stir.test', (ROOT / '.local/secrets/login_password').read_text().strip())
    token, tenant, superuser_id = root['accessToken'], root['tenants'][0]['id'], root['user']['id']
    users = f'{SHELL}/tenants/{tenant}/users'
    suffix = secrets.token_hex(3)

    def member(name, membership='user', language=None):
        email, password = f'{name}-{suffix}@stir.test', f'{name.title()}-' + secrets.token_urlsafe(12)
        created = request(users, 'POST', {'email': email, 'subject': email, 'displayName': f'{name.title()} {suffix}', 'authProvider': 'local',
                                          'role': membership, 'enabled': True, 'password': password, 'language': language}, token, expected=(200, 201))
        return created['userId'], email, password

    boss_id, boss_email, boss_password = member('boss', 'admin', 'es')
    administrator = next(role for role in request(f'{SHELL}/tenants/{tenant}/roles', token=token) if role['key'] == 'admin')
    request(f'{SHELL}/tenants/{tenant}/roles/users/{boss_id}', 'PUT', {'roleIds': [administrator['id']]}, token, expected=(200, 204))
    ann_id, ann_email, ann_password = member('ann', language='fr')
    cai_id, cai_email, cai_password = member('cai', language='es')

    boss_secret = turn_on_two_step(sign_in(boss_email, boss_password)['accessToken'])
    turn_on_two_step(sign_in(ann_email, ann_password)['accessToken'])
    turn_on_two_step(sign_in(cai_email, cai_password)['accessToken'])
    boss = sign_in(boss_email, boss_password, boss_secret)['accessToken']

    listed = {row['userId']: row for row in request(users, token=boss)}
    check('the list says who has two-step verification on', listed[ann_id]['mfaActive'] and listed[boss_id]['mfaActive'])
    check('a workspace administrator (not the platform superuser) sees each member's language',
          listed[ann_id]['language'] == 'fr' and listed[cai_id]['language'] == 'es')
    dee_email = f'dee-{suffix}@stir.test'
    dee = request(users, 'POST', {'email': dee_email, 'subject': dee_email, 'displayName': 'Dee', 'authProvider': 'local', 'role': 'user',
                  'enabled': True, 'password': 'Dee-' + secrets.token_urlsafe(12), 'language': 'de'}, boss, expected=(200, 201))
    request(f'{users}/{dee["userId"]}', 'PUT', {'email': dee_email, 'subject': dee_email, 'displayName': 'Dee', 'authProvider': 'local',
            'role': 'user', 'enabled': True, 'language': 'it'}, boss)
    check('the workspace administrator creates a member in German and changes it to Italian',
          dee['language'] == 'de' and next(r for r in request(users, token=boss) if r['userId'] == dee['userId'])['language'] == 'it')

    def reset(user_id, password, code, expected):
        return request(f'{users}/{user_id}/mfa/reset', 'POST', {'password': password, 'code': code}, boss, expected=expected)

    check('one\'s own is refused (that is My account)', reset(boss_id, boss_password, '000000', 409).get('message') == 'MFA_RESET_SELF')
    check('the platform superuser\'s is refused', reset(superuser_id, boss_password, '000000', (404, 409)).get('message') in ('MFA_RESET_SUPERUSER', 'USER_NOT_FOUND'))
    check('a wrong password is refused', reset(ann_id, 'not-my-password', fresh(boss_secret), 403).get('message') == 'CURRENT_PASSWORD_INCORRECT')
    check('a wrong code is refused', reset(ann_id, boss_password, '000000', 403).get('message') == 'INVALID_TOTP')
    check('nothing was reset by the refusals', next(r for r in request(users, token=boss) if r['userId'] == ann_id)['mfaActive'])

    reset(ann_id, boss_password, fresh(boss_secret), 204)
    check('with the password and a fresh code it is reset and the list says so',
          not next(r for r in request(users, token=boss) if r['userId'] == ann_id)['mfaActive'])
    notice = email_to(ann_email, 'validation en deux étapes')
    html = notice.get('HTML', '')
    check('the member is told by email, in French, who reset it',
          notice['Subject'] == 'Votre validation en deux étapes sur Mailbox Test Market a été réinitialisée'
          and f'<strong>Boss {suffix}</strong> a réinitialisé votre validation en deux étapes' in html and 'Si vous ne l' in html)
    after = request(SHELL + '/auth/login', 'POST', {'email': ann_email, 'password': ann_password})
    check('the member signs in without a code (or is asked to set it up again)',
          'accessToken' in after or after.get('status') == 'MFA_SETUP_REQUIRED')

    odd = request(users, 'POST', {'email': f'odd-{suffix}@stir.test', 'subject': f'odd-{suffix}@stir.test', 'displayName': 'Odd',
                  'authProvider': 'local', 'role': 'stir_electorate', 'enabled': True, 'password': 'Odd-' + secrets.token_urlsafe(12)}, token, expected=400)
    check('a membership type other than Member, Administrator or Owner is refused', odd.get('message') == 'INVALID_MEMBERSHIP')

    errors = []
    shots = os.environ.get('STIR_SHOTS')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_context(locale='es-ES', viewport={'width': 1440, 'height': 1000}).new_page()
        page.set_default_timeout(30000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            page.goto(BASE)
            page.locator('input[type=email]').fill(boss_email)
            page.locator('input[type=password]').fill(boss_password)
            page.locator('button[type=submit]').click()
            page.get_by_test_id('mfa-code').fill(fresh(boss_secret))
            page.get_by_test_id('mfa-submit').click()
            page.locator('aside nav button[title="Usuarios"]').click()
            cai_row = page.locator('tr', has_text=cai_email)
            expect(cai_row.get_by_test_id('user-mfa-state')).to_have_text('Activado')
            expect(page.locator('tr', has_text=boss_email).get_by_test_id('user-mfa-reset')).to_have_count(0)
            cai_row.get_by_test_id('user-mfa-reset').click()
            dialog = page.get_by_test_id('mfa-reset-dialog')
            expect(dialog).to_contain_text('Restablecer el acceso en dos pasos')
            dialog.get_by_test_id('mfa-reset-password').fill(boss_password)
            dialog.get_by_test_id('mfa-reset-code').fill(fresh(boss_secret))
            if shots: page.screenshot(path=os.path.join(shots, 'mfa-reset-dialog.png'))
            dialog.get_by_test_id('mfa-reset-submit').click()
            expect(page.get_by_role('status')).to_contain_text('Se le ha avisado por correo')
            expect(cai_row.get_by_test_id('user-mfa-state')).to_have_text('No activado')
            expect(cai_row.get_by_test_id('user-mfa-reset')).to_have_count(0)
            if shots: page.screenshot(path=os.path.join(shots, 'mfa-reset-done.png'))
            cai_row.get_by_role('button', name='Editar').click()
            membership = page.get_by_test_id('user-membership')
            expect(membership.locator('option')).to_have_count(3)
            if shots: page.screenshot(path=os.path.join(shots, 'membership-type.png'))
        finally:
            browser.close()
    assert not errors, errors
    check('in the browser the key on a row resets that member after the administrator\'s password and code', True)
    email_to(cai_email, 'acceso en dos pasos')
    check('the second member is told too, in Spanish', True)
    print('MEMBER MFA RESET E2E: PASS')


if __name__ == '__main__':
    main()
