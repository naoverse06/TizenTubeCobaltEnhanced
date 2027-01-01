// Licensed under the Apache License, Version 2.0. See http://www.apache.org/licenses/LICENSE-2.0

package dev.cobalt.coat;

import android.content.Context;

/** App identity shared by the Android TV shell and the standalone Starboard build. */
final class TceApp {
  static final String PACKAGE_NAME = "app.tizentube.cobalt.enhanced";
  static final String UPDATE_AUTHORITY = PACKAGE_NAME + ".fileprovider";

  private TceApp() {}

  static boolean isTce(Context context) {
    return isPrimary(context) || isAlpha(context);
  }

  static boolean isPrimary(Context context) {
    return PACKAGE_NAME.equals(context.getPackageName());
  }

  static boolean isAlpha(Context context) {
    return (PACKAGE_NAME + ".alpha").equals(context.getPackageName());
  }
}
