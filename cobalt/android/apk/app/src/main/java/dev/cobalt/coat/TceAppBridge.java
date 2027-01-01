// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import android.content.Context;
import dev.cobalt.coat.javabridge.CobaltJavaScriptInterface;
import dev.cobalt.util.AssetLoader;
import java.lang.ref.WeakReference;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import org.chromium.content_public.browser.JavascriptInjector;
import org.json.JSONArray;

/** Both TCE apps can load bundled scripts. Only the primary app can install updates. */
public final class TceAppBridge {
  private static final String TV_ORIGIN = "https://www.youtube.com";
  private static final List<String> TV_ORIGINS = Collections.singletonList(TV_ORIGIN);

  private final Context application;
  private final WeakReference<CobaltActivity> host;
  final TceUpdater updater;

  static TceAppBridge create(CobaltActivity activity) {
    return TceApp.isTce(activity) ? new TceAppBridge(activity) : null;
  }

  private TceAppBridge(CobaltActivity activity) {
    application = activity.getApplicationContext();
    host = new WeakReference<>(activity);
    updater = TceUpdater.getInstance(application);
  }

  void register(JavascriptInjector injector) {
    injector.addPossiblyUnsafeInterface(
        this, "TceScript", CobaltJavaScriptInterface.class, TV_ORIGINS);
    if (TceApp.isPrimary(application)) {
      injector.addPossiblyUnsafeInterface(
          updater, "TceUpdater", CobaltJavaScriptInterface.class, TV_ORIGINS);
    }
  }

  // Cobalt's reduced ICU data omits language names. Resolve the menu in one bridge call.
  @CobaltJavaScriptInterface
  public String getLanguageNames(String language, String codes) {
    if (language == null || language.length() > 64 || codes == null || codes.length() > 1024) {
      return "[]";
    }
    Locale display = Locale.forLanguageTag(language);
    if (display.getLanguage().isEmpty()) return "[]";
    JSONArray names = new JSONArray();
    for (String code : codes.split(",")) {
      Locale locale = Locale.forLanguageTag(code);
      names.put(locale.getDisplayName(display));
    }
    return names.toString();
  }

  @CobaltJavaScriptInterface
  public void load() {
    String source = AssetLoader.loadJavaScriptFromAssets(application, "tce/userScript.js");
    CobaltActivity activity = host.get();
    if (activity == null) return;

    // Navigation and Activity recreation can both happen while reading the asset.
    activity.runOnUiThread(() -> {
      if (activity.isFinishing() || activity.isDestroyed()) return;
      activity.evaluateJavaScript(
          "if (location.origin === '" + TV_ORIGIN + "' && "
              + "(location.pathname === '/tv' || location.pathname === '/tv/') && "
              + "window.__tceFallback && !window.__tceStarted) {\n"
              + source
              + "\n}");
    });
  }
}
