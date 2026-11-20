import { useState, type ReactNode } from "react";

import {
  formatWeekLabel,
  type DoraBand,
  type RepositoryTableRow,
  type WeeklyPoint,
} from "@/features/engineering-metrics/metricsDashboardUtils";

type Accent = "lavender" | "blue" | "mint" | "peach" | "violet";

/* ------------------------------------------------------------------ */
/* DORA KPI card                                                       */
/* ------------------------------------------------------------------ */

export function DoraKpiCard({
  title,
  subtitle,
  subtitleTestId,
  value,
  available,
  band,
  complete,
  accent,
  icon,
  testId,
  valueTestId,
  bandTestId,
  completeTestId,
  incompleteTestId,
  onSelect,
}: {
  title: string;
  /** Short visible qualifier shown under the title (e.g. proxy-metric explanation). */
  subtitle?: string;
  subtitleTestId?: string;
  value: string;
  available: boolean;
  band: DoraBand | null;
  complete: boolean;
  accent: Accent;
  icon: ReactNode;
  testId: string;
  valueTestId: string;
  bandTestId: string;
  completeTestId: string;
  incompleteTestId: string;
  onSelect: () => void;
}) {
  return (
    <article
      className={`insight-kpi metrics-kpi eo-kpi insight-kpi-${accent} metrics-kpi-clickable ${
        available ? "" : "insight-kpi-unavailable"
      }`}
      data-testid={testId}
      data-complete={available ? (complete ? "true" : "false") : undefined}
      onClick={onSelect}
    >
      <div className="eo-kpi-head">
        <span className="insight-kpi-icon" aria-hidden="true">
          {icon}
        </span>
        <h3>{title}</h3>
      </div>
      {subtitle ? (
        <p className="eo-kpi-subtitle" data-testid={subtitleTestId}>
          {subtitle}
        </p>
      ) : null}
      <div className="eo-kpi-valuerow">
        <p className="insight-kpi-value" data-testid={valueTestId}>
          {available ? value : "Unavailable"}
        </p>
        {available && band ? (
          <span className={`eo-band eo-band-${band.toLowerCase()}`} data-testid={bandTestId}>
            {band}
          </span>
        ) : null}
      </div>
      {available ? (
        complete ? (
          <p className="eo-kpi-complete" data-testid={completeTestId}>
            Complete data
          </p>
        ) : (
          <p className="partial-data-indicator eo-kpi-partial" data-testid={incompleteTestId}>
            Partial
          </p>
        )
      ) : null}
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* Weekly trend chart                                                  */
/* ------------------------------------------------------------------ */

export interface WeeklySeries {
  id: string;
  label: string;
  kind: "bar" | "line";
  points: WeeklyPoint[];
  format: (value: number) => string;
}

const CHART_W = 760;
const CHART_H = 230;
const PAD_L = 52;
const PAD_R = 14;
const PAD_T = 14;
const PAD_B = 30;
const MAX_X_LABELS = 8;
const GRID_LINES = 4;

function WeeklyChart({ series }: { series: WeeklySeries }) {
  const { points } = series;
  const innerW = CHART_W - PAD_L - PAD_R;
  const innerH = CHART_H - PAD_T - PAD_B;
  const maxValue = Math.max(...points.map((point) => point.value), 0);
  const top = maxValue > 0 ? maxValue * 1.1 : 1;
  const slot = innerW / points.length;
  const xAt = (index: number) => PAD_L + slot * index + slot / 2;
  const yAt = (value: number) => PAD_T + innerH - (value / top) * innerH;
  const labelEvery = Math.max(1, Math.ceil(points.length / MAX_X_LABELS));

  return (
    <svg
      className="eo-chart"
      viewBox={`0 0 ${CHART_W} ${CHART_H}`}
      role="img"
      aria-label={`${series.label} by week`}
      data-testid="weekly-trend-chart"
    >
      {Array.from({ length: GRID_LINES + 1 }, (_, i) => {
        const value = (top / GRID_LINES) * i;
        const y = yAt(value);
        return (
          <g key={i}>
            <line className="eo-chart-grid" x1={PAD_L} x2={CHART_W - PAD_R} y1={y} y2={y} />
            <text className="eo-chart-axis" x={PAD_L - 8} y={y + 3} textAnchor="end">
              {series.format(value)}
            </text>
          </g>
        );
      })}
      {series.kind === "bar"
        ? points.map((point, index) => {
            const barW = Math.min(36, slot * 0.6);
            const y = yAt(point.value);
            return (
              <rect
                key={point.weekStart}
                className="eo-chart-bar"
                x={xAt(index) - barW / 2}
                y={y}
                width={barW}
                height={Math.max(0, PAD_T + innerH - y)}
                rx={3}
              >
                <title>{`${formatWeekLabel(point.weekStart)}: ${series.format(point.value)}`}</title>
              </rect>
            );
          })
        : (
          <>
            <polyline
              className="eo-chart-line"
              fill="none"
              points={points.map((point, i) => `${xAt(i)},${yAt(point.value)}`).join(" ")}
            />
            {points.map((point, index) => (
              <circle
                key={point.weekStart}
                className="eo-chart-dot"
                cx={xAt(index)}
                cy={yAt(point.value)}
                r={3.5}
              >
                <title>{`${formatWeekLabel(point.weekStart)}: ${series.format(point.value)}`}</title>
              </circle>
            ))}
          </>
        )}
      {points.map((point, index) =>
        index % labelEvery === 0 ? (
          <text
            key={point.weekStart}
            className="eo-chart-axis"
            x={xAt(index)}
            y={CHART_H - 8}
            textAnchor="middle"
          >
            {formatWeekLabel(point.weekStart)}
          </text>
        ) : null,
      )}
    </svg>
  );
}

export function WeeklyTrendCard({ series }: { series: WeeklySeries[] }) {
  const [activeId, setActiveId] = useState(series[0]?.id ?? "");
  const active = series.find((item) => item.id === activeId) ?? series[0];
  const hasChart = !!active && active.points.length >= 2;

  return (
    <section className="eo-card eo-trend" data-testid="weekly-trend-card">
      <div className="eo-card-head">
        <div>
          <h2>Weekly trend</h2>
          <p className="muted">Weekly values derived from the loaded samples (UTC weeks).</p>
        </div>
        <div className="eo-toggle-group" role="group" aria-label="Trend series">
          {series.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`eo-toggle ${item.id === active?.id ? "active" : ""}`}
              aria-pressed={item.id === active?.id}
              data-testid={`trend-toggle-${item.id}`}
              onClick={() => setActiveId(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>
      {hasChart && active ? (
        <WeeklyChart series={active} />
      ) : (
        <p className="eo-empty" data-testid="weekly-trend-empty">
          Not enough weekly data to chart {active?.label.toLowerCase() ?? "this series"} yet.
        </p>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Code health cards                                                   */
/* ------------------------------------------------------------------ */

export function CodeChurnCard({
  valueText,
  available,
  complete,
  weekly,
  onOpen,
}: {
  valueText: string;
  available: boolean;
  complete: boolean;
  weekly: WeeklyPoint[];
  onOpen: () => void;
}) {
  const max = Math.max(...weekly.map((point) => point.value), 1);
  return (
    <article
      className={`eo-card eo-health-card metrics-kpi-clickable ${available ? "" : "insight-kpi-unavailable"}`}
      data-testid="code-churn-card"
      onClick={onOpen}
    >
      <div className="eo-card-head">
        <h3>Code Churn</h3>
        {available && !complete ? (
          <span className="partial-data-indicator" data-testid="code-churn-incomplete">
            Partial
          </span>
        ) : null}
      </div>
      <p className="eo-health-value">
        <span data-testid="code-churn-value">{valueText}</span>
        {valueText !== "Unavailable" ? <span className="eo-health-unit">lines changed</span> : null}
      </p>
      {weekly.length >= 2 ? (
        <div className="eo-mini-bars" data-testid="code-churn-weekly" aria-label="Weekly churn">
          {weekly.map((point) => (
            <div
              key={point.weekStart}
              className="eo-mini-bar"
              title={`${formatWeekLabel(point.weekStart)}: ${point.value} lines`}
            >
              <span style={{ height: `${Math.max(4, (point.value / max) * 100)}%` }} />
              <em>{formatWeekLabel(point.weekStart)}</em>
            </div>
          ))}
        </div>
      ) : null}
      <button
        type="button"
        className="metrics-card-link"
        data-testid="code-churn-view-details"
        onClick={(event) => {
          event.stopPropagation();
          onOpen();
        }}
      >
        View details →
      </button>
    </article>
  );
}

const DONUT_R = 42;
const DONUT_C = 2 * Math.PI * DONUT_R;

export function FileRevisitCard({
  valueText,
  percent,
  available,
  noFiles = false,
  complete,
  touched,
  revisited,
  windowDays,
  onOpen,
}: {
  valueText: string;
  percent: number | null;
  available: boolean;
  /** Available but zero files touched: no denominator, so not a genuine 0%. */
  noFiles?: boolean;
  complete: boolean;
  touched: number;
  revisited: number;
  windowDays: number;
  onOpen: () => void;
}) {
  const pct = percent === null ? 0 : Math.min(100, Math.max(0, percent));
  const measurable = available && !noFiles;
  return (
    <article
      className={`eo-card eo-health-card metrics-kpi-clickable ${measurable ? "" : "insight-kpi-unavailable"}`}
      data-testid="file-revisit-card"
      onClick={onOpen}
    >
      <div className="eo-card-head">
        <h3>File Revisit</h3>
        {available && !complete ? (
          <span className="partial-data-indicator" data-testid="file-revisit-incomplete">
            Partial
          </span>
        ) : null}
      </div>
      <div className="eo-donut-row">
        <div className="eo-donut" data-testid="file-revisit-donut">
          <svg viewBox="0 0 100 100" aria-hidden="true">
            <circle className="eo-donut-track" cx="50" cy="50" r={DONUT_R} />
            {measurable ? (
              <circle
                className="eo-donut-arc"
                cx="50"
                cy="50"
                r={DONUT_R}
                strokeDasharray={`${(pct / 100) * DONUT_C} ${DONUT_C}`}
                transform="rotate(-90 50 50)"
              />
            ) : null}
          </svg>
          <span className="eo-donut-value" data-testid="file-revisit-value">
            {valueText}
          </span>
        </div>
        <div className="eo-donut-copy">
          {noFiles ? (
            <p className="eo-donut-counts" data-testid="file-revisit-no-files">
              No files were touched by merged PRs in this period.
            </p>
          ) : null}
          {measurable ? (
            <p className="eo-donut-counts">
              <strong>{revisited}</strong> of <strong>{touched}</strong> touched files were
              modified again
            </p>
          ) : null}
          <p className="muted">
            Share of files changed in merged PRs that were changed again within {windowDays} days.
            Not a bug rate.
          </p>
        </div>
      </div>
      <button
        type="button"
        className="metrics-card-link"
        data-testid="file-revisit-view-details"
        onClick={(event) => {
          event.stopPropagation();
          onOpen();
        }}
      >
        View details →
      </button>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* By repository table                                                 */
/* ------------------------------------------------------------------ */

export function RepositoryMetricsTable({
  rows,
  onSelect,
  onExport,
}: {
  rows: RepositoryTableRow[];
  onSelect: (row: RepositoryTableRow) => void;
  onExport: () => void;
}) {
  return (
    <section className="eo-card eo-repo-table" data-testid="repository-metrics-section">
      <div className="eo-card-head">
        <h2>By repository</h2>
        <button
          type="button"
          className="button secondary eo-small-button"
          data-testid="export-repository-csv"
          disabled={rows.length === 0}
          onClick={onExport}
        >
          Export CSV
        </button>
      </div>
      {rows.length === 0 ? (
        <p className="eo-empty" data-testid="repository-metrics-empty">
          No repositories in the current scope.
        </p>
      ) : (
        <div className="table-wrap">
          <table className="analytics-table" data-testid="repository-metrics-table">
            <thead>
              <tr>
                <th>Repository</th>
                <th>Deploys</th>
                <th>Lead Time</th>
                <th>Failure Rate</th>
                <th>Churn</th>
                <th>Revisit</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.fullName} data-testid="repository-metrics-row">
                  <td>
                    <button
                      type="button"
                      className="eo-link-button mono"
                      data-testid="repository-metrics-link"
                      onClick={() => onSelect(row)}
                    >
                      {row.fullName}
                    </button>
                  </td>
                  <td>{row.deploys}</td>
                  <td>{row.leadTime}</td>
                  <td>{row.failureRate}</td>
                  <td>{row.churn}</td>
                  <td>{row.revisit}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
