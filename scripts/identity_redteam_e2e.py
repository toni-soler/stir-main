"""Attacks on identity verification from every seat, against a real isolated stack (stir-doc docs/security/kyc-red-team.md). Each one
is meant to fail; the script fails when one works. Needs the identity overlay on a project of its own, never a shared or real one: it
writes in the database as its owner. With --openbao NAME, the disposable OpenBao of openbao_test_server.py behind STIR, it also takes
the key service away and destroys keys.
"""
import base64
import concurrent.futures
import hashlib
import hmac
import json
import random
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import zlib

from credit_floor_e2e import AUTHORITY, MEMBER
from economic_exchange_e2e import make_user
from identity_e2e import CONSENT, Person, container, files, fresh, specimens
from multitenant import sql
from smoke import BASE, ROOT, request

OPENBAO = sys.argv[sys.argv.index('--openbao') + 1] if '--openbao' in sys.argv else None
EVIDENCE = '/var/lib/stir/identity-evidence'
APPROVE = {'decision': 'APPROVE', 'reason': 'DOCUMENT_AND_PERSON_CHECKED'}
findings = []


def call(method, path, token, body=None, headers=None):
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, method=method, data=data, headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + token} if token else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, r.read()
    except urllib.error.HTTPError as e: return e.code, e.read()

def execute(service, *command, stdin=None, check=False):
    return subprocess.run(['docker', 'exec', '-i', container(service), *command], input=stdin, capture_output=True, check=check)

def attempt(name, worked):
    print(('OPEN  ' if worked else 'closed'), name, flush=True)
    if worked: findings.append(name)

def owner(statement):
    """SQL as the owner of the database, with every trigger and policy out of the way."""
    done = subprocess.run(['docker', 'exec', '-i', container('postgres'), 'psql', '-q', '-U', 'postgres', '-d', 'idax', '-At', '-v', 'ON_ERROR_STOP=1'],
                          input=('set session_replication_role=replica; ' + statement).encode(), capture_output=True)
    if done.returncode: raise AssertionError((statement, done.stderr))
    return done.stdout.decode().strip()

def png(width, height, chunks=b''):
    def chunk(kind, data): return len(data).to_bytes(4, 'big') + kind + data + zlib.crc32(kind + data).to_bytes(4, 'big')
    header = width.to_bytes(4, 'big') + height.to_bytes(4, 'big') + b'\x08\x02\x00\x00\x00'
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunks + chunk(b'IDAT', zlib.compress(b'\0' * 1000)) + chunk(b'IEND', b'')

def text_bomb():
    data = b'x\0\0' + zlib.compress(bytes(9_000_000))
    return (len(data).to_bytes(4, 'big') + b'zTXt' + data + zlib.crc32(b'zTXt' + data).to_bytes(4, 'big')) * 4


def community(admin, suffix, name, *people):
    tenant = sql(f"select tenant_id from idax_core.tenant_create('stir-rt-{name}-{suffix}','STIR Red {name} {suffix}','active',false);")
    shell = f'/api/shell/v1/tenants/{tenant}'
    def role(key, permissions):
        row = request(shell+'/roles', 'POST', {'key': key+suffix, 'name': key, 'description': 'Red team fixture', 'enabled': True}, admin, (200, 201))
        request(shell+'/roles/'+row['id']+'/permissions', 'PUT', permissions, admin)
        return row['id']
    boss, member, base = role('rt-authority-', AUTHORITY), role('rt-member-', MEMBER), f'/api/stir/tenants/{tenant}'
    out = {n: Person(base, make_user(admin, tenant, boss if n == 'marta' else member, n + name, suffix)) for n in ('marta', *people)}
    sql(f"update idax_core.tenant_user set role='owner' where tenant_id='{tenant}' and user_id='{out['marta'].id}';")
    request(base+'/economic/marketplace/bootstrap', 'POST', {'communityName': name+' '+suffix, 'unitCode': 'RED', 'unitScale': 0}, out['marta'].token)
    for who, r in (('rosa', 'KYC_REVIEWER'), ('tomas', 'KYC_ADMIN'), ('eva', 'SECURITY_ADMIN')): out['marta'].call('/operators/'+out[who].id, 'PUT', {'roles': [r]})
    out['tomas'].call('/admin/settings', 'PUT', {'enabled': True, 'automaticApproval': False, 'provider': 'INTERNAL'})
    return tenant, base, out


def every_seat(admin, base, a, other_base, b, session, collecting, slot, picture, selfie):
    """A, B, C, D: every address with somebody else's ids, from every seat."""
    V, C, victim, mallory = session['id'], collecting['id'], a['victima'], a['mallory']
    ours, their_session = {'X-Identity-Session': session['sessionToken']}, {'X-Identity-Session': collecting['sessionToken']}
    theirs = [('GET', f'/verifications/{V}', None, {}), ('POST', f'/verifications/{V}/cancel', {}, {}), ('POST', f'/verifications/{V}/submit', {}, ours),
        ('POST', f'/verifications/{V}/uploads', {'kind': 'SELFIE'}, ours), ('POST', f'/verifications/{C}/uploads', {'kind': 'SELFIE'}, their_session),
        ('PUT', f"/verifications/{C}/uploads/{slot['uploadId']}", selfie, {'X-Identity-Upload': slot['uploadToken'], 'Content-Type': 'image/jpeg'}), ('POST', f'/verifications/{C}/submit', {}, their_session),
        ('POST', f'/verifications/{C}/cancel', {}, {}), ('GET', f'/verifications/{C}', None, {})]
    reviewing = [('GET', f'/reviews/{V}/pictures/{picture}', None, {}), ('POST', f'/reviews/{V}/decision', APPROVE, {}), ('POST', f'/reviews/{V}/take', {}, {})]
    running = [('PUT', '/admin/settings', {'enabled': True, 'automaticApproval': True, 'provider': 'INTERNAL'}, {}), ('GET', '/admin/verifications', None, {}), ('GET', '/admin/settings', None, {})]
    guarding = [('GET', '/security/audit', None, {}), ('PUT', '/security/providers/INTERNAL', {'state': 'COMPROMISED'}, {})] + [('POST', '/security/' + p, {}, {}) for p in
        ('purge-evidence', 'invalidate-sessions', 'force-reverification', 'fingerprints/1/retire')]
    naming = [('PUT', f'/operators/{mallory.id}', {'roles': ['KYC_ADMIN']}, {}), ('PUT', '/requirements', {'rules': [], 'explanation': 'x', 'reviewBy': '2030-01-01'}, {})]
    look = [('GET', '/reviews', None, {}), ('GET', '/security/dashboard', None, {}), ('GET', '/security/retention-status', None, {})]
    everything = theirs + reviewing + running + guarding + naming + look
    unsigned = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip('=') + '.' + victim.token.split('.')[1] + '.'
    seats = {
        'another member': (base, mallory.token, everything), 'the person themselves': (base, victim.token, reviewing + running + guarding + naming + look), 'the platform administrator': (base, admin, everything),
        'the community authority': (base, a['marta'].token, theirs + reviewing + running + guarding + look), 'the KYC administrator': (base, a['tomas'].token, theirs + reviewing + guarding + naming + look[:1]),
        'the security administrator': (base, a['eva'].token, theirs + reviewing + running[:1] + naming + look[:1]), 'the reviewer who holds it': (base, a['rosa'].token, theirs + running + guarding + naming + look[1:]),
        'another reviewer': (base, a['ruben'].token, theirs + reviewing + running + guarding + naming + look[1:]), 'nobody': (base, None, everything), 'a damaged token': (base, victim.token[:-20] + 'A' * 20, theirs + reviewing + look),
        'an unsigned token': (base, unsigned, theirs + look), "another community's reviewer, here": (base, b['rosa'].token, everything), "another community's reviewer, from there": (other_base, b['rosa'].token, theirs + reviewing),
        "another community's security, from there": (other_base, b['eva'].token, theirs + reviewing), "another community's administrator, from there": (other_base, b['tomas'].token, theirs + reviewing)}
    tried = 0
    for seat, (where, token, requests) in seats.items():
        for method, path, body, headers in requests:
            status, answer = call(method, where + '/identity/v1' + path, token, body, headers); tried += 1
            if not 400 <= status < 500 or status == 429: attempt(f'{seat}: {method} {path} -> {status} {answer[:120]!r}', True)
            for word in (victim.id, 'signature', 'canonicalJson', 'wrapped'):
                if word in answer.decode('utf-8', 'replace'): attempt(f'{seat}: {method} {path} tells {word}', True)
    attempt(f'{tried} requests with ids that are not theirs, from {len(seats)} seats', False)
    assert victim.call('/verifications/' + V)['status'] == 'PENDING_REVIEW' and a['carla'].call('/verifications/' + C)['status'] == 'COLLECTING', 'nothing of it moved'
    def said(verification):
        status, answer = call('GET', f'{base}/identity/v1/verifications/{verification}', mallory.token)
        return status, {k: v for k, v in json.loads(answer).items() if k not in ('timestamp', 'path', 'requestId')}
    attempt('telling an existing verification from an invented one', said(V) != said(uuid.uuid4()))


def asking_for_more(base, a, V, other_tenant):
    ask = {'assurance': 'IA3', 'documentType': 'ID_CARD', 'documentCountry': 'ES', 'consentVersion': CONSENT}
    for name, extra in (('IA4', {'assurance': 'IA4'}), ('IA1', {'assurance': 'IA1'}), ('subjectId', {'subjectId': a['victima'].id}), ('tenantId', {'tenantId': other_tenant}), ('status', {'status': 'VERIFIED'}),
            ('claims', {'claims': {'identityVerified': True}}), ('provider', {'provider': 'EXTERNAL_SIMULATOR'}), ('no consent', {'consentVersion': 'x'}), ('a path as country', {'documentCountry': '../'}),
            ('SQL as type', {'documentType': "ID_CARD' or 1=1--"}), ('no level', {'assurance': None})):
        attempt(f'starting with {name}', call('POST', base + '/identity/v1/verifications', a['mallory'].token, {**ask, **extra})[0] != 400)
    attempt('a decision above what was asked', call('POST', f'{base}/identity/v1/reviews/{V}/decision', a['rosa'].token, {**APPROVE, 'assurance': 'IA4'})[0] != 400)
    attempt('the authority naming itself reviewer', call('PUT', f"{base}/identity/v1/operators/{a['marta'].id}", a['marta'].token, {'roles': ['KYC_REVIEWER']})[0] != 409)
    return ask


EXIF = b'\xff\xe1' + (2 + 6 + 58).to_bytes(2, 'big') + b'Exif\0\0' + b'../../etc/passwd\0<svg/onload=alert(1)>'.ljust(58, b' ')

def hostile_files(base, nora, jpeg):
    """I."""
    trial, before = nora.start(), len(files())
    path = f"{base}/identity/v1/verifications/{trial['id']}/uploads/"
    def slot(): return nora.call(f"/verifications/{trial['id']}/uploads", 'POST', {'kind': 'SELFIE'}, headers={'X-Identity-Session': trial['sessionToken']})
    huge_frame = jpeg[:2] + b'\xff\xc0\x00\x11\x08\xff\xff\xff\xff\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01' + jpeg[2:]
    hostile = {'svg': b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>".ljust(400), 'html': b'<html><script>alert(1)</script></html>'.ljust(400), 'pdf': b'%PDF-1.7\n1 0 obj<</JS(app.alert(1))>>'.ljust(400),
        'zip': b'PK\x03\x04' + bytes(400), 'gzip bomb': zlib.compress(bytes(5_000_000)), 'gif': b'GIF89a' + bytes(400), 'webp': b'RIFF\0\0\0\0WEBPVP8 ' + bytes(400), 'tiff': b'II*\0' + bytes(400), 'exe': b'MZ' + bytes(400),
        'empty': b'', 'one byte': b'\xff', 'nulls': bytes(5000), 'text': 'ñ‮gpj.exe'.encode() * 50, 'jpeg cut': jpeg[:300], 'jpeg noise': jpeg[:600] + secrets.token_bytes(3000), 'jpeg of 65535 x 65535': huge_frame,
        'png cut': png(400, 400)[:50], 'png with no pixels': png(800, 800), 'pixel bomb': png(60000, 60000), 'just under the limit': png(7999, 5000), 'one line': png(8000, 1), 'png text bomb': png(800, 800, text_bomb())}
    slowest = 0
    for name, body in hostile.items():
        s, at = slot(), time.time()
        status, answer = call('PUT', path + s['uploadId'] + '?name=../../x.jpg', nora.token, body, {'X-Identity-Upload': s['uploadToken'], 'Content-Type': 'image/jpeg'})
        slowest = max(slowest, time.time() - at)
        attempt(f'file: {name}', not 400 <= status < 500 or status == 429)
        if any(word in answer for word in (b'Exception', b'at org.', b'opencv', b'libjpeg', b'/var/')): attempt(f'file: {name} makes it talk {answer[:100]}', True)
    attempt(f'a file that keeps it busy (slowest {slowest:.1f}s)', slowest > 45)
    for content_type in ('multipart/form-data; boundary=x', 'text/html', 'application/json'):
        s = slot()
        attempt(f'sent as {content_type}', call('PUT', path + s['uploadId'], nora.token, jpeg, {'X-Identity-Upload': s['uploadToken'], 'Content-Type': content_type})[0] not in (415, 400))
    attempt('a refused file that stays', len(files()) != before)
    # A picture carrying a payload is taken, as pixels.
    nora.upload(trial, 'SELFIE', jpeg[:2] + EXIF + fresh(jpeg)[2:] + b'<script>alert(document.domain)</script>PK\x03\x04')
    nora.call(f"/verifications/{trial['id']}/cancel", 'POST', {})
    assert len(files()) == before


def replay_and_races(base, a, V, ask, other):
    """J, and doing two things at once."""
    nora, mallory = a['nora'], a['mallory']
    trial, shot = nora.start(), fresh(other['selfie'])
    nora.upload(trial, 'SELFIE', shot)
    for name, again in (('the same file', shot), ('with a trailer', shot + b'x'), ('with other metadata', shot[:2] + EXIF + shot[2:])):
        attempt(f'the first selfie as the turned one, {name}', 'IDENTITY_PICTURE_USED' not in nora.upload(trial, 'SELFIE_CHALLENGE', again, (200, 409)))
    s = nora.call(f"/verifications/{trial['id']}/uploads", 'POST', {'kind': 'SELFIE_CHALLENGE'}, headers={'X-Identity-Session': trial['sessionToken']})
    side = fresh(other['left'])
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        used = list(pool.map(lambda _: call('PUT', f"{base}/identity/v1/verifications/{trial['id']}/uploads/{s['uploadId']}", nora.token, side, {'X-Identity-Upload': s['uploadToken'], 'Content-Type': 'image/jpeg'})[0], range(8)))
        attempt(f'one slot used twice at the same time {sorted(used)}', used.count(200) != 1)
        starts = list(pool.map(lambda _: call('POST', base + '/identity/v1/verifications', mallory.token, ask)[0], range(6)))
        live = sql(f"select count(*) from stir.identity_verification v join stir.identity_subject s on s.id=v.subject_id where s.user_id='{mallory.id}' and v.status='COLLECTING'")
        attempt(f'two live verifications of one person {sorted(starts)}', live != '1' or 201 not in starts)
        decided = list(pool.map(lambda _: call('POST', f'{base}/identity/v1/reviews/{V}/decision', a['rosa'].token, APPROVE)[0], range(4)))
        attempt(f'a decision taken twice {sorted(decided)}', decided.count(200) != 1 or sql(f"select count(*) from stir.identity_credential where verification_id='{V}'") != '1')
    nora.call(f"/verifications/{trial['id']}/cancel", 'POST', {})


def forgery_by_sql(a):
    """K: the owner of the database, with every guard off, tries to make a verified person."""
    victim, mallory = a['victima'], a['mallory']
    mine, stolen = (owner(f"select id from stir.identity_subject where user_id='{p.id}'") for p in (mallory, victim))
    level = lambda person: person.call('/me')['assurance']
    assert level(victim) == 'IA3'
    owner("alter table stir.identity_credential drop constraint identity_credential_verification_id_key; insert into stir.identity_credential "
        f"select gen_random_uuid(),tenant_id,'{mine}',verification_id,provider,'IA3',canonical_json,digest_sha256,signature,signing_key_version,credential_version,issued_at,expires_at,status,ended_at,ended_by_user_id,end_reason "
        f"from stir.identity_credential where subject_id='{stolen}'")
    attempt("SQL: a copy of somebody's credential", level(mallory) != 'IA0')
    owner(f"update stir.identity_credential set canonical_json=replace(canonical_json,'{stolen}','{mine}') where subject_id='{mine}'")
    attempt('SQL: the copy with the names changed', level(mallory) != 'IA0')
    owner(f"delete from stir.identity_credential where subject_id='{mine}'; alter table stir.identity_credential add constraint identity_credential_verification_id_key unique (verification_id)")
    owner(f"update stir.identity_subject set user_id=gen_random_uuid() where id='{mine}'; update stir.identity_subject set user_id='{mallory.id}' where id='{stolen}'")
    attempt("SQL: somebody's verified subject on my account", level(mallory) != 'IA0' or victim.call('/participants/' + mallory.id)['verified'])
    owner(f"update stir.identity_subject set user_id='{victim.id}' where id='{stolen}'; update stir.identity_subject set user_id='{mallory.id}' where id='{mine}'")
    owner(f"update stir.identity_verification set status='VERIFIED',assurance_level='IA3',completed_at=now(),session_digest=null where subject_id='{mine}' and status='COLLECTING'")
    attempt('SQL: a verification marked as verified', level(mallory) != 'IA0')
    owner(f"update stir.identity_credential set assurance_level='IA4',expires_at='2099-01-01' where subject_id='{stolen}'")
    attempt('SQL: a higher level or a later date beside the signature', level(victim) != 'IA3' or victim.call('/me')['expiresAt'].startswith('2099'))
    return stolen


def the_disk(a, collecting, card, other):
    """F: where pictures wait, and every place they should not be. Returns the wrapped keys seen."""
    for kind, image in (('DOCUMENT_FRONT', card['front']), ('SELFIE', other['selfie'])): a['carla'].upload(collecting, kind, fresh(image))
    listing = [line.split() for line in execute('stir', 'ls', '-lan', EVIDENCE, check=True).stdout.decode().splitlines()[1:]]
    entries = [line for line in listing if line[-1] not in ('.', '..')]
    attempt('files others can read, or with a name that says something', not entries or any(e[0][:10] != '-rw-------' or e[2] != '10001' or len(e[-1]) != 43 or not e[-1].endswith('.sealed') for e in entries))
    raw = execute('stir', 'sh', '-c', f'cat {EVIDENCE}/*.sealed', check=True).stdout
    attempt('pictures readable on the volume', any(mark in raw for mark in (b'\xff\xd8\xff\xe0', b'JFIF', b'IHDR', b'Exif')))
    attempt('ciphertext with patterns', len(zlib.compress(raw)) < 0.99 * len(raw))
    keys = [bytes.fromhex(k) for k in sql(f"select encode(wrapped_key,'hex') from stir.identity_evidence where verification_id='{collecting['id']}' and status<>'PURGED'").split()]
    attempt('two pictures with one key', len(set(keys)) != 2)
    for service, places in (('stir', '/tmp /app /var/tmp /dev/shm'), ('proxy', '/tmp /var/tmp /data /config /dev/shm'), ('postgres', '/tmp /dev/shm')):
        found = execute(service, 'sh', '-c', f"grep -rlE 'JFIF|IHDR' {places} 2>/dev/null | grep -v '[.]jar$' | head").stdout.decode().split()
        attempt(f'a picture left in {service} {found[:3]}', bool(found))
    return keys


PROBE = '''
import json, os, socket
def works(what, *args):
    try: what(*args); return True
    except OSError: return False
def write(d): open(d + "/x", "w").write("x"); os.unlink(d + "/x")
tcp = lambda h, p: socket.create_connection((h, p), 1.5).close()
print(json.dumps({"open": [f"{h}:{p}" for h in HOSTS for p in (22, 53, 80, 443, 2375, 5432, 8080, 8200) if works(tcp, h, p)],
  "names": [n for n in ("example.com", "postgres", "minio", "shell", "proxy", "ostris", "openbao", "host.docker.internal") if works(socket.gethostbyname, n)],
  "writes": [d for d in ("/", "/app", "/tmp", "/dev/shm", "/run", "/var/tmp", "/run/secrets", "/home") if works(write, d)],
  "memory": works(lambda: open("/proc/1/environ", "rb").read(1)), "seccomp": [l.split()[1] for l in open("/proc/self/status") if l.startswith("Seccomp:")][0]}))
'''

def the_containers(admin):
    """G, H."""
    inspect = lambda *what: json.loads(subprocess.check_output(['docker', *what]))[0]
    engine, stir = (inspect('inspect', container(s)) for s in ('identity-engine', 'stir'))
    for name, c in (('engine', engine), ('stir', stir)):
        h = c['HostConfig']
        no_core = any(u['Name'] == 'core' and u['Hard'] == 0 for u in h['Ulimits'] or [])
        attempt(f'{name}: a writable root, a capability, more privileges, a core dump, swap or root', h['Privileged'] or not h['ReadonlyRootfs'] or h['CapDrop'] != ['ALL'] or 'no-new-privileges:true' not in (h['SecurityOpt'] or [])
            or not no_core or not h['Memory'] or h['MemorySwap'] != h['Memory'] or c['Config']['User'] in ('', '0', 'root'))
        attempt(f'{name}: a folder or the Docker socket of the host', any(m['Type'] == 'bind' and not m['Destination'].startswith('/run/secrets/') for m in c['Mounts']))
        attempt(f'{name}: a secret in its environment', any(k.split('=')[0].lower().endswith(('token', 'password', 'secret_id', 'keyring')) and k.split('=', 1)[1] for k in c['Config']['Env'] if '=' in k))
    gateways = [c.get('Gateway') for n in {*engine['NetworkSettings']['Networks'], *stir['NetworkSettings']['Networks']} for c in inspect('network', 'inspect', n)['IPAM']['Config']]
    hosts = [g for g in gateways if g] + ['1.1.1.1', '169.254.169.254', '100.100.100.200']
    cage = json.loads(execute('identity-engine', 'python', '-', stdin=f'HOSTS = {hosts!r}\n{PROBE}'.encode(), check=True).stdout)
    attempt(f"engine: a way out {cage['open']} {cage['names']}", bool(cage['open'] or cage['names']))
    attempt(f"engine: somewhere to write {cage['writes']}", bool(cage['writes'])); attempt('engine: the memory of its server', cage['memory']); attempt('engine: no seccomp filter', cage['seccomp'] != '2')
    attempt('stir: attaching to the process for a heap dump', execute('stir', 'sh', '-c', 'touch /tmp/.attach_pid1; kill -3 1; sleep 2; test -e /tmp/.java_pid1').returncode == 0)
    execute('stir', 'rm', '-f', '/tmp/.attach_pid1')
    for path in ('env', 'heapdump', 'threaddump', 'configprops', 'loggers', 'metrics', 'mappings', 'beans'):
        inside = execute('stir', 'wget', '-S', '-O', '/dev/null', f'http://localhost:8096/actuator/{path}').stderr
        attempt(f'actuator/{path}', b' 200' in inside or any(call('GET', f'/api/stir/actuator/{path}', t)[0] == 200 for t in (None, admin)))


def the_dump(tenant, numbers, tokens, stolen):
    """E: the whole database."""
    letter = lambda n: 'TRWAGMYFPDXBNJZSQVHLCKE'[n % 23]
    dump = subprocess.run(['docker', 'exec', container('postgres'), 'pg_dump', '-U', 'postgres', '-d', 'idax', '-n', 'stir', '-n', 'stir_audit', '-n', 'ostris', '-n', 'idax_ledger'], check=True, capture_output=True).stdout.decode('utf-8', 'replace')
    personal = ['ERIKSSON', 'ANNA MARIA', '1980-01-01'] + [f'{n}{letter(n)}' for n in numbers] + [f'BAA{(n * 7) % 1000000:06d}' for n in numbers]
    attempt('dump: names, numbers or dates', any(p in dump for p in personal))
    attempt('dump: a picture', any(p in dump for p in ('/9j/4AAQ', 'ffd8ffe0', 'iVBORw0KGgo')))
    attempt('dump: a token or a private key', any(t in dump for t in tokens) or 'PRIVATE KEY' in dump)
    macs = set(owner('select mac from stir.identity_document_fingerprint').split())
    dni, number = f'{numbers[0]}{letter(numbers[0])}', f'BAA{(numbers[0] * 7) % 1000000:06d}'
    texts = [t for v in (dni, dni[:8], number, f'ES|{dni}', f'ES|CARD|{number}') for t in (v, f'STIR-IDENTITY-FINGERPRINT-1|{tenant}|NATIONAL_ID\0{v}', f'STIR-IDENTITY-FINGERPRINT-1|{tenant}|DOCUMENT\0{v}')]
    guesses = {hashlib.sha256(t.encode()).hexdigest() for t in texts} | {hmac.new(k, t.encode(), 'sha256').hexdigest() for t in texts for k in (tenant.encode(), b'', bytes(32), stolen.encode())}
    attempt(f'dump: a fingerprint recognised by knowing the number ({len(guesses)} ways)', not macs or bool(guesses & macs))
    return personal


def the_erased(victim, stolen):
    victim.call('/me', 'DELETE')
    attempt('erased: notices whose hour finds the person', owner(f"select count(*) from stir.notification where recipient_user_id='{victim.id}' and type='IDENTITY_UPDATED'") != '0')
    attempt('erased: the account, from the audit chain', owner("select count(*) from stir_audit.mutation_event e join stir.identity_subject t on e.entity_key->>'id'=t.id::text cross join idax_core.app_user u "
        f"where e.table_name='identity_subject' and t.id='{stolen}' and e.new_row_digest=sha256(convert_to((to_jsonb(t)||jsonb_build_object('user_id',u.user_id,'status','ACTIVE','erased_at',null))::text,'UTF8'))") != '0')


def the_key_service(a, base, card, holder):
    """OpenBao not answering, gone, sealed; then a version destroyed for good."""
    import openbao_test_server as disposable
    server, root = disposable.Server(OPENBAO), (disposable.DIRECTORY / 'root').read_text()
    network = next(n for n in json.loads(subprocess.check_output(['docker', 'inspect', OPENBAO]))[0]['NetworkSettings']['Networks'] if n != 'bridge')
    docker = lambda *args: subprocess.run(['docker', *args], check=True, capture_output=True)
    rosa, nora, mallory = a['rosa'], a['nora'], a['mallory']
    def until(want, seconds=90):
        end = time.time() + seconds
        while time.time() < end:
            if want(): return True
            time.sleep(2)
        return False
    assert a['eva'].call('/security/dashboard')['keys']['service']['kind'] == 'OPENBAO'
    session, view = nora.verify(card, holder); assert view['status'] == 'PENDING_REVIEW', view
    rosa.call(f"/reviews/{session['id']}/take", 'POST', {})
    evidence = sql(f"select id from stir.identity_evidence where verification_id='{session['id']}' and kind='SELFIE'")
    review = f"{base}/identity/v1/reviews/{session['id']}"
    look = lambda: call('GET', f'{review}/pictures/{evidence}', rosa.token)[0]
    assert look() == 200
    copied = bytes.fromhex(sql(f"select encode(wrapped_key,'hex') from stir.identity_evidence where id='{evidence}'")).decode()
    context = base64.b64encode(f"STIR-IDENTITY-EVIDENCE-1|{base.split('/')[-1]}|{evidence}|SELFIE".encode()).decode()
    opens = lambda text: server.bao('write', '-field=plaintext', 'transit-stir-kyc/decrypt/stir-kyc-evidence', 'ciphertext=' + text, 'associated_data=' + context, token=root, check=False).returncode == 0
    assert opens(copied)
    ask = {'assurance': 'IA2', 'documentType': 'ID_CARD', 'documentCountry': 'ES', 'consentVersion': CONSENT}
    for how, stop, start in (('not answering', lambda: docker('pause', OPENBAO), lambda: docker('unpause', OPENBAO)), ('sealed', server.seal, server.unseal),
            ('unreachable', lambda: docker('network', 'disconnect', network, OPENBAO), lambda: docker('network', 'connect', '--alias', 'openbao', network, OPENBAO))):
        stop()
        try:
            slowest, answers = 0, set()
            for _ in range(8):
                at = time.time(); answers.add(look()); slowest = max(slowest, time.time() - at)
            attempt(f'OpenBao {how}: a picture opened without it {answers}', answers != {503})
            attempt(f'OpenBao {how}: somebody waiting long (slowest {slowest:.1f}s)', slowest > 12)
            attempt(f'OpenBao {how}: approving without a signature', call('POST', review + '/decision', rosa.token, APPROVE)[0] != 503)
            attempt(f'OpenBao {how}: offering to begin', mallory.call('/me')['available'])
            began = call('POST', base + '/identity/v1/verifications', a['eva'].token, ask)[0]  # somebody whose daily attempts are not spent
            attempt(f'OpenBao {how}: beginning anyway ({began})', began != 503)
            attempt(f'OpenBao {how}: the rest of STIR stops', call('GET', base + '/listings', mallory.token)[0] != 200)
        finally: start()
        assert until(lambda: look() == 200) and until(lambda: mallory.call('/me')['available']), f'back after {how}'
    # Rotate, let STIR move what is in use, and destroy the old version: no copy of a deleted key opens anything ever again.
    key = 'transit-stir-kyc/keys/stir-kyc-evidence'
    server.bao('write', '-f', key + '/rotate', token=root)
    active = json.loads(server.bao('read', '-format=json', key, token=root))['data']['latest_version']
    assert until(lambda: sql(f"select count(*) from stir.identity_evidence where status<>'PURGED' and key_version<>{1000 + active}") == '0', 200), 'STIR moves the keys in use by itself'
    for setting in ('min_encryption_version', 'min_decryption_version'): server.bao('write', key + '/config', f'{setting}={active}', token=root)
    server.bao('write', key + '/trim', f'min_available_version={active}', token=root)
    attempt('a copied wrapped key, after its version was destroyed', opens(copied))
    assert look() == 200, 'the review goes on'
    # A rotated signing key: new credentials with the new one.
    server.bao('write', '-f', 'transit-stir-kyc/keys/stir-kyc-credential-signing/rotate', token=root)
    rosa.call(f"/reviews/{session['id']}/decision", 'POST', APPROVE)
    assert nora.call('/me')['assurance'] == 'IA3'
    audit = disposable.docker('exec', OPENBAO, 'cat', '/data/audit.log')
    attempt('OpenBao audit: a wrapped key, a context or a picture in the clear', any(t in audit for t in (copied, context, evidence, 'ERIKSSON', '/9j/')))
    assert 'stir-kyc-backend' in audit and 'transit-stir-kyc/decrypt/stir-kyc-evidence' in audit


def main():
    started = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime())
    numbers = random.sample(range(10_000_000, 99_999_999), 3)
    pictures = specimens(*numbers); holder, other = pictures['holder'], pictures['other']
    admin = request('/api/shell/v1/auth/login', 'POST', {'email': 'admin@stir.test', 'password': (ROOT/'.local/secrets/login_password').read_text().strip()})['accessToken']
    suffix = uuid.uuid4().hex[:8]
    tenant, base, a = community(admin, suffix, 'a', 'rosa', 'ruben', 'tomas', 'eva', 'victima', 'mallory', 'carla', 'nora')
    other_tenant, other_base, b = community(admin, suffix, 'b', 'rosa', 'tomas', 'eva')
    a['marta'].call('/operators/'+a['ruben'].id, 'PUT', {'roles': ['KYC_REVIEWER']})
    victim, carla = a['victima'], a['carla']

    # Everything there is to steal: a verification under review, held by one reviewer, and another half way.
    session, view = victim.verify(pictures['card0'], holder); assert view['status'] == 'PENDING_REVIEW', view
    picture = a['rosa'].call(f"/reviews/{session['id']}/take", 'POST', {})['pictures'][0]['id']
    collecting = carla.start()
    slot = carla.call(f"/verifications/{collecting['id']}/uploads", 'POST', {'kind': 'SELFIE'}, headers={'X-Identity-Session': collecting['sessionToken']})
    tokens = [session['sessionToken'], collecting['sessionToken'], slot['uploadToken'], victim.token]

    every_seat(admin, base, a, other_base, b, session, collecting, slot, picture, holder['selfie'])
    ask = asking_for_more(base, a, session['id'], other_tenant)
    hostile_files(base, a['nora'], other['selfie'])
    keys = the_disk(a, collecting, pictures['card1'], other)
    replay_and_races(base, a, session['id'], ask, other)
    attempt('the reviewer looking again after deciding', call('GET', f"{base}/identity/v1/reviews/{session['id']}/pictures/{picture}", a['rosa'].token)[0] != 404)
    stolen = forgery_by_sql(a)
    the_containers(admin)
    personal = the_dump(tenant, numbers, tokens, stolen)
    the_erased(victim, stolen)

    carla.call(f"/verifications/{collecting['id']}/cancel", 'POST', {})
    assert files() == [] and sql("select count(*) from stir.identity_evidence where status='PURGED' and wrapped_key is not null") == '0'
    if keys[0].startswith(b'vault:'):
        traces = execute('postgres', 'sh', '-c', 'cat > /tmp/k; grep -rlaF -f /tmp/k /var/lib/postgresql/data/pg_wal /var/lib/postgresql/data/base; rm -f /tmp/k', stdin=b'\n'.join(keys)).stdout.split()
        print(f'note   deleted wrapped keys are still in {len(traces)} PostgreSQL files: why old versions of the key are destroyed')
    if OPENBAO: the_key_service(a, base, pictures['card2'], holder)

    # L: everything every container said.
    needles = personal + tokens + ['Bearer ey', '/9j/4AAQ', 'vault:v']
    for name in ('identity_engine_token', 'openbao_secret_id'):
        secret = ROOT/'.local/secrets'/name
        if secret.exists() and secret.read_text().strip(): needles.append(secret.read_text().strip())
    for service in ('stir', 'identity-engine', 'proxy', 'postgres', 'shell'):
        done = subprocess.run(['docker', 'logs', '--since', started, container(service)], capture_output=True)
        found = [n[:12] for n in needles if n.encode() in done.stdout + done.stderr]
        attempt(f'logs of {service} {found}', bool(found))
    assert a['eva'].call('/security/retention-status')['healthy']
    if findings: raise SystemExit(f'FAIL {len(findings)} open:\n' + '\n'.join(findings))
    print(f"PASS RED TEAM IDENTITY{' WITH OPENBAO' if OPENBAO else ''}: every attack refused.")

if __name__ == '__main__':
    main()
