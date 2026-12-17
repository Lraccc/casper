import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, TOKEN_HEADER, getSnapshot, setToken } from "../src/api/client";
import { snapshot } from "./fixtures";

function stubFetch(body: unknown, status = 200): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(async () => ({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the api client", () => {
  it("unwraps the success envelope", async () => {
    stubFetch({ ok: true, data: snapshot });
    setToken("t-123");
    await expect(getSnapshot()).resolves.toEqual(snapshot);
  });

  it("sends the token in the header, never in the URL", async () => {
    const fetchMock = stubFetch({ ok: true, data: snapshot });
    setToken("t-123");
    await getSnapshot();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/snapshot");
    expect((init.headers as Record<string, string>)[TOKEN_HEADER]).toBe("t-123");
    expect(url).not.toContain("t-123");
  });

  it("maps an error envelope to an ApiError", async () => {
    stubFetch(
      { ok: false, error: { code: "forbidden", message: "bad token" } },
      403,
    );
    setToken("wrong");
    await expect(getSnapshot()).rejects.toMatchObject({
      name: "ApiError",
      code: "forbidden",
      status: 403,
    });
  });

  it("maps a network failure to an ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("offline");
      }),
    );
    setToken("t-123");
    await expect(getSnapshot()).rejects.toBeInstanceOf(ApiError);
  });
});
