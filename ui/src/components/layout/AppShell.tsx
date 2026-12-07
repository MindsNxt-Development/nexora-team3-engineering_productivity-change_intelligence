import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";

function IconPlug() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M9 2v4H7a2 2 0 0 0-2 2v2a5 5 0 0 0 4 4.9V21h2v-6.1A5 5 0 0 0 15 10V8a2 2 0 0 0-2-2h-2V2H9zm2 6h2v2a3 3 0 1 1-6 0V8h2v2h2V8z"
      />
    </svg>
  );
}

function IconRepo() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M4 3h12a2 2 0 0 1 2 2v15l-4-2-4 2-4-2-4 2V5a2 2 0 0 1 2-2zm2 4v2h8V7H6zm0 4v2h8v-2H6zm0 4v2h5v-2H6z"
      />
    </svg>
  );
}

function IconChart() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M4 19h16v2H4v-2zm2-2V9h2v8H6zm5 0V5h2v12h-2zm5 0v-5h2v5h-2z"
      />
    </svg>
  );
}

function IconMetrics() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M3 5h18v2H3V5zm2 4h4v10H5V9zm6 0h4v10h-4V9zm6 0h4v10h-4V9z"
      />
    </svg>
  );
}

function IconChange() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M4 5h16v2H4V5zm2 4h12v2H6V9zm-2 4h16v2H4v-2zm2 4h8v2H6v-2z"
      />
    </svg>
  );
}

function IconMenu() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M4 6h16v2H4V6zm0 5h16v2H4v-2zm0 5h16v2H4v-2z" />
    </svg>
  );
}

function IconClose() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M18.3 5.7 12 12l6.3 6.3-1.4 1.4L10.6 13.4 4.3 19.7 2.9 18.3 9.2 12 2.9 5.7 4.3 4.3l6.3 6.3 6.3-6.3z"
      />
    </svg>
  );
}

function IconLogo() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M12 2 3 7v10l9 5 9-5V7l-9-5zm0 2.2 6.5 3.6v1.7L12 13.1 5.5 9.5V7.8L12 4.2zM5.5 11.4l5.5 3.1v5.3l-5.5-3.1v-5.3zm7.5 8.4v-5.3l5.5-3.1v5.3L13 19.8z"
      />
    </svg>
  );
}

const NAV_ITEMS = [
  { to: "/", label: "Connection", end: true, icon: <IconPlug /> },
  { to: "/repositories", label: "Code Repositories", end: false, icon: <IconRepo /> },
  { to: "/analytics", label: "PR Analytics", end: false, icon: <IconChart /> },
  {
    to: "/engineering-metrics",
    label: "Engineering Intelligence",
    end: false,
    icon: <IconMetrics />,
  },
  {
    to: "/change-intelligence",
    label: "Change Intelligence",
    end: false,
    icon: <IconChange />,
  },
] as const;

export function AppShell() {
  const location = useLocation();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  useEffect(() => {
    setMobileNavOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!mobileNavOpen) {
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileNavOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileNavOpen]);

  return (
    <div className={`app-shell ${mobileNavOpen ? "nav-open" : ""}`}>
      <div
        className="sidebar-backdrop"
        aria-hidden={!mobileNavOpen}
        onClick={() => setMobileNavOpen(false)}
      />

      <aside className="sidebar" aria-label="Application">
        <div className="sidebar-brand">
          <span className="sidebar-logo" aria-hidden="true">
            <IconLogo />
          </span>
          <div className="brand-block">
            <div className="brand">Nexora</div>
            <p className="brand-subtitle">Engineering Productivity &amp; Change Intelligence</p>
          </div>
          <button
            type="button"
            className="sidebar-close"
            aria-label="Close navigation"
            onClick={() => setMobileNavOpen(false)}
          >
            <IconClose />
          </button>
        </div>

        <nav className="sidebar-nav" aria-label="Primary">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
            >
              {item.icon}
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="app-main">
        <header className="mobile-topbar">
          <button
            type="button"
            className="sidebar-toggle"
            aria-label="Open navigation"
            aria-expanded={mobileNavOpen}
            onClick={() => setMobileNavOpen(true)}
          >
            <IconMenu />
          </button>
          <div className="mobile-brand">Nexora</div>
        </header>
        <main className="page">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
