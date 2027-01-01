# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import package_alpha as alpha


class AlphaPackage(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.revision = 'a' * 40
        script = b'window.pr = true;'
        (self.folder / 'v1').mkdir()
        (self.folder / 'LICENSE.txt').write_bytes(b'current license')
        (self.folder / 'v1/userScript.js').write_bytes(script)
        (self.folder / 'v1/manifest.json').write_text(json.dumps({
            'commit': self.revision,
            'bytes': len(script),
            'sha256': hashlib.sha256(script).hexdigest(),
        }), encoding='utf-8')

    def test_rejects_stale_or_corrupt_bundle(self):
        with self.assertRaises(ValueError):
            alpha.read_bundle(self.folder, 'b' * 40)
        (self.folder / 'v1/userScript.js').write_bytes(b'window.pr = null;')
        with self.assertRaises(ValueError):
            alpha.read_bundle(self.folder, self.revision)

    def test_replaces_all_assets_and_only_removes_signatures(self):
        base = self.folder / 'base.apk'
        output = self.folder / 'pr.apk'
        service = 'META-INF/services/test'
        with zipfile.ZipFile(base, 'w') as apk:
            for path in alpha.ASSETS:
                apk.writestr(path, b'old')
            apk.writestr('META-INF/CERT.RSA', b'old signature')
            apk.writestr(service, b'service')
            apk.writestr('classes.dex', b'code', compress_type=zipfile.ZIP_DEFLATED)
        assets = alpha.read_bundle(self.folder, self.revision)
        alpha.replace_assets(base, output, assets)
        with zipfile.ZipFile(output) as apk:
            self.assertEqual(apk.read(service), b'service')
            self.assertEqual(apk.read('classes.dex'), b'code')
            self.assertNotIn('META-INF/CERT.RSA', apk.namelist())
            for path, content in assets.items():
                self.assertEqual(apk.read(path), content)
                self.assertEqual(apk.getinfo(path).compress_type, zipfile.ZIP_STORED)

    def test_rejects_the_primary_app_and_wrong_cpu(self):
        info = ("package: name='app.tizentube.cobalt.enhanced.alpha' versionCode='1' "
                "versionName='0.0.0-alpha.1'\napplication-debuggable\nnative-code: 'arm64-v8a'\n")
        with patch.object(alpha.subprocess, 'check_output', return_value=info) as badging:
            alpha.check_apk('test.apk', 'arm64-v8a', self.folder)
            with self.assertRaises(ValueError):
                alpha.check_apk('test.apk', 'armeabi-v7a', self.folder)
            badging.return_value = info.replace('.alpha', '')
            with self.assertRaises(ValueError):
                alpha.check_apk('test.apk', 'arm64-v8a', self.folder)
