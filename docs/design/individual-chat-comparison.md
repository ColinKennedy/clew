# Individual chat commands

The earlier latency benchmark measures independent requests. This comparison
asks how ClewKit and full A2UI handle three separate messages in the same
session, where each subsequent selection depends on the previous one.

## Measurement

One live run used Claude Sonnet 4.6 through Claude ACP 0.119.2. Both routes
began with the Projects view visible and no selections.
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
adapter's cumulative estimate and the change during each turn.

The results cover one cold run. To measure variability, repeat the same
messages from the same initial state with a fresh session for each route.
Check the selected record after each message, count planning and fallback
calls, and record missing usage separately from zero usage. Measure adapter
startup separately to compare steady-state timings.
