// Framework-free overlay. `mountOverlay(client)` or the <clew-overlay> custom element.
// The DOM lives in a shadow root so host CSS cannot leak in or out.

import { ClewClient } from "./client.js";
import { CSS } from "./styles.js";
import {
  CollapseController, SPEEDS, clampRect, displayRect, filterScenarios,
  previousDisabled, primaryButton, statusText, stepClasses,
} from "./view.js";

const STORAGE_KEY = "clew-overlay-rect";
const DEFAULT_RECT = { x: 16, y: 16, w: 320, h: 420 };

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  e.append(...kids);
  return e;
}

export class ClewOverlay {
  /**
   * @param {import("./client.js").ClewClient} client
   * @param {{parent?: Element, storage?: Storage | null, collapseDelay?: number, title?: string}} [opts]
   */
  constructor(client, opts = {}) {
    this.client = client;
    this.storage = opts.storage === undefined ? globalThis.localStorage ?? null : opts.storage;
    this.host = el("div");
    this.root = this.host.attachShadow({ mode: "open" });
    this.rect = this._loadRect();
    this.query = "";
    this.state = null;
    this._build(opts.title ?? "Guide");
    this.collapse = new CollapseController({
      delay: opts.collapseDelay,
      onChange: () => this._layout(),
    });
    this._wire();
    (opts.parent ?? document.body).append(this.host);
    this._layout();
    this._unsub = client.subscribe((s) => this.update(s));
    client.getState?.().catch(() => {});
  }

  _loadRect() {
    try {
      const r = JSON.parse(this.storage?.getItem(STORAGE_KEY) ?? "null");
      if (r && ["x", "y", "w", "h"].every((k) => Number.isFinite(r[k]))) return r;
    } catch { /* ignore corrupt storage */ }
    return { ...DEFAULT_RECT };
  }

  _saveRect() {
    try { this.storage?.setItem(STORAGE_KEY, JSON.stringify(this.rect)); } catch { /* ignore */ }
  }

  _build(title) {
    const style = el("style", { textContent: CSS });
    this.handle = el("button", { className: "handle", textContent: "\u22EE", title: "Drag / reopen" });
    this.bar = el("div", { className: "bar" }, this.handle, el("span", { className: "title", textContent: title }));
    this.search = el("input", { type: "search", placeholder: "Search scenarios" });
    this.scenarioList = el("ul", { className: "scenarios" });
    this.primary = el("button", { className: "act" });
    this.prev = el("button", { className: "act secondary", textContent: "Previous" });
    this.status = el("span", { className: "status" });
    this.autoBox = el("input", { type: "checkbox" });
    this.speed = el("select", {}, ...SPEEDS.map((s) => el("option", { value: String(s), textContent: `${s}x` })));
    this.speed.value = "1";
    this.stepList = el("ul", { className: "steps" });
    this.qText = el("span", { className: "q" });
    this.yes = el("button", { className: "act", textContent: "Yes" });
    this.no = el("button", { className: "act secondary", textContent: "No" });
    this.ask = el("div", { className: "ask", hidden: true }, this.qText, this.yes, this.no);
    this.body = el(
      "div", { className: "body" },
      this.search, this.scenarioList,
      el("div", { className: "controls" }, this.primary, this.prev, this.status),
      el("label", { className: "auto" }, this.autoBox, "Autoplay", this.speed),
      this.ask, this.stepList,
    );
    this.grip = el("div", { className: "grip" });
    this.panel = el("div", { className: "panel" }, this.bar, this.body, this.grip);
    this.root.append(style, this.panel);
  }

  _layout() {
    const vw = globalThis.innerWidth ?? 1024, vh = globalThis.innerHeight ?? 768;
    this.rect = clampRect(this.rect, vw, vh);
    const d = displayRect(this.rect, this.collapse?.collapsed ?? false);
    const s = this.panel.style;
    s.left = `${d.x}px`; s.top = `${d.y}px`; s.width = `${d.w}px`; s.height = `${d.h}px`;
    this.panel.classList.toggle("collapsed", this.collapse?.collapsed ?? false);
  }

  _wire() {
    const c = this.client;
    this.panel.addEventListener("pointerenter", () => this.collapse.pointerEnter());
    this.panel.addEventListener("pointerleave", () => this.collapse.pointerLeave());
    this.panel.addEventListener("click", () => this.collapse.handleClick());
    this.search.addEventListener("input", () => { this.query = this.search.value; this._renderScenarios(); });
    this.primary.addEventListener("click", () => { const p = primaryButton(this.state); this._send(() => c.command({ op: p.op })); });
    this.prev.addEventListener("click", () => this._send(() => c.previous()));
    this.autoBox.addEventListener("change", () => this._send(() => c.autoplay(this.autoBox.checked, Number(this.speed.value))));
    this.speed.addEventListener("change", () => this._send(() => c.autoplay(this.autoBox.checked, Number(this.speed.value))));
    this.yes.addEventListener("click", () => this._send(() => c.answer(true)));
    this.no.addEventListener("click", () => this._send(() => c.answer(false)));
    this._drag(this.handle, (r, dx, dy) => ({ ...r, x: r.x + dx, y: r.y + dy }), "dragging");
    this._drag(this.grip, (r, dx, dy) => ({ ...r, w: r.w + dx, h: r.h + dy }), "resizing");
  }

  _drag(target, apply, cls) {
    target.addEventListener("pointerdown", (ev) => {
      if (this.collapse.collapsed) return; // a click on the collapsed handle reopens instead
      ev.preventDefault();
      target.setPointerCapture?.(ev.pointerId);
      const start = { ...this.rect }, x0 = ev.clientX, y0 = ev.clientY;
      this.collapse.setBusy(true);
      this.panel.classList.add(cls);
      const move = (e) => { this.rect = apply(start, e.clientX - x0, e.clientY - y0); this._layout(); };
      const up = () => {
        target.removeEventListener("pointermove", move);
        target.removeEventListener("pointerup", up);
        target.removeEventListener("pointercancel", up);
        this.panel.classList.remove(cls);
        this._saveRect();
        this.collapse.setBusy(false);
      };
      target.addEventListener("pointermove", move);
      target.addEventListener("pointerup", up);
      target.addEventListener("pointercancel", up);
    });
  }

  async _send(fn) {
    try { await fn(); } catch (e) { this.status.textContent = String(e.message ?? e); }
  }

  update(state) {
    this.state = state;
    const p = primaryButton(state);
    this.primary.textContent = p.label;
    this.primary.disabled = p.disabled;
    this.prev.disabled = previousDisabled(state);
    this.status.textContent = statusText(state);
    this.autoBox.checked = !!state.autoplay;
    if (state.speed) this.speed.value = String(state.speed);
    this.ask.hidden = !(state.status === "asking" && state.question);
    this.qText.textContent = state.question ?? "";
    this._renderScenarios();
    this._renderSteps();
  }

  _renderScenarios() {
    const s = this.state;
    const names = filterScenarios(s?.scenarios ?? [], this.query);
    this.scenarioList.replaceChildren(...names.map((n) => {
      const li = el("li", { textContent: n, className: n === s?.scenario ? "selected" : "" });
      li.addEventListener("click", () => this._send(() => this.client.load(n)));
      return li;
    }));
  }

  _renderSteps() {
    const s = this.state;
    this.stepList.replaceChildren(...(s.steps ?? []).map((st, i) => {
      const li = el("li", { className: stepClasses(st, i, s), title: st.status }, el("span", { className: "dot" }), st.title);
      li.addEventListener("click", () => this._send(() => this.client.jump(i)));
      return li;
    }));
    this.stepList.querySelector(".current")?.scrollIntoView?.({ block: "nearest" });
  }

  destroy() {
    this._unsub?.();
    this.collapse.dispose();
    this.host.remove();
  }
}

export function mountOverlay(client, opts) {
  return new ClewOverlay(client, opts);
}

/** `<clew-overlay token="..." bridge="http://127.0.0.1:PORT">` */
export function defineOverlayElement(name = "clew-overlay") {
  if (customElements.get(name)) return;
  customElements.define(name, class extends HTMLElement {
    connectedCallback() {
      const client = this.client ?? new ClewClient({
        baseUrl: this.getAttribute("bridge") ?? "", token: this.getAttribute("token") ?? "",
      });
      this._overlay = new ClewOverlay(client, { parent: this });
    }
    disconnectedCallback() { this._overlay?.destroy(); }
  });
}
