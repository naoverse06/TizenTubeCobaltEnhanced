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
    function removeAds(list, key) {
      const items = list?.[key];
      if (!Array.isArray(items)) return;
      const filtered = items.filter(item => !item?.adSlotRenderer);
      if (filtered.length === items.length) return;
      list[key] = filtered;

      // The same index can point to a different video after the first Home response is filtered.
      const { selectedIndex } = list;
      if (!Number.isInteger(selectedIndex)) return;
      const index = filtered.indexOf(items[selectedIndex]);
      if (index >= 0 && !filtered[index]?.continuationItemRenderer) {
        list.selectedIndex = index;
      } else if (selectedIndex >= filtered.length || filtered[selectedIndex]?.continuationItemRenderer) {
        list.selectedIndex = 0;
      }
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
        removeAds(sections, 'contents');
        for (const entry of sections.contents) {
          removeAds(entry?.shelfRenderer?.content?.horizontalListRenderer, 'items');
        }
      }
      removeAds(response?.continuationContents?.horizontalListContinuation, 'items');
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
