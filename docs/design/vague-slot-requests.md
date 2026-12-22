# Requests that leave a slot to someone else

**Update after the [five experiments](delegated-requests.md).** The exact
request below now completes from a blank host screen. ClewKit keeps
the reviewed steps and asks the host's GapFiller to choose a real shot.
the host uses its own records for that choice. The sentence worked in
[22 chat trials](delegated-requests.md#the-reported-sentence-in-chat)
without a model call. The [tutorial](../planning.md#let-the-app-choose-a-record)
shows how to do this without adding a rule to the feature file.

## What happened in the original run

In host, the request "I want you to pick a shot, any shot, and open its
latest version" took about 11 seconds. A scenario covers it: "Open a shot
and review its latest version" (`scenarios/open_shot.feature`). The time went
to a Claude round trip, even though a curated plan exists.

The request took this path:

1. The phrase matcher (`clew.phrases`) found nothing. It matches only the
   `# example:` lines under each step, not scenario titles. None of those
   lines covers this wording.
2. Even with a matching example, the matcher needs a real value for
   `<shot>`, such as `sh0040`. On purpose, it never picks a value. "A shot"
   and "any shot" ask someone to choose, so the request cannot match.
3. With no match, `Planner.plan_request` falls back to the itemizer. host
   sets no local model (`CLEW_LLM_URL`), so its ACP Claude agent is the
   itemizer (`host/acp/runtime.py`). That call is the slow part. A judge
   call to the same agent may follow when the top candidates are close.

The run was not traced, so the exact split of the 11 seconds is unknown.

## Why it matters

- **The design already asks for this.** AGENTS.md says that when a strong
  match is missing one requirement, clewkit keeps the step and hands only
  the missing requirement to the AI. Here the only missing piece is "choose
  a shot". Instead, the AI was asked to split and plan the whole request.
- **The GapFiller never ran.** It only runs while a plan is being carried
  out and a step is missing something. This request failed earlier, at
  matching, so the narrow gap never existed.
- **Cost and speed.** A request that only leaves a choice open pays for a
  full AI split, and often a judge call, instead of one small fill or a
  question to the user.
- **Reproducibility.** The AI split can differ between runs, so the same
  request can produce different plans. Planning locally and filling only
  the slot keeps the curated steps the same every time.
- **Authoring cost.** Without a fix, authors would need an example line for
  every vague wording ("a shot", "any shot", "some shot", "one of the
  shots"), and it still would not match, because the slot has no value.

## Original proposal

1. Let example phrases accept vague references ("a shot", "any shot",
   "one of the shots") for a slot and treat them as an unbound slot.
2. Plan the matched steps locally, with no model call.
3. Report the unbound slot the usual way (`Proposal.unbound`), and fill it
   by asking the user or by sending the GapFiller only the needed fact, for
   example "make a shot selected".
4. Check the observed state afterwards, as with any other gap.

## What the experiment settled

- A user who names a record keeps that exact choice. When the user asks
  the app to choose, the host can suggest IDs or ask for them. A host
  that provides only `fill` can select a record and let ClewKit verify it.
- “A shot”, “any shot”, “some shot” and “one of the shots” work when
  the existing step uniquely describes selecting one shot. “Every shot”
  or “any shot except sh0040” needs more information.
- `Session.propose` leaves the choice open. A user can type the project
  and shot in either order. An example value never supplies this choice.
- A detour to a different record pauses dependent work. Restore the
  selected record or replan. A jump cannot bypass a missing choice.
