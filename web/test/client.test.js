import assert from "node:assert/strict";
import { test } from "node:test";
import { ClewClient } from "../src/client.js";

const state = (index) => ({ scenarios: ["a"], scenario: "a", steps: [], index, status: "playing" });

class FakeES {
  static last;
  constructor(url) { this.url = url; this.closed = false; FakeES.last = this; }
  close() { this.closed = true; }
}

function mk(handler) {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, init });
    const { status = 200, body } = handler(url, init);
    return { ok: status < 400, status, json: async () => body };
  };
  return { calls, client: new ClewClient({ baseUrl: "http://h/", token: "tk", fetch, EventSource: FakeES }) };
}

test("commands POST json with bearer token and update state", async () => {
  const { client, calls } = mk(() => ({ body: { result: {}, state: state(2) } }));
  const seen = [];
  client.subscribe((s) => seen.push(s.index));
  await client.jump(2);
  assert.equal(calls[0].url, "http://h/command");
  assert.equal(calls[0].init.headers.Authorization, "Bearer tk");
  assert.deepEqual(JSON.parse(calls[0].init.body), { op: "jump", index: 2 });
  assert.deepEqual(seen, [2]);
  assert.equal(client.state.index, 2);
});

test("command helpers build the right payloads", async () => {
  const { client, calls } = mk(() => ({ body: { result: {}, state: state(0) } }));
  await client.load("x"); await client.autoplay(true, 2); await client.answer(false);
  await client.start(); await client.next(); await client.previous(); await client.stop(); await client.list();
  assert.deepEqual(calls.map((c) => JSON.parse(c.init.body)), [
    { op: "load", name: "x" }, { op: "autoplay", on: true, speed: 2 }, { op: "answer", yes: false },
    { op: "start" }, { op: "next" }, { op: "previous" }, { op: "stop" }, { op: "list" },
  ]);
});

test("errors from the bridge reject", async () => {
  const { client } = mk(() => ({ status: 401, body: { error: "unauthorized" } }));
  await assert.rejects(client.next(), /unauthorized/);
});

test("subscribe opens one event stream with token and closes when last leaves", () => {
  const { client } = mk(() => ({ body: {} }));
  const u1 = client.subscribe(() => {});
  const u2 = client.subscribe(() => {});
  const src = FakeES.last;
  assert.equal(src.url, "http://h/events?token=tk");
  src.onmessage({ data: JSON.stringify(state(3)) });
  assert.equal(client.state.index, 3);
  u1();
  assert.equal(src.closed, false);
  u2();
  assert.equal(src.closed, true);
});

test("late subscribers get current state; bad event data reports error", () => {
  const { client } = mk(() => ({ body: {} }));
  const errors = [];
  client.onError((e) => errors.push(e.message));
  client.subscribe(() => {});
  FakeES.last.onmessage({ data: JSON.stringify(state(1)) });
  const got = [];
  client.subscribe((s) => got.push(s.index));
  assert.deepEqual(got, [1]);
  FakeES.last.onmessage({ data: "not json" });
  assert.equal(errors.length, 1);
});

test("fromLocation reads token and bridge", () => {
  const c = ClewClient.fromLocation({ search: "?token=abc&bridge=http://x:1" });
  assert.equal(c.token, "abc");
  assert.equal(c.baseUrl, "http://x:1");
});
