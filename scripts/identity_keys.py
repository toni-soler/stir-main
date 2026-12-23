"""The identity keyring: the secret behind identity verification (stir-doc docs/security/kyc-key-rotation.md).

Three families of keys, each versioned: `wrapping` encrypts the key of each picture, `fingerprint` makes the keyed
fingerprints that notice a document used twice, `signing` signs credentials. initialize.py creates it once.

  python scripts/identity_keys.py status
  python scripts/identity_keys.py rotate wrapping|fingerprint|signing     add a version and make it the active one
  python scripts/identity_keys.py retire wrapping|fingerprint|signing N   remove an old version (what it protects ends)
  python scripts/identity_keys.py hand-over                               the keys go to OpenBao: write what is still needed to read
                                                                          and check what this keyring made (identity_keyring_before)

Restart stir afterwards. Keep a copy of the file off this host, apart from the database backups.
"""
import base64
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / '.local/secrets/identity_keyring'
FAMILIES = ('wrapping', 'fingerprint', 'signing')

def openssl():
    found = shutil.which('openssl') or str(Path(os.environ.get('ProgramFiles', '')) / 'Git/usr/bin/openssl.exe')
    if not Path(found).exists(): raise SystemExit('OpenSSL is required for the identity signing key')
    return found

def new_key(family):
    if family != 'signing': return base64.b64encode(secrets.token_bytes(32)).decode()
    private = subprocess.run([openssl(), 'genpkey', '-algorithm', 'ED25519', '-outform', 'DER'], check=True, stdout=subprocess.PIPE).stdout
    public = subprocess.run([openssl(), 'pkey', '-inform', 'DER', '-pubout', '-outform', 'DER'], input=private, check=True, stdout=subprocess.PIPE).stdout
    return {'private': base64.b64encode(private).decode(), 'public': base64.b64encode(public).decode()}

def write(ring):
    # 0644 inside a 0700 directory, like every other secret here (see initialize.py): the container runs as another user.
    # Written in place: replacing the file would leave a running container with the old one until it is recreated.
    PATH.write_text(json.dumps(ring), encoding='utf-8')
    if os.name != 'nt': PATH.chmod(0o644)

def ensure():
    if not PATH.exists(): write({family: {'active': 1, 'keys': {'1': new_key(family)}} for family in FAMILIES})

def rotate(ring, family):
    version = max(map(int, ring[family]['keys'])) + 1
    ring[family]['keys'][str(version)] = new_key(family)
    ring[family]['active'] = version
    return version

def retire(ring, family, version):
    if ring[family]['active'] == int(version): raise SystemExit('That version is the active one: rotate first')
    if ring[family]['keys'].pop(str(version), None) is None: raise SystemExit('No such version')

def hand_over(ring):
    """Everything but the private signing keys: after this nothing here can issue a credential."""
    before = {**ring, 'signing': {**ring['signing'], 'keys': {v: {'public': k['public']} for v, k in ring['signing']['keys'].items()}}}
    target = PATH.with_name('identity_keyring_before')
    target.write_text(json.dumps(before), encoding='utf-8')
    if os.name != 'nt': target.chmod(0o644)

def main():
    args = sys.argv[1:]
    if not PATH.exists(): raise SystemExit('No keyring yet: run scripts/initialize.py')
    ring = json.loads(PATH.read_text(encoding='utf-8'))
    if args[:1] == ['rotate'] and len(args) == 2 and args[1] in FAMILIES:
        print(f'{args[1]}: version {rotate(ring, args[1])} is now active; older versions still work until you retire them.')
        write(ring)
    elif args[:1] == ['retire'] and len(args) == 3 and args[1] in FAMILIES:
        retire(ring, args[1], args[2]); write(ring)
        print(f'{args[1]}: version {args[2]} removed.')
    elif args == ['hand-over']:
        hand_over(ring)
        print('Written identity_keyring_before, without private signing keys. Once STIR runs with OpenBao, move identity_keyring off this host.')
    elif args != ['status']: raise SystemExit(__doc__)
    for family in FAMILIES: print(f"{family:12} active {ring[family]['active']}  versions {', '.join(sorted(ring[family]['keys'], key=int))}")

if __name__ == '__main__': main()
