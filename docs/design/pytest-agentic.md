# Collect agent attempts in pytest

An app author wants to rerun just the orange guidance attempt for the second
example of open_shot. Headless discovery already splits Examples rows, but
the evaluation runner returns a list after running the selected combinations.
The host currently has to implement pytest collection itself.

Success means Python discovery and pytest collection agree on stable IDs,
collection needs no agent or app, and selecting one ID runs and grades just
that attempt. Keep pytest optional and reuse the replay and grading contracts.

The first plugin test collected 36 IDs from one plain scenario and two
outline rows across six modes and two repeats. Selecting the second orange
attempt for the last row ran one test. The first privacy checks missed the
dynamically called pytest hooks until we listed them in the public interface.
Both checks then passed.

## Decision

Ship explicit plugin loading with the pytest extra. An automatic pytest
entry point would load ClewKit in unrelated test suites too. The host still
supplies the session, so collection never needs credentials or an LLM.
[Discovery tests](../../tests/test_pytest_plugin.py) cover matrix IDs and
selection. [Telemetry tests](../../tests/test_telemetry.py) exercise grading.

A clean Python 3.11 wheel install discovered three rows without pytest.
Adding the pytest extra passed all six tests in test_testing.py and
test_pytest_plugin.py. The first tutorial check caught import formatting
and showed why running a test file as a script was insufficient. The
[docs check](../../tests/test_docs.py) now invokes both test runners.
These checks use stand-ins and do not measure a live agent's performance.

The first [Windows matrix run](https://github.com/ColinKennedy/clewkit/actions/runs/50967361977)
selected Python 3.15.3 for stable. ONNX Runtime 1.32.0 had no compatible
distribution, so installation stopped before pytest. Check syntax on the
latest stable interpreter and fall back to 3.14 for tests only on that
specific install error. A compatible lock automatically restores the full
stable run. Keep 3.11 and 3.12 strict.
