"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import OpenAlertsBadge from "@/components/alerts/OpenAlertsBadge";

interface MobileNavContextValue {
  isOpen: boolean;
  open: () => void;
  close: () => void;
  toggle: () => void;
}

const MobileNavContext = createContext<MobileNavContextValue>({
  isOpen: false,
  open: () => {},
  close: () => {},
  toggle: () => {},
});

export function useMobileNav() {
  return useContext(MobileNavContext);
}

const NAV_ITEMS = [
  { href: "/", id: "nav-dashboard", icon: "📊", label: "Dashboard" },
  { href: "/map", id: "nav-map", icon: "🗺️", label: "Live Map" },
  { href: "/ports", id: "nav-ports", icon: "⚓", label: "Ports" },
  { href: "/analytics", id: "nav-analytics", icon: "📈", label: "Analytics" },
  { href: "/market", id: "nav-market", icon: "🌍", label: "Market" },
  { href: "/news", id: "nav-news", icon: "📰", label: "News Intel" },
  { href: "/data-quality", id: "nav-data-quality", icon: "🧪", label: "Data Quality" },
  { href: "/alerts", id: "nav-alerts", icon: "🚨", label: "Alerts" },
] as const;

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [isOpen, setIsOpen] = useState(false);

  const open = useCallback(() => setIsOpen(true), []);
  const close = useCallback(() => setIsOpen(false), []);
  const toggle = useCallback(() => setIsOpen((v) => !v), []);

  // Close drawer on route change
  useEffect(() => {
    setIsOpen(false);
  }, [pathname]);

  // Close drawer on Escape
  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setIsOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen]);

  const isMapRoute = pathname === "/map";

  return (
    <MobileNavContext.Provider value={{ isOpen, open, close, toggle }}>
      <div className="app-container">
        {isOpen && (
          <div
            className="sidebar-backdrop"
            data-testid="mobile-nav-backdrop"
            onClick={close}
            aria-hidden="true"
          />
        )}

        <aside
          className={`sidebar${isOpen ? " mobile-open" : ""}`}
          data-testid="app-sidebar"
        >
          <div className="sidebar-logo">
            <div className="sidebar-logo-brand">
              <div className="sidebar-logo-icon">🛢️</div>
              <h1>
                Oil Tanker
                <span>Monitor</span>
              </h1>
            </div>
            <button
              type="button"
              className="sidebar-close-btn"
              onClick={close}
              aria-label="Close navigation menu"
              data-testid="mobile-nav-close"
            >
              ✕
            </button>
          </div>

          <nav className="sidebar-nav">
            {NAV_ITEMS.map((item) => {
              const isActive =
                item.href === "/"
                  ? pathname === "/"
                  : pathname?.startsWith(item.href);
              return (
                <Link
                  key={item.id}
                  href={item.href}
                  className={`nav-link${isActive ? " active" : ""}`}
                  id={item.id}
                  onClick={close}
                >
                  <span className="nav-icon">{item.icon}</span>
                  <span>{item.label}</span>
                  {item.href === "/alerts" && <OpenAlertsBadge />}
                </Link>
              );
            })}
          </nav>

          <div className="sidebar-footer">
            <div className="sidebar-status">
              <div className="status-dot"></div>
              <span>AIS Stream Active</span>
            </div>
            <Link
              href="/system"
              id="nav-system"
              className={`sidebar-system-link${pathname?.startsWith("/system") ? " active" : ""}`}
              onClick={close}
            >
              🖥️ System health
            </Link>
          </div>
        </aside>

        <main className={`main-content${isMapRoute ? " main-content-map" : ""}`}>
          {!isMapRoute && (
            <header className="mobile-top-bar">
              <button
                type="button"
                className="mobile-menu-btn"
                onClick={toggle}
                aria-label="Open navigation menu"
                aria-expanded={isOpen}
              >
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
                  <line x1="3" y1="6" x2="21" y2="6" />
                  <line x1="3" y1="12" x2="21" y2="12" />
                  <line x1="3" y1="18" x2="21" y2="18" />
                </svg>
              </button>
              <div className="mobile-top-bar-brand">
                <span>🛢️</span>
                <span>Oil Tanker Monitor</span>
              </div>
            </header>
          )}
          {children}
        </main>
      </div>
    </MobileNavContext.Provider>
  );
}
