// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#include "third_party/blink/renderer/core/tce/tce_request_policy.h"

#include "services/network/public/mojom/content_security_policy.mojom-blink.h"
#include "third_party/blink/renderer/core/tce_script.h"
#include "third_party/blink/renderer/platform/wtf/text/ascii_ctype.h"
#include "third_party/blink/renderer/platform/wtf/text/strcat.h"
#include "third_party/blink/renderer/platform/wtf/text/string_view.h"

namespace blink {
namespace {

// Allow only a count lookup for one video, excluding other API operations.
bool IsTceRatingRequest(const AtomicString& target) {
  constexpr char kPrefix[] =
      "https://returnyoutubedislikeapi.com/votes?videoId=";
  constexpr unsigned kIdStart = sizeof(kPrefix) - 1;
  if (target.length() != kIdStart + 11 || !target.StartsWith(kPrefix)) {
    return false;
  }
  for (unsigned i = kIdStart; i < target.length(); ++i) {
    const auto c = target[i];
    if (!IsASCIIAlphanumeric(c) && c != '-' && c != '_') {
      return false;
    }
  }
  return true;
}

// Keep the exception limited to AiSList's four data files on the shared host.
bool IsTceAiListRequest(const AtomicString& target) {
  constexpr char kPrefix[] =
      "https://raw.githubusercontent.com/Override92/AiSList/main/AiSList/"
      "aislist_";
  if (!target.StartsWith(kPrefix)) {
    return false;
  }
  const StringView name(target, sizeof(kPrefix) - 1);
  return name == "blocklist.txt" || name == "blocklist_channelids.txt" ||
         name == "warnlist.txt" || name == "warnlist_channelids.txt";
}

bool IsTceConnection(const AtomicString& target) {
  // The network probe uses the bare URL. Only the script has a timestamp.
  return target == kTceScriptUrl || IsTceRatingRequest(target) ||
         IsTceAiListRequest(target) ||
         target.StartsWith("https://api.github.com/repos/naoverse06/"
                           "TizenTubeCobaltEnhanced/releases?");
}

}  // namespace

bool IsTceRequestAllowed(const KURL& page,
                         network::mojom::blink::CSPDirectiveName type,
                         const KURL& url,
                         ResourceRequest::RedirectStatus redirect_status) {
  using network::mojom::blink::CSPDirectiveName;
  if (!IsTceTvPage(page) ||
      redirect_status != ResourceRequest::RedirectStatus::kNoRedirect) {
    return false;
  }

  const auto& target = url.GetString();
  if (type == CSPDirectiveName::ConnectSrc) {
    return IsTceConnection(target);
  }
  return type == CSPDirectiveName::ScriptSrcElem &&
         target.StartsWith(WTF::StrCat({kTceScriptUrl, "?v="})) &&
         !url.HasFragmentIdentifier();
}

}  // namespace blink
