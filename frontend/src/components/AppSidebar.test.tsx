import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AppSidebar from "@/components/AppSidebar";
import { THEME_KEY } from "@/lib/theme";
import { overview } from "@/test/systemFixtures";

// The side bar: the screens of the core and the theme.

function systemPrefers(theme: "dark" | "light") {
  window.matchMedia = vi.fn((query: string) => ({
    matches: query === "(prefers-color-scheme: dark)" ? theme === "dark" : query === "(prefers-color-scheme: light)" && theme === "light",
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as unknown as typeof window.matchMedia;
}

function renderHeader() {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(overview), { headers: { "Content-Type": "application/json" } })));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AppSidebar />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const screens = (list: HTMLElement) => within(list).getAllByRole("link").map((a) => a.getAttribute("href"));

const root = () => document.documentElement;
const logo = () => screen.getByRole("img", { name: "Ariadne" });

describe("AppSidebar", () => {
  beforeEach(() => {
    localStorage.clear();
    root().classList.remove("dark");
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("links the name of the product to the overview", () => {
    systemPrefers("light");
    renderHeader();
    expect(screen.getByRole("link", { name: /Ariadne/ })).toHaveAttribute("href", "/");
  });

  it("leads to the overview, changes, proposals, jobs, models, and help in this order", () => {
    systemPrefers("light");
    renderHeader();
    expect(screens(screen.getByRole("navigation"))).toEqual(["/", "/changes", "/proposals", "/jobs", "/models", "/help"]);
  });

  it("groups the screens of the work, of the system, and the help apart", () => {
    systemPrefers("light");
    renderHeader();
    const [work, system, help] = within(screen.getByRole("navigation")).getAllByRole("list");
    expect(screens(work)).toEqual(["/", "/changes", "/proposals"]);
    expect(screens(system)).toEqual(["/jobs", "/models"]);
    expect(screens(help)).toEqual(["/help"]);
  });

  it("shows at the overview how many items need a person", async () => {
    systemPrefers("light");
    renderHeader();
    const link = screen.getByRole("link", { name: /^Overview/ });
    await vi.waitFor(() => expect(link).toHaveTextContent("4"));
  });

  it("follows a dark system theme when nothing is stored", () => {
    systemPrefers("dark");
    renderHeader();
    expect(root()).toHaveClass("dark");
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();
    expect(logo().getAttribute("src")).toMatch(/logo-dark/);
  });

  it("follows a light system theme when nothing is stored", () => {
    systemPrefers("light");
    renderHeader();
    expect(root()).not.toHaveClass("dark");
    expect(screen.getByRole("button", { name: "Switch to dark theme" })).toBeInTheDocument();
    expect(logo().getAttribute("src")).toMatch(/logo-light/);
  });

  it("prefers the stored theme over the system theme", () => {
    systemPrefers("dark");
    localStorage.setItem(THEME_KEY, "light");
    renderHeader();
    expect(root()).not.toHaveClass("dark");
    expect(logo().getAttribute("src")).toMatch(/logo-light/);
  });

  it("ignores a stored value that is not a theme", () => {
    systemPrefers("dark");
    localStorage.setItem(THEME_KEY, "blue");
    renderHeader();
    expect(root()).toHaveClass("dark");
  });

  it("switches the theme and remembers the choice", async () => {
    systemPrefers("light");
    renderHeader();

    await userEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(root()).toHaveClass("dark");
    expect(logo().getAttribute("src")).toMatch(/logo-dark/);
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");

    await userEvent.click(screen.getByRole("button", { name: "Switch to light theme" }));
    expect(root()).not.toHaveClass("dark");
    expect(logo().getAttribute("src")).toMatch(/logo-light/);
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
  });

  it("works when the browser storage is not available", async () => {
    systemPrefers("light");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    renderHeader();
    expect(root()).not.toHaveClass("dark");

    await userEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(root()).toHaveClass("dark");
  });
});
