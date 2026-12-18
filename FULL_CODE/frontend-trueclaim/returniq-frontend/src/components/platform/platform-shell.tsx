"use client";

import { useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import type { NavigationItem } from "@/types/platform";
import { apiClient, type HealthStatus } from "@/services/api-client";
import { getDemoSession, getDemoSessionSnapshot, subscribeDemoSession } from "@/services/demo-auth";
import SignOutButton from "@/components/auth/sign-out-button";

const navigation: NavigationItem[] = [
  { key: "overview", href: "/overview", label: "Overview", abbreviation: "OV" },
  { key: "global-intelligence", href: "/global-intelligence", label: "Global Intelligence", abbreviation: "GL" },
  { key: "investigation-studio", href: "/investigation-studio", label: "Investigation Studio", abbreviation: "IS" },
  { key: "grievance-intelligence", href: "/grievance-intelligence", label: "Grievance Intelligence", abbreviation: "GI" },
  { key: "analytics-reports", href: "/analytics-reports", label: "Analytics & Reports", abbreviation: "AR" },
  { key: "product-intelligence", href: "/product-intelligence", label: "Product Intelligence", abbreviation: "PI" },
  { key: "customer-insights", href: "/customer-insights", label: "Customer Insights", abbreviation: "CI" },
  { key: "ai-copilot", href: "/ai-copilot", label: "AI Copilot", abbreviation: "AI" },
  { key: "audit-trail", href: "/audit-trail", label: "Audit Trail", abbreviation: "AT" },
  { key: "settings", href: "/settings", label: "Settings", abbreviation: "SE" },
];

export default function PlatformShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const authenticated = useSyncExternalStore<boolean | null>(
    subscribeDemoSession,
    getDemoSessionSnapshot,
    () => null,
  );
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);

  const results = useMemo(
    () => navigation.filter((item) => item.label.toLowerCase().includes(search.trim().toLowerCase())),
    [search],
  );

  useEffect(() => {
    if (authenticated === false) router.replace("/login");
  }, [authenticated, router]);

  useEffect(() => {
    if (authenticated !== true) return;
    let active = true;
    const loadHealth = () => {
      apiClient
        .getHealth()
        .then((res) => {
          if (active) {
            setHealth(res);
            setBackendError(null);
          }
        })
        .catch((err) => {
          if (active) {
            setHealth(null);
            setBackendError(err instanceof Error ? err.message : "Backend unreachable");
          }
        });
    };
    loadHealth();
    const onSettingsChange = () => loadHealth();
    window.addEventListener("returniq-settings-change", onSettingsChange);
    return () => {
      active = false;
      window.removeEventListener("returniq-settings-change", onSettingsChange);
    };
  }, [authenticated]);

  if (authenticated !== true) {
    return <div className="platform-auth-loading" role="status">Checking local session…</div>;
  }

  const session = getDemoSession();
  const isConnected = Boolean(health && health.status === "ok");
  const modelReady = health?.model_status === "trained";

  return (
    <div className="platform-layout">
      {sidebarOpen && <button className="sidebar-backdrop" aria-label="Close navigation" onClick={() => setSidebarOpen(false)} />}
      <aside className={`platform-sidebar${sidebarOpen ? " is-open" : ""}`}>
        <Link className="platform-brand" href="/" aria-label="ReturnIQ home" onClick={() => setSidebarOpen(false)}>
          <span className="brand-mark">R</span><span>Return<span className="brand-accent">IQ</span></span>
        </Link>
        <div className="sidebar-section-label">WORKSPACE</div>
        <nav className="platform-navigation" aria-label="Platform navigation">
          {navigation.map((item) => {
            const active = pathname === item.href || (pathname === "/dashboard" && item.href === "/overview");
            return (
              <Link
                className={`platform-nav-link${active ? " active" : ""}`}
                href={item.href}
                key={item.key}
                aria-current={active ? "page" : undefined}
                onClick={() => setSidebarOpen(false)}
              >
                <span className="nav-abbreviation">{item.abbreviation}</span>
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
        <div className="sidebar-bottom">
          <div className="connection-indicator">
            <span className={`status-dot${isConnected ? "" : " offline"}`} />
            {isConnected ? "ReturnIQ AI connected" : "Backend offline"}
          </div>
          <p>{isConnected ? `Model: ${health?.model_status} (${health?.runtime_mode})` : "Start FastAPI on :8000"}</p>
        </div>
      </aside>

      <div className="platform-main">
        <header className="platform-topbar">
          <button className="sidebar-toggle" type="button" onClick={() => setSidebarOpen(true)} aria-label="Open navigation">☰</button>
          <div className="workspace-search">
            <span aria-hidden="true">⌕</span>
            <input
              aria-label="Search workspaces"
              placeholder="Search workspaces"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {search && (
              <div className="search-results">
                <p>WORKSPACES</p>
                {results.length ? results.map((item) => (
                  <Link key={item.key} href={item.href} onClick={() => setSearch("")}>
                    <span className="nav-abbreviation">{item.abbreviation}</span>{item.label}<span aria-hidden="true">↗</span>
                  </Link>
                )) : <span className="search-empty">No matching workspace</span>}
              </div>
            )}
          </div>
          <span className="topbar-data-status">
            <span className={`status-dot${isConnected ? "" : " offline"}`} />
            {isConnected ? (modelReady ? "Live AI · Trained" : `Live API · ${health?.runtime_mode}`) : "Backend disconnected"}
          </span>
          <div className="topbar-actions">
            <div className="topbar-popover-wrap">
              <button
                className={`icon-button${notificationsOpen ? " selected" : ""}`}
                aria-label="Open notification center"
                aria-expanded={notificationsOpen}
                type="button"
                onClick={() => { setNotificationsOpen(!notificationsOpen); setProfileOpen(false); }}
              >
                <svg aria-hidden="true" viewBox="0 0 20 20" width="15" height="15" fill="none">
                  <path d="M5.2 8.2a4.8 4.8 0 0 1 9.6 0c0 5 1.7 5.2 1.7 6.3H3.5c0-1.1 1.7-1.3 1.7-6.3ZM8 17h4" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.5" />
                </svg>
              </button>
              {notificationsOpen && (
                <div className="topbar-popover notification-popover">
                  <div className="popover-heading">
                    <strong>System Status</strong>
                    <span>{isConnected ? "Connected" : "Offline"}</span>
                  </div>
                  <div className="popover-empty">
                    <span>{isConnected ? "✓" : "!"}</span>
                    <p>
                      {isConnected
                        ? `FastAPI backend online (${health?.service}, persistence=${health?.persistence_backend}, model=${health?.model_status}).`
                        : `Could not reach backend API (${backendError || "connection refused"}).`}
                    </p>
                  </div>
                  <small>Human review is preserved on high-risk escalations.</small>
                </div>
              )}
            </div>
            <div className="topbar-popover-wrap">
              <button
                className="profile-button"
                type="button"
                aria-expanded={profileOpen}
                onClick={() => { setProfileOpen(!profileOpen); setNotificationsOpen(false); }}
              >
                <span className="profile-avatar">R</span>
                <span className="profile-label">{session?.email || "ReturnIQ user"}</span>
                <span aria-hidden="true">⌄</span>
              </button>
              {profileOpen && (
                <div className="topbar-popover profile-popover">
                  <strong>{session?.email || "Active session"}</strong>
                  <span>Connected to Saffron Retail Group workspace.</span>
                  <Link href="/settings" onClick={() => setProfileOpen(false)}>Account & API settings <span aria-hidden="true">→</span></Link>
                  <SignOutButton className="profile-sign-out" />
                </div>
              )}
            </div>
          </div>
        </header>
        <main className="platform-content">
          <div className="global-data-banner">
            <span className={`status-dot${isConnected ? "" : " offline"}`} />
            {isConnected
              ? `Connected to ${health?.service} · Model: ${health?.model_status} · Runtime: ${health?.runtime_mode} · Cost matrix loaded: ${health?.cost_matrix_loaded ? "Yes" : "No"}`
              : `Backend API is unreachable (${backendError || "start uvicorn app.main:app on port 8000"}).`}
          </div>
          {children}
        </main>
      </div>
    </div>
  );
}
