// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;
import androidx.core.content.FileProvider;
import dev.cobalt.coat.javabridge.CobaltJavaScriptInterface;
import dev.cobalt.util.Log;
import java.io.File;
import java.io.IOException;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

/** Downloads only signed updates of the installed TCE app, never a caller-supplied URL. */
public final class TceUpdater {
  private static final String TAG = "TceUpdater";
  private static TceUpdater instance;

  // Only these messages are safe to log. Network exceptions can contain signed URLs.
  static final class UpdateFailure extends IOException {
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
    if (!TceApp.isPrimary(context)) return 0;
    try {
      return context.getPackageManager().getPackageInfo(TceApp.PACKAGE_NAME, 0).versionCode;
    } catch (PackageManager.NameNotFoundException e) {
      return 0;
    }
  }

  @CobaltJavaScriptInterface
  public boolean download(String version, int code, String sha256) {
    // Older scripts do not supply the TV language. Keep the Android locale for those requests.
    return downloadWithLanguage(version, code, sha256, null);
  }

  @CobaltJavaScriptInterface
  public boolean downloadWithLanguage(String version, int code, String sha256, String language) {
    String abi = CobaltBuildInfo.APK_ABI;
    int installed = getVersionCode();
    if (installed <= 0
        || code <= installed
        || !validRequest(version, abi, sha256)
        || !busy.compareAndSet(false, true)) {
      return false;
    }
    new Thread(() -> runDownload(version, code, abi, sha256, language), "TCE update").start();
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

  // Limit the locale override to this request. Installation may resume in a different Activity.
  private void showError(int message, String language) {
    Context localized = context;
    if (language != null && language.length() <= 64) {
      Locale locale = Locale.forLanguageTag(language);
      if (!locale.getLanguage().isEmpty()) {
        Configuration override = new Configuration();
        override.setLocale(locale);
        localized = context.createConfigurationContext(override);
      }
    }
    Toast.makeText(context, localized.getText(message), Toast.LENGTH_LONG).show();
  }

  private void runDownload(String version, int code, String abi, String sha256, String language) {
    try {
      File apk = TceApkDownloader.getVerifiedApk(context, version, code, abi, sha256);
      main.post(() -> installWhenResumed(activity -> openInstaller(activity, apk, language)));
    } catch (Exception e) {
      Log.w(TAG, "Update failed (%s)", failureReason(e));
      main.post(() -> {
        busy.set(false);
        showError(R.string.tce_update_download_failed, language);
      });
    }
  }

  private void openInstaller(Activity activity, File apk, String language) {
    try {
      if (!apk.isFile()) throw new IllegalStateException("Update cache cleared");
      Uri uri = FileProvider.getUriForFile(context, TceApp.UPDATE_AUTHORITY, apk);
      Intent intent = new Intent(Intent.ACTION_VIEW)
          .setDataAndType(uri, "application/vnd.android.package-archive")
          .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
      activity.startActivity(intent);
    } catch (RuntimeException e) {
      Log.w(TAG, "Cannot open installer (%s)", failureReason(e));
      showError(R.string.tce_update_install_failed, language);
    } finally {
      busy.set(false);
    }
  }
}
