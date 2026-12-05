"""Real browser proof of the objections panel (stir-doc REFERENCE_OBJECTIONS.md): a member objects to a
reference through the rendered form, the community authority answers it through its own form, and the
member opens the reference from the link in the answer notification and reads the reasons. The rules
are proven over HTTP by reference_objections_e2e.py.
"""
import uuid
from playwright.sync_api import sync_playwright, expect
from smoke import BASE, ROOT, request
from multitenant import sql
from marketplace_browser_smoke import make_login
from community_references_e2e import MEMBER

def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant = sql(f"select tenant_id from idax_core.tenant_create('objection-b-{suffix}','Objections Browser {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Local browser test', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    publisher_login = make_login(admin, tenant, role('publisher', MEMBER+['stir.references.publish', 'stir.notifications.read']), 'publisher', suffix)
    member_login = make_login(admin, tenant, role('member', MEMBER+['stir.notifications.read']), 'member', suffix)
    publisher = request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], publisher_login)))
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{publisher['user']['id']}';")
    pub, base = publisher['accessToken'], f'/api/stir/tenants/{tenant}'
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': 'Objections '+suffix, 'unitCode': 'OBJ', 'unitScale': 2}, pub)
    definition = request(base+'/references', 'POST', {'name': 'Bread '+suffix, 'scope': 'One plain 500g loaf',
        'attributes': {}, 'quantityBasis': '1', 'quantityUnit': 'loaf'}, pub)
    proposal = request(base+'/references/'+definition['id']+'/proposals', 'POST', {'kind': 'CONVENTION', 'lowerValue': '3', 'upperValue': '4',
        'explanation': 'Assembly convention', 'origin': 'Assembly', 'validDays': 90}, pub)
    request(base+'/references/proposals/'+proposal['id']+'/publish', 'POST', {'decision': 'Initial decision'}, pub)
    reference_url = BASE+'/stir/references?definition='+definition['id']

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
                return page

            member = signed_in(member_login)
            member.goto(reference_url)
            panel = member.get_by_test_id('objection-panel')
            panel.locator('summary').click()
            member.get_by_test_id('objection-ground').select_option('BAND')
            member.get_by_test_id('objection-statement').fill('The band ignores the bakery prices in the old town')
            member.get_by_test_id('objection-submit').click()
            expect(member.get_by_role('status')).to_contain_text('Objection sent')
            expect(member.get_by_test_id('objection-item')).to_contain_text('Waiting for an answer')
            expect(member.get_by_test_id('objection-answer-form')).to_have_count(0)

            authority = signed_in(publisher_login)
            authority.goto(reference_url)
            expect(authority.get_by_test_id('objection-open-count')).to_contain_text('1 waiting for an answer')
            authority.get_by_test_id('objection-outcome').select_option('PARTLY_UPHELD')
            authority.get_by_test_id('objection-follow-up').select_option('POLICY_REVIEW')
            authority.get_by_test_id('objection-reasoning').fill('The old town bakeries were outside the evidence window; we will review the policy')
            authority.get_by_test_id('objection-answer-submit').click()
            expect(authority.get_by_role('status')).to_contain_text('Answer sent')
            authority.close()

            member.goto(BASE+'/stir/notifications')
            member.get_by_role('button', name='Your objection to a reference was answered').first.click()
            member.wait_for_url('**/stir/references?definition='+definition['id'])
            member.get_by_test_id('objection-panel').locator('summary').click()
            answer = member.get_by_test_id('objection-answer')
            expect(answer).to_contain_text('Partly upheld')
            expect(answer).to_contain_text('The reference policy')
            expect(answer).to_contain_text('outside the evidence window')
            member.close()
            assert not errors, errors
        finally:
            browser.close()
    print('PASS BROWSER REFERENCE OBJECTIONS: a member objects through the form; the community authority answers through its '
          'own form; the member follows the notification to the reference and reads the reasons.')

if __name__ == '__main__':
    main()
