import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProviderTrace } from "../src/components/agents/ProviderTrace";
import type { ProviderCall } from "../src/api/types";

/** One provider call, in the shape the core's projection sends. */
const call: ProviderCall = {
  request_id: "r-771",
  model: "free-model",
  messages: [
    { role: "user", content: "Summarise the roadmap", tool_calls: [], tool_call_id: "" },
    {
      role: "assistant",
      content: "",
      tool_calls: [
        { id: "c-1", name: "read_file", arguments: { path: "ROADMAP.md" } },
      ],
      tool_call_id: "",
    },
  ],
  tools: [{ type: "function", function: { name: "read_file" } }],
  prompt_tokens: 12,
  completion_tokens: 8,
  total_tokens: 20,
};

/**
 * Stub the core's provider-calls endpoint.
 *
 * The stub honours the `request_id` filter the way the core does — the
 * core reads it from the query string, because a GET has no body.
 */
function stubProviderCalls(calls: ProviderCall[]): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const requestId = new URL(url, "http://127.0.0.1").searchParams.get(
        "request_id",
      );
      const data = requestId
        ? calls.filter((call) => call.request_id === requestId)
        : calls;
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, data }),
      };
    }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the provider trace", () => {
  it("shows what the call sent", async () => {
    // The point of the view: the owner's own words are visible, so nothing
    // leaves the machine invisibly.
    stubProviderCalls([call]);
    render(<ProviderTrace />);
    await waitFor(() => {
      expect(screen.getByTestId("provider-call")).toBeInTheDocument();
    });
    expect(screen.getByText("Summarise the roadmap")).toBeInTheDocument();
    // `read_file` appears twice: once as the call the model asked for, and
    // once as the schema it was offered. Both are shown.
    expect(screen.getAllByText("read_file")).toHaveLength(2);
    expect(screen.getByText("free-model")).toBeInTheDocument();
  });

  it("asks the core for only the request it was given", async () => {
    // The agent monitor knows the request id; the trace is for that turn.
    // The filter travels in the query string — the core does the filtering,
    // so the component must actually send it.
    stubProviderCalls([call, { ...call, request_id: "r-772" }]);
    render(<ProviderTrace requestId="r-772" />);
    await waitFor(() => {
      expect(screen.getAllByTestId("provider-call")).toHaveLength(1);
    });
    expect(screen.getByText("r-772")).toBeInTheDocument();
    expect(screen.queryByText("r-771")).not.toBeInTheDocument();
    const asked = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls;
    expect(asked[0][0]).toContain("request_id=r-772");
  });

  it("says so when a request has no call", async () => {
    stubProviderCalls([call]);
    render(<ProviderTrace requestId="r-999" />);
    await waitFor(() => {
      expect(
        screen.getByText("No provider call was recorded for this request."),
      ).toBeInTheDocument();
    });
  });

  it("reports a failure instead of showing nothing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new Error("offline");
      }),
    );
    render(<ProviderTrace />);
    await waitFor(() => {
      expect(screen.getByText(/offline/)).toBeInTheDocument();
    });
  });
});
