import { useEffect, useState } from "react";

// Navegação por hash: #/ (lista), #/nova (nova frente), #/frente/<thread>.
export type Route = { tela: "lista" } | { tela: "nova" } | { tela: "frente"; thread: string };

export function parseHash(hash: string): Route {
  const m = hash.match(/^#\/frente\/([\w-]+)/);
  if (m) return { tela: "frente", thread: m[1] };
  if (hash.startsWith("#/nova")) return { tela: "nova" };
  return { tela: "lista" };
}

export function go(route: Route) {
  window.location.hash = route.tela === "frente" ? `#/frente/${route.thread}` : route.tela === "nova" ? "#/nova" : "#/";
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const on = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}
