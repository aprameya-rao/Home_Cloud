"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api, ApiError, errorMessage, type UserOut } from "@/lib/api";
import { IconCloud, IconDisk, IconFolder, IconHome, IconNodes, IconTrash } from "./Icons";
import { UploadsProvider } from "./Uploads";
import { UserContext } from "./UserContext";
import styles from "./AppShell.module.css";

const NAV = [
  { href: "/", label: "Overview", icon: IconHome },
  { href: "/files", label: "Files", icon: IconFolder },
  { href: "/hdd", label: "HDD", icon: IconDisk },
  { href: "/nodes", label: "Nodes", icon: IconNodes },
  { href: "/trash", label: "Trash", icon: IconTrash },
] as const;

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

type AuthState = { status: "loading" } | { status: "ok"; user: UserOut } | { status: "error"; error: unknown };

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [auth, setAuth] = useState<AuthState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .me()
      .then((user) => {
        if (!cancelled) setAuth({ status: "ok", user });
      })
      .catch((error: unknown) => {
        if (!cancelled) setAuth({ status: "error", error });
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const logout = async () => {
    setLoggingOut(true);
    try {
      await api.logout();
    } catch {
      /* the cookie may already be gone; go to login regardless */
    }
    // Full navigation on purpose: drops all client state of the old session.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  };

  if (auth.status !== "ok") {
    const unauth = auth.status === "error" && auth.error instanceof ApiError && auth.error.status === 401;
    return (
      <div className={styles.center}>
        {auth.status === "loading" || unauth ? (
          <div className="state" role="status">
            <div className="spinner" aria-hidden="true" />
            <span>{unauth ? "Redirecting to sign in…" : "Loading HomeCloud…"}</span>
          </div>
        ) : (
          <div className="state" role="alert">
            <h1>Cannot reach HomeCloud</h1>
            <p>{errorMessage(auth.error)}</p>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                setAuth({ status: "loading" });
                setAttempt((a) => a + 1);
              }}
            >
              Try again
            </button>
          </div>
        )}
      </div>
    );
  }

  const user = auth.user;

  return (
    <UserContext.Provider value={user}>
      <UploadsProvider>
        <a className={styles.skip} href="#main">
          Skip to content
        </a>
        <div className={styles.shell}>
          <header className={styles.topbar}>
            <Link href="/" className={styles.brand}>
              <IconCloud width={22} height={22} />
              <span>HomeCloud</span>
            </Link>
            <button type="button" className="btn btn-sm" onClick={logout} disabled={loggingOut}>
              {loggingOut ? "Signing out…" : "Sign out"}
            </button>
          </header>

          <aside className={styles.sidebar}>
            <Link href="/" className={`${styles.brand} ${styles.sidebarBrand}`}>
              <IconCloud width={22} height={22} />
              <span>HomeCloud</span>
            </Link>
            <nav id="primary-nav" aria-label="Primary">
              <ul className={styles.nav}>
                {NAV.map(({ href, label, icon: Icon }) => {
                  const active = isActive(pathname, href);
                  return (
                    <li key={href}>
                      <Link href={href} className={active ? styles.active : undefined} aria-current={active ? "page" : undefined}>
                        <Icon />
                        <span>{label}</span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </nav>
            <div className={styles.user}>
              <div className={styles.userName}>
                <span className="truncate" title={user.username}>
                  {user.username}
                </span>
                {user.is_admin && <span className="badge badge-info badge-plain">admin</span>}
              </div>
              <button type="button" className="btn btn-sm" onClick={logout} disabled={loggingOut}>
                {loggingOut ? "Signing out…" : "Sign out"}
              </button>
            </div>
          </aside>

          <main id="main" className={styles.main} tabIndex={-1}>
            {children}
          </main>

          {/* Phones: a fixed tab bar instead of the sidebar. */}
          <nav className={styles.tabbar} aria-label="Primary (mobile)">
            {NAV.map(({ href, label, icon: Icon }) => {
              const active = isActive(pathname, href);
              return (
                <Link key={href} href={href} className={active ? styles.tabActive : undefined} aria-current={active ? "page" : undefined}>
                  <Icon width={22} height={22} />
                  <span>{label}</span>
                </Link>
              );
            })}
          </nav>
        </div>
      </UploadsProvider>
    </UserContext.Provider>
  );
}
