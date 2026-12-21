import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError } from "@/services/apiClient";
import {
  getChangeIntelligenceDashboard,
  type ChangeIntelligenceDataMode,
} from "@/services/changeIntelligenceApi";
import type { PocDashboardResponse } from "@/types/changeIntelligence";

let cached: PocDashboardResponse | null = null;
let cachedKey = "";
let inflight: Promise<PocDashboardResponse> | null = null;
let inflightKey = "";
let inflightForced = false;

export function clearDashboardCache() {
  cached = null;
  cachedKey = "";
  inflight = null;
  inflightKey = "";
  inflightForced = false;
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
  analyse?: boolean;
  repository?: string | null;
  pullRequest?: number | null;
  taskId?: string | null;
  dataMode?: ChangeIntelligenceDataMode | null;
}): Promise<PocDashboardResponse> {
  const key = selectionKey(options.dataMode, options.repository, options.pullRequest, options.taskId);
  const refresh = Boolean(options.refresh);
  const analyse = Boolean(options.analyse) && options.pullRequest != null;
  const forced = refresh || analyse;
  // The key is registered before the response arrives, so a second identical
  // load (React StrictMode remount, repeated effect) shares this request.
  // A plain load may join a pending refresh or analysis; those never join a plain load.
  if (inflight && inflightKey === key && (!forced || inflightForced)) {
    return inflight;
  }
  const request = getChangeIntelligenceDashboard({
    refresh,
    ...(analyse ? { analyse: true } : {}),
    repository: options.repository,
    pullRequest: options.pullRequest,
    taskId: options.taskId,
    dataMode: options.dataMode,
  }).then((response) => {
    cached = response;
    cachedKey = key;
    return response;
  });
  inflight = request;
  inflightKey = key;
  inflightForced = forced;
  const settle = () => {
    if (inflight === request) {
      inflight = null;
      inflightKey = "";
      inflightForced = false;
    }
  };
  request.then(settle, settle);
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
  const [analysing, setAnalysing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Results for a selection the component has left, or after unmount, are ignored.
  const currentKey = useRef(key);
  const mounted = useRef(true);
  currentKey.current = key;

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const load = useCallback(
    async (loadOptions?: { refresh?: boolean; analyse?: boolean }) => {
      const refresh = Boolean(loadOptions?.refresh);
      const analyse = Boolean(loadOptions?.analyse) && pullRequest != null;
      const requestKey = selectionKey(dataMode, repository, pullRequest, taskId);
      const isCurrent = () => mounted.current && currentKey.current === requestKey;
      if (analyse) {
        setAnalysing(true);
      } else if (refresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const response = await requestDashboard({
          refresh,
          analyse,
          repository,
          pullRequest,
          taskId,
          dataMode,
        });
        if (isCurrent()) {
          setDashboard(response);
        }
      } catch (err) {
        if (isCurrent()) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Change Intelligence data could not be loaded.",
          );
        }
      } finally {
        if (isCurrent()) {
          setLoading(false);
          setRefreshing(false);
          setAnalysing(false);
        }
      }
    },
    [repository, pullRequest, taskId, dataMode],
  );

  useEffect(() => {
    const nextKey = selectionKey(dataMode, repository, pullRequest, taskId);
    if (cached === null || cachedKey !== nextKey) {
      setDashboard(null);
      void load();
    } else {
      setDashboard(cached);
      setLoading(false);
    }
  }, [load, repository, pullRequest, taskId, dataMode]);

  return { dashboard, loading, refreshing, analysing, error, load };
}
