# approval-loop

[![CI](https://github.com/cemre-akkaya/approval-loop/actions/workflows/ci.yml/badge.svg)](https://github.com/cemre-akkaya/approval-loop/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://pypi.org/project/approval-loop/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Agent frameworks end the story at *"the LLM called a tool."* That is the easy half. The hard half is everything a real operator needs before they let an LLM touch a production system:

1. **The action must be reviewable before it happens.** A queue, not a callback.
2. **The reviewer needs evidence, not prose.** Structured data points they can check in ten seconds.
3. **The action must be undoable.** A registered inverse that replays captured pre-state — not "the model can call a delete tool."
4. **The agent must not be able to propose things the system cannot do.** The gap between what the model says and what the code implements is where trust dies.
5. **Somebody must measure whether the accepted actions helped**, and feed that back.

LangChain, LlamaIndex, and provider function-calling loops solve *dispatch*. None of them ship an approval queue with lifecycle states, a registered inverse per action, an evidence-pack format, dedup against rejected work, or a way to audit whether the agent's vocabulary matches the executor's capability. Teams rebuild all five, badly, every time.

`approval-loop` is that missing layer. It is deliberately **not** an LLM framework: it never imports a provider SDK, never owns your prompt, never manages memory. It owns the contract between *"an LLM suggested something"* and *"the system changed."*

```
observe()  ->  Finding[]
                  |
                  v
       LLM proposal generation   (prompt is GENERATED from the registry)
                  |
                  v
   vocabulary check -> param-schema check -> self-eval -> dedup
                  |
                  v
          ApprovalQueue (pending)  <---- human decides
                  |  approved
                  v
      Dispatcher -> handler(params) -> (before_state, after_state)
                  |
                  v
     OutcomeStore  <---- measure(t + N days) ----> next prompt's "learned patterns"
                  |
                  v
             undo(proposal_id)   replays the registered inverse
```

## The 60-second example

`pip install approval-loop` — no services, no credentials, and any `Callable[[str], str]` works as the LLM (below, a stub).

```python
import json
from approval_loop import (ActionRegistry, ActionResult, Context, Decision,
                           Dispatcher, MemoryBackend, ParamSchema, PromptBuilder, generate)

registry = ActionRegistry()

@registry.register(
    "attach_item_to_shelf",
    description="Attach a catalog item to a shelf so it appears in that shelf's listing.",
    params=ParamSchema(required=["shelf_id", "item_id"],
                       types={"shelf_id": (int, str), "item_id": (int, str)}),
    example={"shelf_id": 4021, "item_id": 88117},
    reversible=True,
)
def attach(params, ctx):
    before = {"attached": ctx.client.is_attached(params["shelf_id"], params["item_id"])}
    if before["attached"]:
        return ActionResult(before, {"skipped": True})
    link_id = ctx.client.attach(params["shelf_id"], params["item_id"])
    return ActionResult(before, {"attached": True, "link_id": link_id})

@registry.inverse("attach_item_to_shelf")
def undo_attach(before, after, ctx):
    if not after.get("skipped"):
        ctx.client.detach_link(after["link_id"])

registry.validate()   # reversible-without-inverse fails HERE, not at 3 a.m.

prompt = PromptBuilder(registry).build(
    domain_context="A storefront with curated shelves.",
    findings=[{"finding": "trending item absent from shelf", "resource_id": 88117}],
)
queue = MemoryBackend()
result = generate(prompt, llm=my_llm, registry=registry, queue=queue, topic="shelf")

proposal = queue.list()[0]                       # a human reads the evidence pack...
queue.decide(proposal.id, Decision.APPROVE, by="me")

dispatcher = Dispatcher(registry, queue, Context(client=my_client))
dispatcher.drain_once()                          # ...and only then does anything execute
dispatcher.undo(proposal.id)                     # replays the registered inverse
```

Runnable end-to-end version (with the stub LLM): [`examples/shelf_demo.py`](examples/shelf_demo.py).

## Agent honesty auditing

The most useful command in this repo answers a question almost nobody asks: **if a human approved everything in the queue right now, what fraction would actually change the world?**

```
$ approval-loop --app my_app audit --format md

## Coverage audit — 2031-02-14T09:12:00Z
Effective coverage: 21/94 actions (22.3%) across 47 proposals, 4 topics.

| topic   | proposals | actions | executable | unregistered | param mismatch | dup |
|---------|----------:|--------:|-----------:|-------------:|---------------:|----:|
| shelf   |        22 |      41 |          9 |           26 |              6 |   3 |
| listing |        15 |      33 |          8 |            0 |             25 |   1 |

### Unregistered action types (agent proposes, code cannot execute)
| type              | actions | topics |
|-------------------|--------:|--------|
| merge_shelves     |      14 | shelf  |
```

Coverage is the honesty metric for an agent. A system that proposes forty things and can execute four is lying to its operator — and until you measure it, the lie is invisible, because the UI still says "approved." The audit cross-references every queued action against the handler registry (implemented vs. invented) and every param dict against its schema (executable vs. crash), and flags duplicates, contradictory pairs, and reversibility gaps.

Wire it into CI with `--fail-under`:

```yaml
- run: approval-loop --app my_app audit --fail-under 0.8
```

A PR that adds proposal-generating logic without the matching handler now fails the build.

## The registry generates the prompt

The load-bearing design decision: handlers are the source of truth, and the LLM's action vocabulary is **rendered out of the handler registry** at prompt-build time.

```python
prompt_section = registry.render_prompt_section()   # not a hand-written constant
```

- Delete a handler and it vanishes from the prompt in the same commit. Add one and the model learns it with no prompt edit. There is no second list to forget to update.
- The same `ParamSchema` renders the prompt's shape section *and* runs the post-generation validator — the model is told the exact contract that will judge it.
- Few-shot examples live on the registration, next to the code that consumes them, so a signature change and its example move together.

The failure this prevents is real: maintain the vocabulary as a hand-written constant alongside the handler map and the two *will* drift, until most of what your agent proposes names actions no executor can run — silently, because approving a no-op still renders a green checkmark.

## Guardrails you get for free

Each of these exists because its absence is a specific production failure:

- **Multi-tier JSON parsing.** Models intermittently prepend prose or wrap output in fences. Three escalating parse passes (whole string → fenced block → bracket slice) stop entire runs from being silently dropped as "zero proposals."
- **Vocabulary validation.** Models invent plausible siblings — given `attach_item_to_shelf` they will propose `merge_shelves`. Unknown types are dropped and counted before any human sees them. A silent no-op on approval is the worst bug this library exists to prevent.
- **Param-schema validation, counted separately.** Right verb, wrong nouns (`title` for `name`, an item *name* where an *id* belongs) is a different failure than an invented verb, and the drop counters keep them distinct — that distinction tells you whether to fix the prompt or the schema.
- **Programmatic self-evaluation.** A rubric of cheap deterministic predicates (evidence present, reversibility stated, blast radius under cap, not recently rejected) with a drop threshold. Not a judge LLM: that costs a second call and grades its own homework. The per-check boolean vector is stored, so you can see *which* instruction the model ignores over time.
- **Dedup against pending AND recently-rejected.** Deduping only against executed work creates an infinite reproposal loop: same finding, same proposal, same rejection, forever — until the reviewer stops reading the queue. Rejection is a signal that must persist (default lookback: 30 days).
- **Impact estimates suppressed by default.** Uncalibrated "35–40% lift" claims are unfalsifiable at review time and obviously wrong in hindsight; they burn reviewer trust faster than anything else. Quantitative content is forced into checkable `data_points`. Opt in with `impact_estimates="allow"` if you have a real calibration source.
- **Bounded retry.** A failing proposal retries up to `max_failures` (default 3), then auto-rejects with the last error preserved in `decided_reason`. Unbounded retry against a permanently broken handler fills logs and hides real work.
- **Finding normalization.** Observer infrastructure errors ("upstream timed out") are stripped from business findings and surfaced as a separate count — so scanner failures never masquerade as facts about the system under management.
- **First failure stops the proposal.** Actions run in order; state is persisted per action before the next starts. Half-applied is bad; half-applied-and-invisible is worse.

## Core concepts

| Concept | What it is |
|---|---|
| `ActionRegistry` / `@register` | Declares an action: handler, description, `ParamSchema`, few-shot example, reversibility, approval target |
| `@registry.inverse` | The undo function; receives captured before/after state. `reversible=True` without one fails `registry.validate()` at startup |
| `Proposal` / `EvidencePack` | What lands in the queue: what/why/reversibility plus checkable `DataPoint`s |
| `ApprovalQueue` | Lifecycle: pending → approved/rejected → executed/failed → undone/measured. `decide()` is the only mutator a UI needs |
| `Decision.MODIFY` | Human edits the action list; both versions are recorded — that diff is the highest-signal training data in the system |
| `Dispatcher` | Executes approved proposals, persists per-action state, runs inverses in reverse order, enforces the undo window |
| `FeedbackStore` | `learned_patterns()` returns a prompt-injectable text block: approval rates, per-type rejection counts, and reviewer rejection reasons verbatim. The cheapest useful learning loop there is |

## Storage backends

- **SQLite (default, zero-config).** One file, WAL mode, tables created on first use. `ApprovalLoop` works with no services running.
- **Memory** for tests and demos.
- Both implement the same `ApprovalQueue` protocol; conformance-test your own backend with the shared suite in [`tests/test_backends.py`](tests/test_backends.py).

## Serverless UI + worker

Review UIs often run where long jobs can't (serverless/edge). So the UI **enqueues** on approve, and a separate worker **dequeues**:

```
*/10 * * * *  cd /srv/myapp && approval-loop --app my_app drain
```

`drain` pops until empty and exits — the scheduler owns the cadence, and a crashed worker self-heals on the next tick instead of staying down.

## Queue hygiene

Handlers change underneath a live queue: a handler gets deleted, a schema tightens, and already-queued proposals are stuck (nothing pops a pending item). `cleanup` walks pending proposals and rejects the ones that no longer validate — dry-run by default, `--apply` to commit, re-runnable by construction:

```
$ approval-loop --app my_app cleanup
Cleanup DRY RUN (pass --apply to reject): 47 pending checked, 12 invalid.
```

## UI integration

`approval-loop --app my_app export-types` dumps a JSON snapshot of the registry (types, schemas, reversibility). A web UI can use it to gray out an Approve button whose action would silently no-op — the button-level version of the coverage audit.

## Non-goals & FAQ

- **Not an LLM client.** You pass a `Callable[[str], str]`; a provider SDK is never imported. Works with any model.
- **Not a workflow engine or scheduler.** Bring cron, systemd, or Actions.
- **Not a UI.** You get the queue API and JSON contracts; render them however you like.
- **Not RBAC.** `approval_target` is a routing string; you enforce it.
- **Can it auto-approve?** You can wire `decide()` to a bot, and the library will not stop you. It also will not help you: every guardrail here exists because "the model said so" is not evidence. Start with a human on the queue and earn your way to auto-approval per action type, with outcome data.

## Development

```
pip install -e ".[dev]"
pytest
```

MIT license.
