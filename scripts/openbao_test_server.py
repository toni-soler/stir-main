"""A disposable OpenBao for tests: TLS, raft storage on tmpfs, a file audit device, and a pretend neighbour application
("neighbour": a KV and a Transit mount, a policy and an AppRole of its own) that was there first. Nothing here is real, and it never
touches another instance: it is a container of its own, removed at the end.

  python scripts/openbao_test_server.py up NAME PORT [NETWORK]    writes .local/openbao-test/{ca.pem,root,unseal}
  python scripts/openbao_test_server.py down NAME
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.local/openbao-test'
IMAGE = os.environ.get('OPENBAO_IMAGE', 'openbao/openbao:2.7.4')
CONFIG = '''
ui = false
disable_mlock = true
api_addr = "https://127.0.0.1:8200"
cluster_addr = "https://127.0.0.1:8201"
listener "tcp" { address = "0.0.0.0:8200"  tls_cert_file = "/bao/cert.pem"  tls_key_file = "/bao/key.pem"  tls_min_version = "tls12" }
storage "raft" { path = "/data"  node_id = "test" }
audit "file" "main" { options { file_path = "/data/audit.log"  mode = "0600" } }
'''
NEIGHBOUR = 'path "neighbour/*" { capabilities = ["create","read","update","list"] }\npath "transit-neighbour/*" { capabilities = ["create","read","update","list"] }\n'


def docker(*args, **kwargs): return subprocess.run(['docker', *args], check=True, capture_output=True, text=True, **kwargs).stdout.strip()

class Server:
    def __init__(self, name): self.name = name
    def bao(self, *args, token=None, check=True, stdin=None):
        env = ['-e', 'BAO_ADDR=https://127.0.0.1:8200', '-e', 'BAO_CACERT=/bao/ca.pem'] + (['-e', 'BAO_TOKEN=' + token] if token else [])
        done = subprocess.run(['docker', 'exec', '-i', *env, self.name, 'bao', *args], capture_output=True, text=True, input=stdin)
        if check and done.returncode: raise AssertionError((args, done.stderr))
        return done.stdout.strip() if check else done
    def unseal(self): self.bao('operator', 'unseal', (DIRECTORY / 'unseal').read_text())
    def seal(self): self.bao('operator', 'seal', token=(DIRECTORY / 'root').read_text())

def up(name, port, network=None, alias='openbao'):
    shutil.rmtree(DIRECTORY, ignore_errors=True); DIRECTORY.mkdir(parents=True, mode=0o755)
    run = lambda *a, **k: subprocess.run(a, check=True, cwd=DIRECTORY, capture_output=True, **k)
    run('openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes', '-days', '2', '-subj', '/CN=test ca', '-keyout', 'ca.key', '-out', 'ca.pem')
    run('openssl', 'req', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes', '-subj', '/CN=openbao', '-keyout', 'key.pem', '-out', 'csr.pem')
    (DIRECTORY / 'ext').write_text(f'subjectAltName=DNS:localhost,DNS:{alias},IP:127.0.0.1\n')
    run('openssl', 'x509', '-req', '-in', 'csr.pem', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-days', '2', '-extfile', 'ext', '-out', 'cert.pem')
    (DIRECTORY / 'config.hcl').write_text(CONFIG)
    for f in DIRECTORY.iterdir(): f.chmod(0o644)
    subprocess.run(['docker', 'rm', '-f', name], capture_output=True)
    docker('run', '-d', '--name', name, '-p', f'127.0.0.1:{port}:8200', '-v', f'{DIRECTORY}:/bao:ro', '--tmpfs', '/data:mode=1777', '--entrypoint', 'bao', IMAGE, 'server', '-config=/bao/config.hcl')
    if network: docker('network', 'connect', '--alias', alias, network, name)
    server = Server(name)
    for _ in range(40):
        if server.bao('status', check=False).returncode in (0, 2): break
        time.sleep(0.5)
    keys = json.loads(server.bao('operator', 'init', '-key-shares=1', '-key-threshold=1', '-format=json'))
    (DIRECTORY / 'unseal').write_text(keys['unseal_keys_b64'][0]); (DIRECTORY / 'root').write_text(keys['root_token'])
    server.unseal()
    root = keys['root_token']
    for _ in range(40):
        if server.bao('token', 'lookup', token=root, check=False).returncode == 0: break
        time.sleep(0.5)
    # What was there before STIR.
    server.bao('secrets', 'enable', '-path=neighbour', 'kv', token=root); server.bao('kv', 'put', 'neighbour/secret', 'value=PRETEND-NEIGHBOUR-SECRET', token=root)
    server.bao('secrets', 'enable', '-path=transit-neighbour', 'transit', token=root); server.bao('write', '-f', 'transit-neighbour/keys/main', token=root)
    server.bao('auth', 'enable', 'approle', token=root)
    server.bao('policy', 'write', 'neighbour', '-', token=root, stdin=NEIGHBOUR); server.bao('write', 'auth/approle/role/neighbour', 'token_policies=neighbour', 'token_ttl=15m', token=root)
    return server

def down(name):
    subprocess.run(['docker', 'rm', '-f', name], capture_output=True)
    shutil.rmtree(DIRECTORY, ignore_errors=True)

if __name__ == '__main__':
    if sys.argv[1:2] == ['up'] and len(sys.argv) in (4, 5): up(sys.argv[2], *sys.argv[3:])
    elif sys.argv[1:2] == ['down'] and len(sys.argv) == 3: down(sys.argv[2])
    else: raise SystemExit(__doc__)
