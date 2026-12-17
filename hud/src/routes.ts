/**
 * Hash routing, in a few lines.
 *
 * A router library is more than this app needs: the core serves the SPA
 * fallback, but hash routing needs no server configuration at all.
 */

import { useEffect, useState } from "react";

/** The views the HUD has. */
export const ROUTES = [
  "chat",
  "agents",
  "audit",
  "conversations",
  "memory",
  "health",
  "settings",
] as const;

export type Route = (typeof ROUTES)[number];

/** The route the URL names, or the chat window. */
export function currentRoute(): Route {
  // The fragment can carry the session token as well as the route, so
  // the route is the first segment that names one.
  const name = window.location.hash
    .replace(/^#\/?/, "")
    .split(/[&/]/)[0];
  return (ROUTES as readonly string[]).includes(name)
    ? (name as Route)
    : "chat";
}

/** Go to a view. */
export function navigate(route: Route): void {
  window.location.hash = `#/${route}`;
}

/** Re-render when the hash changes. */
export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(currentRoute);
  useEffect(() => {
    const onChange = () => setRoute(currentRoute());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
