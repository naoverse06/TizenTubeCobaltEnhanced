# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Run this PC's two guarded Cobalt *development* builds in order."""

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile


@dataclass
class Project:
    """Use the checkout selected at startup for both tools and release records."""

    apk: Path

    @property
    def js(self):
        return self.apk.parent / 'TizenTube'

    @property
    def history(self):
        return self.apk / 'out/tce-distribution'


project = Project(Path(__file__).resolve().parents[2])
LOCAL = Path.home() / 'AppData/Local'
BUILD = LOCAL / 'TizenTubeCobalt'
SDK = LOCAL / 'Android/Sdk/build-tools/36.0.0'
TARGETS = (
    ('arm', 'armeabi-v7a', 'Build-Cobalt-32.cmd'),
    ('arm64', 'arm64-v8a', 'Build-Cobalt.cmd'),
)


def output(*cmd):
    return subprocess.check_output(cmd, encoding='utf-8', errors='replace').strip()


def wsl(script):
    return output('wsl.exe', '--distribution', 'CobaltBuild', '--user', 'builder',
                  '--exec', '/bin/sh', '-c', script)


def certificate(apk):
    certs = output('java', '-jar', SDK / 'lib/apksigner.jar', 'verify', '--print-certs', apk)
    signers = re.findall(r'^Signer #\d+ certificate SHA-256 digest: ([a-f0-9]{64})$', certs, re.M)
    if len(signers) != 1:
        raise ValueError('APK の署名者を特定できません。')
    return signers[0], 'certificate DN: CN=Android Debug,' in certs


def inspect_apk(apk, abi, *, debug):
    info = output(SDK / 'aapt2.exe', 'dump', 'badging', apk)
    version = re.search(r"^package: name='app\.tizentube\.cobalt\.enhanced' "
                        r"versionCode='(\d+)' versionName='([^']+)'", info, re.M)
    if not version or ('application-debuggable' in info.splitlines()) != debug:
        raise ValueError('TCE のアプリ ID、版、デバッグ設定を確認できません。')
    if re.findall(r'^native-code: (.*)$', info, re.M) != [f"'{abi}'"]:
        raise ValueError(f'対象 CPU が {abi} と異なります。')
    with zipfile.ZipFile(apk) as archive:
        if not archive.read('assets/tce/LICENSE.txt'):
            raise ValueError('同梱 JS のライセンスが空です。')
        script = archive.read('assets/tce/userScript.js')
        manifest = json.loads(archive.read('assets/tce/manifest.json'))
    digest = hashlib.sha256(script).hexdigest()
    if not script or manifest['sha256'] != digest or manifest['bytes'] != len(script):
        raise ValueError('同梱 JS と manifest.json が一致しません。')
    return version.groups(), digest


def sha256(path):
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def verify(apk, abi):
    signer, is_debug = certificate(apk)
    if not is_debug:
        raise ValueError('開発署名を確認できません。')
    version, digest = inspect_apk(apk, abi, debug=True)
    print(f'{abi}  {apk.relative_to(project.apk)}  SHA-256 {sha256(apk)}', flush=True)
    return version, signer, digest


def check_pair(verify_only):
    if not verify_only:
        source = wsl('wslpath -w "$(cat "$HOME/windows-root")"')
        if not Path(source).samefile(project.apk):
            raise ValueError('この作業場所は WSL の同期元と異なります。')
        for _, _, launcher in TARGETS:
            if not (BUILD / launcher).is_file():
                raise FileNotFoundError(launcher)

    first = None
    for cpu, abi, launcher in TARGETS:
        tree = None
        if not verify_only:
            print(f'{abi} の差分ビルドを開始します。', flush=True)
            # Exit 78 is a safety stop. Never verify an old APK after a failed build.
            subprocess.run([BUILD / launcher, '--no-pause'], check=True, cwd=project.apk)
            tree = wsl('git -C "$HOME/cobalt/src" rev-parse --verify refs/cobalt-build/last')
        apk = project.apk / f'out/android-{cpu}_devel/apks/Cobalt.apk'
        metadata = verify(apk, abi)
        if first is None:
            first = tree, metadata
        elif first != (tree, metadata):
            raise ValueError('32・64ビット版でソース、版、開発署名または同梱 JS が異なります。')
    (code, name), _, digest = metadata
    print('既存 APK の照合のみ' if verify_only else '両 CPU のビルドと照合が完了しました。')
    print(f'TCE {name} ({code})  JS SHA-256 {digest}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-only', action='store_true', help='既存 APK のみ照合します。')
    try:
        check_pair(parser.parse_args().verify_only)
    except subprocess.CalledProcessError as error:
        print('一括処理を停止しました。終了コード', error.returncode, file=sys.stderr)
        sys.exit(error.returncode)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f'一括処理を停止しました。{error}')
