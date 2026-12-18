import { useRef, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth";

export default function Layout() {
  const { logout, user, isAdmin } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);

  return (
    <div className="app-shell">
      <header
        className="topbar"
        onKeyDown={(event) => {
          if (event.key === "Escape" && menuOpen) {
            setMenuOpen(false);
            toggle.current?.focus();
          }
        }}
      >
        <div className="brand">
          <span className="brand-mark">RM</span>
          <div>
            <div className="brand-title">RCON Server Manager</div>
            <div className="brand-sub">Query · RCON · Stats</div>
          </div>
        </div>
        <button
          ref={toggle}
          type="button"
          className="btn ghost nav-toggle"
          aria-expanded={menuOpen}
          aria-controls="main-nav"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          Menu
        </button>
        <nav
          id="main-nav"
          aria-label="Main"
          className={menuOpen ? "nav open" : "nav"}
          onClick={(event) => {
            if (event.target instanceof Element && event.target.closest("a, button")) setMenuOpen(false);
          }}
        >
          <NavLink to="/" end>
            Dashboard
          </NavLink>
          <NavLink to="/players">Players</NavLink>
          {isAdmin && <NavLink to="/servers">Servers</NavLink>}
          {isAdmin && <NavLink to="/schedules">Schedules</NavLink>}
          {isAdmin && <NavLink to="/users">Users</NavLink>}
          <NavLink to="/settings">Settings</NavLink>
          <NavLink to="/account">
            {user?.display_name || user?.email || "Account"}
          </NavLink>
          <button className="btn ghost" onClick={() => logout()}>
            Logout
          </button>
        </nav>
      </header>
      <main className="main">
        <Outlet />
      </main>
    </div>
  );
}
