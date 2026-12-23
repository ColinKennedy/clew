# Individual chat commands in QMLTest

The existing QMLTest comparator can send “pick ORBIT from the projects view”,
“click sh0060”, and “select the latest version” as three separate messages.
It records the resulting selections and wall time. It does not record the
tokens or dollar cost of either route. The earlier latency benchmark uses
separate cases and cannot answer this multi-turn question.

Use a fresh QMLTest window and agent session for each route. Check the actual
project, shot and latest version, and record whether the A2UI agent produced
a surface on each turn. Count all AI calls, including any ClewKit planning
or fallback calls. Distinguish zero usage from unavailable usage. Report
cost at a stated rate or from the provider when available.

## Measurement and decision

Extend `qml_test/checks/compare_chat_commands.py` and keep it on the normal
QMLTest Chat entry point. The ACP prompt recorder distinguishes a local turn
from an AI prompt with missing usage. Claude reports per-prompt tokens and
cumulative session cost. Summing the last cost from each session keeps an
earlier turn from being counted twice. The offline tests in
`qml_test/tests/test_chat_comparison.py` verified that the three guided
messages reach the expected record with zero prompts, that chat and planning
usage are combined, and that missing fields remain missing. Run
`uv run pytest -q tests/test_chat_comparison.py tests/test_acp_client.py`
from QMLTest.

One live run used Claude Sonnet 4.6 through Claude ACP 0.119.2. Both routes
began on the same QMLTest layout with Projects visible and no selections.
Both selected ORBIT, `ORBIT_sh0060` and `ORBIT_sh0060_comp_v002` in order.
Full A2UI rendered in Chat after each message. It recovered from an invalid
shot target on the second turn. Neither route needed user review.

| Route | Correct end state | Wall time | ACP prompts | Tokens | Estimated USD |
|---|---|---:|---:|---:|---:|
| ClewKit individual commands | Yes | 0.579 s | 0 | 0 | $0.00 |
| Full A2UI | Yes | 73.568 s | 3 | 493,577 | $0.4000 |

| Message | ClewKit | Full A2UI | A2UI tokens | A2UI estimated USD |
|---|---:|---:|---:|---:|
| pick ORBIT from the projects view | 0.035 s | 54.950 s | 147,010 | $0.2642 |
| click sh0060 | 0.520 s | 8.720 s | 189,520 | $0.0728 |
| select the latest version | 0.024 s | 9.899 s | 157,047 | $0.0630 |

The timer includes lazy agent startup in the first turn that needs it,
tool calls, and UI execution. It excludes window and search-index setup.
The A2UI token count comprises 23 uncached input, 452,153 cache-read,
39,650 cache-write and 1,751 output tokens. The USD figures use the
adapter's cumulative estimate and the change during each turn. A single cold run measures this interaction and does not
establish typical latency or cost. Repeat the test with an already-installed
adapter and fresh sessions to measure variability or isolate startup.

From the QMLTest root, save selections, turn timing and raw usage with:

```powershell
uv run python checks/compare_chat_commands.py --agent claude --model claude-sonnet-4-6 --timeout 120 --output .local/three-chat-comparison-usage.json
```
