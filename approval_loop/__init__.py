"""approval-loop: the contract between "an LLM suggested something" and "the system changed"."""

from . import audit
from .backends.memory import MemoryBackend
from .backends.sqlite import SqliteBackend
from .cleanup import cleanup
from .dedup import DedupIndex, signature
from .dispatch import Dispatcher, DispatchError, ExecutionLog, UndoLog, UndoWindowExpired
from .evaluation import DEFAULT_RUBRIC, DEFAULT_THRESHOLD, EvalCheck, EvalContext, self_evaluate
from .feedback import FeedbackStore, RateStats, SqliteFeedbackStore
from .generate import GenerationResult, generate
from .normalize import is_infrastructure_error, normalize_findings
from .parsing import multi_tier_json_parse
from .prompt import PROPOSAL_JSON_SCHEMA, PromptBuilder
from .proposal import (
    DataPoint,
    Decision,
    EvidencePack,
    Outcome,
    Proposal,
    ProposalStatus,
    ProposedAction,
)
from .queue import ApprovalQueue, QueueError
from .registry import (
    ActionRegistry,
    ActionResult,
    Context,
    ParamSchema,
    RegistryError,
)

__version__ = "0.1.0"

__all__ = [
    "DEFAULT_RUBRIC",
    "DEFAULT_THRESHOLD",
    "PROPOSAL_JSON_SCHEMA",
    "ActionRegistry",
    "ActionResult",
    "ApprovalQueue",
    "Context",
    "DataPoint",
    "Decision",
    "DedupIndex",
    "DispatchError",
    "Dispatcher",
    "EvalCheck",
    "EvalContext",
    "EvidencePack",
    "ExecutionLog",
    "FeedbackStore",
    "GenerationResult",
    "MemoryBackend",
    "Outcome",
    "ParamSchema",
    "PromptBuilder",
    "Proposal",
    "ProposalStatus",
    "ProposedAction",
    "QueueError",
    "RateStats",
    "RegistryError",
    "SqliteBackend",
    "SqliteFeedbackStore",
    "UndoLog",
    "UndoWindowExpired",
    "audit",
    "cleanup",
    "generate",
    "is_infrastructure_error",
    "multi_tier_json_parse",
    "normalize_findings",
    "self_evaluate",
    "signature",
]
