/**
 * Display-only helpers for the Engineering Overview dashboard.
 *
 * Nothing here calls the API or invents data: bands are derived from values the
 * API already returned, and weekly series are bucketed from real samples
 * (deployment history items, supporting commits, recovery matches, churn PRs).
 */

import type {
  CodeChurnPrSample,
  DeploymentFrequencyMetric,
  FileRevisitRateMetric,
  LeadTimeCommitSample,
  LeadTimeForChangesMetric,
  RecoveryMatchSample,
} from "@/types/engineeringMetrics";
import type { NormalizedDeploymentEvent } from "@/types/deployments";
import type { UnifiedRepositoryMetricResult } from "@/types/unifiedEngineeringMetrics";

/* ------------------------------------------------------------------ */
/* DORA bands (Accelerate-style thresholds, display only)              */
/* ------------------------------------------------------------------ */

export type DoraBand = "Elite" | "High" | "Medium" | "Low";

const DAYS_PER_WEEK = 7;
const DAYS_PER_MONTH = 30;
const HOURS_PER_DAY = 24;
const HOURS_PER_WEEK = 168;

function isNumber(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * Deployment Frequency (deployments per day):
 * Elite >= 1/day, High >= 1/week, Medium >= 1/month, otherwise Low.
 * Prefers `frequency_per_day`; otherwise derives value / period_days.
 */
export function doraBandDeploymentFrequency(
  df: DeploymentFrequencyMetric | null | undefined,
): DoraBand | null {
  if (!df || !df.available || !isNumber(df.value)) {
    return null;
  }
  let perDay: number | null = null;
  if (isNumber(df.frequency_per_day)) {
    perDay = df.frequency_per_day;
  } else if (isNumber(df.period_days) && df.period_days > 0) {
    perDay = df.value / df.period_days;
  }
  if (perDay === null) {
    return null;
  }
  if (perDay >= 1) {
    return "Elite";
  }
  if (perDay >= 1 / DAYS_PER_WEEK) {
    return "High";
  }
  if (perDay >= 1 / DAYS_PER_MONTH) {
    return "Medium";
  }
  return "Low";
}

/** Shared duration bands (hours): Elite < 1h, High < 1 day, Medium < 1 week, else Low. */
function durationBand(hours: number): DoraBand {
  if (hours < 1) {
    return "Elite";
  }
  if (hours < HOURS_PER_DAY) {
    return "High";
  }
  if (hours < HOURS_PER_WEEK) {
    return "Medium";
  }
  return "Low";
}

/** Lead Time for Changes — median hours. */
export function doraBandLeadTime(lt: LeadTimeForChangesMetric | null | undefined): DoraBand | null {
  if (!lt || !lt.available || !isNumber(lt.median)) {
    return null;
  }
  return durationBand(lt.median);
}

/*
 * No DORA bands are derived for the deployment failure rate or deployment recovery
 * time: both are deployment-based proxies (GitHub Actions runs), not incident-based
 * DORA Change Failure Rate / Time to Restore, so the Accelerate thresholds do not apply.
 */

/* ------------------------------------------------------------------ */
/* File Revisit display                                                */
/* ------------------------------------------------------------------ */

export const REVISIT_NO_DATA = "No data";

/**
 * True when the API reports File Revisit as available but no files were touched, so
 * there is no denominator. Such a value is not a genuine 0% revisit rate.
 */
export function revisitHasNoFiles(revisit: FileRevisitRateMetric | null | undefined): boolean {
  return !!revisit?.available && revisit.unique_files_touched === 0;
}

/** "50.0%", "No data" (zero files touched) or "Unavailable" (incomplete / missing). */
export function formatRevisitValue(revisit: FileRevisitRateMetric | null | undefined): string {
  if (revisitHasNoFiles(revisit)) {
    return REVISIT_NO_DATA;
  }
  return revisit?.available && isNumber(revisit.value)
    ? `${revisit.value.toFixed(1)}%`
    : "Unavailable";
}

/* ------------------------------------------------------------------ */
/* Weekly series                                                       */
/* ------------------------------------------------------------------ */

export interface WeeklyPoint {
  /** Monday (UTC) of the ISO week, YYYY-MM-DD. */
  weekStart: string;
  value: number;
}

const DAY_MS = 86_400_000;

/** Monday (UTC) of the ISO week containing `iso`, as YYYY-MM-DD. */
export function isoWeekStart(iso: string | null | undefined): string | null {
  if (!iso) {
    return null;
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return null;
  }
  const dayStart = Date.UTC(parsed.getUTCFullYear(), parsed.getUTCMonth(), parsed.getUTCDate());
  const mondayOffset = (new Date(dayStart).getUTCDay() + 6) % 7;
  return new Date(dayStart - mondayOffset * DAY_MS).toISOString().slice(0, 10);
}

export function median(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function toSortedPoints(buckets: Map<string, number>): WeeklyPoint[] {
  return Array.from(buckets.entries())
    .map(([weekStart, value]) => ({ weekStart, value }))
    .sort((a, b) => a.weekStart.localeCompare(b.weekStart));
}

function groupByWeek<T>(
  entries: T[],
  weekOf: (entry: T) => string | null,
  valueOf: (entry: T) => number | null,
): Map<string, number[]> {
  const groups = new Map<string, number[]>();
  for (const entry of entries) {
    const week = weekOf(entry);
    const value = valueOf(entry);
    if (!week || value === null || !Number.isFinite(value)) {
      continue;
    }
    const list = groups.get(week);
    if (list) {
      list.push(value);
    } else {
      groups.set(week, [value]);
    }
  }
  return groups;
}

function eventWeek(event: NormalizedDeploymentEvent): string | null {
  return isoWeekStart(event.completed_at || event.updated_at);
}

/**
 * Successful production runs per ISO week. Weeks with no runs between the first and
 * last observed week are zero-filled (they are genuinely empty in the loaded sample).
 */
export function weeklyDeploymentSeries(items: NormalizedDeploymentEvent[]): WeeklyPoint[] {
  const counts = new Map<string, number>();
  const seen = new Set<string>();
  for (const event of items) {
    if (event.environment !== "production" || event.status !== "success") {
      continue;
    }
    if (seen.has(event.deployment_id)) {
      continue;
    }
    seen.add(event.deployment_id);
    const week = eventWeek(event);
    if (week) {
      counts.set(week, (counts.get(week) ?? 0) + 1);
    }
  }
  const observed = toSortedPoints(counts);
  if (observed.length < 2) {
    return observed;
  }
  const filled: WeeklyPoint[] = [];
  const last = observed[observed.length - 1].weekStart;
  let cursor = Date.parse(`${observed[0].weekStart}T00:00:00Z`);
  const end = Date.parse(`${last}T00:00:00Z`);
  while (cursor <= end) {
    const key = new Date(cursor).toISOString().slice(0, 10);
    filled.push({ weekStart: key, value: counts.get(key) ?? 0 });
    cursor += DAYS_PER_WEEK * DAY_MS;
  }
  return filled;
}

/** Weekly failed / (failed + success) percentage for production runs. */
export function weeklyFailureRateSeries(items: NormalizedDeploymentEvent[]): WeeklyPoint[] {
  const failed = new Map<string, number>();
  const success = new Map<string, number>();
  const seen = new Set<string>();
  for (const event of items) {
    if (event.environment !== "production") {
      continue;
    }
    if (event.status !== "success" && event.status !== "failure") {
      continue;
    }
    if (seen.has(event.deployment_id)) {
      continue;
    }
    seen.add(event.deployment_id);
    const week = eventWeek(event);
    if (!week) {
      continue;
    }
    const bucket = event.status === "failure" ? failed : success;
    bucket.set(week, (bucket.get(week) ?? 0) + 1);
  }
  const weeks = new Set([...failed.keys(), ...success.keys()]);
  const rates = new Map<string, number>();
  for (const week of weeks) {
    const f = failed.get(week) ?? 0;
    const s = success.get(week) ?? 0;
    if (f + s > 0) {
      rates.set(week, (f / (f + s)) * 100);
    }
  }
  return toSortedPoints(rates);
}

/** Weekly median lead time (hours) from non-excluded supporting commits. */
export function weeklyLeadTimeSeries(commits: LeadTimeCommitSample[]): WeeklyPoint[] {
  const groups = groupByWeek(
    commits.filter((commit) => !commit.excluded && commit.committed_at),
    (commit) => isoWeekStart(commit.committed_at),
    (commit) => commit.lead_time_hours,
  );
  const medians = new Map<string, number>();
  for (const [week, values] of groups) {
    const m = median(values);
    if (m !== null) {
      medians.set(week, m);
    }
  }
  return toSortedPoints(medians);
}

/** Weekly median restore time (hours) from matched recoveries, bucketed by failure week. */
export function weeklyRestoreSeries(matches: RecoveryMatchSample[]): WeeklyPoint[] {
  const groups = groupByWeek(
    matches.filter((match) => match.matched && match.failed_at),
    (match) => isoWeekStart(match.failed_at),
    (match) => match.recovery_hours,
  );
  const medians = new Map<string, number>();
  for (const [week, values] of groups) {
    const m = median(values);
    if (m !== null) {
      medians.set(week, m);
    }
  }
  return toSortedPoints(medians);
}

/** Weekly summed PR churn (additions + deletions), bucketed by `merged_at`. */
export function weeklyChurnSeries(pullRequests: CodeChurnPrSample[]): WeeklyPoint[] {
  const groups = groupByWeek(
    pullRequests.filter((pr) => pr.merged_at && pr.size_available),
    (pr) => isoWeekStart(pr.merged_at),
    (pr) => pr.churn,
  );
  const sums = new Map<string, number>();
  for (const [week, values] of groups) {
    sums.set(
      week,
      values.reduce((total, value) => total + value, 0),
    );
  }
  return toSortedPoints(sums);
}

/** Successful production deployments across all repositories (deduplicated). */
export function productionDeploymentsFromRepositories(
  repositories: UnifiedRepositoryMetricResult[],
): NormalizedDeploymentEvent[] {
  const byId = new Map<string, NormalizedDeploymentEvent>();
  for (const row of repositories) {
    for (const event of row.metrics?.production_deployments ?? []) {
      byId.set(event.deployment_id, event);
    }
  }
  return Array.from(byId.values());
}

const SHORT_MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

/** "Jul 6" style label for a YYYY-MM-DD week start. */
export function formatWeekLabel(weekStart: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(weekStart);
  if (!match) {
    return weekStart;
  }
  return `${SHORT_MONTHS[Number(match[2]) - 1] ?? match[2]} ${Number(match[3])}`;
}

/** "Jul 1, 2026" style label for a YYYY-MM-DD calendar date. */
export function formatCalendarDate(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) {
    return value;
  }
  return `${SHORT_MONTHS[Number(match[2]) - 1] ?? match[2]} ${Number(match[3])}, ${match[1]}`;
}

/* ------------------------------------------------------------------ */
/* Date presets                                                        */
/* ------------------------------------------------------------------ */

export type DatePreset = "30d" | "90d" | "ytd" | "custom";

export const DATE_PRESET_OPTIONS: Array<{ id: DatePreset; label: string }> = [
  { id: "30d", label: "Last 30 days" },
  { id: "90d", label: "Last 90 days" },
  { id: "ytd", label: "Year to date" },
  { id: "custom", label: "Custom" },
];

function parseCalendarDate(value: string): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) {
    return null;
  }
  return Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

/**
 * Inclusive range for a preset, anchored on `anchorTo` (the dashboard's default end date,
 * so presets stay consistent with the project's fixed reporting window rather than the
 * wall clock). Returns null for "custom" (the caller keeps the current dates).
 */
export function presetDateRange(
  preset: DatePreset,
  anchorTo: string,
): { from: string; to: string } | null {
  const anchor = parseCalendarDate(anchorTo);
  if (preset === "custom" || anchor === null) {
    return null;
  }
  if (preset === "ytd") {
    const year = new Date(anchor).getUTCFullYear();
    return { from: `${year}-01-01`, to: anchorTo };
  }
  const days = preset === "30d" ? 30 : 90;
  return {
    from: new Date(anchor - (days - 1) * DAY_MS).toISOString().slice(0, 10),
    to: anchorTo,
  };
}

/* ------------------------------------------------------------------ */
/* Relative time                                                       */
/* ------------------------------------------------------------------ */

/** "just now", "5 min ago", "3 h ago", "2 d ago" … for an ISO timestamp. */
export function formatTimeAgo(iso: string | null | undefined, now: number = Date.now()): string | null {
  if (!iso) {
    return null;
  }
  const then = Date.parse(iso);
  if (Number.isNaN(then)) {
    return null;
  }
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  if (seconds < 45) {
    return "just now";
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return `${minutes} min ago`;
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) {
    return `${hours} h ago`;
  }
  const days = Math.round(hours / 24);
  if (days < 30) {
    return `${days} d ago`;
  }
  const months = Math.round(days / 30);
  if (months < 12) {
    return `${months} mo ago`;
  }
  return `${Math.round(days / 365)} y ago`;
}

/* ------------------------------------------------------------------ */
/* By-repository table + CSV                                           */
/* ------------------------------------------------------------------ */

export interface RepositoryTableRow {
  fullName: string;
  ownerLogin: string;
  name: string;
  deploys: string;
  leadTime: string;
  failureRate: string;
  churn: string;
  revisit: string;
}

const EM_DASH = "—";

export function buildRepositoryRows(
  repositories: UnifiedRepositoryMetricResult[],
  formatHours: (value: number | null | undefined) => string,
): RepositoryTableRow[] {
  return repositories.map((row) => {
    const m = row.metrics;
    const df = m?.deployment_frequency;
    const lt = m?.lead_time_for_changes;
    const fr = m?.production_deployment_failure_rate;
    const churn = m?.code_churn;
    const revisit = m?.file_revisit_rate;
    return {
      fullName: row.full_name,
      ownerLogin: row.owner_login,
      name: row.name,
      deploys: df?.available && isNumber(df.value) ? String(df.value) : EM_DASH,
      leadTime: lt?.available && isNumber(lt.median) ? formatHours(lt.median) : EM_DASH,
      failureRate: fr?.available && isNumber(fr.value) ? `${fr.value.toFixed(1)}%` : EM_DASH,
      churn: churn?.available && isNumber(churn.total_churn) ? String(churn.total_churn) : EM_DASH,
      revisit: revisitHasNoFiles(revisit)
        ? REVISIT_NO_DATA
        : revisit?.available && isNumber(revisit.value)
          ? `${revisit.value.toFixed(1)}%`
          : EM_DASH,
    };
  });
}

function csvCell(value: string): string {
  return /[",\n\r]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

export function repositoryRowsToCsv(rows: RepositoryTableRow[]): string {
  const header = ["Repository", "Deploys", "Lead Time", "Failure Rate", "Churn", "Revisit"];
  const lines = [header.map(csvCell).join(",")];
  for (const row of rows) {
    lines.push(
      [row.fullName, row.deploys, row.leadTime, row.failureRate, row.churn, row.revisit]
        .map(csvCell)
        .join(","),
    );
  }
  return lines.join("\n");
}
