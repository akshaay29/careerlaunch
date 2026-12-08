"use client";

import { createContext, type ReactNode, useCallback, useContext, useMemo, useState } from "react";

type FeedRefresh = {
  /** Bumped each time the feed should reload its first page (0: never). */
  token: number;
  /** Asks the feed to reload (e.g. after "Refresh now" collected new Listings). */
  requestReload: () => void;
};

const FeedRefreshContext = createContext<FeedRefresh>({ token: 0, requestReload: () => {} });

/** Shared by the feed page's header ("Refresh now") and the feed below it. */
export function FeedRefreshProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState(0);
  const requestReload = useCallback(() => setToken((t) => t + 1), []);
  const value = useMemo(() => ({ token, requestReload }), [token, requestReload]);
  return <FeedRefreshContext.Provider value={value}>{children}</FeedRefreshContext.Provider>;
}

export function useFeedRefresh(): FeedRefresh {
  return useContext(FeedRefreshContext);
}
