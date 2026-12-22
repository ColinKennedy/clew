# External-save workflow

From the repository root, start the reference host.

```powershell
uv run python -m examples.external_save.host ./external-save-work
```

Open the loopback URL printed in the terminal. Select an asset and choose **Open
asset**. The workflow navigates to it and opens the Blender step. Save the model
from the fake Blender control and then save the texture from the fake Photoshop
control. The final step records the edit and both file paths in `assets.sqlite3`
under the workspace.

**Refresh mode** defaults to Manual. Click **Refresh** after a save to check for
it. Polling checks every second. Server events receive save notifications from
the demo's SSE stream and refresh on receipt. Each mode verifies the file in the
current asset's unique edit directory. By default, readiness enables **Continue**,
which proceeds on click. **Continue automatically** accepts future resume
offers produced by refresh.

**Skip wait** skips the walkthrough's explicit wait row. Photoshop still
requires the model file and registration still requires the texture file.
You can open chair and table edits at the same time. The plan buttons show each
edit's readiness and switch which plan may drive the shared UI. Refresh checks
both edit directories. Continuing from a ready plan requires focusing it first.
The demo uses the shared wait coordinator for readiness and execution ownership.

Pass `--blender PATH` or `--photoshop PATH` to launch a locally installed editor
for that step. Save each completed document to the exact path displayed in the
browser. For a file written in stages, save to a temporary name and rename once
the write is complete. The editor binaries and source assets are supplied by the
user. The reference host passes the edit folder as the working directory and
registers finished file paths, so authoring and applying the texture remain user
actions.

Run the transport and SQLite regression with the standard library runner.

```powershell
uv run python -m unittest discover -s tests -p test_external_save_host.py -v
```
