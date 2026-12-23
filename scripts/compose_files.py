"""Which compose files this host runs, in one place: production (.local/production) and identity verification
(.local/identity) are marked by a file, so deploy, status, backup and restore always agree."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = (ROOT / '.local/identity').exists()

def compose(production):
    files = (['compose.production.yml'] if production else []) + (['deploy/compose.identity.yml'] if IDENTITY else [])
    return ['docker', 'compose'] + [part for name in (['compose.yml'] + files if files else []) for part in ('-f', name)]
