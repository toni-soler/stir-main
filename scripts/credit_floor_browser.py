"""Real browser proof of the credit limit screen (stir-doc CREDIT_FLOOR_POLICY.md): the community
authority opens /stir/credit-floor directly (a reload of the route), sees the platform default said to
be a default, sets the limit with a reason through the rendered form, and the page shows the policy
with its provenance and history; a plain member sees the same provenance but no form. The rules
behind it (bounds, refusals, osTRIS application, votes) are proven over HTTP by credit_floor_e2e.py.
"""
import uuid
from playwright.sync_api import sync_playwright, expect
from smoke import BASE, ROOT, request
from multitenant import sql
from marketplace_browser_smoke import make_login
from credit_floor_e2e import AUTHORITY, MEMBER

def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('credit-b-{suffix}','Credit Browser {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Local browser test', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    authority_login = make_login(admin, tenant, role('authority', AUTHORITY), 'authority', suffix)
    member_login = make_login(admin, tenant, role('member', MEMBER), 'member', suffix)
    authority = request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], authority_login)))
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{authority['user']['id']}';")
    request(f'/api/stir/tenants/{tenant}/economic/marketplace/bootstrap', 'POST',
        {'communityName': 'Credit '+suffix, 'unitCode': 'CRB', 'unitScale': 2}, authority['accessToken'])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        errors = []
        try:
            def open_credit_floor(credentials):
                page = browser.new_page(); page.set_default_timeout(30000); page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(BASE)
                page.locator('input[type=email]').fill(credentials[0]); page.locator('input[type=password]').fill(credentials[1])
                page.locator('button[type=submit]').click()
                page.locator('.module-card').filter(has=page.get_by_role('heading', name='STIR', exact=True)).click()
                page.goto(BASE+'/stir/credit-floor')  # a reload of the route itself, not a click inside the app
                expect(page.get_by_test_id('credit-floor-page')).to_be_visible()
                return page

            page = open_credit_floor(authority_login)
            expect(page.get_by_test_id('credit-floor-provenance')).to_contain_text('1000.00 CRB')
            expect(page.get_by_test_id('credit-floor-provenance')).to_contain_text('platform default')
            expect(page.get_by_test_id('credit-floor-bounds')).to_contain_text('the defaults apply')
            page.get_by_test_id('credit-floor-direct').locator('summary').click()
            page.get_by_test_id('credit-floor-depth').fill('250.50')
            page.get_by_test_id('credit-floor-explanation').fill('Room for newcomers, reviewed in six months')
            page.get_by_test_id('credit-floor-submit').click()
            expect(page.get_by_role('status')).to_contain_text('The new limit applies to every account now.')
            provenance = page.get_by_test_id('credit-floor-provenance')
            expect(provenance).to_contain_text('-250.50 CRB')
            expect(provenance).to_contain_text('policy v1, decided by the community authority')
            expect(provenance).to_contain_text('Room for newcomers, reviewed in six months')
            expect(page.get_by_test_id('credit-floor-history')).to_contain_text('-250.50 CRB')
            page.close()

            member = open_credit_floor(member_login)
            expect(member.get_by_test_id('credit-floor-provenance')).to_contain_text('policy v1, decided by the community authority')
            expect(member.get_by_test_id('credit-floor-direct')).to_have_count(0)
            member.close()
            assert not errors, errors
        finally:
            browser.close()
    print('PASS BROWSER CREDIT FLOOR: a reload of /stir/credit-floor works; the default is said to be a default; '
          'the community authority sets the limit with a reason through the form; provenance and history render; '
          'a member sees them without the form.')

if __name__ == '__main__':
    main()
