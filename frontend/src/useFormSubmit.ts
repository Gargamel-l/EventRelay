import { useEffect, useRef, useState } from "react";
import { post } from "./api";

export function useFormSubmit<T>(
  path: string,
  onSuccess: (value: T) => void,
  fallbackMessage: string,
) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestRef = useRef<AbortController | null>(null);

  useEffect(() => () => requestRef.current?.abort(), []);

  async function submit(body: unknown): Promise<void> {
    if (requestRef.current) return;

    const controller = new AbortController();
    const { signal } = controller;
    requestRef.current = controller;
    setBusy(true);
    setError("");
    try {
      const result = await post<T>(path, body, signal);
      if (!signal.aborted) onSuccess(result);
    } catch (error) {
      if (!signal.aborted) {
        setError(error instanceof Error ? error.message : fallbackMessage);
      }
    } finally {
      if (!signal.aborted) {
        requestRef.current = null;
        setBusy(false);
      }
    }
  }

  return { busy, error, setError, submit };
}
