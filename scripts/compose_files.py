"""Which compose files this host runs, in one place: production (.local/production), identity verification
(.local/identity) and its keys in OpenBao (.local/identity-openbao) are marked by a file, so deploy, status, backup and restore always agree."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = (ROOT / '.local/identity').exists()
OPENBAO = IDENTITY and (ROOT / '.local/identity-openbao').exists()

def compose(production):
    files = (['compose.production.yml'] if production else []) + (['deploy/compose.identity.yml'] if IDENTITY else []) + (['deploy/compose.identity-openbao.yml'] if OPENBAO else [])
    return ['docker', 'compose'] + [part for name in (['compose.yml'] + files if files else []) for part in ('-f', name)]
