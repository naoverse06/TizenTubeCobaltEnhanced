// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import android.content.Context;
import dev.cobalt.coat.TceUpdater.UpdateFailure;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.math.BigInteger;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;

/**
 * Returns a verified APK. After a cancelled installation, the cached APK is reused only if it
 * passes verification again.
 */
final class TceApkDownloader {
  private static final String RELEASES =
      "https://github.com/naoverse06/TizenTubeCobaltEnhanced/releases/download/v";
  private static final int MAX_BYTES = 512 * 1024 * 1024;

  private TceApkDownloader() {}

  interface PackageCheck {
    void verify(File apk) throws Exception;
  }

  static File getVerifiedApk(Context context, String version, int code, String abi, String sha256)
      throws Exception {
    File directory = new File(context.getCacheDir(), "tce-updates");
    File apk = new File(directory, sha256 + ".apk");
    prepareCache(directory, apk);
    PackageCheck check = file ->
        TceApkVerifier.verify(context.getPackageManager(), file, version, code, abi);
    if (reuseVerified(apk, sha256, check)) return apk;

    URL asset = new URL(RELEASES + version + "/TCE-" + code + "-" + abi + ".apk");
    File temp = File.createTempFile("download-", ".apk", directory);
    try {
      downloadTo(asset, temp, sha256);
      check.verify(temp);
      if (!temp.renameTo(apk)) throw new UpdateFailure("cannot store verified APK");
      return apk;
    } finally {
      temp.delete();
    }
  }

  private static void prepareCache(File directory, File candidate) throws IOException {
    if (!directory.isDirectory() && !directory.mkdir()) {
      throw new UpdateFailure("cannot create update cache");
    }

    File[] cached = directory.listFiles();
    if (cached == null) return;
    for (File file : cached) {
      if (!file.equals(candidate) && file.getName().endsWith(".apk")) file.delete();
    }
  }

  static boolean reuseVerified(File apk, String sha256, PackageCheck check) throws IOException {
    if (!apk.isFile()) return false;
    // The package on the TV may have changed since the installer was cancelled.
    try (FileInputStream input = new FileInputStream(apk)) {
      verifyContents(input, null, sha256);
      check.verify(apk);
      return true;
    } catch (Exception e) {
      if (!apk.delete() && apk.exists()) throw new UpdateFailure("cannot clear invalid update");
      return false;
    }
  }

  static boolean allowedRedirect(URL url) {
    return "https".equals(url.getProtocol())
        && "release-assets.githubusercontent.com".equals(url.getHost())
        && url.getUserInfo() == null
        && (url.getPort() == -1 || url.getPort() == 443);
  }

  private static void downloadTo(URL url, File file, String sha256) throws Exception {
    for (int hop = 0; hop < 3; hop++) {
      HttpURLConnection connection = (HttpURLConnection) url.openConnection();
      connection.setInstanceFollowRedirects(false);
      connection.setConnectTimeout(15000);
      connection.setReadTimeout(30000);
      connection.setUseCaches(false);
      try {
        int status = connection.getResponseCode();
        if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308) {
          url = new URL(url, connection.getHeaderField("Location"));
          if (!allowedRedirect(url)) throw new UpdateFailure("unexpected redirect");
          continue;
        }
        if (status != 200) throw new UpdateFailure("HTTP " + status);
        if (connection.getContentLengthLong() > MAX_BYTES) throw new UpdateFailure("APK too large");
        try (InputStream input = connection.getInputStream()) {
          saveVerified(input, file, sha256);
        }
        return;
      } finally {
        connection.disconnect();
      }
    }
    throw new UpdateFailure("too many redirects");
  }

  static void saveVerified(InputStream input, File file, String sha256) throws Exception {
    try (FileOutputStream output = new FileOutputStream(file)) {
      verifyContents(input, output, sha256);
    }
  }

  private static void verifyContents(InputStream input, FileOutputStream output, String sha256)
      throws Exception {
    MessageDigest digest = MessageDigest.getInstance("SHA-256");
    byte[] buffer = new byte[65536];
    long total = 0;
    int size;
    while ((size = input.read(buffer)) != -1) {
      total += size;
      if (total > MAX_BYTES) throw new UpdateFailure("APK too large");
      digest.update(buffer, 0, size);
      if (output != null) {
        try {
          output.write(buffer, 0, size);
        } catch (IOException e) {
          throw new UpdateFailure("cannot write APK to cache");
        }
      }
    }
    String actual = String.format(Locale.ROOT, "%064x", new BigInteger(1, digest.digest()));
    if (total == 0) throw new UpdateFailure("empty download");
    if (!actual.equals(sha256)) throw new UpdateFailure("SHA-256 mismatch");
  }
}
