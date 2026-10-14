"""Decide whether a generated repair may replace the original trace.

The symbolic checker can accept a repair only when the repaired trace is fully
verified and the original trace is not. The strict three-signal gate remains
the baseline. The quality gate can accept a verified symbolic correction
without a weak judge, and otherwise uses an LLM repair-quality score. No gate
receives the benchmark reference answer.
"""

from dataclasses import dataclass
import re
from tokenize import TokenError

from reasoning_chain import analyze_chain


ACCEPT_REPAIR = "ACCEPT_REPAIR"
KEEP_ORIGINAL = "KEEP_ORIGINAL"
CLEAR_SCORE_MARGIN = 0.10


@dataclass(frozen=True)
class RepairAcceptance:
    """The comparison of an original trace and one generated replacement."""

    accepted: bool
    reason: str
    original_verification_mode: str
    repaired_verification_mode: str


@dataclass(frozen=True)
class AcceptanceSignals:
    """Signals for the conservative gate. None of them is a reference answer."""

    original_verifier_score: float
    repaired_verifier_score: float
    tool_check_contradicts: bool
    pairwise_prefers_repair: bool
    trigger_verifier_name: str
    judge_name: str


@dataclass(frozen=True)
class ConservativeDecision:
    """The pairwise gate result: accept the repair or keep the original."""

    decision: str
    reason: str

    @property
    def accepted(self) -> bool:
        return self.decision == ACCEPT_REPAIR


def _inspect(problem: str, steps: list[str]) -> tuple[str, bool]:
    """Return the verification mode and whether every step is symbolically valid."""
    if not steps:
        return "empty", False
    try:
        analysis = analyze_chain(problem, steps)
    except (ValueError, TypeError, SyntaxError, ArithmeticError, TokenError):
        return "unreadable", False
    if analysis.verification_mode != "symbolic":
        return analysis.verification_mode, False
    return "symbolic", analysis.error_node_id is None


def compare_repair_states(
    problem: str,
    original_steps: list[str],
    repaired_steps: list[str],
) -> RepairAcceptance:
    """Reject a replacement that is not symbolically more reliable than the original."""
    original_mode, original_verified = _inspect(problem, original_steps)
    repaired_mode, repaired_verified = _inspect(problem, repaired_steps)
    if repaired_mode != "symbolic" or original_mode != "symbolic":
        return RepairAcceptance(
            False,
            "The two states are not both symbolically comparable, so the repair is not more reliable.",
            original_mode,
            repaired_mode,
        )
    if not repaired_verified:
        return RepairAcceptance(
            False,
            "The repaired trace still has a symbolic error.",
            original_mode,
            repaired_mode,
        )
    if original_verified:
        return RepairAcceptance(
            False,
            "The original trace is already symbolically verified.",
            original_mode,
            repaired_mode,
        )
    return RepairAcceptance(
        True,
        "The repaired trace is symbolically verified and the original trace is not.",
        original_mode,
        repaired_mode,
    )


def conservative_accept(signals: AcceptanceSignals) -> ConservativeDecision:
    """Accept a repair only when three independent checks all agree.

    The verifier that triggered the repair cannot also be the pairwise judge.
    A missing or weak signal keeps the original trace.
    """
    if signals.trigger_verifier_name == signals.judge_name:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "The verifier that triggered the repair cannot approve it.",
        )
    score_gain = signals.repaired_verifier_score - signals.original_verifier_score
    if score_gain < CLEAR_SCORE_MARGIN:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "The repair verifier score does not improve clearly.",
        )
    if signals.tool_check_contradicts:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "A symbolic or tool check contradicts the repair.",
        )
    if not signals.pairwise_prefers_repair:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "The independent judge does not prefer the repaired trace.",
        )
    return ConservativeDecision(
        ACCEPT_REPAIR,
        "The score improves clearly, no tool check contradicts the repair, and the independent judge prefers it.",
    )


@dataclass(frozen=True)
class QualityGateSignals:
    """Baselines plus the repair-quality score. None of them is a reference answer."""

    original_quality: float | None
    repaired_quality: float | None
    tool_check_contradicts: bool
    verified_symbolic_correction: bool
    pairwise_prefers_repair: bool
    scorer_name: str
    judge_name: str


def accept_on_reliable_signals(signals: QualityGateSignals) -> ConservativeDecision:
    """Accept a verified symbolic correction, or a clear quality-score gain.

    The pairwise judge is kept as a baseline. It cannot veto a correction the
    symbolic checker has verified, and it is not required for the quality score.
    A symbolic contradiction still keeps the original trace.
    """
    if signals.tool_check_contradicts:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "A symbolic or tool check contradicts the repair.",
        )
    if signals.verified_symbolic_correction:
        return ConservativeDecision(
            ACCEPT_REPAIR,
            "A symbolic check verifies the repair and the original trace does not.",
        )
    if signals.scorer_name == signals.judge_name:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "The repair-quality scorer cannot also be the pairwise judge.",
        )
    if signals.original_quality is None or signals.repaired_quality is None:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "The repair-quality score is missing.",
        )
    score_gain = signals.repaired_quality - signals.original_quality
    if score_gain < CLEAR_SCORE_MARGIN:
        return ConservativeDecision(
            KEEP_ORIGINAL,
            "The repair-quality score does not improve clearly.",
        )
    return ConservativeDecision(
        ACCEPT_REPAIR,
        "The repair-quality score improves clearly and no tool check contradicts the repair.",
    )


def reliability_score(prediction: dict[str, object]) -> float:
    """Turn process-verifier error confidence into a higher-is-better score."""
    return 1.0 - float(prediction["location_confidence"])


def tool_check_contradicts(problem: str, repaired_steps: list[str]) -> bool:
    """True only when a symbolic check can read the repair and still finds an error."""
    mode, verified = _inspect(problem, repaired_steps)
    return mode == "symbolic" and not verified


class SymbolicConsistencyJudge:
    """Pairwise judge. It does not use the process verifier or a reference answer."""

    name = "symbolic_consistency_judge"

    def prefers_repair(
        self,
        problem: str,
        original_steps: list[str],
        repaired_steps: list[str],
    ) -> bool:
        original_mode, original_verified = _inspect(problem, original_steps)
        repaired_mode, repaired_verified = _inspect(problem, repaired_steps)
        return (
            original_mode == "symbolic"
            and repaired_mode == "symbolic"
            and repaired_verified
            and not original_verified
        )


def pairwise_prompt(
    problem: str,
    original_steps: list[str],
    repaired_steps: list[str],
) -> str:
    """Ask a judge to compare two traces without a reference answer."""
    original = "\n".join(f"{index}. {step}" for index, step in enumerate(original_steps, 1))
    repaired = "\n".join(f"{index}. {step}" for index, step in enumerate(repaired_steps, 1))
    return (
        "Compare two solutions of the same math problem. "
        "You do not know the correct final answer. "
        "Reply with exactly ACCEPT_REPAIR if the repaired solution is clearly more reliable. "
        "Otherwise reply with exactly KEEP_ORIGINAL.\n\n"
        f"Problem:\n{problem}\n\n"
        f"Original solution:\n{original}\n\n"
        f"Repaired solution:\n{repaired}\n"
    )


_QUALITY_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SCORE_LINE = re.compile(
    r"(?im)^[ \t]*score[ \t]*:[ \t]*(\d+(?:\.\d+)?)[ \t]*$"
)


def quality_prompt(problem: str, steps: list[str]) -> str:
    """Ask a verifier to check one solution. The correct answer is not included."""
    rendered = "\n".join(f"{index}. {step}" for index, step in enumerate(steps, 1))
    return (
        "Check this math solution. "
        "You do not know the correct final answer. "
        "Do not rewrite the solution. "
        "Reply with exactly two lines. "
        "Line 1 is ERROR if a step is wrong, otherwise OK. "
        "Line 2 is SCORE: 0.00, using 1 only when every step follows and 0 when there is a clear error.\n\n"
        f"Problem:\n{problem}\n\n"
        f"Solution:\n{rendered}\n"
    )


def _score_in_range(value: float) -> float | None:
    if value < 0.0 or value > 1.0:
        return None
    return value


def _verdict(raw_response: str) -> str | None:
    """Return OK or ERROR when a reply states one verdict. Mixed verdicts are rejected."""
    found = ""
    for line in raw_response.splitlines():
        label = line.strip().upper()
        verdict = ""
        if label == "OK":
            verdict = "OK"
        elif label == "ERROR" or label.startswith("ERROR:") or label.startswith("ERROR "):
            verdict = "ERROR"
        if not verdict:
            continue
        if found and found != verdict:
            return "mixed"
        found = verdict
    return found or None


def parse_quality_score(raw_response: str) -> float | None:
    """Read one score in [0, 1]. A verdict that disagrees with the score is missing."""
    labeled = _SCORE_LINE.findall(raw_response)
    if len(labeled) == 1:
        value = _score_in_range(float(labeled[0]))
    elif len(labeled) > 1:
        value = None
    else:
        numbers = _QUALITY_NUMBER.findall(raw_response)
        value = _score_in_range(float(numbers[0])) if len(numbers) == 1 else None
    if value is None:
        return None
    verdict = _verdict(raw_response)
    if verdict == "mixed":
        return None
    if verdict == "OK" and value < 0.5:
        return None
    if verdict == "ERROR" and value > 0.5:
        return None
    return value


def prefers_repaired_trace(raw_response: str) -> bool:
    """Treat an unclear or mixed judge reply as a refusal."""
    label = raw_response.upper()
    return "ACCEPT_REPAIR" in label and "KEEP_ORIGINAL" not in label


class LlmRepairQualityScorer:
    """Scores one trace at a time. It is not the pairwise judge and sees no reference answer."""

    name = "llm_repair_quality_verifier"

    def __init__(self, complete) -> None:
        self.complete = complete
        self.last_raw_response = ""
        self._scores: dict[tuple[str, tuple[str, ...]], float | None] = {}
        self._raw: dict[tuple[str, tuple[str, ...]], str] = {}

    def score(self, problem: str, steps: list[str]) -> float | None:
        key = (problem, tuple(steps))
        if key not in self._scores:
            self._raw[key] = str(self.complete(quality_prompt(problem, steps)))
            self._scores[key] = parse_quality_score(self._raw[key])
        self.last_raw_response = self._raw[key]
        return self._scores[key]


class LlmPairwiseJudge:
    """Independent judge. It is not the process verifier and it sees no reference answer."""

    name = "independent_llm_judge"

    def __init__(self, complete) -> None:
        self.complete = complete
        self.last_raw_response = ""

    def prefers_repair(
        self,
        problem: str,
        original_steps: list[str],
        repaired_steps: list[str],
    ) -> bool:
        self.last_raw_response = str(
            self.complete(pairwise_prompt(problem, original_steps, repaired_steps))
        )
        return prefers_repaired_trace(self.last_raw_response)


def decide_repair(
    problem: str,
    original_steps: list[str],
    repaired_steps: list[str],
    scorer,
    judge: SymbolicConsistencyJudge,
    trigger_verifier_name: str = "process_verifier",
) -> ConservativeDecision:
    """Combine the three gate signals. The scorer and the judge must be different."""
    signals = AcceptanceSignals(
        original_verifier_score=reliability_score(scorer(problem, original_steps)),
        repaired_verifier_score=reliability_score(scorer(problem, repaired_steps)),
        tool_check_contradicts=tool_check_contradicts(problem, repaired_steps),
        pairwise_prefers_repair=judge.prefers_repair(problem, original_steps, repaired_steps),
        trigger_verifier_name=trigger_verifier_name,
        judge_name=judge.name,
    )
    return conservative_accept(signals)
