"""Real browser proof of the who-decides-what page (stir-doc COMMUNITY_CHARTER.md): the community authority
opens it from the STIR navigation, states the community's scope through the form, and a member reads the
statement, the authorities and the known / proposed / pending view. Rules: community_charter_e2e.py.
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
    tenant = sql(f"select tenant_id from idax_core.tenant_create('charter-b-{suffix}','Charter Browser {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Local browser test', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    authority_login = make_login(admin, tenant, role('authority', AUTHORITY), 'authority', suffix)
    member_login = make_login(admin, tenant, role('member', MEMBER), 'member', suffix)
    authority = request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], authority_login)))
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{authority['user']['id']}';")
    request(f'/api/stir/tenants/{tenant}/economic/marketplace/bootstrap', 'POST', {'communityName': 'Charter '+suffix, 'unitCode': 'CHB', 'unitScale': 2}, authority['accessToken'])

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        errors = []
        try:
            def signed_in(credentials):
                page = browser.new_page(); page.set_default_timeout(30000); page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(BASE)
                page.locator('input[type=email]').fill(credentials[0]); page.locator('input[type=password]').fill(credentials[1])
                page.locator('button[type=submit]').click()
                page.locator('.module-card').filter(has=page.get_by_role('heading', name='STIR', exact=True)).click()
                page.goto(BASE+'/stir/home')
                page.get_by_test_id('nav-charter').click()
                expect(page.get_by_test_id('charter-page')).to_be_visible()
                return page

            page = signed_in(authority_login)
            expect(page.get_by_test_id('charter-no-statement')).to_be_visible()
            expect(page.get_by_test_id('charter-ready')).to_contain_text('Before the first agreement')
            page.get_by_test_id('charter-direct').locator('summary').click()
            page.get_by_test_id('charter-scope').fill('Goods and services between neighbours of the square')
            page.get_by_test_id('charter-exclusions').fill('Rent, wages and anything paid by an employer')
            page.get_by_test_id('charter-convention').select_option('TIME')
            page.get_by_test_id('charter-note').fill('One hour of anyone\'s time is our first yardstick')
            page.get_by_test_id('charter-submit').click()
            expect(page.get_by_role('status')).to_contain_text('Statement saved.')
            page.close()

            member = signed_in(member_login)
            statement = member.get_by_test_id('charter-statement')
            expect(statement).to_contain_text('Goods and services between neighbours of the square')
            expect(statement).to_contain_text('Time')
            expect(statement).to_contain_text('decided by the community authority')
            expect(member.get_by_test_id('charter-authorities')).to_contain_text('The workspace owners and administrators')
            expect(member.get_by_test_id('charter-authorities')).to_contain_text('The seven keys have not been set up yet')
            expect(member.get_by_test_id('charter-kpp')).to_contain_text('Statement review')
            expect(member.get_by_test_id('charter-direct')).to_have_count(0)
            member.close()
            assert not errors, errors
        finally:
            browser.close()
    print('PASS BROWSER COMMUNITY CHARTER: reachable from the STIR navigation; the authority states the scope through the form; '
          'a member reads the statement, who decides what and the known / proposed / pending view, without the form.')

if __name__ == '__main__':
    main()
