import type { ClewClient, ClientOptions, OverlayOptions, PlayerState } from "./index.js";
export function useClewPlayer(clientOrOptions: ClewClient | ClientOptions): { state: PlayerState | null; client: ClewClient };
export function ClewOverlayView(props: ({ client: ClewClient } | { baseUrl?: string; token: string }) & OverlayOptions): unknown;
