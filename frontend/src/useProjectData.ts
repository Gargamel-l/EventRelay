import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, errorText } from "./api";
import type {
  Delivery,
  Endpoint,
  Overview,
  ReceiverMode,
  ReceiverState,
  Session,
} from "./types";

const POLL_INTERVAL_MS = 3000;

export function useProjectData(
  session: Session | null,
  projectId: string,
  onUnauthorized: () => void,
) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [endpoints, setEndpoints] = useState<Endpoint[]>([]);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [receiverMode, setReceiverMode] = useState<ReceiverMode>("healthy");
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const hasLoaded = useRef(false);
  const refresh = useCallback(() => setRefreshTick((value) => value + 1), []);

  useEffect(() => {
    hasLoaded.current = false;
    setOverview(null);
    setDeliveries([]);
    setEndpoints([]);
    setLastUpdated(null);
    setLoading(false);
    setRefreshing(false);
    setError("");
  }, [session, projectId]);

  useEffect(() => {
    if (!session || !projectId) return;

    const controller = new AbortController();
    const { signal } = controller;
    const suffix = `?project_id=${encodeURIComponent(projectId)}`;
    let inProgress = false;

    async function load(): Promise<void> {
      if (inProgress || signal.aborted) return;

      inProgress = true;
      setLoading(!hasLoaded.current);
      setRefreshing(hasLoaded.current);
      try {
        const [stats, items, targets] = await Promise.all([
          api<Overview>(`/api/v1/overview${suffix}`, { signal }),
          api<Delivery[]>(`/api/v1/deliveries${suffix}&limit=100`, { signal }),
          api<Endpoint[]>(`/api/v1/endpoints${suffix}`, { signal }),
        ]);
        if (signal.aborted) return;

        setOverview(stats);
        setDeliveries(items);
        setEndpoints(targets);
        setLastUpdated(new Date());
        setError("");
        hasLoaded.current = true;

        if (session?.demo_mode) {
          const receiver = await api<ReceiverState>("/api/v1/demo/receiver", {
            signal,
          });
          if (!signal.aborted) setReceiverMode(receiver.mode);
        }
      } catch (error) {
        if (signal.aborted) return;

        if (error instanceof ApiError && error.status === 401) onUnauthorized();
        else setError(errorText(error));
      } finally {
        if (!signal.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
        inProgress = false;
      }
    }

    void load();
    const interval = setInterval(() => {
      if (!document.hidden) void load();
    }, POLL_INTERVAL_MS);
    return () => {
      controller.abort();
      clearInterval(interval);
    };
  }, [session, projectId, refreshTick, onUnauthorized]);

  return {
    overview,
    deliveries,
    endpoints,
    setEndpoints,
    loading,
    refreshing,
    error,
    setError,
    receiverMode,
    setReceiverMode,
    lastUpdated,
    refresh,
  };
}
