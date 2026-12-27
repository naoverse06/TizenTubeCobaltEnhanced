// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef THIRD_PARTY_BLINK_RENDERER_CORE_TCE_SCRIPT_H_
#define THIRD_PARTY_BLINK_RENDERER_CORE_TCE_SCRIPT_H_

#include "third_party/blink/renderer/platform/weborigin/kurl.h"

namespace blink {

inline constexpr char kTceScriptUrl[] =
    "https://naoverse06.github.io/TizenTubeEnhanced/v1/userScript.js";

inline bool IsTceTvPage(const KURL& url) {
  return url.ProtocolIs("https") && url.Host() == "www.youtube.com" &&
         !url.HasPort() && url.User().empty() && url.Pass().empty() &&
         (url.GetPath() == "/tv" || url.GetPath() == "/tv/");
}

}  // namespace blink

#endif  // THIRD_PARTY_BLINK_RENDERER_CORE_TCE_SCRIPT_H_
