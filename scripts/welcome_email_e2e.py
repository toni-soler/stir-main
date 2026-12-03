"""Creating a LOCAL user emails them a temporary password, which they change from My account.

Runs against an isolated stack started with the test-only mailbox overlay:
  docker compose -p <project> -f compose.yml -f deploy/compose.mail-sink.yml up -d --build --wait
STIR_TEST_URL (smoke.BASE) is the stack; STIR_MAILPIT_URL (default http://127.0.0.1:8025) its Mailpit API.

1. HTTP: the form knows welcome emails are on; the superuser creates a user with no password; the welcome email
   reaches that address with the sign-in link and a temporary password, which signs in.
2. HTTP: changing the password with a wrong current one is refused (403) without ending the session; a short one is
   refused (400); the right one changes it; the old password no longer signs in, the new one does.
3. Browser (Spanish): the new user opens My account from the avatar, changes the password with the rendered form and
   sees the confirmation; the new password signs in.
4. Language: a user created in English gets the welcome email in English (with the English password path); the list
   shows their language; they change it to French themselves; signing in in a Spanish browser opens in French.
"""
import html as htmllib
import json
import os
import re
import secrets
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

from smoke import BASE, ROOT, request

SHELL = '/api/shell/v1'
MAILPIT = os.environ.get('STIR_MAILPIT_URL', 'http://127.0.0.1:8025').rstrip('/')
# The sign-in link the stack was started with (STIR_MAIL_LOGIN_URL, else STIR_PUBLIC_BASE_URL).
LOGIN_URL = os.environ.get('STIR_MAIL_LOGIN_URL') or os.environ.get('STIR_PUBLIC_BASE_URL') or BASE.rstrip('/')


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    print('PASS: ' + name, flush=True)


def mailpit(path):
    with urllib.request.urlopen(MAILPIT + path, timeout=15) as response:
        return json.loads(response.read())


def welcome_email(address, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        found = mailpit('/api/v1/search?query=' + urllib.request.quote(f'to:"{address}"'))
        if found.get('messages'):
            return mailpit('/api/v1/message/' + found['messages'][0]['ID'])
        time.sleep(2)
    raise AssertionError(f'no welcome email reached {address}')


def login(email, password, expected=200):
    return request(SHELL + '/auth/login', 'POST', {'email': email, 'password': password}, expected=expected)


def main():
    admin = login('admin@stir.test', (ROOT / '.local/secrets/login_password').read_text().strip())
    token, tenant = admin['accessToken'], admin['tenants'][0]['id']
    check('the user form knows welcome emails are on', request(f'{SHELL}/tenants/{tenant}/users/welcome-email', token=token)['enabled'] is True)

    email = f'welcome-{secrets.token_hex(4)}@stir.test'
    request(f'{SHELL}/tenants/{tenant}/users', 'POST', {'email': email, 'subject': email, 'displayName': 'Eva Welcome',
                                                        'authProvider': 'local', 'role': 'user', 'enabled': True}, token, expected=(200, 201))
    message = welcome_email(email)
    html = message.get('HTML', '')
    temporary = re.search(r'Contraseña temporal:</strong>\s*([^<\s]+)', html)
    check('the welcome email reaches the new address with the sign-in link and a temporary password',
          temporary and f'href="{LOGIN_URL}"' in html and [to['Address'] for to in message['To']] == [email])
    check('the email names the configured product in the subject and the heading, in its colour, and not IDAX',
          message.get('Subject') == 'Bienvenido a Mailbox Test Market' and 'color:#1f4a2c' in html
          and 'Bienvenido a Mailbox Test Market' in html and 'IDAX' not in html)
    temporary = htmllib.unescape(temporary.group(1))  # the email is HTML: & arrives as &amp;
    session = login(email, temporary)
    check('the temporary password signs in', session.get('accessToken'))
    me = session['accessToken']

    wrong = request(SHELL + '/me/password', 'POST', {'currentPassword': 'not-it', 'newPassword': 'a long enough one'}, me, 403)
    check('a wrong current password is refused without ending the session',
          wrong.get('code') == 'CURRENT_PASSWORD_INCORRECT' and request(SHELL + '/session', token=me) is not None)
    short = request(SHELL + '/me/password', 'POST', {'currentPassword': temporary, 'newPassword': 'short'}, me, 400)
    check('a password under 10 characters is refused', short.get('code') == 'PASSWORD_TOO_SHORT')
    chosen = 'Eva-' + secrets.token_urlsafe(12)
    request(SHELL + '/me/password', 'POST', {'currentPassword': temporary, 'newPassword': chosen}, me, 204)
    login(email, temporary, expected=401)
    check('after the change the temporary password no longer signs in and the new one does', login(email, chosen).get('accessToken'))

    # Removing a user only ends the membership: adding them back with an empty password would keep the old one and
    # send nothing, so it is refused; with a password it works.
    user_id = session['user']['id']
    request(f'{SHELL}/tenants/{tenant}/users/{user_id}', 'DELETE', token=token, expected=(200, 204))
    again = request(f'{SHELL}/tenants/{tenant}/users', 'POST', {'email': email, 'subject': email, 'displayName': 'Eva Again',
                    'authProvider': 'local', 'role': 'user', 'enabled': True}, token, expected=409)
    check('adding back a removed user with an empty password is refused', again.get('message') == 'USER_EXISTS_SET_PASSWORD')
    request(f'{SHELL}/tenants/{tenant}/users', 'POST', {'email': email, 'subject': email, 'displayName': 'Eva Welcome',
            'authProvider': 'local', 'role': 'user', 'enabled': True, 'password': 'Readded-' + secrets.token_urlsafe(9)}, token, expected=(200, 201))

    # A member's language: chosen on creation, it writes the welcome email; then it is theirs to change.
    ann = f'welcome-en-{secrets.token_hex(4)}@stir.test'
    bad = request(f'{SHELL}/tenants/{tenant}/users', 'POST', {'email': ann, 'subject': ann, 'displayName': 'Ann',
                  'authProvider': 'local', 'role': 'user', 'enabled': True, 'language': 'klingon'}, token, expected=400)
    check('an unknown language is refused before anything is created', bad.get('message') == 'UNSUPPORTED_LANGUAGE')
    created = request(f'{SHELL}/tenants/{tenant}/users', 'POST', {'email': ann, 'subject': ann, 'displayName': 'Ann English',
                      'authProvider': 'local', 'role': 'user', 'enabled': True, 'language': 'en-GB'}, token, expected=(200, 201))
    check('the new member is created with English as their language', created.get('language') == 'en')
    english = welcome_email(ann)
    english_html = english.get('HTML', '')
    ann_temporary = re.search(r'Temporary password:</strong>\s*([^<\s]+)', english_html)
    check('a member created in English gets the welcome email in English, with the English password path',
          english.get('Subject') == 'Welcome to Mailbox Test Market' and ann_temporary and 'Hello Ann English,' in english_html
          and 'My profile → Change password' in english_html and 'Contraseña' not in english_html)
    check('the users list shows each member\'s language',
          next(row for row in request(f'{SHELL}/tenants/{tenant}/users', token=token) if row['email'] == ann)['language'] == 'en')
    ann_password = htmllib.unescape(ann_temporary.group(1))
    ann_token = login(ann, ann_password)['accessToken']
    check('the member reads their own language', request(SHELL + '/me/language', token=ann_token).get('language') == 'en')
    request(SHELL + '/me/language', 'PUT', {'language': 'fr'}, ann_token)
    check('the member changes their own language and the administrator sees it',
          request(SHELL + '/me/language', token=ann_token).get('language') == 'fr'
          and next(row for row in request(f'{SHELL}/tenants/{tenant}/users', token=token) if row['email'] == ann)['language'] == 'fr')

    final = 'Eva-' + secrets.token_urlsafe(12)
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_context(locale='es-ES', viewport={'width': 1280, 'height': 900}).new_page()
        page.set_default_timeout(30000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            page.goto(BASE)
            page.locator('input[type=email]').fill(email)
            page.locator('input[type=password]').fill(chosen)
            page.locator('button[type=submit]').click()
            page.get_by_test_id('nav-account').click()
            panel = page.get_by_test_id('account-password')
            expect(panel.get_by_role('heading')).to_have_text('Cambiar contraseña')
            panel.get_by_test_id('account-password-current').fill(chosen)
            panel.get_by_test_id('account-password-new').fill(final)
            panel.get_by_test_id('account-password-repeat').fill(final)
            panel.get_by_test_id('account-password-submit').click()
            expect(panel.get_by_test_id('account-password-changed')).to_contain_text('Contraseña cambiada')
            expect(panel.get_by_test_id('account-password-current')).to_have_value('')
            # Ann's language is French: in a Spanish browser the Shell still opens in French after signing in.
            french = browser.new_context(locale='es-ES', viewport={'width': 1280, 'height': 900}).new_page()
            french.on('pageerror', lambda error: errors.append(str(error)))
            french.goto(BASE)
            french.locator('input[type=email]').fill(ann)
            french.locator('input[type=password]').fill(ann_password)
            french.locator('button[type=submit]').click()
            expect(french.locator('html')).to_have_attribute('lang', 'fr', timeout=30000)
            print('PASS: signing in opens the interface in the member\'s own language', flush=True)
        finally:
            browser.close()
    assert not errors, errors
    check('in the browser, My account changes the password and clears the fields; the new one signs in', login(email, final).get('accessToken'))
    print('WELCOME EMAIL, LANGUAGE AND PASSWORD CHANGE E2E: PASS')


if __name__ == '__main__':
    main()
