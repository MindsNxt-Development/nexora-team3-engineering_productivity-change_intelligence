import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/components/layout/AppShell";
import { AnalyticsPage } from "@/features/analytics/AnalyticsPage";
import { ChangeIntelligencePage } from "@/features/change-intelligence/ChangeIntelligencePage";
import { PullRequestReportPage } from "@/features/change-intelligence/PullRequestReportPage";
import { EngineeringMetricsPage } from "@/features/engineering-metrics/EngineeringMetricsPage";
import { GitHubConnectionPage } from "@/features/github-connection/GitHubConnectionPage";
import { RepositoriesPage } from "@/features/repositories/RepositoriesPage";

export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<GitHubConnectionPage />} />
        <Route path="repositories" element={<RepositoriesPage />} />
        <Route path="analytics" element={<AnalyticsPage />} />
        <Route path="engineering-metrics" element={<EngineeringMetricsPage />} />
        <Route path="change-intelligence" element={<ChangeIntelligencePage />} />
        <Route
          path="change-intelligence/pull-requests/:prNumber"
          element={<PullRequestReportPage />}
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
