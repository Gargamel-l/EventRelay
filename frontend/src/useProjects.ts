import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, errorText } from "./api";
import type { Project } from "./types";

const PROJECT_KEY = "eventrelay.project";

export function useProjects(onUnauthorized: () => void) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setProjectId] = useState(
    () => sessionStorage.getItem(PROJECT_KEY) || "",
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const requestRef = useRef<AbortController | null>(null);
  const reload = useCallback(() => setRefreshTick((value) => value + 1), []);

  const applyProjects = useCallback(
    (values: Project[], preferredProjectId?: string) => {
      setProjects(values);
      setProjectId((current) => {
        const selected = preferredProjectId ?? current;
        return values.some((project) => project.id === selected)
          ? selected
          : values[0]?.id || "";
      });
      setError("");
    },
    [],
  );

  const updateProjects = useCallback(
    (values: Project[], preferredProjectId?: string) => {
      requestRef.current?.abort();
      applyProjects(values, preferredProjectId);
      setLoading(false);
    },
    [applyProjects],
  );

  const addProject = useCallback((project: Project) => {
    requestRef.current?.abort();
    setProjects((current) =>
      current.some((existing) => existing.id === project.id)
        ? current.map((existing) =>
            existing.id === project.id ? project : existing,
          )
        : [...current, project],
    );
    setProjectId(project.id);
    setLoading(false);
    setError("");
  }, []);

  useEffect(() => {
    sessionStorage.setItem(PROJECT_KEY, selectedProjectId);
  }, [selectedProjectId]);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    requestRef.current = controller;
    setLoading(true);

    async function load(): Promise<void> {
      try {
        const values = await api<Project[]>("/api/v1/projects", { signal });
        if (!signal.aborted) applyProjects(values);
      } catch (error) {
        if (signal.aborted) return;

        if (error instanceof ApiError && error.status === 401) onUnauthorized();
        else setError(errorText(error));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }

    void load();
    return () => controller.abort();
  }, [refreshTick, onUnauthorized, applyProjects]);

  const projectId = projects.some((project) => project.id === selectedProjectId)
    ? selectedProjectId
    : "";

  return {
    projects,
    projectId,
    setProjectId,
    loading,
    error,
    reload,
    updateProjects,
    addProject,
  };
}
