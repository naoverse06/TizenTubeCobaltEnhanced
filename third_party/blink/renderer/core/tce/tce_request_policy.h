// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

#ifndef THIRD_PARTY_BLINK_RENDERER_CORE_TCE_TCE_REQUEST_POLICY_H_
#define THIRD_PARTY_BLINK_RENDERER_CORE_TCE_TCE_REQUEST_POLICY_H_

#include "services/network/public/mojom/content_security_policy.mojom-blink-forward.h"
#include "third_party/blink/renderer/platform/loader/fetch/resource_request.h"
#include "third_party/blink/renderer/platform/weborigin/kurl.h"

namespace blink {

bool IsTceRequestAllowed(const KURL& page,
                         network::mojom::blink::CSPDirectiveName type,
                         const KURL& url,
                         ResourceRequest::RedirectStatus redirect_status);

}  // namespace blink

#endif  // THIRD_PARTY_BLINK_RENDERER_CORE_TCE_TCE_REQUEST_POLICY_H_
