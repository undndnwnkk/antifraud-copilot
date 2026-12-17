import { useEffect, useState } from "react";

export type Route = { page: "queue" } | { page: "case"; id: string };

export function parseHash(hash: string): Route {
  const match = /^#\/cases\/([0-9a-fA-F-]{36})$/.exec(hash);
  return match?.[1] ? { page: "case", id: match[1] } : { page: "queue" };
}

export function useHashRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const update = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return route;
}

export function caseHref(id: string): string {
  return `#/cases/${id}`;
}
