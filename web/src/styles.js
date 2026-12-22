export const CSS = `
:host { all: initial; }
* { box-sizing: border-box; }
.panel {
  position: fixed; z-index: 2147483000; overflow: hidden;
  font: 13px/1.4 system-ui, sans-serif; color: #1c1f26; background: #fff;
  border: 1px solid #c9ced8; border-radius: 10px; box-shadow: 0 6px 24px rgba(0,0,0,.18);
  transition: width .25s ease, height .25s ease, border-radius .25s ease, box-shadow .25s ease;
  display: flex; flex-direction: column;
}
.panel.dragging, .panel.resizing { transition: none; user-select: none; }
.panel.collapsed { border-radius: 16px; cursor: pointer; }
.panel.collapsed:hover { box-shadow: 0 0 0 3px #3b82f6aa, 0 6px 24px rgba(0,0,0,.18); }
.bar { display: flex; align-items: center; gap: 6px; padding: 4px 8px 4px 2px; border-bottom: 1px solid #e3e6ec; flex: none; height: 30px; }
.handle { width: 28px; height: 28px; border: 0; background: none; font-size: 18px; line-height: 1; cursor: grab; color: #555; flex: none; }
.panel.dragging .handle { cursor: grabbing; }
.title { font-weight: 600; flex: 1; white-space: nowrap; opacity: 1; transition: opacity .2s ease; }
.body { display: flex; flex-direction: column; gap: 8px; padding: 8px; min-height: 0; flex: 1; opacity: 1; transition: opacity .2s ease .1s; }
.panel.collapsed .body, .panel.collapsed .title, .panel.collapsed .grip { opacity: 0; pointer-events: none; transition-delay: 0s; }
.panel.collapsed .bar { border-bottom-color: transparent; }
input[type=search] { width: 100%; padding: 4px 6px; border: 1px solid #c9ced8; border-radius: 6px; font: inherit; }
ul { list-style: none; margin: 0; padding: 0; overflow: auto; }
.scenarios { max-height: 96px; flex: none; border: 1px solid #e3e6ec; border-radius: 6px; }
.steps { flex: 1; min-height: 40px; border: 1px solid #e3e6ec; border-radius: 6px; }
li { padding: 4px 8px; cursor: pointer; display: flex; gap: 6px; }
li:hover { background: #eef3ff; }
li.selected, .step.current { background: #dbe8ff; font-weight: 600; }
.step .dot { width: 8px; height: 8px; border-radius: 50%; background: #c9ced8; margin-top: 5px; flex: none; }
.s-done .dot { background: #22a559; } .s-running .dot, .s-animating .dot { background: #3b82f6; }
.s-skipped .dot { background: #999; } .s-adapted .dot { background: #e49b0f; } .s-error .dot { background: #d33; }
.controls, .auto, .ask { display: flex; gap: 6px; align-items: center; flex: none; }
button.act { padding: 4px 12px; border: 1px solid #3b82f6; background: #3b82f6; color: #fff; border-radius: 6px; font: inherit; cursor: pointer; }
button.act.secondary { background: #fff; color: #3b82f6; }
button.act:disabled { opacity: .45; cursor: default; }
.status { color: #555; font-size: 12px; flex: 1; text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ask { background: #fff7e0; border: 1px solid #e8d08a; border-radius: 6px; padding: 6px; flex-wrap: wrap; }
.ask[hidden], .auto [hidden] { display: none; }
.ask .q { flex: 1 1 100%; }
.grip { position: absolute; right: 0; bottom: 0; width: 16px; height: 16px; cursor: nwse-resize; opacity: .6; transition: opacity .2s ease;
  background: linear-gradient(135deg, transparent 50%, #8a93a6 50%, #8a93a6 58%, transparent 58%, transparent 74%, #8a93a6 74%, #8a93a6 82%, transparent 82%); }
`;
