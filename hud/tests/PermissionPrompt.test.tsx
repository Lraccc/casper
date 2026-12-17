import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PermissionPrompt } from "../src/components/permissions/PermissionPrompt";
import { criticalPrompt, sensitivePrompt } from "./fixtures";

describe("the approval panel", () => {
  it("renders the detail verbatim, character for character", () => {
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={vi.fn()} />);
    const detail = screen.getByTestId("permission-detail");
    expect(detail.textContent).toBe(criticalPrompt.detail);
  });

  it("shows the tool name and the tier", () => {
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={vi.fn()} />);
    expect(screen.getByText("files.write")).toBeInTheDocument();
    expect(screen.getByTestId("permission-tier").textContent).toBe("critical");
  });

  it("has exactly two buttons: Approve and Deny", () => {
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={vi.fn()} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(2);
    expect(buttons[0]).toHaveTextContent("Approve");
    expect(buttons[1]).toHaveTextContent("Deny");
    expect(screen.queryByText(/remember/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/approve all/i)).not.toBeInTheDocument();
  });

  it("marks the arguments as context, not as the target", () => {
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={vi.fn()} />);
    expect(
      screen.getByText(/supplementary context, not the target/i),
    ).toBeInTheDocument();
  });

  it("posts one approval", () => {
    const onAnswer = vi.fn().mockResolvedValue(undefined);
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByText("Approve"));
    expect(onAnswer).toHaveBeenCalledTimes(1);
    expect(onAnswer).toHaveBeenCalledWith("approved");
  });

  it("posts one denial", () => {
    const onAnswer = vi.fn().mockResolvedValue(undefined);
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByText("Deny"));
    expect(onAnswer).toHaveBeenCalledTimes(1);
    expect(onAnswer).toHaveBeenCalledWith("denied");
  });

  it("keeps the prompt pending when the answer POST fails", async () => {
    const onAnswer = vi.fn().mockRejectedValue(new Error("network down"));
    render(<PermissionPrompt prompt={criticalPrompt} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByText("Approve"));
    await waitFor(() => {
      expect(screen.getByText(/still pending/i)).toBeInTheDocument();
    });
    // The prompt is still on screen: it is removed by the decision event,
    // not by the click.
    expect(screen.getByTestId("permission-prompt")).toBeInTheDocument();
    expect(screen.getByTestId("permission-detail").textContent).toBe(
      criticalPrompt.detail,
    );
  });

  it("shows an advisory countdown for a critical prompt and a sensitive one", () => {
    const { unmount } = render(
      <PermissionPrompt prompt={criticalPrompt} onAnswer={vi.fn()} />,
    );
    expect(screen.getByText(/advisory/i)).toBeInTheDocument();
    unmount();
    render(<PermissionPrompt prompt={sensitivePrompt} onAnswer={vi.fn()} />);
    expect(screen.getByText(/advisory/i)).toBeInTheDocument();
  });
});
