"""The OpenBao side of STIR's identity verification (stir-doc OPENBAO_KYC_INTEGRATION.md): one Transit mount, one AppRole mount
and STIR's own policies, beside whatever else the instance keeps and without touching it. It never deletes, never edits a
mount it did not create, and never prints a secret.

An OpenBao administrator, once:
  setup [--bound-cidrs CIDR,...] [--namespace-create]   create what is missing (safe to repeat); --dry-run says what it would do

The KYC operator, with a token of the policy stir-kyc-operator:
  status                       keys, versions, what STIR may do now and when its SecretIDs end
  secret-id                    a new SecretID, as a wrapping token that opens once (15 minutes)
  rotate evidence|fingerprint|signing
  retire evidence|fingerprint|signing VERSION   destroys that version and every earlier one, for good
  disable evidence|fingerprint|signing|all      takes effect at once: STIR's tokens are revoked
  enable  evidence|fingerprint|signing|all
  revoke-credentials           destroys every SecretID and token of STIR

On the STIR host, without any OpenBao permission:
  install ROLE_ID              reads the wrapping token from standard input and writes .local/secrets/openbao_{role,secret}_id
  check                        signs in as STIR and proves what it can and cannot do; changes nothing

Environment: BAO_ADDR (https), BAO_CACERT, BAO_NAMESPACE, BAO_TOKEN (not for install and check).
"""
import argparse
import base64
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICIES = ROOT.parent / 'stir-backend/openbao'
SECRETS = ROOT / '.local/secrets'
MOUNT, AUTH, ROLE = 'transit-stir-kyc', 'approle-stir-kyc', 'stir-kyc-backend'
KEYS = {'evidence': ('stir-kyc-evidence', {'type': 'aes256-gcm96'}), 'fingerprint': ('stir-kyc-document-fingerprint', {'type': 'hmac', 'key_size': 32}),
        'signing': ('stir-kyc-credential-signing', {'type': 'ed25519'})}
POLICY = {'evidence': 'stir-kyc-evidence', 'fingerprint': 'stir-kyc-fingerprint', 'signing': 'stir-kyc-signing'}
NONE = 'stir-kyc-none'
# Fifteen minutes is how long a stolen token is worth; the SecretID ends too, so its renewal is a habit and not an accident.
ROLE_SETTINGS = {'token_type': 'service', 'token_ttl': '15m', 'token_max_ttl': '15m', 'token_no_default_policy': True, 'bind_secret_id': True, 'secret_id_ttl': '2160h', 'secret_id_num_uses': 0}
RATE = 50  # requests a second to the whole mount: a verification needs about thirty; guessing every DNI would take three weeks


class Refused(Exception):
    def __init__(self, status, errors): super().__init__(f'OpenBao answered {status}: {"; ".join(errors)[:300]}'); self.status = status


class Bao:
    def __init__(self, token=None):
        self.address, self.token, self.namespace = os.environ.get('BAO_ADDR', '').rstrip('/'), token, os.environ.get('BAO_NAMESPACE', '')
        if not self.address.startswith('https://'): raise SystemExit('BAO_ADDR must be an https:// address')
        self.tls = ssl.create_default_context(cafile=os.environ.get('BAO_CACERT') or None)

    def __call__(self, method, path, body=None, headers=None, missing=None):
        request = urllib.request.Request(f'{self.address}/v1/{path}', method=method, data=None if body is None else json.dumps(body).encode(), headers={'X-Vault-Request': 'true', **(headers or {})})
        if self.token: request.add_header('X-Vault-Token', self.token)
        if self.namespace: request.add_header('X-Vault-Namespace', self.namespace)
        try:
            with urllib.request.urlopen(request, timeout=10, context=self.tls) as response: data = response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404 and missing is not None: return missing
            try: errors = json.loads(error.read()).get('errors') or []
            except ValueError: errors = []
            raise Refused(error.code, errors)
        return json.loads(data) if data else {}


def policy_text(name): return (POLICIES / f'{name}.hcl').read_text(encoding='utf-8')

def setup(bao, args):
    def do(what, *call):
        print(('would ' if args.dry_run else '') + what)
        if not args.dry_run: bao(*call)
    if args.namespace_create:
        name, bao.namespace = bao.namespace, ''
        if not name or '/' in name: raise SystemExit('BAO_NAMESPACE must name the namespace to create')
        if not bao('GET', f'sys/namespaces/{name}', missing={}): do(f'create namespace {name}', 'POST', f'sys/namespaces/{name}', {})
        bao.namespace = name
        if args.dry_run: print('the rest depends on it'); return
    for path, listing, kind in ((MOUNT, 'sys/mounts', 'transit'), (AUTH, 'sys/auth', 'approle')):
        found = bao('GET', listing); found = found.get('data', found).get(path + '/')
        if found is None: do(f'enable {kind} at {path}', 'POST', f'{listing}/{path}', {'type': kind, 'description': 'STIR identity verification only'})
        elif found['type'] != kind: raise SystemExit(f'{path} exists and is {found["type"]}: nothing was changed')
    for key, settings in KEYS.values():
        if args.dry_run or not bao('GET', f'{MOUNT}/keys/{key}', missing={}):
            do(f'create key {key} ({settings["type"]}, not exportable)', 'POST', f'{MOUNT}/keys/{key}', {**settings, 'exportable': False, 'allow_plaintext_backup': False})
    for name in (*POLICY.values(), 'stir-kyc-operator'): do(f'write policy {name}', 'PUT', f'sys/policies/acl/{name}', {'policy': policy_text(name)})
    role = dict(ROLE_SETTINGS)
    if args.bound_cidrs: role.update(secret_id_bound_cidrs=args.bound_cidrs.split(','), token_bound_cidrs=args.bound_cidrs.split(','))
    existing = {} if args.dry_run else bao('GET', f'auth/{AUTH}/role/{ROLE}', missing={})
    if not existing: role['token_policies'] = ','.join(POLICY.values())  # an operator may have switched one off: repeating setup does not switch it on
    do(f'configure role {ROLE}', 'POST', f'auth/{AUTH}/role/{ROLE}', role)
    own, bao.namespace = bao.namespace, ''  # quotas and audit belong to the whole instance
    if args.dry_run or not bao('GET', 'sys/quotas/rate-limit/stir-kyc', missing={}):
        path = f'{own}/{MOUNT}/' if own else f'{MOUNT}/'
        do(f'limit {MOUNT} to {RATE} requests a second', 'POST', 'sys/quotas/rate-limit/stir-kyc', {'path': path, 'rate': RATE})
    if not args.bound_cidrs: print('WARNING: no --bound-cidrs: a stolen SecretID would work from any address that reaches OpenBao')
    if not args.dry_run:
        audit = bao('GET', 'sys/audit'); audit = audit.get('data', audit)
        if not any(isinstance(d, dict) and d.get('type') for d in audit.values()): print('WARNING: this OpenBao has no audit device enabled')
        bao.namespace = own
        print('RoleID for `install`:', bao('GET', f'auth/{AUTH}/role/{ROLE}/role-id')['data']['role_id'])

def allowed(bao): return [p for p in bao('GET', f'auth/{AUTH}/role/{ROLE}')['data']['token_policies'] if p != NONE]

def status(bao):
    for family, (key, _) in KEYS.items():
        data = bao('GET', f'{MOUNT}/keys/{key}')['data']
        first = max(data['min_decryption_version'], data['min_available_version'], 1)
        print(f"{family:12} {data['type']:14} version {data['latest_version']} active, {first} oldest usable, exportable {str(data['exportable']).lower()}")
    now = allowed(bao)
    print('STIR may use:', ', '.join(f for f, p in POLICY.items() if p in now) or 'nothing')
    for accessor in accessors(bao):
        found = bao('POST', f'auth/{AUTH}/role/{ROLE}/secret-id-accessor/lookup', {'secret_id_accessor': accessor}, missing={}).get('data')
        if found: print('SecretID ends', found['expiration_time'], 'made', found['creation_time'])

def accessors(bao): return bao('LIST', f'auth/{AUTH}/role/{ROLE}/secret-id', missing={'data': {'keys': []}})['data']['keys']
def cut(bao): bao('POST', f'sys/leases/revoke-prefix/auth/{AUTH}/login', {})

def switch(bao, family, on):
    chosen = set(POLICY) if family == 'all' else {family}
    now = {f for f, p in POLICY.items() if p in allowed(bao)}
    now = now | chosen if on else now - chosen
    bao('POST', f'auth/{AUTH}/role/{ROLE}/policies', {'token_policies': ','.join(POLICY[f] for f in POLICY if f in now) or NONE})
    cut(bao)
    print('STIR may use:', ', '.join(f for f in POLICY if f in now) or 'nothing')

def rotate(bao, family):
    key = KEYS[family][0]
    bao('POST', f'{MOUNT}/keys/{key}/rotate', {})
    print(f"{family}: version {bao('GET', f'{MOUNT}/keys/{key}')['data']['latest_version']} is active; earlier ones still work until retired. STIR notices within a minute.")

def retire(bao, family, version):
    key = KEYS[family][0]
    latest = bao('GET', f'{MOUNT}/keys/{key}')['data']['latest_version']
    if not 1 <= version < latest: raise SystemExit(f'Only versions before the active one ({latest}) can be retired: rotate first')
    bao('POST', f'{MOUNT}/keys/{key}/config', {'min_encryption_version': version + 1})
    bao('POST', f'{MOUNT}/keys/{key}/config', {'min_decryption_version': version + 1})
    bao('POST', f'{MOUNT}/keys/{key}/trim', {'min_available_version': version + 1})
    print(f'{family}: version {version} and earlier are destroyed.')

def secret_id(bao):
    answer = bao('POST', f'auth/{AUTH}/role/{ROLE}/secret-id', {}, headers={'X-Vault-Wrap-TTL': '15m'})
    print(answer['wrap_info']['token'])
    print('Opens once, for 15 minutes: give it to `openbao_kyc.py install` on the STIR host. If it does not open there, somebody else opened it.', file=sys.stderr)

def install(role_id):
    if not re.fullmatch(r'[A-Za-z0-9-]{20,60}', role_id): raise SystemExit('That is not a RoleID')
    token = sys.stdin.readline().strip()
    # Who made it is part of the check: a token made somewhere else would sign STIR in as somebody else's role.
    info = Bao()('POST', 'sys/wrapping/lookup', {'token': token})['data']
    if info['creation_path'].split(f'{AUTH}/')[-1] != f'role/{ROLE}/secret-id': raise SystemExit('This token does not come from STIR\'s role: do not use it')
    secret = Bao(token)('POST', 'sys/wrapping/unwrap', {})['data']['secret_id']
    for name, value in (('openbao_role_id', role_id), ('openbao_secret_id', secret)):
        # In place and 0644 in a 0700 directory, like every secret here (initialize.py): STIR reads it at its next login.
        (SECRETS / name).write_text(value, encoding='utf-8')
        if os.name != 'nt': (SECRETS / name).chmod(0o644)
    print('Installed. Run `openbao_kyc.py check`.')

def check():
    read = lambda name: (SECRETS / name).read_text(encoding='utf-8').strip()
    bao = Bao(); auth = bao('POST', f'auth/{AUTH}/login', {'role_id': read('openbao_role_id'), 'secret_id': read('openbao_secret_id')})['auth']
    bao.token, bad = auth['client_token'], []
    b64 = lambda text: base64.b64encode(text.encode()).decode()
    def may(expected, what, method, path, body=None):
        try:
            time.sleep(0.05)  # under the rate limit
            bao(method, path, body); got = True
        except Refused as refused:
            if refused.status not in (400, 403, 404, 405): raise
            got = refused.status != 403 and expected is not False
        print(('ok   ' if got == expected else 'WRONG'), 'can   ' if got else 'cannot', what)
        if got != expected: bad.append(what)
    if auth['lease_duration'] > 3600 or 'root' in auth['token_policies'] or 'default' in auth['token_policies']: bad.append('token'); print('WRONG the token lasts too long or carries other policies')
    evidence, fingerprint, signing = (KEYS[f][0] for f in ('evidence', 'fingerprint', 'signing'))
    may(True, 'wrap a key', 'POST', f'{MOUNT}/encrypt/{evidence}', {'plaintext': b64('x' * 32), 'associated_data': b64('check')})
    may(True, 'compute a fingerprint', 'POST', f'{MOUNT}/hmac/{fingerprint}', {'input': b64('check'), 'algorithm': 'sha2-256'})
    may(True, 'sign', 'POST', f'{MOUNT}/sign/{signing}', {'input': b64('check')})
    may(False, 'compute fingerprints in bulk', 'POST', f'{MOUNT}/hmac/{fingerprint}', {'algorithm': 'sha2-256', 'batch_input': [{'input': b64('1')}, {'input': b64('2')}]})
    may(False, 'wrap a key without its context', 'POST', f'{MOUNT}/encrypt/{evidence}', {'plaintext': b64('x' * 32)})
    for key in (evidence, fingerprint, signing):
        for kind in ('encryption-key', 'signing-key', 'hmac-key'): may(False, f'export {key} ({kind})', 'GET', f'{MOUNT}/export/{kind}/{key}')
        may(False, f'back up {key}', 'GET', f'{MOUNT}/backup/{key}')
        may(False, f'rotate {key}', 'POST', f'{MOUNT}/keys/{key}/rotate', {})
        may(False, f'configure {key}', 'POST', f'{MOUNT}/keys/{key}/config', {'deletion_allowed': True})
    may(False, 'create a key', 'POST', f'{MOUNT}/keys/check-{os.getpid()}', {'type': 'aes256-gcm96'})
    may(False, 'list its keys', 'LIST', f'{MOUNT}/keys')
    for path in ('sys/mounts', 'sys/auth', 'sys/policies/acl', 'sys/audit', 'sys/raw/core', f'auth/{AUTH}/role/{ROLE}', 'auth/token/lookup-self'): may(False, f'read {path}', 'GET', path)
    # Names of everything else on the instance are not known here: the administrator passes them.
    for other in filter(None, os.environ.get('BAO_CHECK_FORBIDDEN', '').split(',')):
        for method in ('GET', 'LIST', 'POST'): may(False, f'{method} {other}', method, other, {} if method == 'POST' else None)
    if bad: raise SystemExit(f'{len(bad)} permission(s) are not what they should be')

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    first = commands.add_parser('setup'); first.add_argument('--dry-run', action='store_true'); first.add_argument('--bound-cidrs'); first.add_argument('--namespace-create', action='store_true')
    for name in ('status', 'secret-id', 'revoke-credentials', 'check'): commands.add_parser(name)
    commands.add_parser('install').add_argument('role_id')
    commands.add_parser('rotate').add_argument('family', choices=KEYS)
    retiring = commands.add_parser('retire'); retiring.add_argument('family', choices=KEYS); retiring.add_argument('version', type=int)
    for name in ('disable', 'enable'): commands.add_parser(name).add_argument('family', choices=(*KEYS, 'all'))
    args = parser.parse_args()
    try:
        if args.command == 'install': return install(args.role_id)
        if args.command == 'check': return check()
        bao = Bao(os.environ.get('BAO_TOKEN') or sys.exit('BAO_TOKEN is needed'))
        if args.command == 'setup': setup(bao, args)
        elif args.command == 'status': status(bao)
        elif args.command == 'rotate': rotate(bao, args.family)
        elif args.command == 'retire': retire(bao, args.family, args.version)
        elif args.command in ('disable', 'enable'): switch(bao, args.family, args.command == 'enable')
        elif args.command == 'secret-id': secret_id(bao)
        elif args.command == 'revoke-credentials':
            for accessor in accessors(bao): bao('POST', f'auth/{AUTH}/role/{ROLE}/secret-id-accessor/destroy', {'secret_id_accessor': accessor}, missing={})
            cut(bao); print('STIR can no longer sign in. `secret-id` makes a new credential.')
    except Refused as refused: raise SystemExit(str(refused))
    except urllib.error.URLError as error: raise SystemExit(f'OpenBao does not answer: {type(error.reason).__name__}')

if __name__ == '__main__': main()
