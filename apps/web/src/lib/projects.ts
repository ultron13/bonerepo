import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import type { Page, Permission, Project } from "@/lib/types";

/** Every project there is to choose from, and what to call one by its id. */
export function useProjects(enabled = true) {
  const projects = useQuery({
    queryKey: ["projects", "all"],
    enabled,
    queryFn: async () => {
      const found: Project[] = [];
      let cursor = "";
      do {
        const page = await api.get<Page<Project>>(`/api/v1/projects?limit=200${cursor}`);
        found.push(...page.items);
        cursor = page.nextCursor ? `&cursor=${encodeURIComponent(page.nextCursor)}` : "";
      } while (cursor);
      return found.sort((one, other) => one.name.localeCompare(other.name));
    },
  });
  return {
    error: projects.error,
    loading: projects.isPending,
    /** In at least one of them. */
    may: (permission: Permission) =>
      projects.data?.some((project) => project.permissions.includes(permission)) ?? false,
    // A deleted one is still named, and nothing new is made for it.
    options: (projects.data ?? [])
      .filter((project) => project.status === "ACTIVE")
      .map((project) => ({
        value: project.id,
        label: `${project.name} (${project.projectKey})`,
      })),
    nameOf: (id: string) =>
      projects.data?.find((project) => project.id === id)?.name ?? "another project",
  };
}

/** One project, and whether this person may do something in it. No until it is known. */
export function useProject(id: string | undefined) {
  const project = useQuery({
    queryKey: ["project", id],
    queryFn: () => api.get<Project>(`/api/v1/projects/${id}`),
    enabled: id !== undefined,
  });
  return {
    ...project,
    may: (permission: Permission) => project.data?.permissions.includes(permission) ?? false,
  };
}
