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
