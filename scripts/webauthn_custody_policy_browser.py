"""Real browser proof of the Seven Keys WebAuthn custody policy (stir-doc WEBAUTHN_HARDWARE_CUSTODY.md):
seats and the Guardian accept only user-verified (PIN/biometric), device-bound credentials.

Uses CDP virtual authenticators in a real Edge page:
- a synced passkey (Backup Eligible + Backup State) is refused when registered through the rendered
  bootstrap screen, which shows the translated SYNCED_CREDENTIAL_NOT_ALLOWED message;
- an authenticator that does not verify the user produces a real registration response (requested with
  userVerification "discouraged" from the page itself, since STIR's own screen always requires it and the
  browser would refuse before reaching the server); the server refuses it with USER_VERIFICATION_REQUIRED;
- a device-bound, user-verifying authenticator registers through the same screen.

Creates only an isolated local development tenant.
"""
import uuid
from playwright.sync_api import sync_playwright, expect
from smoke import BASE, ROOT, request
from marketplace_browser_smoke import make_login
from community_references_e2e import MEMBER


def add_authenticator(cdp, uv=True, backed_up=False):
    options = {'protocol': 'ctap2', 'transport': 'usb', 'hasResidentKey': False, 'hasUserVerification': uv,
               'isUserVerified': uv, 'automaticPresenceSimulation': True}
    if backed_up:
        options.update({'defaultBackupEligibility': True, 'defaultBackupState': True})
    return cdp.send('WebAuthn.addVirtualAuthenticator', {'options': options})['authenticatorId']


CREATE_WITHOUT_UV = """async (o) => {
  const dec = (s) => Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/') + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0));
  const enc = (b) => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/,'');
  const c = await navigator.credentials.create({ publicKey: {
    challenge: dec(o.challenge), rp: { id: o.rpId, name: o.rpName },
    user: { id: dec(o.userHandle), name: o.userName, displayName: o.userName },
    pubKeyCredParams: [{ type: 'public-key', alg: -7 }],
    authenticatorSelection: { residentKey: 'discouraged', userVerification: 'discouraged' }, attestation: 'none' } });
  return { webauthnCredentialId: enc(c.rawId), attestationObject: enc(c.response.attestationObject), clientDataJson: enc(c.response.clientDataJSON) };
}"""


def main():
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test',
        'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]; name = 'Custody policy ' + suffix
    from multitenant import sql
    tenant = sql(f"select tenant_id from idax_core.tenant_create('gov-cust-{suffix}','{name}','active',false);")
    role = request(f'/api/shell/v1/tenants/{tenant}/roles', 'POST', {'key': 'publisher'+suffix, 'name': 'Governance publisher',
        'description': 'Local browser test', 'enabled': True}, admin, (200, 201))
    request(f'/api/shell/v1/tenants/{tenant}/roles/'+role['id']+'/permissions', 'PUT', MEMBER+['stir.references.publish'], admin)
    login = make_login(admin, tenant, role['id'], 'ana', suffix)
    session = request('/api/shell/v1/auth/login', 'POST', dict(zip(['email', 'password'], login)))
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{session['user']['id']}';")
    token = session['accessToken']
    base = f'/api/stir/tenants/{tenant}'
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': name, 'unitCode': 'CUS', 'unitScale': 2}, token)
    gov = base + '/references/governance'

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        errors = []; page = None
        try:
            page = browser.new_context(locale='es-ES', viewport={'width': 1440, 'height': 1400}).new_page()
            page.set_default_timeout(30000); page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(BASE)
            page.locator('input[type=email]').fill(login[0]); page.locator('input[type=password]').fill(login[1])
            page.locator('button[type=submit]').click()
            page.locator('.module-card').filter(has=page.get_by_role('heading', name='STIR', exact=True)).click()
            page.locator('.surface > header select').first.select_option(label=name)
            page.goto(BASE + '/stir/governance')
            cdp = page.context.new_cdp_session(page)
            cdp.send('WebAuthn.enable', {'enableUI': False})
            seat = page.locator('article.stir-form').first
            seat.get_by_label('Credencial WebAuthn / respaldada por hardware', exact=False).check()

            # 1. A synced passkey (BE + BS) is refused at registration, with the reason shown in plain words.
            synced = add_authenticator(cdp, uv=True, backed_up=True)
            seat.get_by_role('button', name='Registrar credencial de hardware', exact=True).click()
            expect(seat.get_by_role('alert').filter(has_text='sincronizada')).to_be_visible()
            expect(seat.locator('code')).to_have_count(0)
            cdp.send('WebAuthn.removeVirtualAuthenticator', {'authenticatorId': synced})

            # 2. A real browser registration response without user verification is refused by the server.
            no_uv = add_authenticator(cdp, uv=False)
            authority = str(uuid.uuid4())
            options = request(gov+'/webauthn/register/begin', 'POST', {'authorityId': authority, 'context': 'seat-9'}, token)
            created = page.evaluate(CREATE_WITHOUT_UV, options)
            refused = request(gov+'/webauthn/register/finish', 'POST', {'authorityId': authority, 'context': 'seat-9',
                'credentialId': str(uuid.uuid4()), 'userVerificationRequired': True, **created}, token, 400)
            assert refused['message'] == 'USER_VERIFICATION_REQUIRED', refused
            cdp.send('WebAuthn.removeVirtualAuthenticator', {'authenticatorId': no_uv})

            # 3. A device-bound, user-verifying authenticator registers through the same screen.
            add_authenticator(cdp, uv=True)
            seat.get_by_role('button', name='Registrar credencial de hardware', exact=True).click()
            expect(seat.locator('code')).to_be_visible()
            expect(seat.get_by_text('Credencial WebAuthn / respaldada por hardware', exact=False).first).to_be_visible()

            assert not errors, errors
            print('PASS BROWSER WEBAUTHN CUSTODY POLICY: synced passkey (BE/BS) refused with SYNCED_CREDENTIAL_NOT_ALLOWED '
                  'shown in the UI; a real no-UV registration refused with USER_VERIFICATION_REQUIRED; a device-bound '
                  'user-verifying authenticator registered.')
        except Exception:
            if page is not None: page.screenshot(path=str(ROOT/'.local/webauthn-custody-policy-failure.png'), full_page=True)
            raise
        finally: browser.close()


if __name__ == '__main__': main()
