# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

"""Fast checks on TCE's Android resources and bridge declarations, without GN."""

from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / 'cobalt/shell/android'
COAT = ROOT / 'cobalt/android/apk/app/src/main/java/dev/cobalt/coat'


class AndroidInputs(unittest.TestCase):
    def test_arabic_ui_fonts_take_precedence_at_both_weights(self):
        fonts = ElementTree.parse(ROOT / 'starboard/content/fonts/config/android/fonts.xml')
        family = fonts.find("family[@lang='und-Arab']")
        for weight, face in (('400', 'Regular'), ('700', 'Bold')):
            matches = family.findall(f"font[@weight='{weight}'][@style='normal']")
            self.assertEqual([font.text for font in matches], [
                f'NotoNaskhArabicUI-{face}.ttf', f'NotoNaskhArabic-{face}.ttf'])

    def test_tv_app_requests_audio_but_not_camera_or_location(self):
        manifest = (SHELL / 'shell_apk/AndroidManifest.xml.jinja2').read_text(encoding='utf-8')
        permissions = set(re.findall(
            r'<uses-permission\b[^>]*\bandroid:name="android\.permission\.(\w+)"', manifest))
        self.assertIn('RECORD_AUDIO', permissions)
        self.assertFalse(permissions & {'CAMERA', 'ACCESS_COARSE_LOCATION', 'ACCESS_FINE_LOCATION'})

    def test_translations_and_resource_registration(self):
        res = SHELL / 'java/res'
        build = (SHELL / 'BUILD.gn').read_text(encoding='utf-8')
        declared = set(re.findall(r'^\s*"(java/res/values[^/"]*/strings.xml)"', build, re.M))
        actual = {p.relative_to(SHELL).as_posix() for p in res.glob('values*/strings.xml')}
        self.assertEqual(declared, actual)

        def strings(path):
            result = {}
            for item in ElementTree.parse(path).findall('string'):
                name = item.attrib['name']
                text = ''.join(item.itertext()).strip()
                self.assertTrue(text, (path, name))
                self.assertNotIn(name, result, path)
                if name.startswith('tce_'):
                    self.assertNotRegex(text, r'\bTCE\b', (path, name))
                result[name] = sorted(re.findall(r'%(?:\d+\$)?[a-zA-Z]', text))
            return result

        default = strings(res / 'values/strings.xml')
        japanese = strings(res / 'values-ja/strings.xml')
        for path in res.glob('values-*/strings.xml'):
            for key, placeholders in strings(path).items():
                with self.subTest(locale=path.parent.name, key=key):
                    self.assertIn(key, default)
                    self.assertEqual(placeholders, default[key])
        for source in ('CobaltActivity.java', 'PlatformError.java', 'TceUpdater.java'):
            code = (COAT / source).read_text(encoding='utf-8')
            for key in set(re.findall(r'(?<!\.)\bR\.string\.(\w+)', code)):
                with self.subTest(source=source, key=key):
                    self.assertIn(key, japanese)

    def test_updater_targets_the_installed_tce_package(self):
        build = (ROOT / 'cobalt/android/BUILD.gn').read_text(encoding='utf-8')
        app = (COAT / 'TceApp.java').read_text(encoding='utf-8')
        self.assertIn('"manifest_package=app.tizentube.cobalt.enhanced"', build)
        self.assertIn('PACKAGE_NAME = "app.tizentube.cobalt.enhanced"', app)
        downloader = (COAT / 'TceApkDownloader.java').read_text(encoding='utf-8')
        self.assertIn('https://github.com/naoverse06/TizenTubeCobaltEnhanced/releases/download/v', downloader)
        for source in ('TceApp.java', 'TceAppBridge.java', 'TceUpdater.java',
                       'TceApkDownloader.java', 'TceApkVerifier.java'):
            self.assertTrue((COAT / source).is_file(), source)
            self.assertIn(f'"apk/app/src/main/java/dev/cobalt/coat/{source}"', build)

    def test_tce_shares_only_the_update_cache_with_the_installer(self):
        manifest = (SHELL / 'shell_apk/AndroidManifest.xml.jinja2').read_text(encoding='utf-8')
        self.assertEqual(manifest.count('"android.permission.ACCESS_NETWORK_STATE"'), 1)
        self.assertIn("manifest_package == 'app.tizentube.cobalt.enhanced'", manifest)
        self.assertIn('tce_file_paths', manifest)
        resources = (SHELL / 'BUILD.gn').read_text(encoding='utf-8')
        self.assertIn('"java/res/xml/tce_file_paths.xml"', resources)
        paths = ElementTree.parse(SHELL / 'java/res/xml/tce_file_paths.xml').getroot()
        self.assertEqual([(e.tag, e.get('path')) for e in paths], [('cache-path', 'tce-updates/')])
        legacy = ElementTree.parse(SHELL / 'java/res/xml/file_paths.xml')
        self.assertIsNotNone(legacy.find("files-path[@path='.']"))

    def test_alpha_keeps_the_tv_launcher_without_claiming_links_cast_or_updates(self):
        # Render the same template and libraries as the Android build.
        with patch.object(sys, 'path', [str(ROOT / 'third_party'), *sys.path]):
            from jinja2 import Template
        template = Template((SHELL / 'shell_apk/AndroidManifest.xml.jinja2').read_text(encoding='utf-8'))
        android = '{http://schemas.android.com/apk/res/android}'
        package = 'app.tizentube.cobalt.enhanced'
        for alpha in (False, True):
            name = package + '.alpha' if alpha else package
            manifest = ElementTree.fromstring(template.render(manifest_package=name).strip())
            self.assertEqual(manifest.get('package'), name)
            app = manifest.find('application')
            main = app.find('activity')
            label = '@string/tce_alpha_launcher_name' if alpha else '@string/tce_launcher_name'
            self.assertEqual(app.get(android + 'label'), label)
            self.assertEqual(main.get(android + 'label'), label)
            self.assertEqual(app.get(android + 'icon'), '@mipmap/tce_icon')
            self.assertEqual(app.get(android + 'banner'), '@drawable/tce_banner')
            def names(path):
                return {node.get(android + 'name') for node in manifest.findall(path)}
            intents = 'application/activity/intent-filter/'
            self.assertIn('android.intent.category.LEANBACK_LAUNCHER', names(intents + 'category'))
            self.assertEqual('android.intent.action.VIEW' in names(intents + 'action'), not alpha)
            self.assertEqual('android.permission.REQUEST_INSTALL_PACKAGES' in names('uses-permission'),
                             not alpha)
            self.assertEqual('androidx.core.content.FileProvider' in names('application/provider'),
                             not alpha)
            url = main.find(f"meta-data[@{android}name='cobalt.APP_URL']").get(android + 'value')
            self.assertEqual('additionalDataUrl=' in url, not alpha)

    def test_only_the_primary_app_exposes_release_updates(self):
        build = (ROOT / 'cobalt/android/BUILD.gn').read_text(encoding='utf-8')
        app = (COAT / 'TceApp.java').read_text(encoding='utf-8')
        bridge = (COAT / 'TceAppBridge.java').read_text(encoding='utf-8')
        updater = (COAT / 'TceUpdater.java').read_text(encoding='utf-8')
        self.assertIn('"manifest_package=app.tizentube.cobalt.enhanced.alpha"', build)
        self.assertIn('PACKAGE_NAME + ".alpha"', app)
        self.assertIn('isPrimary(context) || isAlpha(context)', app)
        self.assertRegex(bridge, r'if \(TceApp\.isPrimary\(application\)\) \{\s*'
                                 r'injector\.addPossiblyUnsafeInterface\(\s*updater, "TceUpdater"')
        self.assertIn('if (!TceApp.isPrimary(context)) return 0;', updater)

    def test_only_tce_registers_the_tv_interfaces(self):
        activity = (COAT / 'CobaltActivity.java').read_text(encoding='utf-8')
        app_bridge = (COAT / 'TceAppBridge.java').read_text(encoding='utf-8')
        starboard = (COAT / 'BaseStarboardBridge.java').read_text(encoding='utf-8')
        self.assertIn('TceAppBridge.create(this)', activity)
        self.assertIn('mTceBridge.register(javascriptInjector)', activity)
        self.assertIn('TceApp.isTce(activity)', app_bridge)
        self.assertIn('TV_ORIGIN = "https://www.youtube.com"', app_bridge)
        self.assertIn('Collections.singletonList(TV_ORIGIN)', app_bridge)
        for name in ('TceScript', 'TceUpdater'):
            self.assertIn(f'"{name}", CobaltJavaScriptInterface.class, TV_ORIGINS', app_bridge)
        self.assertRegex(app_bridge, r'@CobaltJavaScriptInterface\s+public void load\(\)')
        self.assertRegex(app_bridge, r'@CobaltJavaScriptInterface\s+public String getLanguageNames\('
                         r'\s*String language, String codes\)')
        self.assertIn('"tce/userScript.js"', app_bridge)
        self.assertIn('if (TceApp.isTce(mAppContext)) return false;', starboard)

    def test_tv_bridge_exports_the_apk_abi_and_update_methods(self):
        bridge = (COAT / 'BaseStarboardBridge.java').read_text(encoding='utf-8')
        updater = (COAT / 'TceUpdater.java').read_text(encoding='utf-8')
        # On translated ARM images the preferred device ABI can be x86_64.
        self.assertRegex(bridge, r'getArchitecture\(\)\s*\{\s*return CobaltBuildInfo\.APK_ABI;')
        self.assertIn('CobaltBuildInfo.APK_ABI', updater)
        self.assertRegex(updater, r'@CobaltJavaScriptInterface\s+public int getVersionCode\(\)')
        self.assertRegex(updater, r'@CobaltJavaScriptInterface\s+public boolean download\('
                         r'String version, int code, String sha256\)')
        self.assertRegex(updater, r'@CobaltJavaScriptInterface\s+public boolean downloadWithLanguage\('
                         r'\s*String version, int code, String sha256, String language\)')
