# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Put one exact JavaScript revision in a test-only Alpha APK."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile


PACKAGE = 'app.tizentube.cobalt.enhanced.alpha'
ASSETS = {
    'assets/tce/userScript.js': 'v1/userScript.js',
    'assets/tce/manifest.json': 'v1/manifest.json',
    'assets/tce/LICENSE.txt': 'LICENSE.txt',
}


def read_bundle(directory, revision):
    assets = {name: (directory / path).read_bytes() for name, path in ASSETS.items()}
    script = assets['assets/tce/userScript.js']
    manifest = json.loads(assets['assets/tce/manifest.json'])
    if (not re.fullmatch('[0-9a-f]{40}', revision) or manifest['commit'] != revision
            or not all(assets.values()) or manifest['bytes'] != len(script)
            or manifest['sha256'] != hashlib.sha256(script).hexdigest()):
        raise ValueError('The bundle does not match the requested JavaScript commit.')
    return assets


def replace_assets(base, output, assets):
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(output, 'x') as dst:
        names = src.namelist()
        if len(names) != len(set(names)) or not ASSETS.keys() <= set(names):
            raise ValueError('Expected a single copy of each Alpha asset.')
        for item in src.infolist():
            name = item.filename
            # Drop old JAR signatures, but retain service registrations and other metadata.
            if re.fullmatch(r'META-INF/(MANIFEST\.MF|[^/]+\.(SF|RSA|DSA|EC))', name, re.I):
                continue
            if name in assets:
                dst.writestr(name, assets[name], compress_type=zipfile.ZIP_STORED)
                continue
            with src.open(item) as data:
                item.extra = b''  # zipalign recalculates the offsets.
                with dst.open(item, 'w') as target:
                    shutil.copyfileobj(data, target, 1024 * 1024)


def check_apk(apk, abi, sdk):
    aapt = sdk / ('aapt2.exe' if sys.platform == 'win32' else 'aapt2')
    info = subprocess.check_output([aapt, 'dump', 'badging', apk], encoding='utf-8')
    if (not info.startswith(f"package: name='{PACKAGE}' ")
            or not re.search(r" versionName='\d+\.\d+\.\d+-alpha\.[1-9]\d*'", info.splitlines()[0])
            or 'application-debuggable' not in info.splitlines()
            or re.findall(r'^native-code: (.*)$', info, re.M) != [f"'{abi}'"]):
        raise ValueError('Wrong Alpha package, debug flag or target CPU.')


def package(base, bundle, revision, abi, output, sdk):
    assets = read_bundle(bundle, revision)
    check_apk(base, abi, sdk)
    align = sdk / ('zipalign.exe' if sys.platform == 'win32' else 'zipalign')
    signer = ['java', '-jar', sdk / 'lib/apksigner.jar']
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        raw, aligned, signed = (work / name for name in ('raw.apk', 'aligned.apk', 'signed.apk'))
        replace_assets(base, raw, assets)
        subprocess.run([align, '-P', '16', '4', raw, aligned], check=True)
        # Fork code must never receive a release or workstation signing key.
        key = work / 'alpha.p12'
        subprocess.run(['keytool', '-genkeypair', '-keystore', key, '-alias', 'alpha',
                        '-storepass', 'android', '-keypass', 'android', '-keyalg', 'RSA',
                        '-keysize', '2048', '-validity', '365', '-dname', 'CN=TCE Alpha'], check=True)
        subprocess.run([*signer, 'sign', '--ks', key, '--ks-pass', 'pass:android',
                        '--out', signed, aligned], check=True)
        subprocess.run([*signer, 'verify', '--print-certs', signed], check=True)
        subprocess.run([align, '-c', '-P', '16', '4', signed], check=True)
        check_apk(signed, abi, sdk)
        with zipfile.ZipFile(signed) as apk:
            if any(apk.read(name) != data for name, data in assets.items()):
                raise ValueError('The signed APK does not include the requested assets.')
        signed.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('bundle', type=Path)
    parser.add_argument('revision')
    parser.add_argument('abi', choices=['armeabi-v7a', 'arm64-v8a'])
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    sdk = Path(__file__).resolve().parents[2] / 'third_party/android_sdk/public/build-tools/36.0.0'
    if not sdk.is_dir():
        sdk = Path(os.environ['ANDROID_HOME']) / 'build-tools/36.0.0'
    package(args.base, args.bundle, args.revision, args.abi, args.output, sdk)


if __name__ == '__main__':
    main()
