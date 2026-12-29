# Map scenario widgets to your UI

Every `action`, `explanation`, `show`, `hide`, `collapse` and `expand` entry in a
layout file names a widget by id. Clew never draws anything. It plans in
those ids, and **your app** turns each id into a real control. So any host
that shows steps on screen needs three things, kept in step with each other:

| Piece | Owned by | Answers |
|---|---|---|
| **Catalog** (`ui_catalog.yaml`) | host, shared with Clew | Which widget ids and element names exist? |
| **Registry** (host code) | host | Which real control is each id, and where does it go by default? |
| **Driver** (`execute` / `observe`) | host | How do I act on, show, hide and report on those controls? |

The catalog is the only piece Clew reads. Lint and authoring previews use
it to reject misspelled ids. Planning and ranking do not need it. Hosts still
should treat it as required: it is the one list that scenario authors, the
linter and your own code all agree on.

The examples use Qt. You can apply the same pattern in any toolkit.

## 1. Write the catalog

List stable widget ids and the named parts inside each. Do not list data
values such as `doc040`. They are slots that scenarios fill from examples.

```yaml ui_catalog.yaml
widgets:
  project_picker:
    elements: [item]          # project_picker/item[<project>]
  file_list:
    elements: [row, filter]   # file_list/row[<file>], file_list/filter
  file_detail: {}             # a widget with no named parts
  version_preview:
    elements: [status_badge, play_button]
```

JSON works too (`{"widgets": {"file_list": {"elements": ["row"]}}}`), and
`widgets` may be a plain list of ids when none has named parts. A target
`widget/element[key]` is valid when `element` is listed. Check scenarios with
`clew lint scenarios --catalog ui_catalog.yaml`, or `Catalog.load(...)` in a test.

Treat ids as an API. Renaming one breaks every layout file that uses it.

## 2. Register one control per id

Keep the registry next to the catalog and load the same file, so the app
cannot offer an id the linter rejects. This one gives each id a default dock
area and an optional panel to tab with. A layout file's `next_to` hint wins
when it is present, and these defaults cover everything else.

```python ui_registry.py
"""Register the app's panels from the widget catalog."""

from dataclasses import dataclass

from clew import Catalog

CATALOG = Catalog.load("ui_catalog.yaml").widgets  # id -> element names


@dataclass(frozen=True)
class PanelSpec:
    """Where one panel opens by default."""

    id: str
    default_area: str             # "left" | "right" | "top" | "bottom"
    tab_with: str | None = None   # tab beside this panel when it is open


SPECS = [
    PanelSpec("project_picker", "left"),
    PanelSpec("file_list", "left"),
    PanelSpec("file_detail", "top"),
    PanelSpec("version_preview", "top", tab_with="file_detail"),
]

drift = {spec.id for spec in SPECS} ^ CATALOG.keys()
assert not drift, f"catalog and registry disagree: {sorted(drift)}"
```

The last two lines catch drift as soon as the module is imported.

## 3. Hook ids to Qt widgets

In Qt, a panel is usually a `QDockWidget`. Give each one an `objectName`
equal to its id, and name the inner controls after the catalog's elements.
Your driver can then find any target by id and report what is really shown.

```python qt_shell.py
"""Show and observe catalog panels as Qt docks."""

from clew import ObservedState
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QMainWindow
from ui_registry import SPECS

AREAS = {
    "left": Qt.DockWidgetArea.LeftDockWidgetArea,
    "right": Qt.DockWidgetArea.RightDockWidgetArea,
    "top": Qt.DockWidgetArea.TopDockWidgetArea,
    "bottom": Qt.DockWidgetArea.BottomDockWidgetArea,
}


class Shell(QMainWindow):
    """Main window that holds one dock per panel."""

    def __init__(self) -> None:
        """Create a hidden dock for each registered panel."""
        super().__init__()
        self.specs = {spec.id: spec for spec in SPECS}
        self.panels: dict[str, QDockWidget] = {}
        for spec in SPECS:
            dock = QDockWidget(spec.id.replace("_", " ").title(), self)
            dock.setObjectName(spec.id)  # the catalog id
            dock.setWidget(QLabel(spec.id))  # your real content goes here
            self.addDockWidget(AREAS[spec.default_area], dock)
            dock.hide()
            self.panels[spec.id] = dock

    def show_panel(self, widget_id: str, next_to: str | None = None) -> None:
        """Show a panel, tabbed beside another one when possible."""
        dock = self.panels[widget_id]
        anchor = self.panels.get(next_to or self.specs[widget_id].tab_with or "")
        if anchor is not None and not anchor.isHidden():
            self.tabifyDockWidget(anchor, dock)  # or splitDockWidget to sit side by side
        dock.show()

    def observe(self) -> ObservedState:
        """Report which docks are showing."""
        # Read the live widgets each time. Never report what you last asked for.
        shown = frozenset(name for name, dock in self.panels.items() if not dock.isHidden())
        return ObservedState(visible=shown)


app = QApplication.instance() or QApplication([])
shell = Shell()
shell.show_panel("file_detail")
shell.show_panel("version_preview")  # tabbed with file_detail by default
assert shell.observe().visible == {"file_detail", "version_preview"}
print(sorted(shell.observe().visible))
```

Your driver's `execute` then reads the step:

- `step.action_target.widget` and `step.action_target.element_address` pick the control to act
  on. Raise a `DriverError` for anything the catalog does not list.
- `step.changes` holds `WidgetChange(kind, widget, next_to)` entries. Apply
  them in order. `show` calls `show_panel(widget, next_to)`. Check pins first.
- `step.look_target` is the control to highlight.

A panel that is folded rather than closed belongs in both `visible` and
`collapsed`. [The first lesson](README.md) shows the full driver.

## Adoption checklist

1. Write `ui_catalog.yaml` with every id and element a scenario may use.
2. Register one control per id, with a default spot. Check it against the catalog.
3. Give each control the id as its `objectName` (or your toolkit's equivalent),
   and name inner controls after catalog elements.
4. Implement `execute` and `observe` over that registry.
5. Run `clew lint scenarios --catalog ui_catalog.yaml` in CI.
