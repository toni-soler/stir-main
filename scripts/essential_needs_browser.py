"""Real browser proof of essential needs (stir-doc ESSENTIAL_NEEDS.md): the authority names a need through
the policy form; a member claims their own need privately from the listing; the authority verifies it from
the essential needs page; another member sees the verified badge and not the statement. Rules:
essential_needs_e2e.py.
"""
import uuid
from playwright.sync_api import sync_playwright, expect
from smoke import BASE, ROOT, request
from multitenant import sql
from marketplace_browser_smoke import make_login
from credit_floor_e2e import AUTHORITY, MEMBER

SECRET = 'Three children and no income this month'

def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('ess-b-{suffix}','Essential Browser {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Local browser test', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    authority_login = make_login(admin, tenant, role('authority', AUTHORITY + ['stir.references.publish']), 'authority', suffix)
    member_role = role('member', MEMBER)
    member_login = make_login(admin, tenant, member_role, 'member', suffix)
    reader_login = make_login(admin, tenant, member_role, 'reader', suffix)
    authority = request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], authority_login)))
    member = request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], member_login)))
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{authority['user']['id']}';")
    base = f'/api/stir/tenants/{tenant}'
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': 'Essential '+suffix, 'unitCode': 'ESB', 'unitScale': 2}, authority['accessToken'])
    need = request(base+'/listings', 'POST', {'direction': 'WANTED', 'title': 'Groceries for the week '+suffix, 'description': 'A basic basket',
        'category': 'general', 'resourceKind': 'physical'}, member['accessToken'], 201)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        errors = []
        try:
            def signed_in(credentials, path):
                page = browser.new_page(); page.set_default_timeout(30000); page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(BASE)
                page.locator('input[type=email]').fill(credentials[0]); page.locator('input[type=password]').fill(credentials[1])
                page.locator('button[type=submit]').click()
                page.locator('.module-card').filter(has=page.get_by_role('heading', name='STIR', exact=True)).click()
                page.goto(BASE+path)
                return page

            page = signed_in(authority_login, '/stir/essential-needs')
            expect(page.get_by_test_id('essential-none')).to_be_visible()
            page.get_by_test_id('essential-direct').locator('summary').click()
            fields = page.get_by_test_id('essential-category-fields')
            fields.get_by_label('Code').fill('FOOD'); fields.get_by_label('Name').fill('Food')
            fields.get_by_label('Why it is essential').fill('Nobody in the square goes without a meal')
            fields.get_by_label('Cost for everyone else').fill('Other buyers may wait a little longer')
            page.get_by_test_id('essential-policy-submit').click()
            expect(page.get_by_role('status')).to_contain_text('Policy saved.')
            expect(page.get_by_test_id('essential-category')).to_contain_text('Priority')

            owner = signed_in(member_login, '/stir/listing/'+need['id'])
            owner.get_by_test_id('essential-claim').locator('summary').click()
            owner.get_by_test_id('essential-statement').fill(SECRET)
            owner.get_by_test_id('essential-submit').click()
            expect(owner.get_by_test_id('essential-claim-status')).to_contain_text('Waiting for verification')
            owner.close()

            page.reload()
            pending = page.get_by_test_id('essential-pending')
            expect(pending).to_contain_text(SECRET)
            page.get_by_test_id('essential-verify').click()
            expect(page.get_by_role('status')).to_contain_text('Decision recorded')
            page.close()

            reader = signed_in(reader_login, '/stir/listing/'+need['id'])
            expect(reader.get_by_test_id('essential-badge')).to_contain_text('Verified essential need: Food')
            expect(reader.get_by_test_id('essential-claim')).to_have_count(0)
            assert SECRET not in reader.content()
            reader.close()
            assert not errors, errors
        finally:
            browser.close()
    print('PASS BROWSER ESSENTIAL NEEDS: the authority names a need; the owner claims it privately; the authority verifies it; '
          'another member sees the verified badge, never the statement.')

if __name__ == '__main__':
    main()
