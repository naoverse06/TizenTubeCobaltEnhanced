// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;
import androidx.core.content.FileProvider;
import dev.cobalt.coat.javabridge.CobaltJavaScriptInterface;
import dev.cobalt.util.Log;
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
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;
import java.util.zip.ZipFile;

/** Downloads only signed updates of the installed TCE app, never a caller-supplied URL. */
public final class TceUpdater {
  private static final String TAG = "TceUpdater";
  static final String PACKAGE_NAME = "app.tizentube.cobalt.enhanced";
  private static final String RELEASES =
      "https://github.com/naoverse06/TizenTubeCobaltEnhanced/releases/download/v";
  private static final int MAX_BYTES = 512 * 1024 * 1024;
  private static TceUpdater instance;

  // Only these messages are safe to log. Network exceptions can contain signed URLs.
  private static final class UpdateFailure extends IOException {
    UpdateFailure(String reason) {
      super(reason);
    }
  }

  static String failureReason(Exception error) {
    return error instanceof UpdateFailure ? error.getMessage() : error.getClass().getSimpleName();
  }

  private final Context context;
  private final Handler main = new Handler(Looper.getMainLooper());
  private final AtomicBoolean busy = new AtomicBoolean();

  // Main thread only. The download survives recreation, but a paused Activity must not be retained.
  private Activity resumedActivity;
  private Consumer<Activity> pendingInstall;

  static TceUpdater getInstance(Context context) {
    if (instance == null) {
      instance = new TceUpdater(context.getApplicationContext());
    }
    return instance;
  }

  private TceUpdater(Context context) {
    this.context = context;
  }

  void onResume(Activity activity) {
    resumedActivity = activity;
    tryOpenInstaller();
  }

  void onPause(Activity activity) {
    if (resumedActivity == activity) resumedActivity = null;
  }

  void onWindowFocusGained(Activity activity) {
    if (resumedActivity == activity) tryOpenInstaller();
  }

  void installWhenResumed(Consumer<Activity> install) {
    pendingInstall = install;
    tryOpenInstaller();
  }

  private void tryOpenInstaller() {
    Activity activity = resumedActivity;
    if (pendingInstall == null || activity == null || activity.isFinishing()
        || activity.isDestroyed() || !activity.hasWindowFocus()) {
      return;
    }
    Consumer<Activity> install = pendingInstall;
    pendingInstall = null;
    install.accept(activity);
  }

  @CobaltJavaScriptInterface
  public int getVersionCode() {
    try {
      return context.getPackageManager().getPackageInfo(PACKAGE_NAME, 0).versionCode;
    } catch (PackageManager.NameNotFoundException e) {
      return 0;
    }
  }

  @CobaltJavaScriptInterface
  public boolean download(String version, int code, String sha256) {
    String abi = CobaltBuildInfo.APK_ABI;
    int installed = getVersionCode();
    if (!PACKAGE_NAME.equals(context.getPackageName())
        || installed <= 0
        || code <= installed
        || !validRequest(version, abi, sha256)
        || !busy.compareAndSet(false, true)) {
      return false;
    }
    new Thread(() -> runDownload(version, code, abi, sha256), "TCE update").start();
    return true;
  }

  static boolean validRequest(String version, String abi, String sha256) {
    return ("armeabi-v7a".equals(abi) || "arm64-v8a".equals(abi))
        && version != null
        && version.length() <= 64
        && version.matches("(0|[1-9][0-9]*)(\\.(0|[1-9][0-9]*)){2}(-dev\\.[1-9][0-9]*)?")
        && sha256 != null
        && sha256.matches("[a-f0-9]{64}");
  }

  private void runDownload(String version, int code, String abi, String sha256) {
    File directory = new File(context.getCacheDir(), "tce-updates");
    File apk = new File(directory, sha256 + ".apk");
    try {
      if (!directory.isDirectory() && !directory.mkdir()) {
        throw new UpdateFailure("cannot create update cache");
      }
      // A previous installer may have been cancelled. Keep only the current verified download.
      File[] cached = directory.listFiles();
      if (cached != null) {
        for (File file : cached) {
          if (!file.equals(apk) && file.getName().endsWith(".apk")) file.delete();
        }
      }
      ApkVerifier verifier = file -> verifyApk(file, version, code, abi);
      if (!reuseVerified(apk, sha256, verifier)) {
        URL asset = new URL(RELEASES + version + "/TCE-" + code + "-" + abi + ".apk");
        File temp = File.createTempFile("download-", ".apk", directory);
        try {
          downloadTo(asset, temp, sha256);
          verifier.verify(temp);
          if (!temp.renameTo(apk)) throw new UpdateFailure("cannot store verified APK");
        } finally {
          temp.delete();
        }
      }
      main.post(() -> installWhenResumed(activity -> openInstaller(activity, apk)));
    } catch (Exception e) {
      Log.w(TAG, "Update failed (%s)", failureReason(e));
      main.post(() -> {
        busy.set(false);
        Toast.makeText(context, R.string.tce_update_download_failed, Toast.LENGTH_LONG).show();
      });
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

  interface ApkVerifier {
    void verify(File apk) throws Exception;
  }

  static boolean reuseVerified(File apk, String sha256, ApkVerifier verifier) throws IOException {
    if (!apk.isFile()) return false;
    // The package on the TV may have changed since the installer was cancelled.
    try (FileInputStream input = new FileInputStream(apk)) {
      verifyContents(input, null, sha256);
      verifier.verify(apk);
      return true;
    } catch (Exception e) {
      if (!apk.delete() && apk.exists()) throw new UpdateFailure("cannot clear invalid update");
      return false;
    }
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

  private void verifyApk(File apk, String version, int code, String abi) throws Exception {
    PackageManager pm = context.getPackageManager();
    int flags =
        Build.VERSION.SDK_INT >= 28
            ? PackageManager.GET_SIGNING_CERTIFICATES
            : PackageManager.GET_SIGNATURES;
    PackageInfo installed = pm.getPackageInfo(PACKAGE_NAME, flags);
    PackageInfo update = pm.getPackageArchiveInfo(apk.getPath(), flags);
    verifyIdentity(installed, update, version, code);
    try (ZipFile zip = new ZipFile(apk)) {
      if (zip.getEntry("lib/" + abi + "/libchrobalt.so") == null) {
        throw new UpdateFailure("missing native library for installed ABI");
      }
    }
  }

  static void verifyIdentity(PackageInfo installed, PackageInfo update, String version, int code)
      throws IOException {
    if (update == null) throw new UpdateFailure("unreadable APK");
    if (!PACKAGE_NAME.equals(update.packageName)) throw new UpdateFailure("wrong application ID");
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

  private void openInstaller(Activity activity, File apk) {
    try {
      if (!apk.isFile()) throw new IllegalStateException("Update cache cleared");
      Uri uri = FileProvider.getUriForFile(context, PACKAGE_NAME + ".fileprovider", apk);
      Intent intent = new Intent(Intent.ACTION_VIEW)
          .setDataAndType(uri, "application/vnd.android.package-archive")
          .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
      activity.startActivity(intent);
    } catch (RuntimeException e) {
      Log.w(TAG, "Cannot open installer (%s)", failureReason(e));
      Toast.makeText(context, R.string.tce_update_install_failed, Toast.LENGTH_LONG).show();
    } finally {
      busy.set(false);
    }
  }
}
