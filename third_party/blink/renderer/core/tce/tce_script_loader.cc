// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "third_party/blink/renderer/core/tce/tce_script_loader.h"

#include <string>

#include "base/time/time.h"
#include "third_party/blink/public/resources/grit/blink_resources.h"
#include "third_party/blink/renderer/core/dom/document.h"
#include "third_party/blink/renderer/core/dom/element.h"
#include "third_party/blink/renderer/core/frame/local_dom_window.h"
#include "third_party/blink/renderer/core/frame/local_frame.h"
#include "third_party/blink/renderer/core/html/html_document.h"
#include "third_party/blink/renderer/core/html/html_head_element.h"
#include "third_party/blink/renderer/core/html_names.h"
#include "third_party/blink/renderer/core/script/classic_script.h"
#include "third_party/blink/renderer/core/tce_script.h"
#include "third_party/blink/renderer/platform/data_resource_helper.h"

namespace blink {

void InstallTceScript(Document& document) {
  if (!IsA<HTMLDocument>(document) || !document.GetFrame() ||
      !document.GetFrame()->IsMainFrame() || !document.domWindow() ||
      !IsTceTvPage(document.Url())) {
    return;
  }

  Element* container = document.head();
  if (!container) {
    container = document.documentElement();
  }
  const AtomicString script_id("tce-userscript");
  if (!container || document.getElementById(script_id)) {
    return;
  }

  auto* script = document.CreateRawElement(html_names::kScriptTag);
  script->setAttribute(html_names::kIdAttr, script_id);
  script->setAttribute(html_names::kCrossoriginAttr, AtomicString("anonymous"));
  const double now = base::Time::Now().InMillisecondsFSinceUnixEpochIgnoringNull();
  const std::string url = std::string(kTceScriptUrl) + "?v=" + std::to_string(now);
  const AtomicString source(url.c_str());
  script->setAttribute(html_names::kDataSrcAttr, source);
  container->appendChild(script);

  // The preview APK removes data-src. Starting the GET earlier would also
  // execute the network script when only the bundled version was requested.
  ClassicScript::CreateUnspecifiedScript(
      UncompressResourceAsASCIIString(IDR_TCE_SCRIPT_LOADER_JS),
      ScriptSourceLocationType::kInternal)
      ->RunScript(document.domWindow());
  if (script->isConnected() && script->FastHasAttribute(html_names::kDataSrcAttr)) {
    script->setAttribute(html_names::kSrcAttr, source);
  }
}

}  // namespace blink
