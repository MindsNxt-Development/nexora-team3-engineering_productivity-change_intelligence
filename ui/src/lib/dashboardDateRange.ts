/**
 * Shared dashboard reporting-period defaults for Analytics and Engineering.
 *
 * UI date inputs use an inclusive calendar range. The backend half-open window
 * is [from, to) with date-only values parsed as start-of-day UTC, so API calls
 * must send the day after the inclusive end date.
 */

export const DASHBOARD_DEFAULT_FROM = "2026-07-01";
export const DASHBOARD_DEFAULT_TO = "2026-11-30";

export function defaultDashboardDateRange(): { from: string; to: string } {
  return { from: DASHBOARD_DEFAULT_FROM, to: DASHBOARD_DEFAULT_TO };
}

/** Convert an inclusive YYYY-MM-DD end date to the exclusive UTC API boundary. */
export function toExclusiveApiEndDate(inclusiveTo: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(inclusiveTo.trim());
  if (!match) {
    return inclusiveTo;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const next = new Date(Date.UTC(year, month - 1, day + 1));
  return next.toISOString().slice(0, 10);
}
