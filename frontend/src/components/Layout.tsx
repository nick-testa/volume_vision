import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useStream } from "../context/StreamContext";
import { StatusBar } from "./StatusBar";

export const PAGES = [
  { path: "/camera", label: "Camera", hint: "Raw streams and camera settings" },
  { path: "/calibration", label: "Calibration", hint: "ROI and tare" },
  { path: "/volume", label: "Volume", hint: "Live volume and measurements" },
];

export function Layout() {
  const { connection, status, clientFps } = useStream();
  const [open, setOpen] = useState(false);
  const location = useLocation();
  const current = PAGES.find((p) => location.pathname.startsWith(p.path));

  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    document.title = current ? `${current.label} · Volume Vision` : "Volume Vision";
  }, [current]);

  return (
    <div className="app">
      <header className="app-header">
        <button
          className="hamburger ghost"
          aria-label="Open menu"
          aria-expanded={open}
          aria-controls="nav-drawer"
          onClick={() => setOpen(true)}
        >
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
            <path d="M3 6h18M3 12h18M3 18h18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
          </svg>
        </button>
        <h1>{current?.label ?? "Volume Vision"}</h1>
        <a className="link header-link" href="/api/docs" target="_blank" rel="noreferrer">API docs</a>
      </header>

      <div className={`drawer-backdrop ${open ? "open" : ""}`} onClick={() => setOpen(false)} />
      <nav id="nav-drawer" className={`drawer ${open ? "open" : ""}`} aria-hidden={!open}>
        <div className="drawer-head">
          <strong>Volume Vision</strong>
          <button className="ghost" aria-label="Close menu" onClick={() => setOpen(false)} tabIndex={open ? 0 : -1}>×</button>
        </div>
        {PAGES.map((p) => (
          <NavLink key={p.path} to={p.path} className="drawer-link" tabIndex={open ? 0 : -1}>
            <span>{p.label}</span>
            <small className="muted">{p.hint}</small>
          </NavLink>
        ))}
      </nav>

      <StatusBar connection={connection} status={status} clientFps={clientFps} />
      <Outlet />
    </div>
  );
}
