// Bridge client: sends player commands over HTTP and subscribes to state via Server-Sent Events.
// No dependencies. `fetch` and `EventSource` can be injected (tests, non-browser hosts).

/** @typedef {import("./index.d.ts").PlayerState} PlayerState */

export class ClewClient {
  /**
   * @param {{baseUrl?: string, token: string, fetch?: typeof fetch, EventSource?: any}} opts
   */
  constructor({ baseUrl = "", token, fetch: f, EventSource: ES } = /** @type {any} */ ({})) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.token = token;
    this._fetch = f ?? globalThis.fetch?.bind(globalThis);
    this._ES = ES ?? globalThis.EventSource;
    /** @type {PlayerState | null} */
    this.state = null;
    /** @type {Set<(s: PlayerState) => void>} */
    this._subs = new Set();
    /** @type {Set<(e: Error) => void>} */
    this._errSubs = new Set();
    this._source = null;
  }

  /** Build a client from `?token=` (and optional `?bridge=`) in a page URL. */
  static fromLocation(loc = globalThis.location, opts = {}) {
    const q = new URLSearchParams(loc.search);
    return new ClewClient({
      baseUrl: q.get("bridge") ?? "",
      token: q.get("token") ?? "",
      ...opts,
    });
  }

  _url(path, withToken = false) {
    const u = `${this.baseUrl}${path}`;
    return withToken ? `${u}?token=${encodeURIComponent(this.token)}` : u;
  }

  _setState(s) {
    this.state = s;
    for (const fn of [...this._subs]) fn(s);
  }

  /** Send a raw command. Resolves to `{result, state}`; updates local state. */
  async command(cmd) {
    const res = await this._fetch(this._url("/command"), {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${this.token}` },
      body: JSON.stringify(cmd),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body?.error ?? `HTTP ${res.status}`);
    if (body.state) this._setState(body.state);
    return body;
  }

  async getState() {
    const res = await this._fetch(this._url("/state"), {
      headers: { Authorization: `Bearer ${this.token}` },
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body?.error ?? `HTTP ${res.status}`);
    this._setState(body);
    return body;
  }

  list() { return this.command({ op: "list" }); }
  load(name) { return this.command({ op: "load", name }); }
  start() { return this.command({ op: "start" }); }
  next() { return this.command({ op: "next" }); }
  previous() { return this.command({ op: "previous" }); }
  jump(index) { return this.command({ op: "jump", index }); }
  autoplay(on, speed = this.state?.speed ?? 1) { return this.command({ op: "autoplay", on, speed }); }
  answer(yes) { return this.command({ op: "answer", yes }); }
  stop() { return this.command({ op: "stop" }); }

  /**
   * Subscribe to state changes. Opens the event stream on first subscriber and closes it when the
   * last one leaves. The current state (if known) is delivered immediately.
   * @returns {() => void} unsubscribe
   */
  subscribe(fn) {
    this._subs.add(fn);
    if (this.state) fn(this.state);
    if (!this._source) this._open();
    return () => {
      this._subs.delete(fn);
      if (this._subs.size === 0) this.close();
    };
  }

  onError(fn) {
    this._errSubs.add(fn);
    return () => this._errSubs.delete(fn);
  }

  _open() {
    if (!this._ES) return;
    const src = new this._ES(this._url("/events", true));
    src.onmessage = (ev) => {
      try {
        this._setState(JSON.parse(ev.data));
      } catch (e) {
        for (const fn of this._errSubs) fn(/** @type {Error} */ (e));
      }
    };
    src.onerror = () => {
      for (const fn of this._errSubs) fn(new Error("event stream error"));
    };
    this._source = src;
  }

  close() {
    this._source?.close();
    this._source = null;
  }
}
