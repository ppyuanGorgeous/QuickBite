"""Explicit read-only QuickBite PostgreSQL -> atomic CSV directory export via psql."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from .pipeline import FIELDS


def export(output, service, runner=subprocess.run):
    destination = Path(output).resolve()
    if destination.exists():
        raise ValueError('export destination must not already exist')
    if not service or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in service):
        raise ValueError('use a named PGSERVICE entry; connection credentials do not belong in CLI arguments')
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.quickbite-export-', dir=str(destination.parent)))
    try:
        # psql service files hold credentials outside argv/logs. No shell or user-provided SQL.
        runner(['psql', '--no-psqlrc', '--set=ON_ERROR_STOP=1', '--dbname=service=' + service,
                '--file=' + str(Path(__file__).parent.resolve() / 'sql' / 'export_postgres.sql')],
               cwd=str(staging), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        manifest = {'source': 'quickbite-postgresql-read-only-snapshot', 'files': {}}
        for dataset in FIELDS:
            path = staging / (dataset + '.csv')
            content = path.read_bytes()
            manifest['files'][path.name] = {'sha256': hashlib.sha256(content).hexdigest(), 'bytes': len(content)}
        (staging / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        os.rename(staging, destination)
        return manifest
    finally:
        if staging.exists():
            shutil.rmtree(staging)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--service', required=True, help='name in ~/.pg_service.conf; use a SELECT-only role')
    args = parser.parse_args()
    try:
        print(json.dumps(export(args.output, args.service), indent=2))
    except (ValueError, OSError, subprocess.CalledProcessError):
        # Do not echo psql stderr, connection strings, or credentials into automated logs.
        parser.exit(1, 'export failed; check local psql, service configuration, SELECT grants and source schema\n')
