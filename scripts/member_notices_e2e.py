"""A service client emails a member of its workspace through the Shell (member notices), and can do nothing else.

Runs against an isolated stack with service clients on and the test-only mailbox overlay:
  STIR_SERVICE_AUTH_ENABLED=true STIR_MEMBER_NOTICE_LINK_ORIGINS=https://market.example \\
    docker compose -p <project> -f compose.yml -f deploy/compose.mail-sink.yml up -d --build --wait
STIR_TEST_URL (smoke.BASE) is the stack, STIR_COMPOSE_PROJECT its compose project (for the postgres container the
provisioning script talks to), STIR_MAILPIT_URL (default http://127.0.0.1:8025) its Mailpit API.

1. A person, even the platform superuser, cannot send a notice.
2. vendor/idax-shell/scripts/service_client.sh provisions a client for one workspace (secret generated on the host,
   only its hash in the database); running it again changes nothing.
3. The client gets a token for that workspace, and none for a workspace it has no grant in.
4. A notice reaches a member in their language (French), escaped, with the allowed link; a member whose language was
   not written gets the default language; a member of another workspace is "not found"; a link elsewhere is refused.
5. The notice token opens nothing else in the Shell (the users list), and people still sign in as before.
"""
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

from member_mfa_reset_e2e import SHELL, check, email_to
from smoke import ROOT, request

PROJECT = os.environ.get('STIR_COMPOSE_PROJECT', 'stir-dev')
ORIGIN = 'https://market.example'


def provision(tenant, secret_file):
    env = dict(os.environ, PG=f'{PROJECT}-postgres-1', CLIENT_ID='e2e-member-notices', TENANT_ID=tenant, AUDIENCE='idax-shell',
               PERMISSIONS='shell.member-notices.send', SECRET_FILE=str(secret_file), ACTOR='e2e:member_notices')
    run = subprocess.run(['sh', str(ROOT / 'vendor/idax-shell/scripts/service_client.sh')], env=env, capture_output=True, text=True)
    if run.returncode != 0:
        raise AssertionError('service_client.sh failed: ' + run.stderr[-500:])
    return run.stdout


def notice(member_id, link=None, languages=('en', 'fr')):
    words = {
        'en': {'subject': 'Your month ends soon', 'heading': 'Renewal due', 'body': 'Your agreement <Invoicing> ends on 9 January.\n\nRenew it to keep it going.', 'action': 'Open agreements'},
        'fr': {'subject': 'Votre mois se termine bientôt', 'heading': 'Renouvellement à faire', 'body': 'Votre accord <Facturation> se termine le 9 janvier.\n\nRenouvelez-le pour continuer.', 'action': 'Ouvrir les accords'},
    }
    return {'memberId': member_id, 'defaultLanguage': 'en', 'texts': {code: words[code] for code in languages}, 'link': link}


def main():
    root = request(SHELL + '/auth/login', 'POST', {'email': 'admin@stir.test', 'password': (ROOT / '.local/secrets/login_password').read_text().strip()})
    admin, tenant = root['accessToken'], root['tenants'][0]['id']
    suffix = secrets.token_hex(3)

    def member(workspace, name, language):
        email = f'{name}-{suffix}@stir.test'
        created = request(f'{SHELL}/tenants/{workspace}/users', 'POST', {'email': email, 'subject': email, 'displayName': f'{name.title()} {suffix}',
            'authProvider': 'local', 'role': 'user', 'enabled': True, 'password': 'Pw-' + secrets.token_urlsafe(12), 'language': language}, admin, (200, 201))
        return created['userId'], email

    ann_id, ann_email = member(tenant, 'ann', 'fr')
    bob_id, bob_email = member(tenant, 'bob', 'de')
    other = request(SHELL + '/platform/tenants', 'POST', {'tenantCode': 'notices-' + suffix, 'tenantName': 'Notices ' + suffix,
        'adminEmail': f'owner-{suffix}@stir.test', 'adminDisplayName': 'Owner', 'adminPassword': secrets.token_urlsafe(18)}, admin, 201)['id']
    carl_id, _ = member(other, 'carl', 'en')

    person = request(SHELL + '/member-notices', 'POST', notice(ann_id), admin, 403)
    check('a person, even the platform superuser, cannot send a notice', person == {'error': 'SERVICE_ONLY'})

    with tempfile.TemporaryDirectory() as folder:
        secret_file = Path(folder) / 'client_secret'
        first = provision(tenant, secret_file)
        check('the client is provisioned with a host-generated secret and exactly the notice permission',
              'added a credential' in first and 'permissions shell.member-notices.send' in first and secret_file.stat().st_size >= 32)
        again = provision(tenant, secret_file)
        check('provisioning again changes nothing', 'credential already matches' in again and 'created service client' not in again)
        secret = secret_file.read_text().strip()

    def token(workspace, expected=200):
        return request('/api/service-auth/token', 'POST', {'clientId': 'e2e-member-notices', 'clientSecret': secret, 'tenantId': workspace,
                                                            'audience': 'idax-shell'}, expected=expected)

    service = token(tenant)['accessToken']
    token(other, 401)
    check('the client gets a token for its workspace and none for another', True)
    request('/api/service-auth/token', 'POST', {'clientId': 'e2e-member-notices', 'clientSecret': 'x' * 43, 'tenantId': tenant,
                                                'audience': 'idax-shell'}, expected=401)
    check('a wrong secret gets no token', True)

    sent = request(SHELL + '/member-notices', 'POST', notice(ann_id, ORIGIN + '/#/agreements'), service)
    check('the notice is sent in the member\'s language', sent == {'sent': True, 'outcome': 'SENT', 'language': 'fr'})
    message = email_to(ann_email, 'Votre mois se termine bientôt')
    html = message.get('HTML', '')
    check('the email is escaped, framed and carries the allowed link',
          '&lt;Facturation&gt;' in html and '<Facturation>' not in html and 'href="https://market.example/#/agreements"' in html
          and 'Ouvrir les accords' in html and 'Renouvelez-le pour continuer.' in html)

    fallback = request(SHELL + '/member-notices', 'POST', notice(bob_id), service)
    check('a member whose language was not written gets the default one', fallback['language'] == 'en')
    email_to(bob_email, 'Your month ends soon')

    outsider = request(SHELL + '/member-notices', 'POST', notice(carl_id), service, 404)
    check('a member of another workspace is not found', outsider == {'error': 'MEMBER_NOT_FOUND'})
    elsewhere = request(SHELL + '/member-notices', 'POST', notice(ann_id, 'https://evil.example/#/agreements'), service, 400)
    check('a link to another origin is refused', elsewhere == {'error': 'LINK_NOT_ALLOWED'})

    request(f'{SHELL}/tenants/{tenant}/users', token=service, expected=(401, 403))
    check('the notice token opens nothing else in the Shell', True)
    request(SHELL + '/auth/login', 'POST', {'email': 'admin@stir.test', 'password': (ROOT / '.local/secrets/login_password').read_text().strip()})
    request(f'{SHELL}/tenants/{tenant}/users', token=admin)
    check('people still sign in and work as before', True)
    print('MEMBER NOTICES E2E: PASS')


if __name__ == '__main__':
    main()
