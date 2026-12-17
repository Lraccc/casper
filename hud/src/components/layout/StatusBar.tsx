/** The status bar: health, voice, and the last request's correlation id. */

import { useHud } from "../../state/store";
import { VoiceIndicator } from "../voice/VoiceIndicator";

export function StatusBar() {
  const health = useHud((state) => state.health);
  const voice = useHud((state) => state.voice);
  const lastRequest = useHud((state) => state.lastRequest);
  const connection = useHud((state) => state.connection);

  const core = health.core ?? "unknown";

  return (
    <header className="flex flex-wrap items-center gap-3 border-b border-slate-800 bg-slate-900 px-4 py-2 text-xs">
      <span className="font-semibold uppercase tracking-wide text-slate-400">
        CASPER
      </span>
      <span
        className={
          core === "up" ? "text-emerald-400" : "text-amber-400"
        }
      >
        core: {core}
      </span>
      <VoiceIndicator state={voice.state} available={voice.available} />
      <span
        className={
          connection === "live" ? "text-slate-500" : "text-amber-400"
        }
      >
        {connection}
      </span>
      {lastRequest && (
        <code className="ml-auto text-[10px] text-slate-600">
          {lastRequest.request_id}
          {lastRequest.model ? ` · ${lastRequest.model}` : ""}
        </code>
      )}
    </header>
  );
}
