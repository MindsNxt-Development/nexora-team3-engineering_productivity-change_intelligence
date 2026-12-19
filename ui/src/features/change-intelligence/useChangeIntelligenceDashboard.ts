import { useCallback, useEffect, useState } from "react";

import { ApiError } from "@/services/apiClient";
import {
  getChangeIntelligenceDashboard,
  type ChangeIntelligenceDataMode,
} from "@/services/changeIntelligenceApi";
import type { PocDashboardResponse } from "@/types/changeIntelligence";

let cached: PocDashboardResponse | null = null;
let inflight: Promise<PocDashboardResponse> | null = null;
let cachedKey = "";

export function clearDashboardCache() {
  cached = null;
  inflight = null;
  cachedKey = "";
}

function selectionKey(
  dataMode?: string | null,
  repository?: string | null,
  pullRequest?: number | null,
  taskId?: string | null,
): string {
  return `${dataMode ?? ""}|${repository ?? ""}#${pullRequest ?? ""}|${taskId ?? ""}`;
}

function requestDashboard(options: {
  refresh?: boolean;
  repository?: string | null;
  pullRequest?: number | null;
  taskId?: string | null;
  dataMode?: ChangeIntelligenceDataMode | null;
}): Promise<PocDashboardResponse> {
  const key = selectionKey(options.dataMode, options.repository, options.pullRequest, options.taskId);
  if (!options.refresh && inflight && cachedKey === key) {
    return inflight;
  }
  const request = getChangeIntelligenceDashboard({
    refresh: Boolean(options.refresh),
    repository: options.repository,
    pullRequest: options.pullRequest,
    taskId: options.taskId,
    dataMode: options.dataMode,
  }).then((response) => {
    cached = response;
    cachedKey = key;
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

export function useChangeIntelligenceDashboard(options?: {
  repository?: string | null;
  pullRequest?: number | null;
  taskId?: string | null;
  dataMode?: ChangeIntelligenceDataMode | null;
}) {
  const repository = options?.repository ?? null;
  const pullRequest = options?.pullRequest ?? null;
  const taskId = options?.taskId ?? null;
  const dataMode = options?.dataMode ?? null;
  const key = selectionKey(dataMode, repository, pullRequest, taskId);
  const [dashboard, setDashboard] = useState<PocDashboardResponse | null>(
    cachedKey === key ? cached : null,
  );
  const [loading, setLoading] = useState(cachedKey !== key || cached === null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (loadOptions?: { refresh?: boolean }) => {
      const refresh = Boolean(loadOptions?.refresh);
      if (refresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        setDashboard(
          await requestDashboard({
            refresh,
            repository,
            pullRequest,
            taskId,
            dataMode,
          }),
        );
      } catch (err) {
        setError(
          err instanceof ApiError
            ? err.message
            : "Change Intelligence data could not be loaded.",
        );
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [repository, pullRequest, taskId, dataMode],
  );

  useEffect(() => {
    if (cached === null || cachedKey !== selectionKey(dataMode, repository, pullRequest, taskId)) {
      void load();
    }
  }, [load, repository, pullRequest, taskId, dataMode]);

  return { dashboard, loading, refreshing, error, load };
}
