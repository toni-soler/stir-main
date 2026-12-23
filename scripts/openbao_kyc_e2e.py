"""Proves openbao_kyc.py and STIR's policies on a disposable OpenBao that already keeps something else (openbao_test_server.py):
STIR and that something else cannot reach each other, the operator cannot become an administrator, a stolen token is worth little and
can be cut, retiring a key is final, the audit trail names who used which key without holding what was sent, and the storage of a
sealed instance gives nothing. Needs Docker and openssl; no STIR stack.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import openbao_kyc as kyc
import openbao_test_server as disposable

NAME, PORT = 'stir-openbao-e2e', int(os.environ.get('OPENBAO_TEST_PORT', '18201'))
b64 = lambda data: base64.b64encode(data if isinstance(data, bytes) else data.encode()).decode()


def tool(*args, token=None, stdin=None, ok=True, **extra):
    env = {**os.environ, 'BAO_ADDR': f'https://localhost:{PORT}', 'BAO_CACERT': str(disposable.DIRECTORY / 'ca.pem'), 'BAO_NAMESPACE': '', 'BAO_TOKEN': token or '', **extra}
    code = f'import sys; from pathlib import Path; import openbao_kyc as k; k.SECRETS = Path({str(SECRETS)!r}); sys.argv = ["openbao_kyc.py", *{list(args)!r}]; k.main()'
    done = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).parent, env=env, input=stdin, capture_output=True, text=True)
    assert (done.returncode == 0) == ok, (args, done.returncode, done.stdout, done.stderr)
    return done.stdout + (done.stderr if not ok else '')

def client(token=None):
    os.environ.update(BAO_ADDR=f'https://localhost:{PORT}', BAO_CACERT=str(disposable.DIRECTORY / 'ca.pem'), BAO_NAMESPACE='')
    return kyc.Bao(token)

def refused(status, call, *args, **kwargs):
    try: call(*args, **kwargs)
    except kyc.Refused as e:
        assert e.status in (status if isinstance(status, tuple) else (status,)), (args, e)
        return
    raise AssertionError(f'not refused: {args}')

def login(mount, role_id, secret): return client()('POST', f'auth/{mount}/login', {'role_id': role_id, 'secret_id': secret})['auth']['client_token']


def main():
    server = disposable.up(NAME, PORT)
    root = (disposable.DIRECTORY / 'root').read_text()
    admin = client(root)
    before = {path: admin('GET', path) for path in ('sys/policies/acl/neighbour', 'auth/approle/role/neighbour', 'transit-neighbour/keys/main')}
    mounts = set(admin('GET', 'sys/mounts')['data'])

    # --- Set up beside what is there, twice, without changing it. ---
    tool('setup', '--dry-run', token=root); assert set(admin('GET', 'sys/mounts')['data']) == mounts
    role_id = tool('setup', token=root).split('`install`:')[1].strip()
    tool('setup', token=root)
    assert set(admin('GET', 'sys/mounts')['data']) == mounts | {'transit-stir-kyc/'}
    for path, was in before.items(): assert admin('GET', path)['data'] == was['data'], path
    operator = admin('POST', 'auth/token/create', {'policies': ['stir-kyc-operator'], 'no_default_policy': True, 'ttl': '1h'})['auth']['client_token']

    # --- The credential travels closed and opens once. ---
    wrapped = tool('secret-id', token=operator).splitlines()[0]
    tool('install', role_id, stdin=wrapped + '\n')
    tool('install', role_id, stdin=wrapped + '\n', ok=False)
    foreign = admin('POST', 'auth/approle/role/neighbour/secret-id', {}, headers={'X-Vault-Wrap-TTL': '5m'})['wrap_info']['token']
    assert 'do not use it' in tool('install', role_id, stdin=foreign + '\n', ok=False)
    refused((400, 403), client(operator), 'POST', 'auth/approle-stir-kyc/role/stir-kyc-backend/secret-id', {})  # never unwrapped
    secret = (SECRETS / 'openbao_secret_id').read_text()

    # --- STIR: exactly its own three operations; nothing of the other tenant of this instance. ---
    others = 'neighbour/secret,transit-neighbour/keys/main,transit-neighbour/encrypt/main,transit-neighbour/decrypt/main,auth/approle/role/neighbour,auth/approle/role/neighbour/secret-id,sys/policies/acl/neighbour'
    print(tool('check', BAO_CHECK_FORBIDDEN=others))
    stir = login('approle-stir-kyc', role_id, secret)
    neighbour_role = admin('GET', 'auth/approle/role/neighbour/role-id')['data']['role_id']; neighbour_secret = admin('POST', 'auth/approle/role/neighbour/secret-id', {})['data']['secret_id']
    refused(400, login, 'approle', role_id, secret); refused(400, login, 'approle-stir-kyc', neighbour_role, neighbour_secret)

    # --- And the other way round. ---
    neighbour = client(login('approle', neighbour_role, neighbour_secret))
    assert neighbour('GET', 'neighbour/secret')['data'], 'its own work is untouched'
    context, dek = b64('tenant|row|kind'), b64(os.urandom(32))
    sealed = client(stir)('POST', 'transit-stir-kyc/encrypt/stir-kyc-evidence', {'plaintext': dek, 'associated_data': context})['data']['ciphertext']
    for method, path, body in (('POST', 'encrypt/stir-kyc-evidence', {'plaintext': dek, 'associated_data': context}), ('POST', 'decrypt/stir-kyc-evidence', {'ciphertext': sealed, 'associated_data': context}),
            ('POST', 'hmac/stir-kyc-document-fingerprint', {'input': dek, 'algorithm': 'sha2-256'}), ('POST', 'sign/stir-kyc-credential-signing', {'input': dek}),
            ('GET', 'keys/stir-kyc-evidence', None), ('LIST', 'keys', None), ('POST', 'keys/stir-kyc-evidence/rotate', {})): refused(403, neighbour, method, 'transit-stir-kyc/' + path, body)
    refused((400, 403), neighbour, 'POST', 'transit-neighbour/decrypt/main', {'ciphertext': sealed})
    refused(403, neighbour, 'POST', 'auth/approle-stir-kyc/role/stir-kyc-backend/secret-id', {})

    # --- The operator answers an incident; they cannot make themselves, or STIR, anything more. ---
    op = client(operator)
    everything = 'path "*" { capabilities = ["create","read","update","delete","list","sudo"] }'
    for method, path, body in (('PUT', 'sys/policies/acl/stir-kyc-evidence', {'policy': everything}), ('PUT', 'sys/policies/acl/stir-kyc-operator', {'policy': everything}), ('PUT', 'sys/policies/acl/new', {'policy': everything}),
            ('POST', 'auth/approle-stir-kyc/role/stir-kyc-backend/policies', {'token_policies': 'neighbour'}), ('POST', 'auth/approle-stir-kyc/role/stir-kyc-backend/policies', {'token_policies': 'stir-kyc-evidence,root'}),
            ('POST', 'auth/approle-stir-kyc/role/stir-kyc-backend/policies', {'token_policies': 'stir-kyc-operator'}), ('POST', 'auth/approle-stir-kyc/role/stir-kyc-backend', {'token_policies': 'neighbour'}),
            ('POST', 'auth/approle-stir-kyc/role/mine', {'token_policies': 'neighbour'}), ('POST', 'auth/token/create', {'policies': ['root']}), ('GET', 'neighbour/secret', None),
            ('POST', 'transit-stir-kyc/keys/stir-kyc-evidence/config', {'exportable': True}), ('POST', 'transit-stir-kyc/keys/stir-kyc-credential-signing/config', {'allow_plaintext_backup': True}),
            ('POST', 'transit-stir-kyc/keys/stir-kyc-evidence/config', {'deletion_allowed': True}), ('DELETE', 'transit-stir-kyc/keys/stir-kyc-evidence', None), ('GET', 'transit-stir-kyc/export/encryption-key/stir-kyc-evidence', None),
            ('GET', 'transit-stir-kyc/backup/stir-kyc-credential-signing', None), ('POST', 'transit-stir-kyc/decrypt/stir-kyc-evidence', {'ciphertext': sealed, 'associated_data': context}),
            ('POST', 'transit-stir-kyc/sign/stir-kyc-credential-signing', {'input': dek}), ('POST', 'sys/leases/revoke-prefix/auth/approle/login', {}), ('POST', 'sys/seal', {})): refused(403, op, method, path, body)
    # Even an administrator cannot take the keys out: that was fixed when they were made.
    for kind, key in (('encryption-key', 'stir-kyc-evidence'), ('hmac-key', 'stir-kyc-document-fingerprint'), ('signing-key', 'stir-kyc-credential-signing')): refused((400, 403), admin, 'GET', f'transit-stir-kyc/export/{kind}/{key}')

    # --- The switches: at once, one at a time, and without a word to the other tenant. ---
    sign = lambda token: client(token)('POST', 'transit-stir-kyc/sign/stir-kyc-credential-signing', {'input': dek})
    unwrap = lambda token, value=sealed: client(token)('POST', 'transit-stir-kyc/decrypt/stir-kyc-evidence', {'ciphertext': value, 'associated_data': context})['data']['plaintext']
    tool('disable', 'signing', token=operator)
    refused(403, unwrap, stir)  # the token in STIR's memory, or a thief's, is dead
    stir = login('approle-stir-kyc', role_id, secret)
    refused(403, sign, stir); assert unwrap(stir) == dek
    tool('disable', 'evidence', token=operator); tool('enable', 'signing', token=operator); stir = login('approle-stir-kyc', role_id, secret)
    refused(403, unwrap, stir); sign(stir)
    tool('disable', 'all', token=operator); stir = login('approle-stir-kyc', role_id, secret); refused(403, sign, stir)
    tool('setup', token=root); stir = login('approle-stir-kyc', role_id, secret); refused(403, sign, stir)  # setting up again reopens nothing
    tool('enable', 'all', token=operator); stir = login('approle-stir-kyc', role_id, secret); sign(stir)
    assert neighbour('GET', 'neighbour/secret')['data']

    # --- Rotation keeps what exists; retiring is final, also for an administrator and for old copies. ---
    tool('rotate', 'evidence', token=operator)
    assert unwrap(stir) == dek
    moved = client(stir)('POST', 'transit-stir-kyc/encrypt/stir-kyc-evidence', {'plaintext': dek, 'associated_data': context})['data']['ciphertext']
    assert moved.startswith('vault:v2:')
    tool('retire', 'evidence', '2', token=operator, ok=False)
    tool('retire', 'evidence', '1', token=operator)
    refused(400, unwrap, stir); assert unwrap(stir, moved) == dek
    for body in ({'min_decryption_version': 1}, {'min_encryption_version': 1}):
        try: admin('POST', 'transit-stir-kyc/keys/stir-kyc-evidence/config', body)
        except kyc.Refused: pass
    refused(400, unwrap, root)
    assert 'version 2 active, 2 oldest usable, exportable false' in tool('status', token=operator)

    # --- The rate limit counts what a thief could guess. ---
    guess = lambda n: client(stir)('POST', 'transit-stir-kyc/hmac/stir-kyc-document-fingerprint', {'input': b64(str(n)), 'algorithm': 'sha2-256'})
    allowed, started = 0, time.time()
    for n in range(120):
        try: guess(n); allowed += 1
        except kyc.Refused as e: assert e.status == 429, e
    elapsed = time.time() - started
    assert allowed <= kyc.RATE * (elapsed + 2), (allowed, elapsed)
    time.sleep(1.5)

    # --- Cut off for good. ---
    tool('revoke-credentials', token=operator)
    refused(403, sign, stir); refused((400, 403), login, 'approle-stir-kyc', role_id, secret)
    assert neighbour('GET', 'neighbour/secret')['data']

    # --- What the audit trail says, and what it does not. ---
    audit = disposable.docker('exec', NAME, 'cat', '/data/audit.log')
    entries = [json.loads(line) for line in audit.splitlines()]
    used = [e for e in entries if e['type'] == 'request' and e['request']['path'] == 'transit-stir-kyc/decrypt/stir-kyc-evidence' and e['auth'].get('metadata', {}).get('role_name') == 'stir-kyc-backend']
    assert used and all(e['time'] and e['request']['remote_address'] for e in used), 'who, which key, what, when, from where'
    for hidden in (dek, sealed, stir, secret, operator, 'PRETEND-NEIGHBOUR-SECRET'): assert hidden not in audit, 'the audit trail holds something it should not'

    # --- The same inside a namespace, where even a wrong policy could not name what is outside. ---
    inside = {'BAO_NAMESPACE': 'stir-kyc'}
    role_id = tool('setup', '--namespace-create', token=root, **inside).split('`install`:')[1].strip()
    boxed = client(root); boxed.namespace = 'stir-kyc'
    boxed('PUT', 'sys/policies/acl/mistake', {'policy': everything})
    boxed('POST', 'auth/approle-stir-kyc/role/stir-kyc-backend/secret-id', {})
    tool('install', role_id, stdin=tool('secret-id', token=root, **inside).splitlines()[0] + '\n', **inside)
    assert 'WRONG' not in tool('check', BAO_CHECK_FORBIDDEN='neighbour/secret', **inside)
    boxed.token = boxed('POST', 'auth/token/create', {'policies': ['mistake']})['auth']['client_token']
    assert boxed('GET', 'transit-stir-kyc/keys/stir-kyc-evidence')['data']
    refused((403, 404), boxed, 'GET', 'neighbour/secret')
    boxed.namespace = ''
    refused(403, boxed, 'GET', 'neighbour/secret'); refused(403, boxed, 'GET', 'transit-stir-kyc/keys/stir-kyc-evidence')

    # --- The machine is stolen switched off. ---
    server.seal()
    refused(503, sign, stir)
    storage = subprocess.run(['docker', 'exec', NAME, 'sh', '-c', 'cat $(find /data -type f ! -name audit.log)'], check=True, capture_output=True).stdout
    assert b'stir-kyc-credential-signing' in storage, 'the names of keys are readable, which is why they say nothing of anybody'
    for hidden in (b'PRETEND-NEIGHBOUR-SECRET', secret.encode(), base64.b64decode(dek)): assert hidden not in storage
    server.unseal()
    print(f'PASS OPENBAO: set up beside another tenant without touching it; neither reaches the other; the operator cannot escalate; keys cannot leave; switches and revocation act at once; '
          f'a retired version is gone for ever; {allowed} guesses in {elapsed:.1f}s; the audit trail names the key and holds no content; sealed storage shows names and no content.')

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        SECRETS = Path(folder)
        try: main()
        finally:
            if '--keep' not in sys.argv: disposable.down(NAME)
