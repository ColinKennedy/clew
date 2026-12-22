import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CollapseController, clampRect, displayRect, filterScenarios, previousDisabled, primaryButton, statusText,
} from "../src/view.js";

const st = (status, extra = {}) => ({ scenario: "s", status, index: 1, steps: [{}, {}, {}], ...extra });

test("primary button is Start then Next then Restart", () => {
  assert.deepEqual(primaryButton(null), { label: "Start", op: "start", disabled: true });
  assert.deepEqual(primaryButton(st("idle", { scenario: null })), { label: "Start", op: "start", disabled: true });
  assert.deepEqual(primaryButton(st("ready")), { label: "Start", op: "start", disabled: false });
  for (const s of ["playing", "animating", "waiting"]) assert.equal(primaryButton(st(s)).label, "Next");
  assert.equal(primaryButton(st("asking")).disabled, true);
  assert.equal(primaryButton(st("done")).label, "Restart");
});

test("previous availability", () => {
  assert.equal(previousDisabled(st("ready")), true);
  assert.equal(previousDisabled(st("playing", { index: 0 })), true);
  assert.equal(previousDisabled(st("playing", { index: 2 })), false);
});

test("scenario search matches all words case-insensitively", () => {
  const names = ["Open a shot", "Review version", "Render shot"];
  assert.deepEqual(filterScenarios(names, "SHOT"), ["Open a shot", "Render shot"]);
  assert.deepEqual(filterScenarios(names, "re sh"), ["Render shot"]);
  assert.deepEqual(filterScenarios(names, ""), names);
});

test("status text", () => {
  assert.equal(statusText(null), "Connecting...");
  assert.equal(statusText(st("playing")), "Step 2 of 3");
  assert.equal(statusText(st("done")), "Done");
  assert.equal(statusText(st("playing", { message: "hi" })), "hi");
});

test("clamp keeps rect in viewport; collapsed shows handle at saved origin", () => {
  assert.deepEqual(clampRect({ x: 900, y: -5, w: 100, h: 900 }, 1000, 600), { x: 760, y: 0, w: 240, h: 600 });
  const d = displayRect({ x: 10, y: 20, w: 300, h: 400 }, true);
  assert.deepEqual([d.x, d.y], [10, 20]);
  assert.ok(d.w < 300);
});

function timers() {
  let id = 0; const pending = new Map();
  return {
    setTimer: (fn) => { pending.set(++id, fn); return id; },
    clearTimer: (i) => pending.delete(i),
    fire: () => { const [i, fn] = [...pending][0] ?? []; if (fn) { pending.delete(i); fn(); } },
    count: () => pending.size,
  };
}

test("collapse after leave delay, cancel on re-enter, click reopens", () => {
  const t = timers(); const changes = [];
  const c = new CollapseController({ ...t, onChange: (v) => changes.push(v) });
  c.pointerEnter(); c.pointerLeave();
  assert.equal(t.count(), 1);
  c.pointerEnter();
  assert.equal(t.count(), 0);
  c.pointerLeave(); t.fire();
  assert.deepEqual(changes, [true]);
  c.handleClick();
  assert.deepEqual(changes, [true, false]);
});

test("no collapse while dragging; resumes after", () => {
  const t = timers(); const changes = [];
  const c = new CollapseController({ ...t, onChange: (v) => changes.push(v) });
  c.setBusy(true); c.pointerLeave();
  assert.equal(t.count(), 0);
  c.setBusy(false);
  t.fire();
  assert.deepEqual(changes, [true]);
});

test("default delay is one second", () => {
  let ms;
  const c = new CollapseController({ setTimer: (_f, d) => { ms = d; return 1; }, clearTimer() {} });
  c.pointerLeave();
  assert.equal(ms, 1000);
});
