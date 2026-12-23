"""Local development only. Real HTTP proof of identity verification (stir-doc IDENTITY_VERIFICATION.md) with the real
engine: OCR of synthetic specimen documents and face matching of public-domain portraits, from the first click to a
credential, and what is left afterwards. Needs the identity overlay (deploy/compose.identity.yml) on an isolated project,
with STIR_IDENTITY_SIMULATOR=true for the provider-breach drill.

It proves: the community names operators and switches verification on; a clean document and its holder are verified and
the pictures are gone from disk and database; the same document on another account, another person's face, an expired
document, a stopped engine; that a reviewer sees only what they took; that people and communities never see each other's;
that hostile files are refused; what requirements block; revocation, a compromised provider and erasure; and that no
personal data is in the database, the logs or a backup.
"""
import atexit
import base64
import json
import os
import random
import secrets as random_bytes
import subprocess
import time
import urllib.error
import urllib.request
import uuid

from credit_floor_e2e import AUTHORITY, MEMBER, day
from economic_exchange_e2e import activate_economic, make_user, open_and_accept
from multitenant import compose_project, sql
from smoke import BASE, ROOT, request

ENGINE = ROOT.parent / 'stir-backend/identity-engine'
CONSENT = '2026-1'


def specimens(*numbers):
    subprocess.run(['docker', 'build', '-q', '--target', 'test', '-t', 'stir-identity-specimens', str(ENGINE)], check=True, stdout=subprocess.DEVNULL)
    out = subprocess.run(['docker', 'run', '--rm', '--network', 'none', 'stir-identity-specimens', 'python', 'specimen.py', *map(str, numbers)], check=True, stdout=subprocess.PIPE).stdout
    return {name: {part: base64.b64decode(image) for part, image in images.items()} for name, images in json.loads(out).items()}

_camera = None
def fresh(picture):
    """A new shot of the same scene: other pixels, as from a camera. Other bytes around the same ones are the same picture."""
    global _camera
    if _camera is None:
        _camera = subprocess.Popen(['docker', 'run', '--rm', '-i', '--network', 'none', 'stir-identity-specimens', 'python', 'specimen.py', '--retake'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        atexit.register(_camera.stdin.close)
    _camera.stdin.write(base64.b64encode(picture) + b'\n'); _camera.stdin.flush()
    return base64.b64decode(_camera.stdout.readline())

def put(path, body, token, headers, expected=200, content_type='image/jpeg'):
    req = urllib.request.Request(BASE + path, data=body, method='PUT', headers={'Content-Type': content_type, 'Authorization': 'Bearer ' + token, **headers})
    try:
        with urllib.request.urlopen(req, timeout=60) as response: status, data = response.status, response.read()
    except urllib.error.HTTPError as error: status, data = error.code, error.read()
    except urllib.error.URLError:  # refused by its declared length: the server hangs up while we are still sending
        if expected == (413, 502): return ''
        raise
    allowed = expected if isinstance(expected, tuple) else (expected,)
    if status not in allowed: raise AssertionError(f'PUT {path}: expected {expected}, got {status}; {data[:300]!r}')
    return data.decode('utf-8', 'replace')

def compose(*args, **kwargs):
    return subprocess.run(['docker', 'compose', '-p', compose_project(), *args], cwd=ROOT, check=True, capture_output=True, text=True, **kwargs).stdout

def container(service):
    return subprocess.check_output(['docker', 'ps', '-aq', '--filter', f'label=com.docker.compose.project={compose_project()}', '--filter', f'label=com.docker.compose.service={service}'], text=True).split()[0]

def files():
    """Encrypted pictures on the evidence volume right now, across every community of this isolated stack."""
    return [f for f in subprocess.check_output(['docker', 'exec', container('stir'), 'ls', '/var/lib/stir/identity-evidence'], text=True).split() if f]


class Person:
    def __init__(self, base, session):
        self.identity, self.session, self.token, self.id = base + '/identity/v1', session, session['accessToken'], session['user']['id']

    def call(self, path, method='GET', body=None, expected=(200, 201, 202, 204), headers=None):
        return request(self.identity + path, method, body, self.token, expected, headers)

    def refused(self, status, code, path, method='GET', body=None, headers=None):
        answer = self.call(path, method, body, status, headers)
        assert code in str(answer), (code, answer)

    def start(self, level='IA3', country='ES', kind='ID_CARD'):
        return self.call('/verifications', 'POST', {'assurance': level, 'documentType': kind, 'documentCountry': country, 'consentVersion': CONSENT})

    def upload(self, session, kind, picture, expected=200, content_type='image/jpeg'):
        slot = self.call(f"/verifications/{session['id']}/uploads", 'POST', {'kind': kind}, headers={'X-Identity-Session': session['sessionToken']})
        return put(f"{self.identity}/verifications/{session['id']}/uploads/{slot['uploadId']}", picture, self.token, {'X-Identity-Upload': slot['uploadToken']}, expected, content_type)

    def submit(self, session):
        return self.call(f"/verifications/{session['id']}/submit", 'POST', {}, headers={'X-Identity-Session': session['sessionToken']})

    def wait(self, session, *states, timeout=150):
        deadline = time.time() + timeout
        while time.time() < deadline:
            view = self.call('/verifications/' + session['id'])
            # A result and the destruction of its pictures are two commits, a moment apart.
            if view['status'] in states and (view['evidenceDeleted'] or view['status'] not in ('VERIFIED', 'REJECTED', 'FAILED')): return view
            time.sleep(1.5)
        raise AssertionError((states, view))

    def verify(self, card, person, level='IA3', until=('VERIFIED', 'REJECTED', 'PENDING_REVIEW', 'FAILED')):
        session = self.start(level)
        turned = person['left' if session['challenge'] == 'TURN_LEFT' else 'right']
        pictures = {'DOCUMENT_FRONT': card['front'], 'DOCUMENT_BACK': card['back'], 'SELFIE': person['selfie'], 'SELFIE_CHALLENGE': turned}
        for kind in session['required']: self.upload(session, kind, fresh(pictures[kind]))
        self.submit(session)
        return session, self.wait(session, *until)


def main():
    started = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())
    numbers = random.sample(range(10_000_000, 99_999_999), 4)
    pictures = specimens(*numbers)
    holder, other = pictures['holder'], pictures['other']
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test', 'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]

    def community(name):
        tenant = sql(f"select tenant_id from idax_core.tenant_create('stir-id-{name}-{suffix}','STIR Identity {name} {suffix}','active',false);")
        shell = f'/api/shell/v1/tenants/{tenant}'
        def role(key, permissions):
            row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Identity E2E fixture', 'enabled': True}, admin, (200, 201))
            request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
            return row['id']
        boss, member = role('id-authority-', AUTHORITY), role('id-member-', MEMBER)
        base = f'/api/stir/tenants/{tenant}'
        def person(label, role_id=member):
            session = make_user(admin, tenant, role_id, label + name, suffix)
            request(base+'/participants/me', 'PUT', {'displayName': label.title()+' '+suffix, 'bio': 'E2E', 'location': 'Girona'}, session['accessToken'])
            return Person(base, session)
        marta = person('marta', boss)
        sql(f"update idax_core.tenant_user set role='owner' where tenant_id='{tenant}' and user_id='{marta.id}';")
        request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': name+' '+suffix, 'unitCode': 'IDT', 'unitScale': 0}, marta.token)
        return tenant, base, marta, person

    tenant, base, marta, person = community('a')
    ana, pedro, carla, dora, rosa, tomas, eva = (person(n) for n in ('ana', 'pedro', 'carla', 'dora', 'rosa', 'tomas', 'eva'))

    # --- Off until the community names operators and switches it on. ---
    assert ana.call('/me')['available'] is False
    ana.refused(503, 'IDENTITY_UNAVAILABLE', '/verifications', 'POST', {'assurance': 'IA3', 'documentType': 'ID_CARD', 'documentCountry': 'ES', 'consentVersion': CONSENT})
    ana.call('/operators/'+ana.id, 'PUT', {'roles': ['KYC_ADMIN']}, 403)
    marta.refused(409, 'IDENTITY_REVIEWER_SEPARATE', '/operators/'+marta.id, 'PUT', {'roles': ['KYC_REVIEWER']})
    marta.refused(409, 'IDENTITY_REVIEWER_SEPARATE', '/operators/'+rosa.id, 'PUT', {'roles': ['KYC_REVIEWER', 'KYC_ADMIN']})
    request(base+'/identity/v1/operators/'+ana.id, 'PUT', {'roles': ['KYC_ADMIN']}, admin, (401, 403, 404))
    for who, role in ((rosa, 'KYC_REVIEWER'), (tomas, 'KYC_ADMIN'), (eva, 'SECURITY_ADMIN')): marta.call('/operators/'+who.id, 'PUT', {'roles': [role]})
    settings = {'enabled': True, 'automaticApproval': True, 'provider': 'INTERNAL'}
    marta.call('/admin/settings', 'PUT', settings, 403)
    tomas.call('/admin/settings', 'PUT', settings)
    for path in ('/admin/verifications', '/security/dashboard', '/reviews'): request(base+'/identity/v1'+path, token=admin, expected=(401, 403, 404))
    before = len(files())

    # --- The whole way: a document and its holder, read and compared by the real engine. ---
    session, view = ana.verify(pictures['card0'], holder)
    if view['status'] == 'PENDING_REVIEW':  # one look by a person is a right answer for a doubtful reading, not for this specimen
        raise AssertionError(sql(f"select code from stir.identity_risk_signal where verification_id='{session['id']}'"))
    assert view['status'] == 'VERIFIED' and view['evidenceDeleted'], view
    me = ana.call('/me')
    assert me['assurance'] == 'IA3' and me['claims'] == {'ageOver18': True, 'identityVerified': True}, me
    assert len(files()) == before, 'the pictures are gone from disk'
    assert sql(f"select count(*) from stir.identity_evidence where tenant_id='{tenant}' and (status<>'PURGED' or wrapped_key is not null)") == '0', 'and their keys from the database'
    assert pedro.call('/participants/'+ana.id) == {'verified': True} and ana.call('/participants/'+pedro.id) == {'verified': False}
    steps = sql(f"select string_agg(step||'='||status, ',' order by started_at, completed_at) from stir.identity_verification_step where verification_id='{session['id']}'")
    assert all(s in steps for s in ('EXTRACTION=PASSED', 'DOCUMENT_CHECKS=PASSED', 'FACE_MATCH=PASSED', 'LIVENESS=PASSED', 'DECISION=PASSED', 'CREDENTIAL=PASSED', 'EVIDENCE_PURGE=PASSED')), steps

    # --- Nobody reaches anyone else's. ---
    for method, path in (('GET', ''), ('POST', '/cancel')): pedro.refused(404, 'IDENTITY_NOT_FOUND', '/verifications/'+session['id']+path, method, {} if method == 'POST' else None)
    other_tenant, other_base, julia, _ = community('b')
    julia.refused(404, 'IDENTITY_NOT_FOUND', '/verifications/'+session['id'])
    request(base+'/identity/v1/verifications/'+session['id'], token=julia.token, expected=(400, 403, 404))
    request(base+'/identity/v1/me', expected=401)

    # --- Hostile files and stolen or repeated pictures. ---
    trial = carla.start()
    svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>" + b' ' * 100
    assert 'IDENTITY_IMAGE_TYPE' in carla.upload(trial, 'SELFIE', svg, 415)
    assert 'IDENTITY_IMAGE_TYPE' in carla.upload(trial, 'SELFIE', b'%PDF-1.7 ' + b' ' * 200, 415)
    bomb = bytearray(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' + (60000).to_bytes(4, 'big') * 2 + b'\x08\x02\x00\x00\x00' + bytes(40))
    assert 'IDENTITY_IMAGE_TOO_LARGE' in carla.upload(trial, 'SELFIE', bytes(bomb), 413)
    assert 'IDENTITY_IMAGE_UNREADABLE' in carla.upload(trial, 'SELFIE', other['selfie'][:200] + bytes(5000), 400)
    carla.upload(trial, 'SELFIE', b'\xff\xd8\xff' + bytes(8 * 1024 * 1024 + 10), (413, 502))
    shot = fresh(other['selfie'])
    carla.upload(trial, 'SELFIE', shot)
    assert 'IDENTITY_PICTURE_USED' in carla.upload(trial, 'SELFIE_CHALLENGE', shot, 409)
    assert 'IDENTITY_PICTURE_USED' in carla.upload(trial, 'SELFIE_CHALLENGE', shot + random_bytes.token_bytes(16), 409), 'other bytes, the same pixels'
    pedro_trial = pedro.start()
    assert 'IDENTITY_PICTURE_USED' in pedro.upload(pedro_trial, 'SELFIE', shot, 409)
    pedro.refused(409, 'IDENTITY_SESSION_EXPIRED', f"/verifications/{pedro_trial['id']}/submit", 'POST', {}, {'X-Identity-Session': trial['sessionToken']})
    for who, s in ((carla, trial), (pedro, pedro_trial)): who.call(f"/verifications/{s['id']}/cancel", 'POST', {})
    assert len(files()) == before

    # --- Another person's face, and a document out of date. ---
    _, mismatch = carla.verify(pictures['card1'], other)
    assert mismatch['status'] == 'REJECTED' and mismatch['outcomeCode'] == 'NOT_CONFIRMED', mismatch
    _, expired = carla.verify(pictures['expired1'], holder, 'IA2')
    assert expired['outcomeCode'] == 'DOCUMENT_EXPIRED', expired

    # --- The same document on a second account goes to a person, who sees only what they take. ---
    duplicate, waiting = pedro.verify(pictures['card0'], holder)
    assert waiting['status'] == 'PENDING_REVIEW' and 'REUSED' not in str(waiting), waiting
    ana.call('/reviews', expected=403); tomas.call('/reviews', expected=403)
    queue = rosa.call('/reviews')
    assert [v['id'] for v in queue] == [duplicate['id']] and queue[0]['signals'].count('DOCUMENT_REUSED') == 1, queue
    evidence = sql(f"select id from stir.identity_evidence where verification_id='{duplicate['id']}' and kind='SELFIE'")
    picture_path = f"{base}/identity/v1/reviews/{duplicate['id']}/pictures/{evidence}"
    def picture(token):
        try:
            with urllib.request.urlopen(urllib.request.Request(BASE+picture_path, headers={'Authorization': 'Bearer '+token}), timeout=30) as r: return r.status, r.read(3), r.headers['Cache-Control']
        except urllib.error.HTTPError as e: return e.code, None, None
    assert picture(rosa.token)[0] == 404, 'not before taking it'
    review = rosa.call(f"/reviews/{duplicate['id']}/take", 'POST', {})
    assert len(review['pictures']) == 4 and pedro.id not in str(review)
    assert picture(rosa.token) == (200, b'\xff\xd8\xff', 'no-store') and picture(tomas.token)[0] == 403 and picture(pedro.token)[0] == 403
    on_disk = subprocess.check_output(['docker', 'exec', container('stir'), 'head', '-c', '64', '/var/lib/stir/identity-evidence/'+evidence+'.sealed'])
    assert b'\xff\xd8\xff' not in on_disk and b'JFIF' not in on_disk, 'encrypted at rest'
    rosa.call(f"/reviews/{duplicate['id']}/decision", 'POST', {'decision': 'REJECT', 'reason': 'SUSPECTED_MISUSE'})
    assert pedro.call('/verifications/'+duplicate['id'])['outcomeCode'] == 'NOT_CONFIRMED' and picture(rosa.token)[0] == 404 and len(files()) == before

    # --- A person confirms every result when the community prefers it, and a stopped engine blames nobody. ---
    tomas.call('/admin/settings', 'PUT', {**settings, 'automaticApproval': False})
    second, waiting = pedro.verify(pictures['card2'], holder)
    assert waiting['status'] == 'PENDING_REVIEW'
    rosa.call(f"/reviews/{second['id']}/take", 'POST', {})
    rosa.call(f"/reviews/{second['id']}/decision", 'POST', {'decision': 'APPROVE', 'reason': 'DOCUMENT_AND_PERSON_CHECKED'})
    assert pedro.call('/me')['assurance'] == 'IA3'
    tomas.call('/admin/settings', 'PUT', settings)
    pending = dora.start('IA2')
    for kind, side in (('DOCUMENT_FRONT', 'front'), ('DOCUMENT_BACK', 'back')): dora.upload(pending, kind, fresh(pictures['card3'][side]))
    subprocess.run(['docker', 'stop', container('identity-engine')], check=True, stdout=subprocess.DEVNULL)
    try:
        dora.submit(pending); time.sleep(6)
        assert dora.call('/verifications/'+pending['id'])['status'] in ('SUBMITTED', 'PROCESSING')
        assert eva.call('/security/dashboard')['engine'] == {'reachable': False}
    finally: subprocess.run(['docker', 'start', container('identity-engine')], check=True, stdout=subprocess.DEVNULL)
    assert dora.wait(pending, 'VERIFIED', 'FAILED', 'PENDING_REVIEW', timeout=240)['status'] == 'VERIFIED', 'picked up by the sweep'
    assert dora.call('/me')['assurance'] == 'IA2'

    # --- The community decides what needs an identity; the rest of STIR only asks for a level. ---
    rules = {'rules': [{'operation': 'LISTING_PUBLISH', 'assurance': 'IA2'}, {'operation': 'ECONOMIC_ACTIVATION', 'assurance': 'IA3'},
                       {'operation': 'HIGH_VALUE_TRADE', 'assurance': 'IA3', 'maxAgeDays': 30, 'amountFrom': '50'}], 'explanation': 'We want to know there is a person behind', 'reviewBy': day(120)}
    listing = {'direction': 'OFFER', 'title': 'Bread '+suffix, 'description': 'Two loaves', 'category': 'general', 'resourceKind': 'physical'}
    request(base+'/listings', 'POST', listing, eva.token, 201)
    ana.call('/requirements', 'PUT', rules, 403)
    marta.refused(400, 'IDENTITY_LEVEL_UNREACHABLE', '/requirements', 'PUT', {**rules, 'rules': [{'operation': 'OFFER_MAKE', 'assurance': 'IA4'}]})
    assert marta.call('/requirements', 'PUT', rules)['policy']['version'] == 1
    assert 'IDENTITY_ASSURANCE_REQUIRED' in str(request(base+'/listings', 'POST', listing, eva.token, 403))
    request(base+'/listings', 'POST', listing, dora.token, 201)
    keys = {who: activate_economic(base, who.session) for who in (ana, pedro)}
    assert 'IDENTITY_ASSURANCE_REQUIRED' in str(request(base+'/economic/activate', 'POST', {'publicKeyBase64url': 'A'*43}, dora.token, 403)), 'IA2 is not IA3'
    agreement, _ = open_and_accept(base, ana.session, pedro.session, 'OFFER', 'Bicycle '+suffix, 'general', 60, None)
    trade = f"{base}/agreements/{agreement['id']}/trade"
    request(trade+'/activate', 'POST', {}, ana.token)

    # --- Incidents: one credential, a provider, a person's own wish. ---
    records = tomas.call('/admin/verifications')
    assert ana.id not in str(records) and all(k not in str(records) for k in ('displayName', 'userId')), 'records are not a directory of people'
    mine = next(r for r in records if r['id'] == second['id'])
    assert tomas.call(f"/admin/credentials/{mine['credentialId']}/revoke", 'POST', {}) == {'affected': 1}
    assert pedro.call('/me')['assurance'] == 'IA0'
    from economic_exchange_e2e import sign_authorization
    payload = request(trade+'/signing-payload', token=pedro.token)
    signed = {'credentialId': keys[pedro][2], 'signatureBase64url': sign_authorization(keys[pedro][0], payload['authorizationPayload'])}
    assert 'IDENTITY_ASSURANCE_REQUIRED' in str(request(trade+'/authorizations', 'POST', signed, pedro.token, 403)), 'a revoked credential authorises nothing'
    simulated = any(p['policy']['key'] == 'EXTERNAL_SIMULATOR' for p in tomas.call('/admin/settings')['providers'])
    if simulated:
        tomas.call('/admin/settings', 'PUT', {**settings, 'provider': 'EXTERNAL_SIMULATOR'})
        outside = eva.start(); assert outside['required'] == []
        eva.submit(outside); assert eva.wait(outside, 'VERIFIED')
        tomas.call('/security/providers/EXTERNAL_SIMULATOR', 'PUT', {'state': 'COMPROMISED'}, 403)
        assert eva.call('/security/providers/EXTERNAL_SIMULATOR', 'PUT', {'state': 'COMPROMISED'}) == {'affected': 1}
        assert eva.call('/me')['assurance'] == 'IA0' and ana.call('/me')['assurance'] == 'IA3', 'only what came from that provider'
        tomas.call('/admin/settings', 'PUT', settings)
    ana.call('/me', 'DELETE')
    assert ana.call('/me')['assurance'] == 'IA0' and pedro.call('/participants/'+ana.id) == {'verified': False}
    assert sql(f"select count(*) from stir.identity_subject where user_id='{ana.id}'") == '0'
    dashboard = eva.call('/security/dashboard')
    assert dashboard['retention']['healthy'] and dashboard['duplicateDocuments'] >= 1 and dashboard['replayAttempts'] >= 1 and dashboard['providerFailures'] >= 1, dashboard
    actions = {a['action'] for a in eva.call('/security/audit')} | {a['action'] for a in eva.call('/security/audit?page=1')}
    assert {'OPERATOR_ADDED', 'CONFIGURATION_CHANGED', 'EVIDENCE_VIEWED', 'REVIEW_APPROVED', 'CREDENTIAL_REVOKED', 'SUBJECT_ERASED', 'EVIDENCE_PURGED'} <= actions, actions

    # --- What an intruder would find: the whole database, the logs, a backup. ---
    letter = lambda n: 'TRWAGMYFPDXBNJZSQVHLCKE'[n % 23]
    personal = ['ERIKSSON', 'ANNA MARIA', '1980-01-01'] + [f'{n}{letter(n)}' for n in numbers] + [f'BAA{(n * 7) % 1000000:06d}' for n in numbers]
    dump = subprocess.run(['docker', 'exec', container('postgres'), 'pg_dump', '-U', 'postgres', '-d', 'idax', '-n', 'stir', '-n', 'stir_audit', '-n', 'ostris', '-n', 'idax_ledger'],
                          check=True, stdout=subprocess.PIPE).stdout.decode('utf-8', 'replace')
    logs = ''.join(subprocess.run(['docker', 'logs', '--since', started, container(s)], capture_output=True, text=True, errors='replace').stdout for s in ('stir', 'identity-engine', 'proxy', 'postgres'))
    for text, where in ((dump, 'database'), (logs, 'logs')):
        found = [p for p in personal if p in text]
        assert not found, (where, found)
        assert trial['sessionToken'] not in text, where
    engine = json.loads(subprocess.check_output(['docker', 'inspect', container('identity-engine')]))[0]
    assert engine['HostConfig']['ReadonlyRootfs'] and engine['HostConfig']['CapDrop'] == ['ALL'] and not engine['HostConfig']['PortBindings'] and len(engine['NetworkSettings']['Networks']) == 1
    escape = subprocess.run(['docker', 'exec', container('identity-engine'), 'python', '-c', "import socket; socket.create_connection(('1.1.1.1', 443), 4)"], capture_output=True)
    assert escape.returncode != 0, 'the engine has no way out'
    print('PASS HTTP IDENTITY VERIFICATION: named operators; a real document read and its holder matched to IA3, pictures destroyed; replayed and hostile files refused; '
          'another face and an expired document rejected; a reused document reviewed by the one person who took it; an engine outage waited out; requirements enforced; '
          f"revocation, {'a compromised provider, ' if simulated else ''}erasure; no personal data in the database or the logs.")

if __name__ == '__main__':
    main()
