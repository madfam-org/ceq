import { StrictMode } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import LoginPage from "@/app/login/page";
import AuthCallbackPage from "@/app/auth/callback/page";

const fixture = vi.hoisted(() => ({
  path: "/",
  params: new URLSearchParams(),
  auth: {
    isLoading: false,
    isAuthenticated: false,
    isApiAuthorized: null as boolean | null,
    login: vi.fn(),
  },
  replace: vi.fn(),
  fetch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => fixture.params,
  usePathname: () => fixture.path,
}));
vi.mock("@/contexts/auth-context", () => ({ useAuth: () => fixture.auth }));

beforeEach(() => {
  fixture.params = new URLSearchParams();
  fixture.path = "/";
  fixture.auth.isLoading = false;
  fixture.auth.isAuthenticated = false;
  fixture.auth.isApiAuthorized = null;
  fixture.auth.login.mockReset();
  fixture.replace.mockReset();
  vi.stubGlobal("fetch", fixture.fetch.mockReset());
  vi.stubGlobal("window", new Proxy(window, {
    get(target, key) {
      return key === "location"
        ? { origin: target.location.origin, replace: fixture.replace }
        : Reflect.get(target, key, target);
    },
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("checks the app session before starting one authorization without a timed splash", () => {
  fixture.params.set("returnTo", "/");
  fixture.auth.isLoading = true;
  const page = render(<StrictMode><LoginPage /></StrictMode>);
  expect(screen.getByRole("status")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
  expect(fixture.auth.login).not.toHaveBeenCalled();
  fixture.auth.isLoading = false;
  page.rerender(<StrictMode><LoginPage /></StrictMode>);
  expect(fixture.auth.login).toHaveBeenCalledTimes(1);
  expect(fixture.auth.login).toHaveBeenCalledWith("/", { replace: true });
});

it("replaces the login entry for an authorized app session", () => {
  fixture.params.set("returnTo", "/templates?category=social");
  fixture.auth.isAuthenticated = true;
  fixture.auth.isApiAuthorized = true;
  render(<StrictMode><LoginPage /></StrictMode>);
  expect(fixture.replace).toHaveBeenCalledTimes(1);
  expect(fixture.replace).toHaveBeenCalledWith("/templates?category=social");
  expect(fixture.auth.login).not.toHaveBeenCalled();
});

it.each(["", "returnTo=%2F&error=denied", "returnTo=%2F%2Foutside.example"])(
  "leaves sign-out, failed and invalid entries interactive (%s)",
  (query) => {
    fixture.params = new URLSearchParams(query);
    render(<LoginPage />);
    expect(fixture.auth.login).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Enter CEQ Studio" }));
    expect(fixture.auth.login).toHaveBeenCalledWith("/");
  },
);

it("does not forward an API-rejected session", () => {
  fixture.params.set("returnTo", "/");
  fixture.auth.isAuthenticated = true;
  fixture.auth.isApiAuthorized = false;
  render(<LoginPage />);
  expect(screen.getByRole("alert")).toBeVisible();
  expect(fixture.replace).not.toHaveBeenCalled();
  expect(fixture.auth.login).not.toHaveBeenCalled();
});

it("offers manual recovery after a stalled authorization without starting a second one", () => {
  vi.useFakeTimers();
  fixture.params.set("returnTo", "/");
  render(<StrictMode><LoginPage /></StrictMode>);
  act(() => vi.advanceTimersByTime(15_000));
  expect(screen.getByRole("button")).toBeVisible();
  expect(fixture.auth.login).toHaveBeenCalledTimes(1);
});

function callback() {
  fixture.params.set("code", "fixture");
  fixture.params.set("state", "/templates?category=social");
  render(<StrictMode><AuthCallbackPage /></StrictMode>);
}

const sessionToken = (aud: string) => `header.${btoa(JSON.stringify({ aud }))}.signature`;
const token = sessionToken("ceq-api");
const response = (accessToken: string) => Response.json({
  access_token: accessToken, user: { id: "fixture" },
});

it("redeems the code once and replaces the callback after confirming the new cookie session", async () => {
  const { AuthProvider } = await vi.importActual<typeof import("@/contexts/auth-context")>(
    "@/contexts/auth-context",
  );
  fixture.path = "/auth/callback";
  fixture.params.set("code", "fixture");
  fixture.params.set("state", "/templates?category=social");
  fixture.fetch.mockResolvedValueOnce(response(token)).mockResolvedValueOnce(response(token));
  render(<StrictMode><AuthProvider><AuthCallbackPage /></AuthProvider></StrictMode>);
  await waitFor(() => expect(fixture.replace).toHaveBeenCalledTimes(1));
  expect(fixture.replace).toHaveBeenCalledWith("/templates?category=social");
  expect(fixture.fetch.mock.calls.map(([url]) => url)).toEqual(["/api/auth/token", "/api/auth/session"]);
});

it("keeps the page pending during logout without restarting authorization", async () => {
  const { AuthProvider, useAuth } = await vi.importActual<typeof import("@/contexts/auth-context")>(
    "@/contexts/auth-context",
  );
  const live = `header.${btoa(JSON.stringify({ aud: "ceq-api", exp: Date.now() / 1000 + 3600 }))}.signature`;
  let finish!: (response: Response) => void;
  fixture.fetch
    .mockResolvedValueOnce(response(live))
    .mockResolvedValueOnce(Response.json({}))
    .mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));

  function Session() {
    const auth = useAuth();
    if (auth.isLoading) return <output>Checking session</output>;
    if (!auth.isAuthenticated) return <p>Signed out</p>;
    return <button onClick={auth.logout}>Sign out</button>;
  }

  render(<StrictMode><AuthProvider><Session /></AuthProvider></StrictMode>);
  fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
  expect(screen.getByRole("status")).toBeVisible();
  expect(fixture.replace).not.toHaveBeenCalled();
  finish(Response.json({ ok: true }));
  await waitFor(() => expect(fixture.replace).toHaveBeenCalledWith(`${window.location.origin}/login`));
  expect(fixture.fetch.mock.calls.map(([url]) => url)).toEqual([
    "/api/auth/session", "/api/proxy/v1/credits/balance", "/api/auth/logout",
  ]);
});

it.each([
  ["cookie missing", token, ""],
  ["previous account", token, "older"],
  ["wrong audience", sessionToken("other"), sessionToken("other")],
])("stops at manual recovery for %s", async (_case, issued, readBack) => {
  fixture.fetch.mockResolvedValueOnce(response(issued)).mockResolvedValueOnce(response(readBack));
  callback();
  expect(await screen.findByRole("alert")).toBeVisible();
  expect(fixture.replace).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Try Again" }));
  expect(fixture.auth.login).toHaveBeenCalledWith("/templates?category=social", { replace: true });
});

it("does not echo provider errors or redeem a code alongside an error", async () => {
  fixture.params.set("error", "access_denied");
  fixture.params.set("error_description", "private provider details");
  callback();
  expect(await screen.findByRole("alert")).not.toHaveTextContent("private provider details");
  expect(fixture.fetch).not.toHaveBeenCalled();
  expect(fixture.replace).not.toHaveBeenCalled();
});
