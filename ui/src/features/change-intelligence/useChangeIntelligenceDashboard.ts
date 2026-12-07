import { useCallback, useEffect, useState } from "react";

import { ApiError } from "@/services/apiClient";
import { getChangeIntelligenceDashboard } from "@/services/changeIntelligenceApi";
import type { PocDashboardResponse } from "@/types/changeIntelligence";

let cached: PocDashboardResponse | null = null;
let inflight: Promise<PocDashboardResponse> | null = null;

export function clearDashboardCache() {
  cached = null;
  inflight = null;
}

function requestDashboard(refresh: boolean): Promise<PocDashboardResponse> {
  if (!refresh && inflight) {
    return inflight;
  }
  const request = getChangeIntelligenceDashboard(refresh).then((response) => {
    cached = response;
    return response;
  });
  const settle = () => {
    if (inflight === request) {
      inflight = null;
    }
  };
  request.then(settle, settle);
  inflight = request;
  return request;
}

export function useChangeIntelligenceDashboard() {
  const [dashboard, setDashboard] = useState<PocDashboardResponse | null>(cached);
  const [loading, setLoading] = useState(cached === null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (options?: { refresh?: boolean }) => {
    const refresh = Boolean(options?.refresh);
    if (refresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      setDashboard(await requestDashboard(refresh));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Change Intelligence data could not be loaded.");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    if (cached === null) {
      void load();
    }
  }, [load]);

  return { dashboard, loading, refreshing, error, load };
}
