// Sign-in of the screens.
import { QueryClientProvider, useQuery } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { acceptProposal, getModels } from "@/api/client";
import AppSidebar from "@/components/AppSidebar";
import SessionGate from "@/components/SessionGate";
import { leaveTo } from "@/lib/browser";
import { ADMIN_LABEL, SIGN_IN_LABEL, SIGN_OUT_LABEL } from "@/lib/labels";
import { createQueryClient } from "@/lib/queryClient";

vi.mock("@/lib/browser", () => ({ leaveTo: vi.fn() }));

type Reply = { status: number; body: unknown };
type Call = { method: string; url: string; headers: Headers };

const EVA = { name: "Eva Demo", teams: ["team-docs", "team-ops"], is_admin: false };
const UNAUTHORIZED: Reply = { status: 401, body: { error: "unauthorized", message: "sign in first" } };

let calls: Call[];
let replies: Record<string, Reply | Reply[]>;

beforeEach(() => {
  calls = [];
  replies = { "GET /api/overview": { status: 200, body: { lanes: [] } } };
  vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url: String(url), headers: new Headers(init?.headers) });
    const planned = replies[`${method} ${String(url)}`] ?? { status: 200, body: [] };
    const reply = Array.isArray(planned) ? (planned.length > 1 ? planned.shift()! : planned[0]) : planned;
    return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "Content-Type": "application/json" } });
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(leaveTo).mockReset();
});

function Models() {
  const models = useQuery({ queryKey: ["models"], queryFn: getModels });
  return <p>{models.isSuccess ? "the screens of Ariadne" : "loading"}</p>;
}

function show() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <SessionGate>
          <AppSidebar />
          <Models />
        </SessionGate>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("SessionGate", () => {
  it("asks a person without a session to sign in and shows nothing else", async () => {
    replies["GET /api/session"] = UNAUTHORIZED;
    show();
    expect(await screen.findByRole("link", { name: SIGN_IN_LABEL })).toHaveAttribute("href", "/auth/login");
    expect(screen.queryByText("the screens of Ariadne")).not.toBeInTheDocument();
  });

  it("shows the screens without sign-in when sign-in is off", async () => {
    replies["GET /api/session"] = { status: 200, body: { sign_in: false } };
    show();
    expect(await screen.findByText("the screens of Ariadne")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: SIGN_OUT_LABEL })).not.toBeInTheDocument();
  });

  it("shows who is signed in and their teams", async () => {
    replies["GET /api/session"] = { status: 200, body: EVA };
    show();
    expect(await screen.findByText("Eva Demo")).toBeInTheDocument();
    expect(screen.getByText(/team-docs/)).toHaveTextContent("team-ops");
    expect(screen.queryByText(ADMIN_LABEL)).not.toBeInTheDocument();
  });

  it("marks an administrator", async () => {
    replies["GET /api/session"] = { status: 200, body: { ...EVA, is_admin: true } };
    show();
    expect(await screen.findByText(ADMIN_LABEL)).toBeInTheDocument();
  });

  it("signs out at the backend and then at the identity provider", async () => {
    replies["GET /api/session"] = { status: 200, body: EVA };
    replies["POST /auth/logout"] = { status: 200, body: { logout_url: "http://keycloak.localhost:8080/logout?x=1" } };
    show();
    await userEvent.click(await screen.findByRole("button", { name: SIGN_OUT_LABEL }));
    await waitFor(() => expect(leaveTo).toHaveBeenCalledWith("http://keycloak.localhost:8080/logout?x=1"));
    const logout = calls.find((c) => c.url === "/auth/logout");
    expect(logout?.method).toBe("POST");
    expect(logout?.headers.get("X-Ariadne")).toBe("1");
  });

  it("returns to the start when the identity provider has no sign-out address", async () => {
    replies["GET /api/session"] = { status: 200, body: EVA };
    replies["POST /auth/logout"] = { status: 200, body: { logout_url: null } };
    show();
    await userEvent.click(await screen.findByRole("button", { name: SIGN_OUT_LABEL }));
    await waitFor(() => expect(leaveTo).toHaveBeenCalledWith("/"));
  });

  it("asks to sign in again when the session ends", async () => {
    replies["GET /api/session"] = [{ status: 200, body: EVA }, UNAUTHORIZED];
    replies["GET /api/models"] = UNAUTHORIZED;
    show();
    expect(await screen.findByRole("link", { name: SIGN_IN_LABEL })).toBeInTheDocument();
  });
});

describe("requests that change something", () => {
  it("carry the header that a cross-site form cannot send", async () => {
    await acceptProposal("ARI-P7", 3);
    expect(calls[0].method).toBe("POST");
    expect(calls[0].headers.get("X-Ariadne")).toBe("1");
  });
});
