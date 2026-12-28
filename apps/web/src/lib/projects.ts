import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import type { Page, Project } from "@/lib/types";

/** Every project there is to choose from, and what to call one by its id. */
export function useProjects() {
  const projects = useQuery({
    queryKey: ["projects", "all"],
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
