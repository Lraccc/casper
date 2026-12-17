import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { VoiceIndicator } from "../src/components/voice/VoiceIndicator";
import { emptyState, reduce } from "../src/state/reducer";

describe("the voice indicator", () => {
  it("renders every state the voice subsystem can report", () => {
    const states = ["idle", "listening", "thinking", "speaking", "blocked"] as const;
    for (const state of states) {
      const { unmount } = render(
        <VoiceIndicator state={state} available={true} />,
      );
      const indicator = screen.getByTestId("voice-indicator");
      expect(indicator).toHaveAttribute("data-state", state);
      expect(indicator).toHaveTextContent(state);
      unmount();
    }
  });

  it("renders the event state and infers nothing", () => {
    // A conversation and a stream of text deltas are not voice activity.
    // The indicator still says what the voice event said.
    let state = emptyState;
    state = reduce(state, {
      type: "text.delta",
      request_id: "r-1",
      ts: "t",
      data: { delta: "hello" },
    });
    state = reduce(state, {
      type: "voice.state",
      request_id: null,
      ts: "t",
      data: { state: "idle" },
    });
    render(
      <VoiceIndicator state={state.voice.state} available={state.voice.available} />,
    );
    expect(screen.getByTestId("voice-indicator")).toHaveAttribute(
      "data-state",
      "idle",
    );
  });

  it("says when the voice subsystem is not available", () => {
    render(<VoiceIndicator state="idle" available={false} />);
    expect(screen.getByTestId("voice-indicator")).toHaveTextContent(
      "voice unavailable",
    );
  });
});
