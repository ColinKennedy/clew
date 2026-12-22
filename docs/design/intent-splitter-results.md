# Intent splitting and matching results

The [follow-up study](fast-path-plan.md) kept all 38 previous local successes and
recovered four more. It records the remaining failures and includes the new replay instructions.

The experiment asks whether deterministic splitting can lower host response time while preserving the correct UI path and declining unsupported actions. It measures text splitting and extraction, matching individual intents to curated steps, and executing through ClewKit and offscreen QML.

## Splitting, spelling, and extraction

On the 79-request clean split holdout, the exact output rates were 94.9% for rules, 93.7% for typo-tolerant rules, 92.4% for spaCy, 91.1% for embedding-assisted rules, 26.6% for naive punctuation splitting, and 5.1% for the recorded Gemma baseline. Exact comparison requires the original wording. Gemma also rephrased into capability labels, so the exact-text score measures fidelity and boundary selection together.

On 749 generated typo variants, typo-tolerant rules reached 92.1% exact output and 99.5% identifier preservation. Plain rules reached 70.4% exact. On heavily damaged requests, the two scored 90.7% and 48.0%, respectively. On the same 160 variants recorded for Gemma, typo-tolerant rules kept the intended count, verb, and identifiers on 95.6% of requests compared with 17.5% for Gemma. The rules beat Gemma on 125 requests by that measure and lost on zero.

The rules extractor produced an exact verb, object, value, and identifier record on 100% of 68 clean holdout intents and 99.2% of 709 damaged holdout intents. The first-word baseline reached 5.9% and 3.4%. The rules extractor's median was about 0.04–0.05 ms per intent. Extraction and step selection are separate outcomes.

The spelling fixer corrected 1,071 of 1,769 damaged tokens (60.5%) in the generated holdout. It made two wrong corrections, including `wnat` to `want` where the intended word was `what`. It changed no undamaged tokens on that set and corrected none of the 83 deliberately damaged identifiers in the identifier test.

## Matching individual intents

This benchmark uses a scenario index and per-intent gold labels. It skips planner chaining and UI state. Percentages in the two matcher columns are direct supported-step accuracy. An ASK counts separately.

| Frozen holdout | Supported intents | N-gram gates | Flex | Unsupported intents run, N-gram / Flex |
|---|---:|---:|---:|---:|
| Clean | 141 | 98.6% | 98.6% | 0 / 0 of 23 |
| Near misses | 19 | 100.0% | 100.0% | 1 / 0 of 41 |
| Generated typos | 1,111 | 95.3% | 95.4% | 0 / 0 of 179 |
| Hidden paraphrases | 112 | 27.7% | 25.0% | 1 / 0 of 41 |

The hidden paraphrase set contains 125 requests and 153 graded intents. Flex matched 28 of the 112 supported intents directly and offered the correct step in 18 more confirmations. A frozen combination of WordNet path similarity and maximum similarity to a step's full phrasings raised correct confirmations from 18 to 25, reduced wrong confirmations from 8 to 3, and sent 5 unsupported intents to confirmation versus 4 with Flex. Direct matches stayed at 28 and unsupported auto-runs stayed at zero. A confirmation is an opportunity to recover, separate from an observed successful run.

The development set showed the same pattern. WordNet and whole-intent similarity combined raised correct paraphrase confirmations from 13 to 18 while direct accuracy stayed at 63.4%. Replacing BGE-small with MiniLM at the frozen thresholds lowered direct paraphrase accuracy to 36.6%. MiniLM slightly edged BGE-small on the fixed-pair verb diagnostic (AUC 0.767 versus 0.763), which illustrates why we used step accuracy and wrong executions to select the operating point. The other tested embedding models also failed to show a clear diagnostic advantage over BGE-small.

In a leave-one-source-case-out simulation using 36 genuinely confirmable development phrases, accepting their verbs as synonyms raised direct paraphrase step accuracy to 76.1%, with four wrong supported matches versus two for Flex. Phrase-based memory reached 64.8% and ran one unsupported typo intent. The optimistic pool of 2,050 gold phrase pairs reached 81.7%, with an unsupported near miss and an extra execution. These were simulations. No confirmation memory was enabled in the QML comparison.

## QML evaluation

The arms use the same 151 requests, screen fixtures, and index. A supported request counts as correct when the expected path completes and its end-state checks pass. A clean refusal leaves the observed state unchanged and runs no step. The strict Flex score includes an ASK on an unsupported request as a clean refusal when nothing runs. The separate confirmation score uses the expected path to simulate the user's answer. A wrong execution is a request with a recorded curated execution and an incorrect result. The itemizer and replay were timed separately, so the combined latency is a per-request estimate.

The earlier Gherkin fixture runs give the following comparisons.

| Itemizer and planner | Supported correct / 75 | Clean refusals / 76 | Unsupported ran UI |
|---|---:|---:|---:|
| Gemma, original planner | 72 | 62 | 13 |
| Gemma, n-gram gates and capability checks | 54 | 68 | 8 |
| Gemma, n-gram gates | 54 | 65 | 10 |
| Code, no checks | 48 | 0 | 44 |
| Code, capability checks | 4 | 76 | 0 |
| Code, n-gram gates and capability checks | 3 | 76 | 0 |
| Code, n-gram gates | 25 | 72 | 2 |
| Code without spelling correction, n-gram gates | 25 | 72 | 2 |
| Code, Flex | 33 | 75 | 0 |
| Code, Flex with simulated confirmation | 36 | 75 | 0 |

Spelling correction changed two itemizer outputs among the 151 requests. The replay with and without it produced identical paths, refusals, and end-state outcomes under the n-gram gates.

The live itemizer uses the host's ACP adapter and the grounded prompt used for Gemma, with an extra instruction to preserve unsupported clauses. The Claude Sonnet smoke test completed five requests. The full Claude launch and its retry stopped at the provider's five-hour usage limit before the first new result, so the measured live provider is Codex `gpt-6.2-sol`.

The hybrid routes single-intent requests with a Flex PASS and confidence of at least 0.78 to code. It sends all other requests to the same itemizer and capability checker as the live-provider baseline. The rule was frozen with 446 of 1,572 development requests routed to code and no wrong development outcomes among those 446. The original confidence-only rule still missed a clause from a damaged compound request at confidence 1.0. Restricting the fast path to one returned intent reduced that exposure.

| Configuration | Supported correct | Clean refusals | Wrong executions, supported / unsupported | Silent unsupported | Median / p90 | Live ACP itemizer calls |
|---|---:|---:|---:|---:|---:|---:|
| Gemma, original planner | 72/75 | 62/76 | 3 / 13 | 1 | 0.87 / 1.14 s | — |
| Codex, original planner | 73/75 | 76/76 | 1 / 0 | 0 | 13.29 / 16.44 s | 151 |
| Codex, Flex | 54/75 | 75/76 | 9 / 0 | 1 | 13.31 / 16.52 s | 151 |
| Code, Flex strict | 33/75 | 75/76 | 6 / 0 | 1 | 0.068 / 0.138 s | 0 |
| Hybrid, Code + Codex | 69/75 | 75/76 | 5 / 0 | 1 | 12.96 / 15.67 s | 123 |

| Cohort | Codex correct / supported | Hybrid correct / supported | Clean refusals, Codex / hybrid |
|---|---:|---:|---:|
| Core | 16/16 | 16/16 | No unsupported requests |
| Existing fixtures, including core | 62/63 | 58/63 | 64/64 / 63/64 |
| Blind fixtures | 11/12 | 11/12 | 12/12 / 12/12 |

The hybrid routed 28 requests (18.5%) to code. That route's median was 125 ms, and it produced 22 correct results out of those 28 requests. Five ran wrong or partial supported paths and one unsupported request silently did nothing. Four of those five supported requests ran correctly through the full Codex arm. The other failure, moving the animation task to pending review, ran only the selection step in both arms.

The hybrid reduced estimated median latency by 0.33 s (2.5%) and p90 by 0.77 s (4.7%). It would have used 2,378,283 of the provider's reported tokens, including cached and reasoning tokens, versus 2,920,831 for full Codex. The hybrid reused the recorded Codex splits, so it made no additional model calls during replay. Those token counts represent the calls each policy would use for these inputs.

Codex recovered requests whose boundaries the code splitter already got right. It turned “Add a comment about the camera work” into an add-note intent and “Kick off a review job for this shot” into a submit-review-job intent. It also recovered an actual split failure, “What frames does sh0040 cover? Pull it up”, by returning an open-shot intent followed by a read-frames intent. In the other direction it kept “Print the shot list” and “Play the trailer” intact, and the planner declined both. Gemma had rewritten those into supported UI actions. This comparison includes both the provider change and the added instruction to preserve unsupported clauses.

Holding the matcher fixed at Flex, Codex's itemization improved supported successes from 33 to 54. With the same Codex itemization, the original planner completed 73 supported requests. Both stages contributed to the accuracy gap.

Full Codex gave the highest accuracy on this suite. The hybrid saved 28 calls and traded four correct workflows and one clean refusal for a 0.33 s reduction in median time. High confidence on the per-intent verb and object scores failed to predict the correct UI path for several eligible paraphrases. Evaluate any revised fast path against an independent QML cohort before relying on it.

## Live Judge, GapFiller, and TurnClassifier

With the live Codex plugins enabled, Flex repeated the code-only scores across all 151 requests. Diagnostic counters recorded zero Judge, GapFiller, and TurnClassifier calls. Flex decides which steps are eligible before the Judge, checked plans block unsupported intents before the GapFiller, and these requests start with a fresh session. Confirmation replies use the explicit yes/no path. This arm measures which requests reach the plugins under the frozen configuration.

The existing live host gap test passed separately with Codex and the frozen scenario snapshot. It verified that a request rendered a custom checklist in chat and continued to the next curated step with the expected shot and version selected. It exercises the host's gap path under a different planner configuration.

## Deterministic fast-path follow-up

This round made zero live model calls. It reused deterministic splitting, required all clauses to be accounted for, and tested local evidence for automatic execution. Unsupported and uncertain requests were left unresolved. Preservation of the input clauses, capability selection, and completion of the expected QML path were scored separately.

The local classifier uses BGE-small embeddings and character trigrams over labeled development intents, including unsupported near misses. It predicts a declared capability or abstains based on the score and the gap to the nearest competing label. Its thresholds were set by excluding each normalized development utterance from its own nearest-neighbor search. At the conservative operating point it correctly selected 30 of 231 unique development utterances with zero incorrect selections. On the hidden paraphrase set it accepted 22 of 112 supported intents correctly and accepted zero unsupported intents. The authoring templates additionally recognize literal capability examples and can carry typed identifiers or an explicitly modeled free-text payload through to the planner.

On the same 151-request QML regression suite, a request routed to code counted as a success only if the expected path and end-state checks passed.

| Deterministic admission rule | Routed | Exact QML successes | Wrong or incomplete supported paths | Unsupported UI runs | Routed median |
|---|---:|---:|---:|---:|---:|
| Original hybrid's code route | 28 | 22 | 5 | 0 | 125 ms |
| Flex confidence plus complete clause coverage | 37 | 30 | 6 | 0 | 106 ms |
| Flex plus the selected step's own verb and scope checks | 16 | 16 | 0 | 0 | 127 ms |
| Authored examples and action templates only | 4 | 4 | 0 | 0 | 67 ms |
| Local classifier and authored templates | 21 | 21 | 0 | 0 | 74 ms |
| Combine the exact-verb and local classifier routes | 29 | 29 | 0 | 0 | 127 ms |
| Also allow broader local classifier and Flex agreement | 38 | 37 | 1 | 0 | 133 ms |

The original hybrid and clause-coverage routes each also admitted one unsupported request that silently did nothing. The 38-request version admitted no unsupported requests. Its single strict path mismatch was the same pending-review fixture that counted against full Codex. The task was already pending review at the start, and the tracker deliberately skipped the status change. In a separate replay with the task explicitly in progress, both routes executed both expected steps and reached pending review. The original strict scores stay intact.

The combined rule and the broader agreement variant each completed the same seven of ten supported requests on a fresh 20-request challenge set. Both deferred the other three supported requests and all ten unsupported or retracted requests, with no wrong or partial execution. The broader variant's routed median was 199 ms. The challenge also verified two-step requests, an authored comment paraphrase, and free-text payload preservation. It is a small challenge set designed for this follow-up.

The results support keeping splitting local and allowing automatic execution where the capability evidence agrees. On this regression suite the broader deterministic route covered roughly one quarter of requests. The remaining requests still need bounded candidate judging, clarification, or gap filling. This round measured automatic execution only and left those follow-up paths unresolved.

## Reproduction

The [local routing benchmark](../../benchmarks/splitter/fast_path/) includes the frozen rules, challenge requests and measured results. It uses the experimental capability API in the sibling `clewkit-investigate-splitter/src` worktree. Put that directory and the ClewKit repository root on `PYTHONPATH`, use the study environment with the cached BGE-small model, wordfreq and lemminflect, and set `CLEW_SCENARIOS` to the snapshot's scenarios directory. Run `python -m benchmarks.splitter.fast_path.run SNAPSHOT FEATURES... --output decisions.json` with the snapshot containing both scenarios and index. This generates the routing decisions for the QML replay. The benchmark marks deferred requests with an unresolved placeholder. Count only rows labeled `fast` when measuring automatic execution.

The text benchmark is in [benchmarks/splitter](../../benchmarks/splitter). The scoreboard uses the snapshots under `host-investigate-parity/.local/splitter-e2e-20261220-145245`, `splitter-e2e-flex-20261220-155325`, and `splitter-claude-hybrid-20261220-161539`. The last directory contains the checkpointed ACP itemizer, the frozen hybrid router, the QML replay scripts, and `scoreboard.json` with per-cohort metrics, observed wrong paths, and per-case differences. Those worktrees contain pre-existing experimental changes. The benchmark does not modify their tracked runtime sources.

The deterministic follow-up uses `authored_router.py`, `prototype_router.py`, and the `make_direct_ablation.py`, `make_local_combined.py`, and `make_consensus.py` scripts in the last snapshot directory. Per-request results are under `qml-direct-ablation`, `qml-local-combined`, `qml-local-consensus`, and `qml-fast-challenge-consensus`. The status-transition replay is under `qml-pending-transition`.
