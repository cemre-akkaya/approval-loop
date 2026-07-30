"""Prompt assembly. The library ships zero domain context — that is a caller string."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from .proposal import Proposal
from .registry import ActionRegistry

PROPOSAL_JSON_SCHEMA = """\
Return ONLY a JSON array. Each element:
{
  "topic": "<scan namespace>",
  "title": "<short imperative title>",
  "description": "<one paragraph>",
  "evidence": {
    "what": "<the concrete change, naming real records>",
    "why": "<the observation that justifies it>",
    "reversibility": "<how this gets undone, in plain language>",
    "data_points": [{"label": "...", "value": 0, "unit": null, "trend": "up|down|flat"}],
    "expected_impact": ""
  },
  "actions": [{"type": "<registered action type>", "params": {...}}]
}
No prose before or after the array. No markdown fences."""

_IMPACT_SUPPRESS_NOTE = (
    "Leave evidence.expected_impact as an empty string. Do not estimate impact "
    "percentages or ranges; put every quantitative claim into data_points where "
    "it can be checked."
)


@dataclass
class PromptBuilder:
    registry: ActionRegistry
    output_schema: str = PROPOSAL_JSON_SCHEMA
    impact_estimates: Literal["suppress", "allow"] = "suppress"
    extra_instructions: list[str] = field(default_factory=list)

    def build(
        self,
        *,
        domain_context: str,
        findings: list[dict[str, Any]],
        learned_patterns: str = "",
        recent: list[Proposal] | None = None,
    ) -> str:
        sections = [
            (
                "You are an operations agent. You propose actions; you never execute them. "
                "Every proposal you emit goes to a human review queue with evidence attached."
            ),
            "## Domain context\n\n" + domain_context.strip(),
            self.registry.render_prompt_section(),
        ]
        if self.impact_estimates == "suppress":
            sections.append("## Impact estimates\n\n" + _IMPACT_SUPPRESS_NOTE)
        if learned_patterns.strip():
            sections.append("## Learned patterns from past reviews\n\n" + learned_patterns.strip())
        if recent:
            sections.append("## Recently decided proposals (do not re-propose)\n\n" + _recent_block(recent))
        sections.extend(self.extra_instructions)
        sections.append("## Findings\n\n```json\n" + json.dumps(findings, indent=2, default=str) + "\n```")
        sections.append("## Output format\n\n" + self.output_schema)
        return "\n\n".join(sections)


def _recent_block(recent: list[Proposal]) -> str:
    lines = []
    for p in recent[:50]:
        reason = f" — reviewer said: {p.decided_reason}" if p.decided_reason else ""
        lines.append(f"- [{p.status.value}] {p.topic}: {p.title}{reason}")
    return "\n".join(lines)
