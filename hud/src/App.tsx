import { useEffect } from "react";

import { ChatWindow } from "./components/chat/ChatWindow";
import { ConversationBrowser } from "./components/conversations/ConversationBrowser";
import { HealthPanel } from "./components/health/HealthPanel";
import { AgentMonitor } from "./components/agents/AgentMonitor";
import { MemoryBrowser } from "./components/memory/MemoryBrowser";
import { AuditView } from "./components/permissions/AuditView";
import { PermissionPanel } from "./components/permissions/PermissionPanel";
import { ToolActivity } from "./components/tools/ToolActivity";
import { SettingsPanel } from "./components/settings/SettingsPanel";
import { ErrorBanner } from "./components/common/ErrorBanner";
import { StatusBar } from "./components/layout/StatusBar";
import { ROUTES, navigate, useRoute, type Route } from "./routes";
import { takeTokenFromUrl, useHud } from "./state/store";

const LABELS: Record<Route, string> = {
  chat: "Chat",
  agents: "Agents",
  audit: "Audit",
  conversations: "Conversations",
  memory: "Memory",
  health: "Health",
  settings: "Settings",
};

export function App() {
  const route = useRoute();
  const error = useHud((state) => state.error);
  const setError = useHud((state) => state.setError);
  const refresh = useHud((state) => state.refresh);
  const connect = useHud((state) => state.connect);
  const disconnect = useHud((state) => state.disconnect);

  useEffect(() => {
    const token = takeTokenFromUrl();
    if (!token) {
      setError(
        "No session token. Open the URL the core printed, with its #token=… in it.",
      );
      return;
    }
    void refresh();
    connect();
    return disconnect;
  }, [connect, disconnect, refresh, setError]);

  return (
    <div className="flex h-screen flex-col bg-slate-950 text-slate-200">
      <StatusBar />

      <div className="px-4 pt-2">
        <ErrorBanner message={error} onDismiss={() => setError(null)} />
      </div>

      <nav className="flex flex-wrap gap-1 border-b border-slate-800 px-3 py-2">
        {ROUTES.map((name) => (
          <button
            key={name}
            type="button"
            onClick={() => navigate(name)}
            className={
              route === name
                ? "rounded bg-slate-700 px-3 py-1 text-sm text-slate-100"
                : "rounded px-3 py-1 text-sm text-slate-400 hover:bg-slate-900 hover:text-slate-200"
            }
          >
            {LABELS[name]}
          </button>
        ))}
      </nav>

      {/* The approval panel is always there: a question must never need
          the owner to go looking for it. */}
      <PermissionPanel />

      <main className="min-h-0 flex-1 overflow-y-auto">
        {route === "chat" && (
          <div className="flex h-full min-h-0 flex-col">
            <ChatWindow />
          </div>
        )}
        {route === "agents" && (
          <div className="grid grid-cols-1 lg:grid-cols-2">
            <section>
              <h2 className="px-4 py-2 text-xs font-semibold uppercase text-slate-500">
                Runs
              </h2>
              <AgentMonitor />
            </section>
            <section className="border-t border-slate-800 lg:border-l lg:border-t-0">
              <h2 className="px-4 py-2 text-xs font-semibold uppercase text-slate-500">
                Tool activity
              </h2>
              <ToolActivity />
            </section>
          </div>
        )}
        {route === "audit" && <AuditView />}
        {route === "conversations" && <ConversationBrowser />}
        {route === "memory" && <MemoryBrowser />}
        {route === "health" && <HealthPanel />}
        {route === "settings" && <SettingsPanel />}
      </main>
    </div>
  );
}
