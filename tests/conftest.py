import pytest

from approval_loop import (
    ActionRegistry,
    ActionResult,
    Context,
    DataPoint,
    EvidencePack,
    ParamSchema,
    Proposal,
    ProposedAction,
)


class FakeShelfClient:
    """Stand-in for a real system: shelves with attached items."""

    def __init__(self):
        self.attached: dict[tuple[int, int], int] = {}
        self._next_link = 100

    def is_attached(self, shelf_id, item_id):
        return (shelf_id, item_id) in self.attached

    def attach(self, shelf_id, item_id):
        self._next_link += 1
        self.attached[(shelf_id, item_id)] = self._next_link
        return self._next_link

    def detach_link(self, link_id):
        for key, lid in list(self.attached.items()):
            if lid == link_id:
                del self.attached[key]
                return
        raise KeyError(link_id)


@pytest.fixture
def client():
    return FakeShelfClient()


@pytest.fixture
def registry(client):
    reg = ActionRegistry()

    @reg.register(
        "attach_item_to_shelf",
        description="Attach a catalog item to a shelf.",
        params=ParamSchema(
            required=["shelf_id", "item_id"],
            types={"shelf_id": (int, str), "item_id": (int, str)},
        ),
        example={"shelf_id": 4021, "item_id": 88117},
        reversible=True,
        approval_target="curator",
    )
    def attach(params, ctx):
        shelf_id, item_id = int(params["shelf_id"]), int(params["item_id"])
        before = {"attached": ctx.client.is_attached(shelf_id, item_id)}
        if before["attached"]:
            return ActionResult(before, {"skipped": True, "reason": "already_attached"})
        link_id = ctx.client.attach(shelf_id, item_id)
        return ActionResult(before, {"attached": True, "link_id": link_id})

    @reg.inverse("attach_item_to_shelf")
    def undo_attach(before, after, ctx):
        if after.get("skipped"):
            return
        ctx.client.detach_link(after["link_id"])

    @reg.register(
        "rename_shelf",
        description="Rename a shelf.",
        params=ParamSchema(required=["shelf_id", "name"], types={"shelf_id": int, "name": str}),
        example={"shelf_id": 4021, "name": "Summer picks"},
    )
    def rename(params, ctx):
        return ActionResult({"name": "old"}, {"name": params["name"]})

    @reg.register(
        "explode",
        description="Always fails (test helper).",
        params=ParamSchema(),
    )
    def explode(params, ctx):
        raise RuntimeError("boom")

    return reg


@pytest.fixture
def ctx(client):
    return Context(client=client)


def make_proposal(**overrides) -> Proposal:
    defaults = {
        "topic": "shelf",
        "title": "Attach trending item to summer shelf",
        "description": "Item 88117 is trending and belongs on shelf 4021.",
        "evidence": EvidencePack(
            what="Attach item 88117 to shelf 4021 so it appears in the summer listing.",
            why="Item views doubled week over week and it is absent from the shelf.",
            reversibility="Detach the created link; the shelf returns to its prior state.",
            data_points=[DataPoint("views_wow", 2.1, trend="up")],
        ),
        "actions": [
            ProposedAction("attach_item_to_shelf", {"shelf_id": 4021, "item_id": 88117})
        ],
    }
    defaults.update(overrides)
    return Proposal(**defaults)
