"""Real browser proof of Seven Keys controller replacement (REPLACE_CONTROLLER, stir-doc
CREDENTIAL_RECOVERY.md): bootstrap, Guardian suspension of seat 7, a replacement proposal naming a
new holder and evidence, the six other seats signing, the Guardian and new key starting the public
7-day notice, the countdown with activation still refused, and the replaced holder objecting with the
OLD seat key - all through the rendered page (real WebCrypto Ed25519 keys in IndexedDB, real backend
verification). Activation after the notice cannot be shown in real time (seven days); the backend
Postgres tests cover it with a controllable clock.

Same-device fixture only (every key in one browser): not seven independent custodians. Creates an
isolated local development tenant; no private key ever leaves the browser process.
"""
import re
import uuid
from playwright.sync_api import sync_playwright, expect
from smoke import BASE, ROOT, request
from marketplace_browser_smoke import make_login
from community_references_e2e import MEMBER
from browser_ui import field


def main():
    admin=request('/api/shell/v1/auth/login','POST',{'email':'admin@stir.test',
        'password':(ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix=uuid.uuid4().hex[:8]; name='Replacement UI '+suffix
    from multitenant import sql
    tenant=sql(f"select tenant_id from idax_core.tenant_create('gov-repl-{suffix}','{name}','active',false);")
    role=request(f'/api/shell/v1/tenants/{tenant}/roles','POST',{'key':'publisher'+suffix,'name':'Governance publisher','description':'Local browser test','enabled':True},admin,(200,201))
    request(f'/api/shell/v1/tenants/{tenant}/roles/'+role['id']+'/permissions','PUT',MEMBER+['stir.references.publish'],admin)
    ana_login=make_login(admin,tenant,role['id'],'ana',suffix)
    ana_session=request('/api/shell/v1/auth/login','POST',dict(zip(['email','password'],ana_login)))
    sql(f"update idax_core.tenant_user set role='admin' where tenant_id='{tenant}' and user_id='{ana_session['user']['id']}';")
    ana=ana_session['accessToken']
    base=f'/api/stir/tenants/{tenant}'
    request(base+'/economic/marketplace/bootstrap','POST',{'communityName':name,'unitCode':'REP','unitScale':2},ana)
    new_holder=str(uuid.uuid4())

    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        errors=[]
        page=None
        try:
            page=browser.new_context(locale='es-ES',viewport={'width':1440,'height':1400}).new_page()
            page.set_default_timeout(30000);page.on('pageerror',lambda e:errors.append(str(e)))
            page.goto(BASE)
            page.locator('input[type=email]').fill(ana_login[0]);page.locator('input[type=password]').fill(ana_login[1])
            page.locator('button[type=submit]').click()
            page.locator('.module-card').filter(has=page.get_by_role('heading',name='STIR',exact=True)).click()
            page.locator('.surface > header select').first.select_option(label=name)
            page.goto(BASE + '/stir/governance')

            # --- Bootstrap (same-device test ceremony) ---
            forms=page.locator('article.stir-form')
            expect(forms).to_have_count(8)
            for i in range(8):
                forms.nth(i).get_by_role('button',name='Generar una clave en este dispositivo',exact=True).click()
                expect(forms.nth(i).locator('code')).to_be_visible()
            page.get_by_role('button',name='Construir la carga de inicio',exact=True).click()
            sign_forms=page.locator('article.stir-form')
            expect(sign_forms).to_have_count(8)
            for i in range(8):
                sign_forms.nth(i).get_by_role('button',name='Firmar con la clave de este dispositivo',exact=True).click()
            page.get_by_role('button',name='Activar las siete llaves',exact=True).click()
            expect(page.get_by_text('Asiento 7: ACTIVE',exact=False)).to_be_visible()

            # --- The Guardian suspends seat 7: its holder has left ---
            page.get_by_text('Suspender un asiento de emergencia',exact=False).click()
            suspend=page.locator('details').filter(has_text='Suspender un asiento de emergencia')
            suspend.locator('select').select_option('7')
            suspend.get_by_label(field('Codigo de motivo')).fill('HOLDER_LEFT')
            suspend.get_by_role('button',name='Firmar con la clave de este dispositivo',exact=True).click()
            suspend.get_by_role('button',name='Suspender',exact=True).click()
            expect(page.get_by_text('Asiento 7: EMERGENCY_SUSPENDED',exact=False)).to_be_visible()

            # --- Propose the replacement: new holder, new key, evidence ---
            page.get_by_text('Proponer un cambio',exact=True).click()
            propose_form=page.locator('details').filter(has_text='Proponer un cambio')
            propose_form.locator('select').first.select_option(label='Reemplazar un controlador')
            expect(propose_form.get_by_text('Hacen falta los otros seis asientos',exact=False)).to_be_visible()
            propose_form.get_by_test_id('replacement-new-controller').fill(new_holder)
            propose_form.get_by_role('button',name='Generar una clave en este dispositivo',exact=True).click()
            expect(propose_form.locator('code').last).to_be_visible()
            page.get_by_test_id('proposal-reason').fill('The holder of seat 7 left the community')
            submit=page.get_by_test_id('proposal-submit')
            expect(submit).to_be_disabled()  # no evidence yet
            propose_form.get_by_label(field('Referencias de evidencia')).fill('assembly-minutes-12')
            submit.click()

            card=page.locator('article.stir-panel').filter(has_text='Reemplazar un controlador').first
            expect(card.get_by_test_id('replacement-status')).to_contain_text(new_holder)
            # Sent once: the form closes and clears, so a second click cannot send it again, and
            # the backend refuses the same new key twice anyway (CREDENTIAL_ALREADY_PROPOSED).
            expect(submit).to_be_hidden()
            expect(page.locator('article.stir-panel').filter(has_text='Reemplazar un controlador')).to_have_count(1)
            card.get_by_text('Firmas',exact=True).click()
            card.get_by_role('button',name='Cargar carga de firma',exact=True).click()
            for ordinal in range(1,7):
                card.get_by_role('button',name=f'Firmar con la clave de este dispositivo (Asiento {ordinal})',exact=True).click()
                expect(card.get_by_text(f'Asiento {ordinal}: Firma lista',exact=True)).to_be_visible()
            expect(card.get_by_text('6/6',exact=False)).to_be_visible()

            # --- The Guardian and the new key start the public notice (they do not activate) ---
            card.get_by_test_id('replacement-start-notice').locator('summary').click()
            start=card.get_by_test_id('replacement-start-notice')
            buttons=start.get_by_role('button',name='Firmar con la clave de este dispositivo',exact=True)
            expect(buttons).to_have_count(2)
            buttons.nth(0).click()
            buttons.nth(1).click()
            expect(start.get_by_text('Firma lista',exact=False)).to_have_count(2)
            start.get_by_role('button',name='Iniciar el aviso de 7 días',exact=True).click()
            expect(card.get_by_text('En periodo de aviso',exact=False)).to_be_visible()
            countdown=card.get_by_test_id('replacement-countdown')
            expect(countdown).to_contain_text('Tiempo para objetar')
            expect(countdown).to_contain_text(re.compile(r'[67] d'))
            expect(card.get_by_test_id('replacement-activate').get_by_role('button',name='Activar',exact=True)).to_be_disabled()
            expect(page.get_by_text('Asiento 7: EMERGENCY_SUSPENDED',exact=False)).to_be_visible()

            # --- The replaced holder objects with the OLD seat-7 key: the replacement is cancelled for good ---
            objection=card.get_by_test_id('replacement-objection')
            objection.locator('summary').first.click()
            objection.get_by_role('button',name='Firmar con la clave de este dispositivo',exact=True).click()
            expect(objection.get_by_text('Firma lista',exact=False)).to_be_visible()
            objection.get_by_role('button',name='Enviar la objeción',exact=True).click()
            expect(card.get_by_text('Cancelada por objeción',exact=False).first).to_be_visible()
            expect(card.get_by_test_id('replacement-activate')).to_have_count(0)
            expect(page.get_by_text('Asiento 7: EMERGENCY_SUSPENDED',exact=False)).to_be_visible()
            expect(page.locator('li').filter(has_text='CONTROLLER_REPLACEMENT_OBJECTED')).to_have_count(1)

            assert not errors,errors
            page.screenshot(path=str(ROOT/'.local/controller-replacement-final.png'),full_page=True)
            print('PASS BROWSER CONTROLLER REPLACEMENT: guardian suspension, replacement proposal (new holder + evidence), '
                  '6-of-6 seat signatures, guardian + new-key possession start the 7-day public notice, countdown shown '
                  'and activation refused during it, replaced holder objects with the old key and the replacement is cancelled.')
        except Exception:
            if page is not None: page.screenshot(path=str(ROOT/'.local/controller-replacement-failure.png'),full_page=True)
            raise
        finally: browser.close()

if __name__=='__main__':main()
