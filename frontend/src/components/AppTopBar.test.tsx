// The top bar: where the reader is.
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import AppTopBar from "@/components/AppTopBar";

function show(path: string) {
  render(<MemoryRouter initialEntries={[path]}><AppTopBar /></MemoryRouter>);
  return screen.getByRole("navigation", { name: "Breadcrumb" });
}

describe("AppTopBar", () => {
  it("names the screen of a list as the current page", () => {
    const trail = show("/changes");
    expect(within(trail).getByText("Changes")).toHaveAttribute("aria-current", "page");
  });

  it("leads from a detail back to its list", () => {
    const trail = show("/proposals/ARI-P43");
    expect(within(trail).getByRole("link", { name: "Proposals" })).toHaveAttribute("href", "/proposals");
    expect(within(trail).getByText("ARI-P43")).toHaveAttribute("aria-current", "page");
  });

  it("names the help page as the current page", () => {
    const trail = show("/help");
    expect(within(trail).getByText("Help")).toHaveAttribute("aria-current", "page");
  });

  it("names the overview on the first page", () => {
    const trail = show("/");
    expect(within(trail).getByText("Overview")).toHaveAttribute("aria-current", "page");
  });
});
