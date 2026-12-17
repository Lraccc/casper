/**
 * The voice presence indicator.
 *
 * It renders the `voice.state` event and nothing else. It does not infer
 * voice state from text deltas or from the presence of a conversation: the
 * voice subsystem is the only component that knows when the mic is open and
 * when playback starts, so the HUD shows what it is told.
 */

import type { VoiceState } from "../../api/types";

const STATES: VoiceState[] = [
  "idle",
  "listening",
  "thinking",
  "speaking",
  "blocked",
];

const TONES: Record<VoiceState, string> = {
  idle: "bg-slate-700 text-slate-300",
  listening: "bg-sky-700 text-white",
  thinking: "bg-violet-700 text-white",
  speaking: "bg-emerald-700 text-white",
  blocked: "bg-rose-700 text-white",
};

interface VoiceIndicatorProps {
  state: VoiceState;
  available: boolean;
}

export function VoiceIndicator({ state, available }: VoiceIndicatorProps) {
  const shown = STATES.includes(state) ? state : "idle";

  return (
    <span
      data-testid="voice-indicator"
      data-state={shown}
      className={`inline-flex items-center gap-1.5 rounded px-2 py-0.5 text-xs font-medium ${TONES[shown]}`}
    >
      <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
      {shown}
      {!available && (
        <span className="text-[10px] opacity-70">(voice unavailable)</span>
      )}
    </span>
  );
}
