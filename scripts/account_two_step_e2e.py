"""Anyone - the platform superuser included - can turn on their own two-step sign-in from My account.

The Core never forces two-step sign-in on a platform superuser, so this is how the most powerful account protects
itself. Real HTTP, then a real browser (Spanish), against a stack started with STIR_MFA_ENABLED=true:

1. HTTP: the superuser turns it on (setup, code, one-time recovery codes); the next sign-in asks for a code; a
   current code completes it; turning it off asks for the password and a code.
2. Browser: from the avatar, My account shows the panel; the superuser turns it on through the rendered form with
   the key shown on screen, sees the recovery codes once, and the panel then says it is on.

Leaves the superuser with two-step sign-in off, so other scripts are not affected. STIR_TEST_URL (smoke.BASE).
"""
import base64
import hashlib
import hmac
import re
import struct
import time

from playwright.sync_api import expect, sync_playwright

from smoke import BASE, ROOT, request

SHELL = '/api/shell/v1'
EMAIL = 'admin@stir.test'


def totp(secret):
    key = base64.b32decode(secret.replace(' ', '').upper() + '=' * (-len(secret.replace(' ', '')) % 8))
    digest = hmac.new(key, struct.pack('>Q', int(time.time() // 30)), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f'{(struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7fffffff) % 1000000:06d}'


def fresh(secret, used):
    while (code := totp(secret)) in used:
        time.sleep(2)
    used.add(code)
    return code


def signed_in(password, secret=None, used=None):
    body = request(SHELL + '/auth/login', 'POST', {'email': EMAIL, 'password': password})
    if 'accessToken' in body:
        return body['accessToken'], False
    assert secret, 'a code was asked for unexpectedly'
    return request(SHELL + '/auth/mfa/verify', 'POST', {'challengeToken': body['challengeToken'], 'code': fresh(secret, used)})['accessToken'], True


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print('PASS: ' + name, flush=True)


def main():
    password = (ROOT / '.local/secrets/login_password').read_text().strip()
    token, asked = signed_in(password)
    check('the superuser starts without two-step sign-in', not asked and request(SHELL + '/me/mfa', token=token)['enabled'] is False)

    used = set()
    setup = request(SHELL + '/me/mfa/setup', 'POST', None, token)
    codes = request(SHELL + '/me/mfa/activate', 'POST', {'code': fresh(setup['secret'], used)}, token)['codes']
    check('the superuser turns it on and gets one-time recovery codes', len(codes) >= 8)
    login = request(SHELL + '/auth/login', 'POST', {'email': EMAIL, 'password': password})
    check('from then on the superuser\'s sign-in asks for a code', 'accessToken' not in login and login.get('challengeToken'))
    token, asked = signed_in(password, setup['secret'], used)
    check('a current code completes it', asked and token)
    wrong = request(SHELL + '/me/mfa/disable', 'POST', {'password': password, 'code': '000000'}, token, 403)
    check('turning it off with a wrong code is refused without ending the session', wrong.get('code') == 'INVALID_TOTP')
    request(SHELL + '/me/mfa/disable', 'POST', {'password': password, 'code': fresh(setup['secret'], used)}, token, 204)
    check('turning it off asks for the password and a code; then sign-in is password-only again', not signed_in(password)[1])

    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_context(locale='es-ES', viewport={'width': 1280, 'height': 900}).new_page()
        page.set_default_timeout(30000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            page.goto(BASE)
            page.locator('input[type=email]').fill(EMAIL); page.locator('input[type=password]').fill(password)
            page.locator('button[type=submit]').click()
            page.get_by_test_id('nav-account').click()
            panel = page.get_by_test_id('account-mfa')
            expect(panel.get_by_test_id('account-mfa-off')).to_be_visible()
            panel.get_by_test_id('account-mfa-enable').click()
            secret = panel.get_by_test_id('account-mfa-secret').inner_text()
            panel.get_by_test_id('account-mfa-code').fill(fresh(secret, set()))
            panel.get_by_test_id('account-mfa-activate').click()
            expect(panel.get_by_test_id('account-mfa-recovery-codes').locator('li').first).to_be_visible()
            assert panel.get_by_test_id('account-mfa-recovery-codes').locator('li').count() >= 8
            panel.get_by_test_id('account-mfa-recovery-saved').check()
            panel.get_by_test_id('account-mfa-done').click()
            expect(panel.get_by_test_id('account-mfa-on')).to_contain_text('Activado desde')
            check('in the browser, My account lets the superuser turn it on and shows the recovery codes once', True)
        finally:
            browser.close()
        used = set()
        token, _ = signed_in(password, re.sub(r'\s', '', secret), used)
        request(SHELL + '/me/mfa/disable', 'POST', {'password': password, 'code': fresh(re.sub(r'\s', '', secret), used)}, token, 204)
    assert not errors, errors
    print('ACCOUNT TWO-STEP SIGN-IN E2E: PASS')


if __name__ == '__main__':
    main()
