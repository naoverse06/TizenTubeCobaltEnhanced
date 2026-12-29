(() => {
  if (window !== window.top || location.username || location.password ||
      (location.pathname !== '/tv' && location.pathname !== '/tv/')) return;
  try {
    const settings = JSON.parse(localStorage.getItem('ytaf-configuration'));
    if (settings?.enableAdBlock !== false) filterHomeAdsUntilUserscriptStarts();
    if (!settings?.enableWhoIsWatchingMenu) skipStartupProfileSelector();
  } catch {
    // Missing or unreadable preferences must not block startup.
  }

  function filterHomeAdsUntilUserscriptStarts() {
    const originalParse = JSON.parse;
    const isNotAd = item => !item?.adSlotRenderer;

    function removeRowAds(row) {
      if (Array.isArray(row?.items)) row.items = row.items.filter(isNotAd);
    }

    JSON.parse = function parseStartupResponse() {
      // Leave any later wrapper intact when the userscript takes over.
      if (window.__tceStarted) {
        if (JSON.parse === parseStartupResponse) JSON.parse = originalParse;
        return originalParse.apply(this, arguments);
      }

      const response = originalParse.apply(this, arguments);
      const surface = response?.contents?.tvBrowseRenderer?.content?.tvSurfaceContentRenderer;
      const sections = surface?.content?.sectionListRenderer ??
          response?.contents?.sectionListRenderer ??
          response?.continuationContents?.sectionListContinuation;
      if (Array.isArray(sections?.contents)) {
        sections.contents = sections.contents.filter(isNotAd);
        for (const entry of sections.contents) {
          removeRowAds(entry?.shelfRenderer?.content?.horizontalListRenderer);
        }
      }
      removeRowAds(response?.continuationContents?.horizontalListContinuation);
      return response;
    };
  }

  function skipStartupProfileSelector() {
    const key = 'yt.leanback.default::recurring_actions';
    const record = JSON.parse(localStorage.getItem(key));
    const actions = record?.data?.data;
    if (!actions || typeof actions !== 'object' || Array.isArray(actions)) return;

    // YouTube checks lastFired before the selector has ever been shown.
    // Mark it recent without counting a visit or choosing an account.
    const selector = actions['startup-screen-account-selector-with-guest'] ??=
        { timesFired: 0, dailiesBitSet: 0 };
    selector.lastFired = Date.now();
    localStorage.setItem(key, JSON.stringify(record));
  }
})();
