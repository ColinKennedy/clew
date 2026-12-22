// Pure view logic shared by the vanilla overlay and the React wrapper. No DOM access.

export const SPEEDS = [0.5, 1, 2, 4];
export const COLLAPSE_DELAY_MS = 1000;
export const HANDLE_SIZE = 32;
export const MIN_SIZE = { w: 240, h: 200 };

const ACTIVE = new Set(["playing", "animating", "waiting", "asking"]);

/** Primary button: Start before/after playback, Next during it. */
export function primaryButton(state) {
  if (!state || !state.scenario) return { label: "Start", op: "start", disabled: true };
  switch (state.status) {
    case "playing":
    case "animating":
    case "waiting":
      return { label: "Next", op: "next", disabled: false };
    case "asking":
      return { label: "Next", op: "next", disabled: true };
    case "done":
      return { label: "Restart", op: "start", disabled: false };
    case "error":
      return { label: "Start", op: "start", disabled: false };
    default:
      return { label: "Start", op: "start", disabled: state.status !== "ready" };
  }
}

export function isActive(state) {
  return !!state && ACTIVE.has(state.status);
}

export function previousDisabled(state) {
  return !state || (!isActive(state) && state.status !== "done") || state.index <= 0;
}

/** Case-insensitive substring filter; every whitespace-separated word must match. */
export function filterScenarios(names, query) {
  const words = (query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  return names.filter((n) => words.every((w) => n.toLowerCase().includes(w)));
}

export function stepClasses(step, i, state) {
  const cls = ["step", `s-${step.status}`];
  if (i === state.index) cls.push("current");
  return cls.join(" ");
}

export function statusText(state) {
  if (!state) return "Connecting...";
  if (state.message) return state.message;
  const total = state.steps?.length ?? 0;
  if (!state.scenario) return "Pick a scenario";
  if (state.status === "done") return "Done";
  if (isActive(state)) return `Step ${Math.min(state.index + 1, total)} of ${total}`;
  return `${total} steps`;
}

/** Keep a rect inside the viewport and above the minimum size. */
export function clampRect(r, vw, vh) {
  const w = Math.min(Math.max(r.w, MIN_SIZE.w), vw);
  const h = Math.min(Math.max(r.h, MIN_SIZE.h), vh);
  return {
    x: Math.min(Math.max(r.x, 0), Math.max(vw - w, 0)),
    y: Math.min(Math.max(r.y, 0), Math.max(vh - h, 0)),
    w,
    h,
  };
}

/** The box actually drawn: the saved rect, or a handle at the saved top-left when collapsed. */
export function displayRect(saved, collapsed) {
  return collapsed ? { x: saved.x, y: saved.y, w: HANDLE_SIZE, h: HANDLE_SIZE } : saved;
}

/**
 * Collapse timing: collapses `delay` ms after the pointer leaves; entering cancels it; clicking
 * the handle while collapsed expands. Timers are injectable for tests.
 */
export class CollapseController {
  constructor({ onChange, delay = COLLAPSE_DELAY_MS, setTimer = (fn, ms) => setTimeout(fn, ms), clearTimer = (t) => clearTimeout(t), collapsed = false } = {}) {
    this.collapsed = collapsed;
    this.hovering = false;
    this.busy = false; // dragging or resizing
    this._onChange = onChange ?? (() => {});
    this._delay = delay;
    this._set = setTimer;
    this._clear = clearTimer;
    this._t = null;
  }

  _cancel() {
    if (this._t !== null) this._clear(this._t);
    this._t = null;
  }

  _arm() {
    this._cancel();
    if (this.collapsed || this.hovering || this.busy) return;
    this._t = this._set(() => {
      this._t = null;
      if (!this.hovering && !this.busy) this._setCollapsed(true);
    }, this._delay);
  }

  _setCollapsed(v) {
    if (this.collapsed === v) return;
    this.collapsed = v;
    this._onChange(v);
  }

  pointerEnter() { this.hovering = true; this._cancel(); }
  pointerLeave() { this.hovering = false; this._arm(); }
  setBusy(b) { this.busy = b; if (b) this._cancel(); else this._arm(); }
  /** Click on the handle: expands when collapsed. */
  handleClick() { if (this.collapsed) { this._setCollapsed(false); this._arm(); } }
  dispose() { this._cancel(); }
}
