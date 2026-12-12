import { useState } from "react";
import {
  Activity,
  Boxes,
  BriefcaseBusiness,
  ChartNoAxesCombined,
  CheckSquare,
  ChevronRight,
  ClipboardList,
  GitBranch,
  LayoutDashboard,
  Menu,
  Settings,
  UsersRound,
  Workflow,
  X,
} from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "./api";
import { useResource } from "./hooks/useResource";

const navigation = [
  {
    label: "Workspace",
    items: [
      { label: "Dashboard", to: "/", icon: LayoutDashboard },
      { label: "Projects", to: "/projects", icon: BriefcaseBusiness },
      { label: "PRD intake", to: "/prd", icon: ClipboardList },
      { label: "Task graph", to: "/task-graph", icon: GitBranch },
      { label: "Workforce", to: "/workforce", icon: UsersRound },
    ],
  },
  {
    label: "Planning",
    items: [
      { label: "Skill matching", to: "/matching", icon: Boxes },
      { label: "Scheduling", to: "/scheduling", icon: Workflow },
      { label: "Schedule view", to: "/schedules", icon: ChartNoAxesCombined },
      { label: "Approval", to: "/approvals", icon: CheckSquare },
      { label: "Monitoring", to: "/monitoring", icon: Activity },
      { label: "Agent activity", to: "/agents", icon: Activity },
    ],
  },
  {
    label: "Research",
    items: [
      { label: "Evaluation", to: "/evaluation", icon: ChartNoAxesCombined },
      { label: "Settings", to: "/settings", icon: Settings },
    ],
  },
];

export function AppShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const { data: health, error } = useResource(api.health);

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <div className="app-shell">
        {mobileOpen && (
          <button
            type="button"
            className="mobile-backdrop"
            aria-label="Close navigation menu"
            onClick={() => setMobileOpen(false)}
          />
        )}
        <aside className={`sidebar ${mobileOpen ? "sidebar-open" : ""}`}>
          <div className="brand-lockup">
            <div className="brand-mark">W</div>
            <div>
              <p className="text-sm font-semibold tracking-tight">Workforce OS</p>
              <p className="text-[11px] text-slate-400">Research orchestration</p>
            </div>
            <button
              type="button"
              className="ml-auto rounded-lg p-2 text-slate-400 hover:bg-white/10 md:hidden"
              aria-label="Close navigation"
              onClick={() => setMobileOpen(false)}
            >
              <X className="h-5 w-5" />
            </button>
          </div>
          <nav className="sidebar-nav" aria-label="Main navigation">
            {navigation.map((group) => (
              <div key={group.label}>
                <p className="nav-section-label">{group.label}</p>
                {group.items.map(({ label, to, icon: Icon }) => (
                  <NavLink
                    key={to}
                    to={to}
                    end={to === "/"}
                    className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`}
                    onClick={() => setMobileOpen(false)}
                  >
                    <Icon className="h-[17px] w-[17px]" aria-hidden="true" />
                    <span>{label}</span>
                    <ChevronRight className="nav-chevron h-3.5 w-3.5" aria-hidden="true" />
                  </NavLink>
                ))}
              </div>
            ))}
          </nav>
          <div className="sidebar-note">
            <span className="mb-1 block font-medium text-slate-200">Approval first</span>
            Validated schedules remain proposed until a human approves them.
          </div>
        </aside>

        <div className="main-column">
          <header className="topbar">
            <button
              type="button"
              className="icon-button md:hidden"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="hidden items-center gap-2 text-xs text-muted sm:flex">
              <span className={`connection-dot ${health ? "bg-teal" : "bg-rose"}`} />
              API {health?.status ?? (error ? "unreachable" : "connecting")}
              {health && <span className="text-slate-300">·</span>}
              {health?.environment && <span>{health.environment}</span>}
            </div>
            <div className="ml-auto flex items-center gap-3">
              <span className="hidden text-xs text-muted sm:inline">
                Audit actor label · not authenticated
              </span>
              <NavLink to="/settings" className="avatar-link" aria-label="Open settings">
                OP
              </NavLink>
            </div>
          </header>
          <main className="main-content">
            <Outlet />
          </main>
          <footer className="app-footer">
            <span>Workforce orchestration · research dashboard</span>
            <span>API-backed data · no demo fixtures</span>
          </footer>
        </div>
      </div>
    </div>
  );
}
