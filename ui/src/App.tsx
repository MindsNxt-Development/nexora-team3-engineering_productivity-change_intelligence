import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/components/layout/AppShell";
import { AnalyticsPage } from "@/features/analytics/AnalyticsPage";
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
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
