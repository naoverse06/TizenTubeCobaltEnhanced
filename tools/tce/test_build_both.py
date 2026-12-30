# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from contextlib import redirect_stdout
from io import StringIO
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build_both


class GuardedBuild(unittest.TestCase):
    def test_custom_build_uses_the_same_wsl_and_js_for_both_cpus(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            tools = root / 'local builds'
            tools.mkdir()
            (tools / 'build-cobalt.sh').touch()
            js = root / 'TizenTubeEnhanced'
            script = js / 'mods/dist/tce-pages/v1/userScript.js'
            script.parent.mkdir(parents=True)
            script.write_bytes(b'test')
            (js / 'mods/delivery').mkdir()
            (js / 'mods/delivery/build.mjs').touch()
            metadata = (('203', '2.0.3'), 'signer', build_both.sha256(script))
            with (patch.object(build_both.project, 'apk', root),
                  patch.object(build_both, 'output', side_effect=[temp, 'tree', 'tree']) as read,
                  patch.object(build_both, 'verify', return_value=metadata),
                  patch.object(subprocess, 'run') as run, redirect_stdout(StringIO())):
                build_both.main(['--build-dir', str(tools), '--wsl-distro', 'TV',
                                 '--wsl-user', 'dev', '--js', str(js)])
            prefix = ['wsl.exe', '--distribution', 'TV', '--user', 'dev']
            self.assertEqual([list(call.args[:5]) for call in read.call_args_list], [prefix] * 3)
            self.assertEqual([call.args[0] for call in run.call_args_list], [
                prefix + ['--cd', tools, '--exec', '/bin/bash', './build-cobalt.sh', cpu, '--js', js]
                for cpu in ('arm', 'arm64')
            ])

    def test_verify_only_checks_the_selected_js_without_starting_wsl(self):
        with TemporaryDirectory() as temp:
            script = Path(temp) / 'mods/dist/tce-pages/v1/userScript.js'
            script.parent.mkdir(parents=True)
            script.write_bytes(b'local')
            with (patch.object(build_both, 'output') as read, patch.object(subprocess, 'run') as run,
                  patch.object(build_both, 'verify', return_value=(('203', '2.0.3'), 'signer', 'other')),
                  self.assertRaisesRegex(ValueError, 'JavaScript')):
                build_both.main(['--verify-only', '--js', temp])
            read.assert_not_called()
            run.assert_not_called()

    def test_safety_stop_never_uses_a_stale_apk_or_starts_the_other_cpu(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for cmd in ('Build-Cobalt-32.cmd', 'Build-Cobalt.cmd'):
                (root / cmd).touch()
            old = root / 'out/android-arm_devel/apks/Cobalt.apk'
            old.parent.mkdir(parents=True)
            old.write_bytes(b'old')
            with (patch.object(build_both.project, 'apk', root),
                  patch.object(build_both, 'BUILD', root),
                  patch.object(subprocess, 'check_output', return_value=temp) as output,
                  patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(78, 'guard')) as run):
                with redirect_stdout(StringIO()), self.assertRaises(subprocess.CalledProcessError) as failure:
                    build_both.check_pair(verify_only=False)
                self.assertEqual(failure.exception.returncode, 78)
                run.assert_called_once_with([root / 'Build-Cobalt-32.cmd', '--no-pause'], check=True, cwd=root)
                self.assertEqual(output.call_count, 1)  # Only the WSL path lookup.
                self.assertEqual(old.read_bytes(), b'old')
