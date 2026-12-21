import type {
  PocAnalysisState,
  PocPullRequest,
  ReadinessStatusName,
} from "@/types/changeIntelligence";

export const ALL = "all";
export const PAGE_SIZE = 8;

export interface HierarchySelection {
  organization: string;
  team: string;
  project: string;
  employee: string;
}

export const ALL_SELECTION: HierarchySelection = {
  organization: ALL,
  team: ALL,
  project: ALL,
  employee: ALL,
};

export interface HierarchyOption {
  id: string;
  name: string;
}

export interface ReadinessCounts {
  total: number;
  ready: number;
  conditionally_ready: number;
  not_ready: number;
  insufficient_evidence: number;
  not_analysed: number;
}

export type AnalysisDisplayState = PocAnalysisState | "merged";

export const ANALYSIS_STATE_LABELS: Record<AnalysisDisplayState, string> = {
  analysed: "Analysed",
  not_analysed: "Not Analysed",
  stale: "Analysis Stale",
  failed: "Analysis Failed",
  merged: "Not Applicable",
};

/** Rows without an explicit state predate metadata-first loading and were always analysed. */
export function analysisStateOf(item: PocPullRequest): AnalysisDisplayState {
  if (item.analysis_state) {
    return item.analysis_state;
  }
  return item.state === "merged" && !item.readiness_status ? "merged" : "analysed";
}

const READINESS_KEYS: ReadinessStatusName[] = [
  "ready",
  "conditionally_ready",
  "not_ready",
  "insufficient_evidence",
];

export function hierarchyOptions(items: PocPullRequest[], selection: HierarchySelection) {
  const organization = selection.organization;
  const afterOrg =
    organization === ALL
      ? items
      : items.filter((item) => item.organization_id === organization);
  const afterTeam =
    selection.team === ALL
      ? afterOrg
      : afterOrg.filter((item) => item.team_id === selection.team);
  const afterProject =
    selection.project === ALL
      ? afterTeam
      : afterTeam.filter((item) => item.project_id === selection.project);
  return {
    organizations: distinct(items, "organization_id", "organization_name"),
    teams: distinct(afterOrg, "team_id", "team_name"),
    projects: distinct(afterTeam, "project_id", "project_name"),
    employees: distinct(afterProject, "employee_id", "employee_name"),
  };
}

export function sanitizeSelection(
  items: PocPullRequest[],
  selection: HierarchySelection,
): HierarchySelection {
  const organizations = distinct(items, "organization_id", "organization_name");
  const organization = keep(selection.organization, organizations);
  const teams = distinct(
    organization === ALL ? items : items.filter((item) => item.organization_id === organization),
    "team_id",
    "team_name",
  );
  const team = keep(selection.team, teams);
  const projects = distinct(
    items.filter(
      (item) =>
        (organization === ALL || item.organization_id === organization) &&
        (team === ALL || item.team_id === team),
    ),
    "project_id",
    "project_name",
  );
  const project = keep(selection.project, projects);
  const employees = distinct(
    items.filter(
      (item) =>
        (organization === ALL || item.organization_id === organization) &&
        (team === ALL || item.team_id === team) &&
        (project === ALL || item.project_id === project),
    ),
    "employee_id",
    "employee_name",
  );
  return {
    organization,
    team,
    project,
    employee: keep(selection.employee, employees),
  };
}

export function filterByHierarchy(
  items: PocPullRequest[],
  selection: HierarchySelection,
): PocPullRequest[] {
  return items.filter((item) => {
    if (selection.organization !== ALL && item.organization_id !== selection.organization) {
      return false;
    }
    if (selection.team !== ALL && item.team_id !== selection.team) {
      return false;
    }
    if (selection.project !== ALL && item.project_id !== selection.project) {
      return false;
    }
    if (selection.employee !== ALL && item.employee_id !== selection.employee) {
      return false;
    }
    return true;
  });
}

export function matchesSearch(item: PocPullRequest, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return true;
  }
  const haystack = [
    item.title,
    String(item.pull_request_number),
    item.author,
    item.task_id,
    item.task_title,
    item.task.title,
  ]
    .filter((value): value is string => Boolean(value))
    .join(" ")
    .toLowerCase();
  return haystack.includes(needle);
}

export function filterPullRequests(
  items: PocPullRequest[],
  selection: HierarchySelection,
  query: string,
): PocPullRequest[] {
  return filterByHierarchy(items, selection).filter((item) => matchesSearch(item, query));
}

export function summarizeReadiness(items: PocPullRequest[]): ReadinessCounts {
  const counts: ReadinessCounts = {
    total: items.length,
    ready: 0,
    conditionally_ready: 0,
    not_ready: 0,
    insufficient_evidence: 0,
    not_analysed: 0,
  };
  for (const item of items) {
    if (analysisStateOf(item) === "not_analysed") {
      counts.not_analysed += 1;
    } else if (item.readiness_status && READINESS_KEYS.includes(item.readiness_status)) {
      counts[item.readiness_status] += 1;
    }
  }
  return counts;
}

export function readinessPercent(count: number, total: number): number {
  if (total <= 0) {
    return 0;
  }
  return Math.round((count / total) * 100);
}

export const LIST_PATH = "/change-intelligence";

export interface ReportLocationState {
  fromList?: string;
}

function searchParamsFrom(search?: string): URLSearchParams {
  if (!search) {
    return new URLSearchParams();
  }
  return new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
}

export function listPath(options?: {
  mode?: string | null;
  repository?: string | null;
  search?: string;
}): string {
  const source = searchParamsFrom(options?.search);
  const params = new URLSearchParams();
  const mode = options?.mode || source.get("mode");
  if (mode === "mock" || mode === "hybrid") {
    params.set("mode", mode);
  }
  const repository = options?.repository || source.get("repository");
  if (repository) {
    params.set("repository", repository);
  }
  for (const key of ["org", "team", "project", "employee", "q", "page"] as const) {
    const value = source.get(key);
    if (value) {
      params.set(key, value);
    }
  }
  const query = params.toString();
  return query ? `${LIST_PATH}?${query}` : LIST_PATH;
}

export function reportPath(
  pullRequestNumber: number,
  options?: { mode?: string | null; repository?: string | null; search?: string },
): string {
  const base = `${LIST_PATH}/pull-requests/${pullRequestNumber}`;
  const source = searchParamsFrom(options?.search);
  const params = new URLSearchParams();
  const mode = options?.mode || source.get("mode");
  if (mode === "mock" || mode === "hybrid") {
    params.set("mode", mode);
  }
  const repository = options?.repository || source.get("repository");
  if (repository) {
    params.set("repository", repository);
  }
  const query = params.toString();
  return query ? `${base}?${query}` : base;
}

export function findPullRequest(
  items: PocPullRequest[],
  pullRequestNumber: string | undefined,
): PocPullRequest | null {
  if (!pullRequestNumber || !/^\d+$/.test(pullRequestNumber)) {
    return null;
  }
  return items.find((item) => item.pull_request_number === Number(pullRequestNumber)) ?? null;
}

export interface ListState {
  selection: HierarchySelection;
  query: string;
  page: number;
}

const LIST_PARAMS = {
  organization: "org",
  team: "team",
  project: "project",
  employee: "employee",
} as const;

export function listStateFromParams(params: URLSearchParams): ListState {
  const selection = { ...ALL_SELECTION };
  for (const key of Object.keys(LIST_PARAMS) as Array<keyof HierarchySelection>) {
    selection[key] = params.get(LIST_PARAMS[key]) || ALL;
  }
  const page = Number.parseInt(params.get("page") ?? "", 10);
  return {
    selection,
    query: params.get("q") ?? "",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

export function listStateToParams(state: ListState): URLSearchParams {
  const params = new URLSearchParams();
  for (const key of Object.keys(LIST_PARAMS) as Array<keyof HierarchySelection>) {
    if (state.selection[key] !== ALL) {
      params.set(LIST_PARAMS[key], state.selection[key]);
    }
  }
  if (state.query) {
    params.set("q", state.query);
  }
  if (state.page > 1) {
    params.set("page", String(state.page));
  }
  return params;
}

export function pageCount(total: number): number {
  return Math.max(1, Math.ceil(total / PAGE_SIZE));
}

export function pageItems(items: PocPullRequest[], page: number): PocPullRequest[] {
  const safePage = Math.min(Math.max(page, 1), pageCount(items.length));
  const start = (safePage - 1) * PAGE_SIZE;
  return items.slice(start, start + PAGE_SIZE);
}

function distinct(
  items: PocPullRequest[],
  idKey: "organization_id" | "team_id" | "project_id" | "employee_id",
  nameKey: "organization_name" | "team_name" | "project_name" | "employee_name",
): HierarchyOption[] {
  const options = new Map<string, string>();
  for (const item of items) {
    const id = item[idKey];
    const name = item[nameKey];
    if (id && name) {
      options.set(id, name);
    }
  }
  return Array.from(options, ([id, name]) => ({ id, name })).sort((left, right) =>
    left.name.localeCompare(right.name),
  );
}

function keep(value: string, options: HierarchyOption[]): string {
  if (value === ALL) {
    return ALL;
  }
  return options.some((option) => option.id === value) ? value : ALL;
}
