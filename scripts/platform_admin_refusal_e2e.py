"""A platform administrator is told, clearly, that they cannot act inside STIR (V17), and members are unaffected.

1. HTTP: the superuser's write is refused with 403 PLATFORM_ADMIN_NOT_PARTICIPANT - never a 500 - and the same
   write by the workspace's ordinary owner succeeds.
2. Browser (Spanish): the superuser sees the notice under the STIR tabs; a member does not.

Isolated synthetic workspace, STIR_TEST_URL (smoke.BASE); no JavaScript page error is tolerated.
"""
import secrets
import uuid

from playwright.sync_api import expect, sync_playwright

from smoke import BASE, ROOT, request

SHELL = '/api/shell/v1'


def main():
    admin_password = (ROOT / '.local/secrets/login_password').read_text().strip()
    admin = request(SHELL + '/auth/login', 'POST', {'email': 'admin@stir.test', 'password': admin_password})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    name, email, password = 'Refusal ' + suffix, f'owner-{suffix}@stir.test', secrets.token_urlsafe(18)
    tenant = request(SHELL + '/platform/tenants', 'POST', {'tenantCode': 'refusal-' + suffix, 'tenantName': name,
        'adminEmail': email, 'adminDisplayName': 'Owner', 'adminPassword': password}, admin, 201)['id']
    stir = f'/api/stir/tenants/{tenant}'
    owner = request(SHELL + '/auth/login', 'POST', {'email': email, 'password': password})['accessToken']

    refused = request(stir + '/participants/me', 'PUT', {'displayName': 'Platform admin'}, admin, 403)
    assert str(refused.get('message', '')).startswith('PLATFORM_ADMIN_NOT_PARTICIPANT: '), refused
    print('PASS: the platform administrator\'s write is refused with 403 PLATFORM_ADMIN_NOT_PARTICIPANT, not a 500')
    request(stir + '/participants/me', 'PUT', {'displayName': 'Owner ' + suffix}, owner)
    request(stir + '/listings', 'POST', {'direction': 'OFFER', 'title': 'Seeds ' + suffix, 'description': 'x', 'category': 'general',
                                         'resourceKind': 'physical'}, owner, 201)
    print('PASS: the workspace owner, who is not a platform administrator, completes the profile and publishes')

    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            for who, (login_email, login_password), shows in (('superuser', ('admin@stir.test', admin_password), True),
                                                             ('owner', (email, password), False)):
                page = browser.new_context(locale='es-ES', viewport={'width': 1280, 'height': 900}).new_page()
                page.set_default_timeout(30000)
                page.on('pageerror', lambda error, who=who: errors.append(f'{who}: {error}'))
                page.goto(BASE)
                page.locator('input[type=email]').fill(login_email); page.locator('input[type=password]').fill(login_password)
                page.locator('button[type=submit]').click()
                page.locator('.module-card').filter(has=page.get_by_role('heading', name='STIR', exact=True)).click()
                if not shows:  # the superuser is not a member of this workspace; the notice does not depend on it
                    page.locator('.surface > header select').first.select_option(label=name)
                expect(page.get_by_role('button', name='Marketplace', exact=True)).to_be_visible()
                notice = page.get_by_test_id('platform-admin-notice')
                if shows:
                    expect(notice).to_contain_text('cuenta de administración de la plataforma')
                else:
                    expect(notice).to_have_count(0)
                page.context.close()
            print('PASS: the superuser sees the notice under the STIR tabs; the owner does not')
        finally:
            browser.close()
    assert not errors, errors
    print('PLATFORM ADMIN REFUSAL E2E: PASS')


if __name__ == '__main__':
    main()
