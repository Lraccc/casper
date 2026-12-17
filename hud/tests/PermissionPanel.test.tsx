import { act, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PermissionPanel } from "../src/components/permissions/PermissionPanel";
import { useHud } from "../src/state/store";
import { emptyState, fromSnapshot } from "../src/state/reducer";
import { criticalPrompt, snapshot } from "./fixtures";

describe("the permission panel in the store", () => {
  it("shows a pending prompt that arrives as an event", async () => {
    useHud.setState(fromSnapshot(snapshot));
    render(<PermissionPanel />);
    expect(screen.queryByTestId("permission-prompt")).not.toBeInTheDocument();

    act(() => {
      useHud.getState().apply({
        type: "permission.pending",
        request_id: criticalPrompt.request_id,
        ts: "2026-12-15T10:31:03Z",
        data: {
          prompt_id: criticalPrompt.prompt_id,
          tool: criticalPrompt.tool,
          tier: criticalPrompt.tier,
          detail: criticalPrompt.detail,
          arguments: criticalPrompt.arguments,
        },
      });
    });

    await waitFor(() => {
      expect(screen.getByTestId("permission-prompt")).toBeInTheDocument();
    });
    expect(screen.getByTestId("permission-detail").textContent).toBe(
      criticalPrompt.detail,
    );
  });

  it("keeps the prompt when the answer POST fails", async () => {
    useHud.setState(fromSnapshot(snapshot));
    useHud.setState({
      pendingPermissions: [criticalPrompt],
      decide: async () => {
        throw new Error("network down");
      },
    });
    render(<PermissionPanel />);
    await waitFor(() => {
      expect(screen.getByTestId("permission-prompt")).toBeInTheDocument();
    });
    expect(
      screen.getByTestId("permission-detail").textContent,
    ).toBe(criticalPrompt.detail);
  });

  it("removes the prompt when a permission.decision arrives", async () => {
    useHud.setState({
      ...emptyState,
      pendingPermissions: [criticalPrompt],
    });
    render(<PermissionPanel />);
    expect(screen.getByTestId("permission-prompt")).toBeInTheDocument();

    act(() => {
      useHud.getState().apply({
        type: "permission.decision",
        request_id: criticalPrompt.request_id,
        ts: "2026-12-15T10:31:20Z",
        data: {
          prompt_id: criticalPrompt.prompt_id,
          tool: criticalPrompt.tool,
          tier: criticalPrompt.tier,
          decision: "approved",
          reason: "you said yes",
          agent: "writer",
        },
      });
    });

    await waitFor(() => {
      expect(screen.queryByTestId("permission-prompt")).not.toBeInTheDocument();
    });
  });
});
