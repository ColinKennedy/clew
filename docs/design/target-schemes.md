# Naming widgets by where they are defined (design notes)

The owner's notes, kept close to their own words. Prose and sketches only: `tests/test_docs.py`
skips `docs/design/`. Status and decisions are at the end.

## Why

- A widget registry (`catalog.py` + `catalog.json`) next to the sidecars that name widget ids is a
  lot of duplication for little gain, when everything listed is just a Python class or a QML file
  anyway. Refer to the code directly and enforce it statically.
- If widgets are defined by Python namespace, a static linter can fail when the path is not
  reachable by import.
- clewkit will be used for more than Qt/QML (React and JavaScript at minimum), but most likely it
  stays a Python API. So the core must not assume Qt.
- Where the definition already lives in a `.qml` file, there is no point in a parallel Python class.
  `clewkit[qtpy]` gets an adapter that treats QML files as importable, the way Python classes are.

## What a sidecar says

- Scheme-less `foo.bar.Fizz` is a Python class. `python:foo.bar.Fizz` says the same explicitly.
- `qml:<project-relative path>#<widget>/<element>[key]`, for example
  `qml:qml/Panels.qml#shot_list/row[<shot>]`. The path is relative to the *project* root (the
  nearest `pyproject.toml`, or `--root`), not the git root.
- A top-level `widgets:` map gives short aliases so the long paths are written once:

```yaml
widgets:
  shot_list: qml:src/host/qml/ShotList.qml#shot_list
  tasks: host.widgets.tasks.TaskList
start: [shot_list]
steps:
  pick-shot:
    blue: shot_list/row[<shot>]
```

- The alias is also the short id used at runtime, so observed state and drivers keep stable ids.

## How lint finds them

- `clew lint` reads the part before `:`, looks up a handler for that scheme, and the handler (for
  `qml`, in `clewkit[qtpy]`) does the checking. Handlers register under the `clewkit.schemes`
  entry-point group, so other hosts bring their own.
- Output is standard vimgrep: `file:line:col: message`. Line and column are optional; the relative
  file path is not. One line per location (no `8,14`): a duplicate is reported once at each place.
- QML is parsed with tree-sitter-qmljs. Allow more than one widget per file; do not split files
  just to satisfy the tool.
- Any `#` fragment must be a statically queryable `objectName`: a string literal, unique among its
  siblings. Computed names are errors.
- Elements are found by following component types, matching QML expectations: the widget's type
  resolves to a file, whose objectNames (and those of its base types) are its elements.
  `ShotList.qml` is a `ListPanel` and adds `filter`; `row` comes from the base.

## Cost of the QML route

- The shared `WorkflowPanel.qml` set element names with ternaries on `panelId`, which a static
  check cannot read. Each widget now has its own small file with literal names, and the shared
  panel takes a row delegate and header/footer slots.

## Status and decisions

- Done in clewkit: `schemes.py`, `pyscheme.py`, `qml.py`, `widgets:` aliases in the loader,
  `--root` and `--import-path` on `clew lint`, warnings kept apart from errors.
  Tests: `tests/test_qml_scheme.py`, `tests/test_python_scheme.py`.
- Done in host: one QML file per widget, `catalog.json` removed (element names are read from the
  QML), `widgets:` added to all 11 sidecars.
- Decided: Python is checked with `ast` and nothing is imported (lint stays Qt-free); an
  unresolvable type or base class is a warning, not an error; aliases name widgets, never elements.
- Open: a reverse check (QML `objectName`s no sidecar uses); a widget's elements currently include
  its base's (`list`, `blueTip`, `orangeTip`), which is looser than the old catalog; dock area and
  tab defaults still live in Python (`catalog.py`).
