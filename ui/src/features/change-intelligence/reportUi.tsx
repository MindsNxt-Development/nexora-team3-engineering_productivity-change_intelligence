import type { ReactNode } from "react";

import {
  ANALYSIS_STATE_LABELS,
  type AnalysisDisplayState,
} from "@/features/change-intelligence/changeIntelligenceDashboard";

export type Tone = "good" | "warn" | "bad" | "info" | "neutral";

export function StatusBadge({ kind, value }: { kind: "readiness" | "risk"; value: string | null }) {
  if (!value) {
    return <span className="cid-badge cid-muted">Unavailable</span>;
  }
  return <span className={`cid-badge cid-badge-${kind} cid-${kind}-${value}`}>{labelize(value)}</span>;
}

const ANALYSIS_STATE_TONES: Record<AnalysisDisplayState, Tone> = {
  analysed: "good",
  not_analysed: "neutral",
  stale: "warn",
  failed: "bad",
  merged: "neutral",
};

export function AnalysisStateBadge({ state }: { state: AnalysisDisplayState }) {
  return (
    <span
      className={`cid-chip cid-chip-${ANALYSIS_STATE_TONES[state]}`}
      data-testid="analysis-state"
      data-state={state}
    >
      {ANALYSIS_STATE_LABELS[state]}
    </span>
  );
}

export function Chip({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`cid-chip cid-chip-${tone}`}>{children}</span>;
}

export function Stat({ label, value, tone }: { label: string; value: ReactNode; tone?: Tone }) {
  return (
    <div className={tone ? `cid-stat cid-stat-${tone}` : "cid-stat"}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export function Facts({ rows }: { rows: Array<[string, ReactNode]> }) {
  return (
    <dl className="cid-facts">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{typeof value === "string" || value === null || value === undefined ? text(value) : value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Bullet({ items, empty }: { items: string[]; empty?: string }) {
  if (items.length === 0) {
    return <p className="cid-note">{empty ?? "None recorded."}</p>;
  }
  return (
    <ul className="cid-bullets">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

export function Expand({
  summary,
  count,
  testId,
  children,
}: {
  summary: string;
  count?: number;
  testId?: string;
  children: ReactNode;
}) {
  return (
    <details className="cid-expand" data-testid={testId}>
      <summary>
        {summary}
        {count === undefined ? null : <span className="cid-count">{count}</span>}
      </summary>
      <div className="cid-expand-body">{children}</div>
    </details>
  );
}

export function Callout({ tone, title, children }: { tone: Tone; title: string; children: ReactNode }) {
  return (
    <div className={`cid-callout cid-callout-${tone}`}>
      <strong>{title}</strong>
      {children}
    </div>
  );
}

export function text(value: string | null | undefined): string {
  if (value === null || value === undefined || value.trim() === "") {
    return "Not supplied";
  }
  return value;
}

export function labelize(value: string | null | undefined): string {
  if (!value) {
    return "Not supplied";
  }
  return value.replaceAll("_", " ");
}

export function sentence(value: string | null | undefined): string {
  const label = labelize(value);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

export function scopeTone(status: string | null): Tone {
  if (
    status === "in_scope" ||
    status === "fully_addressed" ||
    status === "supporting_only"
  ) {
    // supporting_only legacy overall maps to IN SCOPE (already implemented).
    return "good";
  }
  if (
    status === "out_of_scope" ||
    status === "unsupported" ||
    status === "contradicted"
  ) {
    return "bad";
  }
  if (
    status === "insufficient_evidence" ||
    status === "analysis_failed" ||
    status === "ambiguous" ||
    status === "not_evaluated" ||
    status === "partially_in_scope" ||
    status === "partially_addressed"
  ) {
    return "warn";
  }
  return status ? "warn" : "neutral";
}

export function semanticFulfilmentTone(classification: string | null | undefined): Tone {
  switch (classification) {
    case "implements":
    case "modified":
    case "fully_addressed":
      return "good";
    case "contradicts":
    case "contradicted":
    case "unrelated":
    case "unsupported":
    case "not_implemented":
      return "bad";
    case "related_supporting":
    case "supporting_only":
      // Already-implemented is a valid completed state for the PoC report.
      return "good";
    case "partially_implements":
    case "partially_addressed":
    case "ambiguous":
    case "insufficient_evidence":
      return "warn";
    default:
      return "neutral";
  }
}

export function executionTone(label: string): Tone {
  const lower = label.toLowerCase();
  if (lower.includes("fail")) {
    return "bad";
  }
  if (lower.includes("pass")) {
    return "good";
  }
  return "warn";
}

export function priorityTone(priority: string | null): Tone {
  const lower = (priority ?? "").toLowerCase();
  if (lower === "critical" || lower === "p0") {
    return "bad";
  }
  if (lower === "high" || lower === "p1") {
    return "warn";
  }
  return "neutral";
}
