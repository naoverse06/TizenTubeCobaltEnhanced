# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Build ARM32 then ARM64 with the guarded development launcher, or verify existing APKs."""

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
        # Release planning uses the paired checkout. Development overrides are local to check_pair.
        return self.apk.parent / 'TizenTube'

    @property
    def history(self):
        return self.apk / 'out/tce-distribution'


project = Project(Path(__file__).resolve().parents[2])
LOCAL = Path.home() / 'AppData/Local'
BUILD = LOCAL / 'TizenTubeCobalt'
SDK = LOCAL / 'Android/Sdk/build-tools/36.0.0'
WSL_DISTRO = 'CobaltBuild'
WSL_USER = 'builder'
TARGETS = (
    ('arm', 'armeabi-v7a', 'Build-Cobalt-32.cmd'),
    ('arm64', 'arm64-v8a', 'Build-Cobalt.cmd'),
)


def output(*cmd):
    return subprocess.check_output(cmd, encoding='utf-8', errors='replace').strip()


def wsl_command(distro, user):
    return ['wsl.exe', '--distribution', distro, '--user', user]


def wsl(script, *, distro=WSL_DISTRO, user=WSL_USER):
    return output(*wsl_command(distro, user), '--exec', '/bin/sh', '-c', script)


def certificate(apk, *, sdk=SDK):
    certs = output('java', '-jar', sdk / 'lib/apksigner.jar', 'verify', '--print-certs', apk)
    signers = re.findall(r'^Signer #\d+ certificate SHA-256 digest: ([a-f0-9]{64})$', certs, re.M)
    if len(signers) != 1:
        raise ValueError('Expected exactly one APK signer.')
    return signers[0], 'certificate DN: CN=Android Debug,' in certs


def inspect_apk(apk, abi, *, debug, sdk=SDK):
    info = output(sdk / ('aapt2.exe' if sys.platform == 'win32' else 'aapt2'), 'dump', 'badging', apk)
    version = re.search(r"^package: name='app\.tizentube\.cobalt\.enhanced' "
                        r"versionCode='(\d+)' versionName='([^']+)'", info, re.M)
    if not version or ('application-debuggable' in info.splitlines()) != debug:
        raise ValueError('Could not verify the TCE app ID, version or debug settings.')
    if re.findall(r'^native-code: (.*)$', info, re.M) != [f"'{abi}'"]:
        raise ValueError(f'The APK does not target {abi}.')
    with zipfile.ZipFile(apk) as archive:
        if not archive.read('assets/tce/LICENSE.txt'):
            raise ValueError('The bundled JavaScript license is empty.')
        script = archive.read('assets/tce/userScript.js')
        manifest = json.loads(archive.read('assets/tce/manifest.json'))
    digest = hashlib.sha256(script).hexdigest()
    if not script or manifest['sha256'] != digest or manifest['bytes'] != len(script):
        raise ValueError('The bundled JavaScript does not match manifest.json.')
    return version.groups(), digest


def sha256(path):
    with path.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def verify(apk, abi, *, sdk=SDK):
    signer, is_debug = certificate(apk, sdk=sdk)
    if not is_debug:
        raise ValueError('The APK does not have a debug signature.')
    version, digest = inspect_apk(apk, abi, debug=True, sdk=sdk)
    print(f'{abi}  {apk.relative_to(project.apk)}  SHA-256 {sha256(apk)}', flush=True)
    return version, signer, digest


def check_pair(verify_only, *, js=None, build_dir=None, wsl_distro=WSL_DISTRO, wsl_user=WSL_USER, sdk=SDK):
    # The standard .cmd launchers select their own WSL distribution and JS checkout.
    # With custom inputs, run the same guarded script directly in the WSL used for checks.
    custom = build_dir is not None or js is not None or (wsl_distro, wsl_user) != (WSL_DISTRO, WSL_USER)
    directory = build_dir or BUILD
    if not verify_only:
        if js is not None and not (js / 'mods/delivery/build.mjs').is_file():
            raise ValueError('The JavaScript checkout must contain mods/delivery/build.mjs.')
        launchers = ['build-cobalt.sh'] if custom else [launcher for _, _, launcher in TARGETS]
        for launcher in launchers:
            if not (directory / launcher).is_file():
                raise FileNotFoundError(f'Missing {launcher}. Use --build-dir for a guarded WSL build.')
        source = wsl('wslpath -w "$(cat "$HOME/windows-root")"', distro=wsl_distro, user=wsl_user)
        if not Path(source).samefile(project.apk):
            raise ValueError('This checkout does not match the WSL sync source.')

    first = None
    for cpu, abi, launcher in TARGETS:
        tree = None
        if not verify_only:
            print(f'Starting an incremental build for {abi}.', flush=True)
            if custom:
                command = wsl_command(wsl_distro, wsl_user) + [
                    '--cd', directory, '--exec', '/bin/bash', './build-cobalt.sh', cpu]
                if js is not None:
                    command.extend(['--js', js])
            else:
                command = [directory / launcher, '--no-pause']
            # Exit 78 is a safety stop. Never verify an old APK after a failed build.
            subprocess.run(command, check=True, cwd=project.apk)
            tree = wsl('git -C "$HOME/cobalt/src" rev-parse --verify refs/cobalt-build/last',
                       distro=wsl_distro, user=wsl_user)
        apk = project.apk / f'out/android-{cpu}_devel/apks/Cobalt.apk'
        metadata = verify(apk, abi, sdk=sdk)
        if js is not None and metadata[2] != sha256(js / 'mods/dist/tce-pages/v1/userScript.js'):
            raise ValueError('Bundled JavaScript does not match the selected checkout output.')
        if first is None:
            first = tree, metadata
        elif first != (tree, metadata):
            raise ValueError('The APKs differ in source, version, debug signer or bundled JavaScript.')
    (code, name), _, digest = metadata
    print('Verified existing APKs only.' if verify_only else 'Built and verified both APKs.')
    print(f'TCE {name} ({code})  JS SHA-256 {digest}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        'Custom builds need an existing guarded build-cobalt.sh and a configured WSL checkout. '
        'The script receives arm or arm64 and, if supplied, --js followed by the absolute Windows path. '
        'A nonzero exit stops both builds. No build launcher or WSL is needed for --verify-only.'))
    parser.add_argument('--verify-only', action='store_true', help='Verify existing APKs without rebuilding.')
    parser.add_argument('--js', type=Path, help='Build from this JS checkout and compare the bundled script '
                        'with its mods/dist/tce-pages/v1/userScript.js. With --verify-only, only compare.')
    parser.add_argument('--build-dir', type=Path, help='Directory containing the guarded build-cobalt.sh.')
    parser.add_argument('--wsl-distro', default=WSL_DISTRO, help='WSL distribution (default: %(default)s).')
    parser.add_argument('--wsl-user', default=WSL_USER, help='WSL user (default: %(default)s).')
    parser.add_argument('--build-tools', type=Path, default=SDK, help='Android SDK Build Tools version directory.')
    args = parser.parse_args(argv)
    check_pair(args.verify_only, js=args.js and args.js.resolve(),
               build_dir=args.build_dir and args.build_dir.resolve(),
               wsl_distro=args.wsl_distro, wsl_user=args.wsl_user, sdk=args.build_tools)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as error:
        print('Batch build stopped with exit code', error.returncode, file=sys.stderr)
        sys.exit(error.returncode)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f'Batch build stopped. {error}')
