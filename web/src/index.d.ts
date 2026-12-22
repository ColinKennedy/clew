export type StepStatus = "pending" | "running" | "animating" | "done" | "skipped" | "adapted" | "error";
export type PlayerStatus = "idle" | "ready" | "playing" | "animating" | "waiting" | "asking" | "done" | "error";

export interface PlayerStep { id: string; title: string; status: StepStatus }

export interface PlayerState {
  scenarios: string[];
  scenario: string | null;
  steps: PlayerStep[];
  index: number;
  status: PlayerStatus;
  autoplay: boolean;
  speed: number;
  question: string | null;
  message: string | null;
}

export type PlayerCommand =
  | { op: "list" } | { op: "load"; name: string } | { op: "start" } | { op: "next" }
  | { op: "previous" } | { op: "jump"; index: number }
  | { op: "autoplay"; on: boolean; speed: number } | { op: "answer"; yes: boolean } | { op: "stop" };

export interface CommandResponse { result: Record<string, unknown>; state: PlayerState }

export interface ClientOptions {
  baseUrl?: string; token: string; fetch?: typeof fetch; EventSource?: typeof EventSource | any;
}

export class ClewClient {
  constructor(opts: ClientOptions);
  static fromLocation(loc?: { search: string }, opts?: Partial<ClientOptions>): ClewClient;
  state: PlayerState | null;
  command(cmd: PlayerCommand): Promise<CommandResponse>;
  getState(): Promise<PlayerState>;
  list(): Promise<CommandResponse>;
  load(name: string): Promise<CommandResponse>;
  start(): Promise<CommandResponse>;
  next(): Promise<CommandResponse>;
  previous(): Promise<CommandResponse>;
  jump(index: number): Promise<CommandResponse>;
  autoplay(on: boolean, speed?: number): Promise<CommandResponse>;
  answer(yes: boolean): Promise<CommandResponse>;
  stop(): Promise<CommandResponse>;
  subscribe(fn: (s: PlayerState) => void): () => void;
  onError(fn: (e: Error) => void): () => void;
  close(): void;
}

export interface OverlayOptions {
  parent?: Element; storage?: Storage | null; collapseDelay?: number; title?: string;
}
export class ClewOverlay {
  constructor(client: ClewClient, opts?: OverlayOptions);
  update(state: PlayerState): void;
  destroy(): void;
}
export function mountOverlay(client: ClewClient, opts?: OverlayOptions): ClewOverlay;
export function defineOverlayElement(name?: string): void;

export interface PrimaryButton { label: string; op: "start" | "next"; disabled: boolean }
export function primaryButton(state: PlayerState | null): PrimaryButton;
export function previousDisabled(state: PlayerState | null): boolean;
export function filterScenarios(names: string[], query: string): string[];
export function statusText(state: PlayerState | null): string;
export function isActive(state: PlayerState | null): boolean;
export const SPEEDS: number[];
export class CollapseController {
  constructor(opts?: { onChange?: (collapsed: boolean) => void; delay?: number;
    setTimer?: (fn: () => void, ms: number) => unknown; clearTimer?: (t: unknown) => void; collapsed?: boolean });
  collapsed: boolean;
  pointerEnter(): void; pointerLeave(): void; setBusy(b: boolean): void; handleClick(): void; dispose(): void;
}
