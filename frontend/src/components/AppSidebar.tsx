// The side bar: the screens of the core and the theme.
import { useMutation, useQuery } from "@tanstack/react-query";
import { CircleHelp, Cpu, FileText, GitCommitHorizontal, LayoutDashboard, ListChecks, LogOut, Moon, Sun, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink } from "react-router";
import { getOverview, signOut } from "@/api/client";
import logoDark from "@/assets/ariadne-logo-dark.png";
import logoLight from "@/assets/ariadne-logo-light.png";
import { useSession } from "@/components/SessionGate";
import { leaveTo } from "@/lib/browser";
import { ADMIN_LABEL, SIGN_OUT_LABEL } from "@/lib/labels";
import { applyTheme, initialTheme, saveTheme, type Theme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { NEEDS_YOU, refetchInterval } from "@/pages/Overview";

const GROUPS = [
  { label: "Work", screens: [
    { to: "/", label: "Overview", icon: LayoutDashboard },
    { to: "/changes", label: "Changes", icon: GitCommitHorizontal },
    { to: "/proposals", label: "Proposals", icon: FileText },
  ] },
  { label: "System", screens: [
    { to: "/jobs", label: "Jobs", icon: ListChecks },
    { to: "/models", label: "Models", icon: Cpu },
  ] },
  { label: "Guide", screens: [
    { to: "/help", label: "Help", icon: CircleHelp },
  ] },
] as const;

const ALL = { team: "", repository: "" };

export default function AppSidebar() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const overview = useQuery({
    queryKey: ["overview", ALL],
    queryFn: () => getOverview(ALL),
    refetchInterval: (query) => refetchInterval(query.state.data),
  });
  const needsYou = overview.data?.lanes.filter((l) => NEEDS_YOU.includes(l.name)).reduce((n, l) => n + l.cards.length, 0) ?? 0;

  useEffect(() => applyTheme(theme), [theme]);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    saveTheme(next);
    setTheme(next);
  }

  return (
    <aside className="sticky top-0 z-30 flex flex-wrap items-center gap-x-4 gap-y-2 border-b bg-sidebar px-4 py-3 text-sidebar-foreground
                      lg:h-screen lg:w-60 lg:shrink-0 lg:flex-col lg:flex-nowrap lg:items-stretch lg:gap-4 lg:border-r lg:border-b-0 lg:px-3 lg:py-4">
      <Link to="/" className="flex items-center gap-3 lg:px-2">
        <img src={theme === "dark" ? logoDark : logoLight} alt="Ariadne" className="size-8 rounded-lg ring-1 ring-sidebar-border" />
        <span aria-hidden className="text-base font-semibold tracking-tight">Ariadne</span>
      </Link>
      <nav className="order-last flex w-full flex-wrap gap-x-4 gap-y-1 text-sm lg:order-none lg:flex-col lg:gap-4">
        {GROUPS.map((group) => (
          <div key={group.label} className="flex flex-col gap-1">
            <span aria-hidden className="hidden px-3 text-[11px] font-semibold tracking-wider text-muted-foreground uppercase lg:block">
              {group.label}
            </span>
            <ul aria-label={group.label} className="flex flex-wrap gap-1 lg:flex-col">
              {group.screens.map(({ to, label, icon: Icon }) => (
                <li key={to}>
                  <NavLink to={to} end={to === "/"}
                           className={({ isActive }) => cn("relative flex items-center gap-2.5 rounded-lg px-3 py-1.5",
                             isActive
                               ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground lg:before:absolute lg:before:inset-y-1.5 lg:before:-left-3 lg:before:w-[3px] lg:before:rounded-r lg:before:bg-gold"
                               : "text-sidebar-foreground/80 hover:bg-accent hover:text-sidebar-foreground")}>
                    <Icon aria-hidden className="size-4 opacity-80" />
                    {label}
                    {to === "/" && needsYou > 0 && (
                      <span className="ml-auto rounded-full bg-primary px-1.5 text-[11px] font-semibold text-primary-foreground tabular-nums">
                        {needsYou}
                      </span>
                    )}
                  </NavLink>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
      <div className="ml-auto flex items-center gap-2 lg:mt-auto lg:ml-0 lg:flex-col lg:items-stretch">
        <SignedInPanel />
        <button type="button" onClick={toggle}
                aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
                className="flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm text-sidebar-foreground/80 hover:bg-accent hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none">
          {theme === "dark" ? <Sun aria-hidden className="size-4" /> : <Moon aria-hidden className="size-4" />}
          {theme === "dark" ? "Light theme" : "Dark theme"}
        </button>
      </div>
    </aside>
  );
}

function SignedInPanel() {
  const session = useSession();
  const leave = useMutation({ mutationFn: signOut, onSuccess: (reply) => leaveTo(reply.logout_url ?? "/") });
  if (!session) return null;
  return (
    <div className="flex items-center gap-2 lg:flex-col lg:items-stretch lg:gap-1.5 lg:border-t lg:border-sidebar-border lg:pt-3">
      <div className="hidden min-w-0 flex-col px-3 lg:flex">
        <span className="flex items-center gap-2 truncate text-sm font-medium">
          <UserRound aria-hidden className="size-4 shrink-0 opacity-80" />
          {session.name}
        </span>
        {session.teams.length > 0 && (
          <span className="truncate pl-6 text-xs text-muted-foreground">{session.teams.join(", ")}</span>
        )}
        {session.is_admin && (
          <span className="mt-1 ml-6 w-fit rounded-full bg-gold/20 px-1.5 text-[11px] font-semibold">{ADMIN_LABEL}</span>
        )}
      </div>
      <button type="button" onClick={() => leave.mutate()} disabled={leave.isPending}
              className="flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm text-sidebar-foreground/80 hover:bg-accent hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:opacity-50">
        <LogOut aria-hidden className="size-4" />
        {SIGN_OUT_LABEL}
      </button>
    </div>
  );
}
