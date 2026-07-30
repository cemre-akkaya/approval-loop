"""The 60-second example: one handler with an inverse, a stub LLM, the full loop.

Run:  python examples/shelf_demo.py
No services, no credentials, no real LLM needed.
"""

import json

from approval_loop import (
    ActionRegistry,
    ActionResult,
    Context,
    Decision,
    Dispatcher,
    MemoryBackend,
    ParamSchema,
    PromptBuilder,
    audit,
    generate,
)

# --- a fake system to manage (yours would be a real API client) -----------


class ShelfClient:
    def __init__(self):
        self.links = {}
        self._next = 100

    def is_attached(self, shelf_id, item_id):
        return (shelf_id, item_id) in self.links

    def attach(self, shelf_id, item_id):
        self._next += 1
        self.links[(shelf_id, item_id)] = self._next
        return self._next

    def detach_link(self, link_id):
        self.links = {k: v for k, v in self.links.items() if v != link_id}


# --- 1. register what the agent may do (this GENERATES the prompt) --------

registry = ActionRegistry()


@registry.register(
    "attach_item_to_shelf",
    description="Attach a catalog item to a shelf so it appears in that shelf's listing.",
    params=ParamSchema(
        required=["shelf_id", "item_id"],
        types={"shelf_id": (int, str), "item_id": (int, str)},
    ),
    example={"shelf_id": 4021, "item_id": 88117},
    reversible=True,
)
def attach_item_to_shelf(params, ctx):
    shelf_id, item_id = int(params["shelf_id"]), int(params["item_id"])
    before = {"attached": ctx.client.is_attached(shelf_id, item_id)}
    if before["attached"]:
        return ActionResult(before, {"skipped": True, "reason": "already_attached"})
    link_id = ctx.client.attach(shelf_id, item_id)
    return ActionResult(before, {"attached": True, "link_id": link_id})


@registry.inverse("attach_item_to_shelf")
def undo_attach(before, after, ctx):
    if not after.get("skipped"):
        ctx.client.detach_link(after["link_id"])


registry.validate()  # reversible without an inverse would fail HERE, not at 3 a.m.

# --- 2. a stub LLM (swap in any Callable[[str], str]) ---------------------


def stub_llm(prompt: str) -> str:
    return json.dumps(
        [
            {
                "topic": "shelf",
                "title": "Attach trending item 88117 to summer shelf",
                "description": "Item 88117 is trending but missing from shelf 4021.",
                "evidence": {
                    "what": "Attach item 88117 to shelf 4021 so it shows in the summer listing.",
                    "why": "Item views doubled week-over-week; the shelf does not carry it.",
                    "reversibility": "Detach the created link; the shelf returns to its prior state.",
                    "data_points": [{"label": "views_wow", "value": 2.1, "trend": "up"}],
                    "expected_impact": "",
                },
                "actions": [
                    {"type": "attach_item_to_shelf", "params": {"shelf_id": 4021, "item_id": 88117}}
                ],
            },
            {  # the model also invents an action — watch it get dropped
                "topic": "shelf",
                "title": "Merge the two summer shelves",
                "description": "",
                "evidence": {"what": "", "why": "", "reversibility": ""},
                "actions": [{"type": "merge_shelves", "params": {"shelf_ids": [1, 2]}}],
            },
        ]
    )


# --- 3. run the loop ------------------------------------------------------

if __name__ == "__main__":
    client = ShelfClient()
    queue = MemoryBackend()

    findings = [
        {"finding": "trending item absent from its shelf", "resource_id": 88117,
         "resource_type": "item"}
    ]
    prompt = PromptBuilder(registry).build(
        domain_context="A storefront with curated shelves of catalog items.",
        findings=findings,
    )
    result = generate(prompt, llm=stub_llm, registry=registry, queue=queue, topic="shelf")
    print(f"generation: {result.summary()}")

    print("\n--- coverage audit (agent honesty check) ---")
    print(audit.render_table(audit.run(queue, registry)))

    proposal = queue.list()[0]
    print(f"\npending: {proposal.title}")
    print(f"  what: {proposal.evidence.what}")
    print(f"  why:  {proposal.evidence.why}")
    print(f"  undo: {proposal.evidence.reversibility}")

    queue.decide(proposal.id, Decision.APPROVE, by="you")
    dispatcher = Dispatcher(registry, queue, Context(client=client))
    dispatcher.drain_once()
    print(f"\nexecuted -> item attached: {client.is_attached(4021, 88117)}")

    dispatcher.undo(proposal.id)
    print(f"undone   -> item attached: {client.is_attached(4021, 88117)}")
