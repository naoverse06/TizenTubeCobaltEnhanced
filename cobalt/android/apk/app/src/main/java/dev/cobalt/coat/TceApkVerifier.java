// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Build;
import dev.cobalt.coat.TceUpdater.UpdateFailure;
import java.io.File;
import java.io.IOException;
import java.util.zip.ZipFile;

/** Checks both cached and newly downloaded APKs against the installed app. */
final class TceApkVerifier {
  private TceApkVerifier() {}

  static void verify(PackageManager packages, File apk, String version, int code, String abi)
      throws IOException, PackageManager.NameNotFoundException {
    int flags =
        Build.VERSION.SDK_INT >= 28
            ? PackageManager.GET_SIGNING_CERTIFICATES
            : PackageManager.GET_SIGNATURES;
    PackageInfo installed = packages.getPackageInfo(TceUpdater.PACKAGE_NAME, flags);
    PackageInfo update = packages.getPackageArchiveInfo(apk.getPath(), flags);
    verifyIdentity(installed, update, version, code);
    verifyNativeLibrary(apk, abi);
  }

  static void verifyIdentity(PackageInfo installed, PackageInfo update, String version, int code)
      throws IOException {
    if (update == null) throw new UpdateFailure("unreadable APK");
    if (!TceUpdater.PACKAGE_NAME.equals(update.packageName)) {
      throw new UpdateFailure("wrong application ID");
    }
    if (!version.equals(update.versionName)) throw new UpdateFailure("version name mismatch");

    boolean signerMatches;
    if (Build.VERSION.SDK_INT >= 28) {
      if (update.getLongVersionCode() != code || code <= installed.getLongVersionCode()) {
        throw new UpdateFailure("invalid version code");
      }
      if (installed.signingInfo == null || update.signingInfo == null) {
        throw new UpdateFailure("missing signing information");
      }
      signerMatches = sameSigner(installed.signingInfo.getApkContentsSigners(),
          update.signingInfo.getApkContentsSigners());
    } else {
      if (update.versionCode != code || code <= installed.versionCode) {
        throw new UpdateFailure("invalid version code");
      }
      signerMatches = sameSigner(installed.signatures, update.signatures);
    }
    if (!signerMatches) throw new UpdateFailure("signer mismatch");
  }

  private static boolean sameSigner(Signature[] installed, Signature[] update) {
    return installed != null && installed.length == 1 && update != null && update.length == 1
        && installed[0].equals(update[0]);
  }

  static void verifyNativeLibrary(File apk, String abi) throws IOException {
    try (ZipFile zip = new ZipFile(apk)) {
      if (zip.getEntry("lib/" + abi + "/libchrobalt.so") == null) {
        throw new UpdateFailure("missing native library for installed ABI");
      }
    }
  }
}
