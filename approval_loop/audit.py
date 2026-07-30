"""Coverage audit — agent honesty auditing.

The question it answers: if a human approved everything in the queue right
now, what fraction would actually change the world? A system that proposes
forty things and can do four is lying to its operator, and until you measure
it the lie is invisible, because the UI still says "approved".
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .proposal import ProposalStatus, utcnow
from .queue import ApprovalQueue
from .registry import ActionRegistry

# Verb pairs that, applied to the same resource, contradict each other.
_ANTONYMS = [
    ("attach", "detach"),
    ("add", "remove"),
    ("enable", "disable"),
    ("publish", "unpublish"),
    ("activate", "deactivate"),
    ("show", "hide"),
]


@dataclass
class TopicRow:
    topic: str
    proposals: int = 0
    actions: int = 0
    executable: int = 0
    unregistered: int = 0
    param_mismatch: int = 0
    duplicates: int = 0


@dataclass
class CoverageReport:
    generated_at: str
    total_proposals: int
    total_actions: int
    executable_actions: int
    topics: list[TopicRow] = field(default_factory=list)
    unregistered_types: list[dict] = field(default_factory=list)  # type, actions, topics
    param_mismatches: list[dict] = field(default_factory=list)  # type, actions, top violation
    duplicate_signatures: list[str] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    reversibility_gaps: list[str] = field(default_factory=list)

    @property
    def effective_coverage(self) -> float:
        return self.executable_actions / self.total_actions if self.total_actions else 1.0


def run(
    queue: ApprovalQueue,
    registry: ActionRegistry,
    *,
    status: ProposalStatus = ProposalStatus.PENDING,
    topic: str | None = None,
) -> CoverageReport:
    proposals = queue.list(status=status, topic=topic, limit=10_000)
    report = CoverageReport(
        generated_at=utcnow().isoformat(timespec="seconds"),
        total_proposals=len(proposals),
        total_actions=0,
        executable_actions=0,
    )

    topic_rows: dict[str, TopicRow] = defaultdict(lambda: TopicRow(topic=""))
    unregistered: dict[str, Counter] = defaultdict(Counter)  # type -> topic counts
    mismatches: dict[str, Counter] = defaultdict(Counter)  # type -> violation counts
    signatures_seen: Counter = Counter()
    resource_verbs: dict[str, set[str]] = defaultdict(set)

    from .dedup import signature as signature_fn

    for p in proposals:
        row = topic_rows[p.topic]
        row.topic = p.topic
        row.proposals += 1
        sig = signature_fn(p)
        signatures_seen[sig] += 1
        if signatures_seen[sig] == 2:
            report.duplicate_signatures.append(sig)
            row.duplicates += 1
        elif signatures_seen[sig] > 2:
            row.duplicates += 1
        for action in p.actions:
            report.total_actions += 1
            row.actions += 1
            registered = registry.get(action.type)
            if registered is None:
                row.unregistered += 1
                unregistered[action.type][p.topic] += 1
                continue
            ok, violation = registered.params.validate(action.params)
            if not ok:
                row.param_mismatch += 1
                mismatches[action.type][violation or "unknown"] += 1
                continue
            report.executable_actions += 1
            row.executable += 1
            _track_contradiction(resource_verbs, report, action.type, action.params)

    for action_type in sorted(registry.types()):
        registered = registry.get(action_type)
        if registered and registered.reversible and registered.inverse is None:
            report.reversibility_gaps.append(
                f"`{action_type}` declares reversible=True but has no registered "
                "inverse — Undo will fail."
            )

    report.topics = sorted(topic_rows.values(), key=lambda r: -r.actions)
    report.unregistered_types = [
        {"type": t, "actions": sum(c.values()), "topics": sorted(c)}
        for t, c in sorted(unregistered.items(), key=lambda kv: -sum(kv[1].values()))
    ]
    report.param_mismatches = [
        {
            "type": t,
            "actions": sum(c.values()),
            "most_common_violation": (
                f"{c.most_common(1)[0][0]} ({c.most_common(1)[0][1]} of {sum(c.values())})"
            ),
        }
        for t, c in sorted(mismatches.items(), key=lambda kv: -sum(kv[1].values()))
    ]
    return report


def _track_contradiction(
    resource_verbs: dict[str, set[str]],
    report: CoverageReport,
    action_type: str,
    params: dict,
) -> None:
    scalars = ",".join(
        sorted(f"{k}={v}" for k, v in params.items() if isinstance(v, (str, int)))
    )
    for a, b in _ANTONYMS:
        for verb, opposite in ((a, b), (b, a)):
            if action_type.startswith(verb + "_"):
                suffix = action_type[len(verb) + 1 :]
                key = f"{suffix}::{scalars}"
                if opposite in resource_verbs[key]:
                    report.contradictions.append(
                        f"{opposite}_{suffix} and {verb}_{suffix} both target ({scalars})"
                    )
                resource_verbs[key].add(verb)
                return


# ---- renderers -----------------------------------------------------------


def render_markdown(report: CoverageReport) -> str:
    lines = [
        f"## Coverage audit — {report.generated_at}",
        (
            f"Effective coverage: {report.executable_actions}/{report.total_actions} actions "
            f"({report.effective_coverage:.1%}) across {report.total_proposals} proposals, "
            f"{len(report.topics)} topics."
        ),
        "",
        "| topic | proposals | actions | executable | unregistered | param mismatch | dup |",
        "|-------|----------:|--------:|-----------:|-------------:|---------------:|----:|",
    ]
    for r in report.topics:
        lines.append(
            f"| {r.topic} | {r.proposals} | {r.actions} | {r.executable} "
            f"| {r.unregistered} | {r.param_mismatch} | {r.duplicates} |"
        )
    if report.unregistered_types:
        lines += [
            "",
            "### Unregistered action types (agent proposes, code cannot execute)",
            "| type | actions | topics |",
            "|------|--------:|--------|",
        ]
        for u in report.unregistered_types:
            lines.append(f"| {u['type']} | {u['actions']} | {', '.join(u['topics'])} |")
    if report.param_mismatches:
        lines += [
            "",
            "### Param mismatches on registered types",
            "| type | actions | most common violation |",
            "|------|--------:|-----------------------|",
        ]
        for m in report.param_mismatches:
            lines.append(
                f"| {m['type']} | {m['actions']} | {m['most_common_violation']} |"
            )
    if report.contradictions:
        lines += ["", "### Contradictory pairs"]
        lines += [f"- {c}" for c in report.contradictions]
    if report.reversibility_gaps:
        lines += ["", "### Reversibility gaps"]
        lines += [f"- {g}" for g in report.reversibility_gaps]
    return "\n".join(lines)


def render_json(report: CoverageReport) -> str:
    return json.dumps(
        {
            "generated_at": report.generated_at,
            "effective_coverage": round(report.effective_coverage, 4),
            "total_proposals": report.total_proposals,
            "total_actions": report.total_actions,
            "executable_actions": report.executable_actions,
            "topics": [vars(r) for r in report.topics],
            "unregistered_types": report.unregistered_types,
            "param_mismatches": report.param_mismatches,
            "duplicate_signatures": report.duplicate_signatures,
            "contradictions": report.contradictions,
            "reversibility_gaps": report.reversibility_gaps,
        },
        indent=2,
    )


def render_table(report: CoverageReport) -> str:
    header = (
        f"Coverage audit  {report.generated_at}\n"
        f"Effective coverage: {report.executable_actions}/{report.total_actions} "
        f"({report.effective_coverage:.1%})\n"
    )
    rows = [
        f"{'topic':<16}{'props':>7}{'actions':>9}{'exec':>7}{'unreg':>7}{'mismatch':>10}{'dup':>5}"
    ]
    for r in report.topics:
        rows.append(
            f"{r.topic:<16}{r.proposals:>7}{r.actions:>9}{r.executable:>7}"
            f"{r.unregistered:>7}{r.param_mismatch:>10}{r.duplicates:>5}"
        )
    return header + "\n".join(rows)
