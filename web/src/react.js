// Thin React wrapper. React is a peer dependency; import this file only from React hosts.
import { createElement, useEffect, useMemo, useRef, useState } from "react";
import { ClewClient } from "./client.js";
import { ClewOverlay } from "./overlay.js";

/** Subscribe to a client's player state. Returns `{state, client}`. */
export function useClewPlayer(clientOrOptions) {
  const client = useMemo(
    () => (clientOrOptions instanceof ClewClient ? clientOrOptions : new ClewClient(clientOrOptions)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [clientOrOptions instanceof ClewClient ? clientOrOptions : clientOrOptions?.baseUrl, clientOrOptions?.token],
  );
  const [state, setState] = useState(client.state);
  useEffect(() => {
    const unsub = client.subscribe(setState);
    client.getState().catch(() => {});
    return unsub;
  }, [client]);
  return { state, client };
}

/**
 * Mounts the same vanilla overlay (in its own shadow root) for the lifetime of the component.
 * Props: `client` or `baseUrl` + `token`, plus overlay options (`title`, `collapseDelay`, `storage`).
 */
export function ClewOverlayView({ client, baseUrl, token, ...opts }) {
  const holder = useRef(null);
  const c = useMemo(() => client ?? new ClewClient({ baseUrl, token }), [client, baseUrl, token]);
  useEffect(() => {
    const overlay = new ClewOverlay(c, { parent: holder.current, ...opts });
    return () => overlay.destroy();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c]);
  return createElement("div", { ref: holder, "data-clew-overlay": "" });
}
