import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { InterestGate } from "@/components/InterestGate";

const authMock = vi.hoisted(() => ({
  user: null as { id: string; email: string } | null,
  token: null as string | null,
}));

vi.mock("@/contexts/auth-context", () => ({
  useAuth: () => ({ user: authMock.user, token: authMock.token }),
}));

describe("InterestGate", () => {
  const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) =>
    Promise.resolve({ status: 201 } as Response),
  );

  beforeEach(() => {
    fetchMock.mockClear();
    global.fetch = fetchMock;
    authMock.user = null;
    authMock.token = null;
  });

  async function submit() {
    const user = userEvent.setup();
    render(<InterestGate featureKey="premium_render" />);
    if (!authMock.user) {
      await user.type(screen.getByLabelText("Email"), "founder@studio.tld");
    }
    await user.click(screen.getByRole("button", { name: /notify me/i }));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const init = fetchMock.mock.calls[0][1];
    return {
      headers: init?.headers as Record<string, string>,
      body: JSON.parse(String(init?.body)),
    };
  }

  it("sends the session token when signed in", async () => {
    authMock.user = { id: "person-1", email: "founder@studio.tld" };
    authMock.token = "token-1";

    const { headers, body } = await submit();

    expect(headers.Authorization).toBe("Bearer token-1");
    expect(body.email).toBe("founder@studio.tld");
    expect(body).not.toHaveProperty("janua_user_id");
  });

  it("sends no token when signed out", async () => {
    const { headers, body } = await submit();

    expect(headers).not.toHaveProperty("Authorization");
    expect(body).not.toHaveProperty("janua_user_id");
  });
});
