import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./layout";
import { DashboardPage } from "./pages/dashboard";
import { ProjectDetailPage, ProjectsPage } from "./pages/projects";
import { PrdPage } from "./pages/prd";
import { TaskGraphPage } from "./pages/task-graph";
import { WorkerDetailPage, WorkforcePage } from "./pages/workforce";
import { MatchingPage } from "./pages/matching";
import { SchedulingPage } from "./pages/scheduling";
import { SchedulesPage } from "./pages/schedules";
import { ApprovalsPage } from "./pages/approvals";
import { MonitoringPage } from "./pages/monitoring";
import { AgentActivityPage } from "./pages/activity";
import { EvaluationPage } from "./pages/evaluation";
import { SettingsPage } from "./pages/settings";

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<DashboardPage />} />
        <Route path="projects" element={<ProjectsPage />} />
        <Route path="projects/:projectId" element={<ProjectDetailPage />} />
        <Route path="prd" element={<PrdPage />} />
        <Route path="task-graph" element={<TaskGraphPage />} />
        <Route path="workforce" element={<WorkforcePage />} />
        <Route path="workforce/:workerId" element={<WorkerDetailPage />} />
        <Route path="matching" element={<MatchingPage />} />
        <Route path="scheduling" element={<SchedulingPage />} />
        <Route path="schedules" element={<SchedulesPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="monitoring" element={<MonitoringPage />} />
        <Route path="agents" element={<AgentActivityPage />} />
        <Route path="evaluation" element={<EvaluationPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return <AppRoutes />;
}
