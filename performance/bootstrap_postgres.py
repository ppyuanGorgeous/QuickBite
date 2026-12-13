"""Download a pinned native PostgreSQL distribution to a user-selected tool directory. No Docker."""
import argparse
import hashlib
import io
import json
import platform
import tarfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = '17.5.0'
SHA256_DARWIN_ARM64 = 'e9d3398e10c2ec926395498b03e75ad1a24eeaed82895e756a7e173b202cf6de'


def bootstrap(destination):
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise RuntimeError('This pinned binary/checksum is for macOS arm64 only; supply another native PG installation elsewhere')
    artifact = 'embedded-postgres-binaries-darwin-arm64v8'
    url = f'https://repo.maven.apache.org/maven2/io/zonky/test/postgres/{artifact}/{VERSION}/{artifact}-{VERSION}.jar'
    data = urllib.request.urlopen(url, timeout=60).read()
    checksum = hashlib.sha256(data).hexdigest()
    if checksum != SHA256_DARWIN_ARM64:
        raise RuntimeError('Native PostgreSQL artifact checksum mismatch')
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        with tarfile.open(fileobj=io.BytesIO(archive.read('postgres-darwin-arm_64.txz')), mode='r:xz') as bundle:
            for member in bundle.getmembers():
                target = (destination / member.name).resolve()
                if not str(target).startswith(str(destination) + '/'):
                    raise RuntimeError('Unsafe archive member')
            bundle.extractall(destination)
    provenance = {'url': url, 'artifact_version': VERSION, 'sha256': checksum, 'docker': False}
    (destination / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    return provenance


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    print(json.dumps(bootstrap(parser.parse_args().output), indent=2))
