import type { OrgRole } from "@/lib/types";

export const ORG_ROLES: { value: OrgRole; short: string; label: string }[] = [
  { value: "GUEST", short: "Guest", label: "Guest — sees only the projects they are added to" },
  {
    value: "VIEWER",
    short: "Viewer",
    label: "Viewer — can read projects, scripts and results",
  },
  {
    value: "TESTER",
    short: "Tester",
    label: "Tester — can also start runs, but not change what runs",
  },
  {
    value: "PERFORMANCE_ENGINEER",
    short: "Engineer",
    label: "Engineer — can also author tests, scripts and thresholds",
  },
  {
    value: "ORG_ADMIN",
    short: "Administrator",
    label: "Administrator — can also change settings, people and credentials",
  },
];

export const orgRole = (role: OrgRole): string =>
  ORG_ROLES.find((item) => item.value === role)?.short ?? role;
