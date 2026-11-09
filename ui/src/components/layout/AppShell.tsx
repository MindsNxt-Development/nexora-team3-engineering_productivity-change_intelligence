import { NavLink, Outlet } from "react-router-dom";

export function AppShell() {
  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">Nexora</div>
        <nav className="nav" aria-label="Primary">
          <NavLink to="/" end>
            Connection
          </NavLink>
          <NavLink to="/repositories">Repositories</NavLink>
          <NavLink to="/analytics">Analytics</NavLink>
        </nav>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  );
}
