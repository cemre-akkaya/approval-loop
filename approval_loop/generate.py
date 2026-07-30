"""The generation pipeline: parse -> vocabulary -> params -> self-eval -> dedup.

Every drop is counted by reason. Those counters are the primary debugging
surface: without them a run that dropped everything is indistinguishable
from a run that found nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from .dedup import DedupIndex, SignatureFn, signature
from .evaluation import DEFAULT_THRESHOLD, EvalCheck, EvalContext, self_evaluate
from .parsing import multi_tier_json_parse
from .proposal import EvidencePack, Proposal, ProposedAction
from .queue import ApprovalQueue
from .registry import ActionRegistry
from .validation import validate_params, validate_vocabulary

logger = logging.getLogger(__name__)

LLM = Callable[[str], str]

DROP_REASONS = (
    "parse_failure",
    "vocabulary",
    "param_schema",
    "low_score",
    "duplicate_pending",
    "duplicate_rejected",
    "duplicate_in_run",
)


@dataclass
class GenerationResult:
    proposals: list[Proposal]
    drops: dict[str, int] = field(default_factory=lambda: {r: 0 for r in DROP_REASONS})
    drop_details: list[str] = field(default_factory=list)

    def summary(self) -> str:
        dropped = sum(self.drops.values())
        parts = [f"{len(self.proposals)} proposals emitted, {dropped} dropped"]
        for reason, count in self.drops.items():
            if count:
                parts.append(f"{reason}={count}")
        return "; ".join(parts)


def generate(
    prompt: str,
    *,
    llm: LLM,
    registry: ActionRegistry,
    queue: ApprovalQueue | None = None,
    topic: str = "default",
    agent_id: str = "default",
    approval_target: str = "default",
    rubric: list[EvalCheck] | None = None,
    score_threshold: int = DEFAULT_THRESHOLD,
    rejected_lookback: timedelta = timedelta(days=30),
    signature_fn: SignatureFn = signature,
    impact_estimates: Literal["suppress", "allow"] = "suppress",
    submit: bool = True,
) -> GenerationResult:
    """Run one generation pass. `llm` is any Callable[[str], str]."""
    result = GenerationResult(proposals=[])
    reply = llm(prompt)
    raw_items = multi_tier_json_parse(reply)
    if not raw_items and reply.strip():
        result.drops["parse_failure"] += 1
        return result

    pending = queue.pending_signatures(topic) if queue is not None else set()
    rejected = (
        queue.rejected_signatures(topic, since=rejected_lookback)
        if queue is not None
        else set()
    )
    dedup = DedupIndex(pending=pending, rejected=rejected, signature_fn=signature_fn)

    for raw in raw_items:
        vocab = validate_vocabulary(raw, registry)
        if not vocab.ok:
            result.drops["vocabulary"] += 1
            result.drop_details.extend(vocab.violations)
            continue
        params = validate_params(raw, registry)
        if not params.ok:
            result.drops["param_schema"] += 1
            result.drop_details.extend(params.violations)
            continue

        proposal = _to_proposal(
            raw,
            topic=topic,
            agent_id=agent_id,
            approval_target=approval_target,
            registry=registry,
            impact_estimates=impact_estimates,
        )

        ctx = EvalContext(
            rejected_signatures=rejected, signature=signature_fn(proposal)
        )
        score, answers = self_evaluate(proposal, ctx, rubric)
        proposal.self_eval_score = score
        proposal.self_eval_answers = answers
        if score < score_threshold:
            result.drops["low_score"] += 1
            result.drop_details.append(
                f"'{proposal.title}' scored {score} < {score_threshold}"
            )
            continue

        drop_reason = dedup.check(proposal)
        if drop_reason is not None:
            result.drops[drop_reason] += 1
            continue

        if queue is not None and submit:
            queue.submit(proposal)
        result.proposals.append(proposal)

    logger.info("generate: %s", result.summary())
    return result


def _to_proposal(
    raw: dict[str, Any],
    *,
    topic: str,
    agent_id: str,
    approval_target: str,
    registry: ActionRegistry,
    impact_estimates: str,
) -> Proposal:
    evidence = EvidencePack.from_dict(raw.get("evidence", {}) or {})
    if impact_estimates == "suppress":
        # Uncalibrated impact numbers are unfalsifiable at review time and
        # obviously wrong in hindsight; quantitative content belongs in
        # data_points, which are checkable.
        evidence.expected_impact = "(impact estimates suppressed by policy)"
    actions = [ProposedAction.from_dict(a) for a in raw.get("actions", [])]
    targets = {
        registry.get(a.type).approval_target for a in actions if registry.get(a.type)
    }
    return Proposal(
        topic=raw.get("topic") or topic,
        title=raw.get("title", "(untitled)"),
        description=raw.get("description", ""),
        evidence=evidence,
        actions=actions,
        agent_id=agent_id,
        approval_target=targets.pop() if len(targets) == 1 else approval_target,
    )
