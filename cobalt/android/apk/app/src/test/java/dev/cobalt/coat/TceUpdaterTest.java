// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.app.Activity;
import android.content.pm.PackageInfo;
import android.content.pm.Signature;
import android.content.pm.SigningInfo;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowSigningInfo;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34, manifest = Config.NONE)
public class TceUpdaterTest {
  private static final String HASH =
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
  @Rule public TemporaryFolder temp = new TemporaryFolder();

  @Test
  public void installWaitsForTheCurrentWindowAndDoesNotReopenAfterCancel() {
    Activity first = Robolectric.buildActivity(Activity.class).setup().get();
    TceUpdater updater = TceUpdater.getInstance(first);
    List<Activity> opened = new ArrayList<>();
    updater.onResume(first);
    updater.onPause(first);
    updater.installWhenResumed(opened::add);
    updater.onWindowFocusGained(first);
    assertTrue(opened.isEmpty());

    var next = Robolectric.buildActivity(Activity.class).setup();
    Activity current = next.get();
    TceUpdater restored = TceUpdater.getInstance(current);
    next.windowFocusChanged(false);
    restored.onResume(current);
    updater.onPause(first);
    assertTrue(opened.isEmpty());
    next.windowFocusChanged(true);
    restored.onWindowFocusGained(current);
    assertEquals(Collections.singletonList(current), opened);

    restored.onPause(current);
    restored.onResume(current);
    restored.onWindowFocusGained(current);
    assertEquals(1, opened.size());
  }

  @Test
  public void installUsesTheFocusedActivityImmediatelyUnlessFinishing() {
    Activity activity = Robolectric.buildActivity(Activity.class).setup().windowFocusChanged(true).get();
    TceUpdater updater = TceUpdater.getInstance(activity);
    List<Activity> opened = new ArrayList<>();
    updater.onResume(activity);
    updater.installWhenResumed(opened::add);
    assertEquals(Collections.singletonList(activity), opened);
    activity.finish();
    updater.installWhenResumed(opened::add);
    assertEquals(1, opened.size());
  }

  @Test
  public void requestAllowsOnlyTceVersionsAndSupportedAbis() {
    assertTrue(TceUpdater.validRequest("1.2.3", "armeabi-v7a", HASH));
    assertTrue(TceUpdater.validRequest("1.2.3-dev.10", "arm64-v8a", HASH));
    assertFalse(TceUpdater.validRequest("1.2.3-dev.0", "arm64-v8a", HASH));
    assertFalse(TceUpdater.validRequest("1.2.3/other", "arm64-v8a", HASH));
    assertFalse(TceUpdater.validRequest("1.2.3", "x86", HASH));
    assertFalse(TceUpdater.validRequest("1.2.3", "arm64-v8a", "invalid"));
  }

  @Test
  public void redirectsStayOnTheReleaseAssetHost() throws Exception {
    String host = "release-assets.githubusercontent.com";
    assertTrue(TceApkDownloader.allowedRedirect(new URL("https://" + host + "/file")));
    assertFalse(TceApkDownloader.allowedRedirect(new URL("https://" + host + ".example.org/file")));
    assertFalse(TceApkDownloader.allowedRedirect(new URL("http://" + host + "/file")));
    assertFalse(TceApkDownloader.allowedRedirect(new URL("https://user@" + host + "/file")));
  }

  @Test
  public void reusesOnlyAnIntactApkThatPassesThePackageChecksAgain() throws Exception {
    File file = temp.newFile();
    assertFalse(TceApkDownloader.reuseVerified(file, HASH, apk -> { throw new AssertionError(); }));
    assertFalse(file.exists());
    TceApkDownloader.saveVerified(new ByteArrayInputStream(new byte[] {97, 98, 99}), file, HASH);
    assertTrue(TceApkDownloader.reuseVerified(file, HASH, apk -> assertEquals(3, apk.length())));
    assertTrue(file.exists());
    assertFalse(TceApkDownloader.reuseVerified(file, HASH, apk -> { throw new IOException("wrong ABI"); }));
    assertFalse(file.exists());
    TceApkDownloader.saveVerified(new ByteArrayInputStream(new byte[] {97, 98, 99}), file, HASH);
    assertFalse(TceApkDownloader.reuseVerified(file, "0" + HASH.substring(1),
        apk -> { throw new AssertionError(); }));
    assertFalse(file.exists());
  }

  @Test
  public void detectsEmptyAndCorruptDownloadsSeparately() throws Exception {
    File file = temp.newFile();
    TceApkDownloader.saveVerified(new ByteArrayInputStream(new byte[] {97, 98, 99}), file, HASH);
    IOException empty = assertThrows(IOException.class,
        () -> TceApkDownloader.saveVerified(new ByteArrayInputStream(new byte[0]), file, HASH));
    IOException corrupt = assertThrows(IOException.class,
        () -> TceApkDownloader.saveVerified(new ByteArrayInputStream(new byte[] {97, 98}), file, HASH));
    assertEquals("empty download", empty.getMessage());
    assertEquals("SHA-256 mismatch", corrupt.getMessage());
  }

  @Test
  public void requiresTheCobaltLibraryForTheInstalledAbi() throws IOException {
    File apk = temp.newFile("update.apk");
    try (ZipOutputStream zip = new ZipOutputStream(new FileOutputStream(apk))) {
      zip.putNextEntry(new ZipEntry("lib/arm64-v8a/libchrobalt.so"));
      zip.closeEntry();
    }

    TceApkVerifier.verifyNativeLibrary(apk, "arm64-v8a");
    assertThrows(IOException.class, () -> TceApkVerifier.verifyNativeLibrary(apk, "armeabi-v7a"));
  }

  private static PackageInfo app(int code, int signer) {
    PackageInfo info = new PackageInfo();
    info.packageName = TceUpdater.PACKAGE_NAME;
    info.setLongVersionCode(code);
    info.versionName = "1.2.3";
    info.signingInfo = new SigningInfo();
    ShadowSigningInfo signing = Shadow.extract(info.signingInfo);
    signing.setSignatures(new Signature[] {new Signature(new byte[] {(byte) signer})});
    return info;
  }

  @Test
  public void networkDiagnosticsDoNotExposeDownloadUrls() {
    IOException error = new IOException("GET https://example.org/asset?token=private");
    assertEquals("IOException", TceUpdater.failureReason(error));
  }

  @Test
  public void requiresSamePackageAndSigner() throws IOException {
    PackageInfo installed = app(40, 1);
    PackageInfo next = app(41, 1);
    TceApkVerifier.verifyIdentity(installed, next, "1.2.3", 41);
    assertThrows(IOException.class, () -> TceApkVerifier.verifyIdentity(installed, null, "1.2.3", 41));
    IOException wrongSigner = assertThrows(IOException.class,
        () -> TceApkVerifier.verifyIdentity(installed, app(41, 2), "1.2.3", 41));
    assertEquals("signer mismatch", TceUpdater.failureReason(wrongSigner));
    next.packageName = "io.gh.reisxd.tizentube.cobalt";
    assertThrows(IOException.class, () -> TceApkVerifier.verifyIdentity(installed, next, "1.2.3", 41));
  }

  @Test
  public void requiresTheExpectedVersionAndAnIncreasingVersionCode() {
    PackageInfo installed = app(40, 1);
    PackageInfo next = app(41, 1);
    assertThrows(IOException.class, () -> TceApkVerifier.verifyIdentity(installed, installed, "1.2.3", 40));
    assertThrows(IOException.class, () -> TceApkVerifier.verifyIdentity(next, installed, "1.2.3", 40));
    assertThrows(IOException.class, () -> TceApkVerifier.verifyIdentity(installed, next, "1.2.3-dev.1", 41));
    assertThrows(IOException.class, () -> TceApkVerifier.verifyIdentity(installed, next, "1.2.3", 42));
  }
}
