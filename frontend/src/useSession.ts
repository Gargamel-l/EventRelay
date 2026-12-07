import { useCallback, useEffect, useState } from "react";
import { api, ApiError, errorText, getToken, removeToken } from "./api";
import type { Session } from "./types";

export function useSession() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState("");

  const connect = useCallback((value: Session) => {
    setSession(value);
    setMessage("");
  }, []);

  const disconnect = useCallback(() => {
    removeToken();
    setSession(null);
    setMessage("");
  }, []);

  const expireSession = useCallback(() => {
    removeToken();
    setSession(null);
    setMessage(
      "Your session expired. Enter the server admin token to reconnect.",
    );
  }, []);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    const { signal } = controller;

    async function restore(): Promise<void> {
      try {
        const value = await api<Session>("/api/v1/session", { signal }, token);
        if (!signal.aborted) setSession(value);
      } catch (error) {
        if (signal.aborted) return;

        setMessage(errorText(error));
        if (error instanceof ApiError && error.status === 401) removeToken();
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }

    void restore();
    return () => controller.abort();
  }, []);

  return { session, loading, message, connect, disconnect, expireSession };
}
