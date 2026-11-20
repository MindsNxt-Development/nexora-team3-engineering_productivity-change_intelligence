import type { ReactNode } from "react";

export function Spinner({
  size = "md",
  label,
  testId,
}: {
  size?: "sm" | "md";
  label?: string;
  testId?: string;
}) {
  return (
    <span className={`nx-spinner-wrap nx-spinner-${size}`} data-testid={testId} role="status">
      <span className="nx-spinner" aria-hidden="true" />
      {label ? <span className="nx-spinner-label">{label}</span> : null}
      {!label ? <span className="visually-hidden">Loading</span> : null}
    </span>
  );
}

export function Skeleton({
  width,
  height,
  className = "",
  rounded = "sm",
}: {
  width?: string | number;
  height?: string | number;
  className?: string;
  rounded?: "sm" | "md" | "full";
}) {
  const style = {
    width: typeof width === "number" ? `${width}px` : width,
    height: typeof height === "number" ? `${height}px` : height,
  };
  return (
    <span
      className={`nx-skeleton nx-skeleton-${rounded} ${className}`.trim()}
      style={style}
      aria-hidden="true"
    />
  );
}

export function RefreshIndicator({
  active,
  label = "Refreshing",
  testId = "refresh-indicator",
}: {
  active: boolean;
  label?: string;
  testId?: string;
}) {
  if (!active) {
    return null;
  }
  return (
    <div className="nx-refresh-indicator" data-testid={testId}>
      <Spinner size="sm" label={label} />
    </div>
  );
}

export function LoadingButtonContent({
  loading,
  loadingLabel,
  children,
}: {
  loading: boolean;
  loadingLabel?: string;
  children: ReactNode;
}) {
  if (!loading) {
    return <>{children}</>;
  }
  return (
    <span className="nx-button-loading">
      <Spinner size="sm" />
      <span>{loadingLabel ?? children}</span>
    </span>
  );
}

export function PageHeaderSkeleton({
  eyebrowWidth = "8rem",
  titleWidth = "14rem",
  leadWidth = "28rem",
}: {
  eyebrowWidth?: string;
  titleWidth?: string;
  leadWidth?: string;
}) {
  return (
    <header className="connection-header insights-header" aria-hidden="true">
      <div className="connection-header-icon nx-skeleton-icon">
        <Skeleton width={28} height={28} rounded="md" />
      </div>
      <div className="nx-skeleton-stack">
        <Skeleton width={eyebrowWidth} height={12} />
        <Skeleton width={titleWidth} height={28} />
        <Skeleton width={leadWidth} height={14} />
      </div>
    </header>
  );
}

export function FilterBarSkeleton({ fields = 4 }: { fields?: number }) {
  return (
    <div className="insights-filters" aria-hidden="true" data-testid="filters-skeleton">
      {Array.from({ length: fields }).map((_, index) => (
        <div className="field" key={`filter-skel-${index}`}>
          <Skeleton width="40%" height={12} />
          <Skeleton width="100%" height={40} rounded="md" />
        </div>
      ))}
      <div className="insights-filter-actions">
        <Skeleton width={96} height={40} rounded="md" />
      </div>
    </div>
  );
}

export function KpiGridSkeleton({
  count = 4,
  testId = "kpi-skeleton-grid",
}: {
  count?: number;
  testId?: string;
}) {
  return (
    <div className="metrics-dora-grid" data-testid={testId} aria-busy="true">
      {Array.from({ length: count }).map((_, index) => (
        <article className="insight-kpi nx-skeleton-card" key={`kpi-skel-${index}`}>
          <div className="insight-kpi-top">
            <Skeleton width={36} height={36} rounded="md" />
            <Skeleton width={10} height={10} rounded="full" />
          </div>
          <Skeleton width="55%" height={14} />
          <Skeleton width="40%" height={28} className="nx-skeleton-value" />
          <Skeleton width="80%" height={12} />
          <Skeleton width="65%" height={12} />
        </article>
      ))}
    </div>
  );
}

export function TableSkeleton({
  columns = 5,
  rows = 6,
  testId = "table-skeleton",
}: {
  columns?: number;
  rows?: number;
  testId?: string;
}) {
  return (
    <div className="table-wrap" data-testid={testId} aria-busy="true">
      <table className="analytics-table">
        <thead>
          <tr>
            {Array.from({ length: columns }).map((_, index) => (
              <th key={`th-skel-${index}`}>
                <Skeleton width="70%" height={12} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: rows }).map((_, row) => (
            <tr key={`tr-skel-${row}`}>
              {Array.from({ length: columns }).map((_, col) => (
                <td key={`td-skel-${row}-${col}`}>
                  <Skeleton width={col === 0 ? "85%" : "60%"} height={12} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PanelSkeleton({
  titleWidth = "10rem",
  children,
  testId,
}: {
  titleWidth?: string;
  children?: ReactNode;
  testId?: string;
}) {
  return (
    <section className="insight-panel" data-testid={testId} aria-busy="true">
      <div className="insight-panel-header">
        <Skeleton width={titleWidth} height={20} />
        <Skeleton width="70%" height={12} />
      </div>
      {children}
    </section>
  );
}

export function ConnectionPageSkeleton() {
  return (
    <section className="connection-page" data-testid="connection-page-skeleton" aria-busy="true">
      <PageHeaderSkeleton titleWidth="16rem" leadWidth="28rem" />
      <div className="connection-overview">
        <div className="connection-overview-card connection-overview-orgs nx-skeleton-card">
          <div className="connection-overview-copy">
            <Skeleton width="58%" height={12} />
            <Skeleton width="72%" height={12} />
          </div>
          <Skeleton width={48} height={36} />
        </div>
        <div className="connection-overview-card connection-overview-active nx-skeleton-card">
          <div className="connection-overview-copy">
            <Skeleton width="52%" height={12} />
            <Skeleton width="66%" height={12} />
          </div>
          <Skeleton width={48} height={36} />
        </div>
        <div className="connection-overview-card connection-overview-health nx-skeleton-card">
          <div className="connection-overview-copy">
            <Skeleton width="48%" height={12} />
            <Skeleton width="70%" height={12} />
          </div>
          <Skeleton width={72} height={36} />
        </div>
      </div>
      <div className="connection-card nx-skeleton-card">
        <Skeleton width="12rem" height={20} />
        <Skeleton width="70%" height={12} />
        <div className="nx-skeleton-stack" style={{ marginTop: "0.75rem" }}>
          <Skeleton width="100%" height={96} rounded="md" />
          <Skeleton width="100%" height={96} rounded="md" />
        </div>
      </div>
    </section>
  );
}

export function InsightsPageSkeleton({
  title = "PR Analytics",
  showKpis = true,
}: {
  title?: string;
  showKpis?: boolean;
}) {
  return (
    <section className="insights-page" data-testid="insights-page-skeleton" aria-busy="true">
      <PageHeaderSkeleton titleWidth={`${Math.min(18, title.length)}rem`} />
      <FilterBarSkeleton fields={3} />
      {showKpis ? <KpiGridSkeleton count={4} /> : null}
      <PanelSkeleton titleWidth="12rem">
        <TableSkeleton columns={4} rows={5} />
      </PanelSkeleton>
    </section>
  );
}

export function MetricsDashboardSkeleton({
  orgMode = false,
  includeHistorySlot = false,
}: {
  orgMode?: boolean;
  includeHistorySlot?: boolean;
}) {
  return (
    <div className="nx-metrics-loading" data-testid="metrics-loading" aria-busy="true">
      {orgMode ? (
        <PanelSkeleton titleWidth="12rem" testId="org-summary-skeleton">
          <div className="metrics-org-summary-grid">
            {Array.from({ length: 6 }).map((_, index) => (
              <div key={`org-sum-skel-${index}`}>
                <Skeleton width="60%" height={12} />
                <Skeleton width="40%" height={22} className="nx-skeleton-value" />
              </div>
            ))}
          </div>
        </PanelSkeleton>
      ) : null}
      <KpiGridSkeleton count={4} />
      <div className="metrics-split-grid">
        {includeHistorySlot ? (
          <PanelSkeleton titleWidth="11rem">
            <TableSkeleton columns={orgMode ? 6 : 5} rows={5} />
          </PanelSkeleton>
        ) : (
          <div className="nx-skeleton-placeholder-panel" aria-hidden="true" />
        )}
        <PanelSkeleton titleWidth="12rem">
          <div className="metrics-activity-grid">
            <article className="insight-kpi nx-skeleton-card">
              <Skeleton width="50%" height={14} />
              <Skeleton width="35%" height={28} className="nx-skeleton-value" />
              <Skeleton width="70%" height={12} />
            </article>
            <article className="insight-kpi nx-skeleton-card">
              <Skeleton width="50%" height={14} />
              <Skeleton width="35%" height={28} className="nx-skeleton-value" />
              <Skeleton width="70%" height={12} />
            </article>
          </div>
        </PanelSkeleton>
      </div>
    </div>
  );
}

export function HistoryLoadingSkeleton({
  columns = 5,
  rows = 5,
}: {
  columns?: number;
  rows?: number;
}) {
  return (
    <div data-testid="history-loading" aria-busy="true">
      <PanelSkeleton titleWidth="11rem">
        <TableSkeleton columns={columns} rows={rows} />
      </PanelSkeleton>
    </div>
  );
}

export function RepositoriesPageSkeleton() {
  return (
    <section className="panel" data-testid="repositories-page-skeleton" aria-busy="true">
      <Skeleton width="10rem" height={28} />
      <Skeleton width="24rem" height={14} className="nx-skeleton-value" />
      <div style={{ marginTop: "1rem" }}>
        <ListSkeleton rows={5} />
      </div>
    </section>
  );
}

export function ListSkeleton({
  rows = 5,
  testId = "list-skeleton",
}: {
  rows?: number;
  testId?: string;
}) {
  return (
    <ul className="nx-list-skeleton" data-testid={testId} aria-busy="true">
      {Array.from({ length: rows }).map((_, index) => (
        <li key={`list-skel-${index}`} className="nx-list-skeleton-item">
          <Skeleton width="70%" height={14} />
          <Skeleton width="45%" height={12} />
        </li>
      ))}
    </ul>
  );
}
