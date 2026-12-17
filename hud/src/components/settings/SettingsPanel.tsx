/** The settings panel: read the settings, and change the ones that change. */

import { useState } from "react";

import type { UserSettings } from "../../api/types";
import { useHud } from "../../state/store";
import { Button } from "../common/Button";

/**
 * The settings, and whether each one needs a restart.
 *
 * The settings that decide *whether* a subsystem exists — the voice
 * subsystem, the memory service, the conversation store — are read once,
 * when CASPER starts. Turning one off in the panel does not remove it
 * from the running session; the change takes hold at the next start.
 * Saying so is better than a toggle that looks applied and is not.
 */
const BOOLEANS: Array<[keyof UserSettings, string, boolean]> = [
  ["voice_enabled", "Voice enabled", true],
  ["push_to_talk", "Push to talk", true],
  ["barge_in_enabled", "Barge-in", true],
  ["memory_enabled", "Memory enabled", true],
  ["conversation_logging", "Conversation logging", true],
];

const NUMBERS: Array<[keyof UserSettings, string, number, number, number, boolean]> = [
  ["voice_speed", "Voice speed", 0.5, 2, 0.1, true],
  ["wake_sensitivity", "Wake sensitivity", 0, 1, 0.05, true],
];

export function SettingsPanel() {
  const settings = useHud((state) => state.settings);
  const update = useHud((state) => state.updateSettings);

  const [draft, setDraft] = useState<Record<string, string>>({});

  const numberValue = (key: keyof UserSettings, fallback: number) => {
    const raw = draft[String(key)];
    if (raw !== undefined) return Number(raw);
    const value = settings[key];
    return typeof value === "number" ? value : fallback;
  };

  return (
    <div className="space-y-4 p-4">
      {BOOLEANS.map(([key, label, restart]) => (
        <label
          key={String(key)}
          className="flex items-center justify-between gap-3 text-sm"
        >
          <span className="text-slate-200">
            {label}
            {restart && (
              <span className="ml-2 text-xs text-slate-500">
                (takes effect at the next start)
              </span>
            )}
          </span>
          <input
            type="checkbox"
            checked={settings[key] === true}
            onChange={(event) =>
              void update({ [String(key)]: event.target.checked })
            }
          />
        </label>
      ))}

      {NUMBERS.map(([key, label, min, max, step, restart]) => (
        <label
          key={String(key)}
          className="flex items-center justify-between gap-3 text-sm"
        >
          <span className="text-slate-200">
            {label}
            {restart && (
              <span className="ml-2 text-xs text-slate-500">
                (takes effect at the next start)
              </span>
            )}
          </span>
          <span className="flex items-center gap-2">
            <input
              type="number"
              min={min}
              max={max}
              step={step}
              value={numberValue(key, min)}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  [String(key)]: event.target.value,
                }))
              }
              className="w-24 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100"
            />
            <Button
              onClick={() => {
                const value = numberValue(key, min);
                setDraft((current) => {
                  const next = { ...current };
                  delete next[String(key)];
                  return next;
                });
                void update({ [String(key)]: value });
              }}
            >
              Save
            </Button>
          </span>
        </label>
      ))}

      <label className="flex items-center justify-between gap-3 text-sm">
        <span className="text-slate-200">
          Default model
          <span className="ml-2 text-xs text-slate-500">
            (takes effect at the next start)
          </span>
        </span>
        <input
          type="text"
          value={
            typeof settings.default_model === "string"
              ? settings.default_model
              : ""
          }
          onChange={(event) =>
            setDraft((current) => ({
              ...current,
              default_model: event.target.value,
            }))
          }
          className="w-56 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-100"
        />
      </label>
      <div>
        <Button
          onClick={() => {
            const model = draft.default_model;
            setDraft((current) => {
              const next = { ...current };
              delete next.default_model;
              return next;
            });
            if (model !== undefined) {
              void update({ default_model: model === "" ? null : model });
            }
          }}
        >
          Save model
        </Button>
      </div>
    </div>
  );
}
