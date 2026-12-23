"""Real browser proof of identity verification (stir-doc IDENTITY_VERIFICATION.md): the authority names a reviewer and an
administrator, who switches it on; a member reads the consent and sends their pictures (some from a file, one from the
camera); the reviewer sees them, approves, and they are gone; the member is verified and others see only the badge.
Rules: identity_e2e.py. Needs the identity overlay on an isolated project.
"""
import os
import pathlib
import random
import tempfile
import uuid

from playwright.sync_api import expect, sync_playwright

from credit_floor_e2e import AUTHORITY, MEMBER
from identity_e2e import files, fresh, specimens
from marketplace_browser_smoke import make_login
from multitenant import sql
from smoke import BASE, ROOT, request


def main():
    pictures = specimens(random.randrange(10_000_000, 99_999_999))
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test', 'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('id-b-{suffix}','Identity Browser {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Local browser test', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    boss, member = role('authority', AUTHORITY), role('member', MEMBER)
    logins = {name: make_login(admin, tenant, boss if name == 'marta' else member, name, suffix) for name in ('marta', 'rosa', 'ana', 'pedro')}
    people = {name: request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], login))) for name, login in logins.items()}
    sql(f"update idax_core.tenant_user set role='owner' where tenant_id='{tenant}' and user_id='{people['marta']['user']['id']}';")
    base = f'/api/stir/tenants/{tenant}'
    for name, person in people.items(): request(base+'/participants/me', 'PUT', {'displayName': name.title()+' '+suffix}, person['accessToken'])
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': 'Identity '+suffix, 'unitCode': 'IDB', 'unitScale': 0}, people['marta']['accessToken'])
    before = len(files())

    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.environ.get('STIR_E2E_BROWSER') or None, headless=True, args=['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'])
        errors = []
        try:
            def signed_in(name, path):
                page = browser.new_context(locale='en-GB', permissions=['camera']).new_page(); page.set_default_timeout(30000); page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(BASE)
                page.locator('input[type=email]').fill(logins[name][0]); page.locator('input[type=password]').fill(logins[name][1])
                page.locator('button[type=submit]').click()
                page.locator('.module-card').filter(has=page.get_by_role('heading', name='STIR', exact=True)).click()
                page.goto(BASE+path)
                return page

            # Marta, the community authority, names the roles; she takes administration herself and Rosa reviews.
            marta = signed_in('marta', '/stir/identity')
            expect(marta.get_by_test_id('identity-unavailable')).to_be_visible()
            marta.get_by_test_id('identity-manage').click()
            for name, wanted in (('rosa', ['KYC_REVIEWER']), ('marta', ['KYC_ADMIN', 'SECURITY_ADMIN'])):
                marta.get_by_test_id('identity-person').fill(people[name]['user']['id'])
                for r in wanted: marta.get_by_test_id('identity-role-'+r).check()
                marta.get_by_test_id('identity-save-roles').click()
                expect(marta.get_by_test_id('identity-operators')).to_contain_text(name.title()+' '+suffix)
            marta.get_by_test_id('identity-enabled').check()
            expect(marta.get_by_test_id('identity-automatic')).not_to_be_checked()
            marta.get_by_test_id('identity-save-settings').click()
            expect(marta.get_by_role('status').filter(has_text='Done.')).to_be_visible()

            # Ana verifies: nothing starts without her agreement.
            ana = signed_in('ana', '/stir/profile')
            ana.get_by_test_id('profile-identity').click()
            expect(ana.get_by_test_id('identity-assurance')).to_have_text('Not verified')
            expect(ana.get_by_test_id('identity-begin')).to_be_disabled()
            ana.get_by_test_id('identity-consent').check(); ana.get_by_test_id('identity-begin').click()
            def send(kind, picture):
                path = pathlib.Path(folder) / f'{kind}.jpg'; path.write_bytes(fresh(picture))
                capture = ana.get_by_test_id('identity-capture-'+kind); expect(capture).to_be_visible()
                capture.get_by_test_id('identity-file').set_input_files(str(path))
                expect(capture).to_have_count(0, timeout=60000)
            send('DOCUMENT_FRONT', pictures['card0']['front']); send('DOCUMENT_BACK', pictures['card0']['back'])
            # The camera opens and closes; its test pattern shows no face, so the picture that counts comes from a file.
            capture = ana.get_by_test_id('identity-capture-SELFIE')
            capture.get_by_role('button', name='Open the camera').click(); expect(capture.get_by_test_id('identity-shoot')).to_be_visible()
            assert ana.evaluate("document.querySelector('.stir-identity-video').srcObject.getTracks().length") == 1
            send('SELFIE', pictures['holder']['selfie'])
            left = 'YOUR left' in ana.get_by_test_id('identity-capture-SELFIE_CHALLENGE').inner_text()
            send('SELFIE_CHALLENGE', pictures['holder']['left' if left else 'right'])
            expect(ana.get_by_test_id('identity-status')).to_contain_text('is reviewing it', timeout=120000)
            assert len(files()) == before + 4

            # Rosa opens it, sees the four pictures, and decides; then they are gone.
            rosa = signed_in('rosa', '/stir/identity/manage')
            expect(rosa.get_by_test_id('identity-settings')).to_have_count(0); expect(rosa.get_by_test_id('identity-security')).to_have_count(0)
            rosa.get_by_test_id('identity-take').click()
            for kind in ('DOCUMENT_FRONT', 'DOCUMENT_BACK', 'SELFIE', 'SELFIE_CHALLENGE'): expect(rosa.get_by_test_id('review-picture-'+kind)).to_be_visible()
            assert people['ana']['user']['id'] not in rosa.content() and 'Ana '+suffix not in rosa.get_by_test_id('identity-reviews').inner_text()
            rosa.get_by_test_id('identity-decide').click()
            expect(rosa.get_by_role('status').filter(has_text='Decision recorded')).to_be_visible()
            assert len(files()) == before

            ana.reload()
            expect(ana.get_by_test_id('identity-assurance')).to_have_text('Document and person checked')
            pedro = signed_in('pedro', '/stir/participants/'+people['ana']['user']['id'])
            expect(pedro.get_by_test_id('identity-badge')).to_contain_text('Verified identity')
            marta.reload()
            expect(marta.get_by_test_id('identity-retention')).to_contain_text('Deletion is up to date')
            expect(marta.get_by_test_id('identity-record')).to_have_count(1)
            assert 'Ana '+suffix not in marta.get_by_test_id('identity-records').inner_text()

            # A requirement, seen by someone who does not meet it.
            requirements = marta.get_by_test_id('identity-requirements'); requirements.locator('summary').first.click()
            marta.get_by_test_id('identity-rule-LISTING_PUBLISH').select_option('IA2'); marta.get_by_test_id('identity-why').fill('We want to know there is a person behind')
            marta.get_by_test_id('identity-save-requirements').click()
            expect(requirements).to_contain_text('Publish a listing: Document checked')
            pedro.goto(BASE+'/stir/new'); pedro.get_by_label('Title').first.fill('Bread'); pedro.get_by_label('Description').first.fill('Two loaves')
            pedro.locator('form.stir-form button[type=submit]').first.click()
            expect(pedro.get_by_role('alert').first).to_contain_text('asks for a verified identity')

            # Ana changes her mind.
            ana.on('dialog', lambda dialog: dialog.accept()); ana.get_by_test_id('identity-erase').click()
            expect(ana.get_by_test_id('identity-assurance')).to_have_text('Not verified')
            pedro.goto(BASE+'/stir/participants/'+people['ana']['user']['id']); expect(pedro.get_by_role('heading', name='Ana '+suffix)).to_be_visible()
            expect(pedro.get_by_test_id('identity-badge')).to_have_count(0)
            assert not errors, errors
        finally:
            browser.close()
    print('PASS BROWSER IDENTITY VERIFICATION: roles named and verification switched on; consent, documents, camera and pictures; one reviewer sees them and decides; '
          'verified, with only a badge for others; a requirement explains itself; erased on request.')

if __name__ == '__main__':
    main()
