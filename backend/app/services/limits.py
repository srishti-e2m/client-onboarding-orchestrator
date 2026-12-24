"""Explicit anti-loop, concurrency, timeout and budget guardrails enforced by code."""

from dataclasses import dataclass

from app.config import settings


class GuardrailViolation(RuntimeError):
    """Raised when a specialist or orchestrator attempts to exceed a hard safety limit."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RunBudgetTracker:
    """Mutable per-run counter that makes infinite retry/peer/escalation loops impossible."""

    max_retries_per_task: int = settings.max_retries_per_task
    max_peer_questions: int = settings.max_peer_questions_per_run
    max_peer_hops: int = settings.max_peer_hops
    max_orchestrator_loops: int = settings.max_orchestrator_loops
    max_escalations: int = settings.max_escalation_attempts
    max_concurrent_workers: int = settings.max_concurrent_workers

    peer_questions_used: int = 0
    peer_hops_used: int = 0
    orchestrator_loops_used: int = 0
    escalations_used: int = 0

    def allow_retry(self, current_attempts: int, error_is_temporary: bool) -> bool:
        """Allow a retry ONLY for temporary failures and strictly within max_retries_per_task."""
        if not error_is_temporary:
            return False
        # Total permitted attempts = 1 initial + max_retries_per_task
        return current_attempts <= self.max_retries_per_task

    def consume_peer_question(self, hop_number: int) -> None:
        if hop_number > self.max_peer_hops:
            raise GuardrailViolation(
                "MAX_PEER_HOPS",
                f"Peer relay blocked: hop {hop_number} exceeds max_peer_hops={self.max_peer_hops}. "
                "Recursive agent-to-agent calls are disabled.",
            )
        if self.peer_questions_used >= self.max_peer_questions:
            raise GuardrailViolation(
                "MAX_PEER_QUESTIONS",
                f"Peer relay blocked: already used {self.peer_questions_used}/{self.max_peer_questions} "
                "allowed questions for this run.",
            )
        self.peer_questions_used += 1
        self.peer_hops_used = max(self.peer_hops_used, hop_number)

    def consume_orchestrator_loop(self) -> None:
        if self.orchestrator_loops_used >= self.max_orchestrator_loops:
            raise GuardrailViolation(
                "MAX_ORCHESTRATOR_LOOPS",
                f"Re-plan/escalation loop blocked: reached hard cap of {self.max_orchestrator_loops}. "
                "Returning best verified partial result or escalating to a human.",
            )
        self.orchestrator_loops_used += 1

    def consume_escalation(self) -> None:
        if self.escalations_used >= self.max_escalation_cap():
            raise GuardrailViolation(
                "MAX_ESCALATIONS",
                "Human escalation limit reached for this run; task closed as unknown.",
            )
        self.escalations_used += 1

    def max_escalation_cap(self) -> int:
        return self.max_escalations

    def remaining_timeout(self, requested_sec: float, elapsed_sec: float, run_timeout_sec: float) -> float:
        """Always enforce the smallest remaining limit so a subtask never outlives the run."""
        remaining_run = max(0.0, run_timeout_sec - elapsed_sec)
        return max(0.1, min(requested_sec, remaining_run))


def public_limits_snapshot() -> dict:
    """Exposed via /api/limits and rendered transparently in the UI & Architecture view."""
    return {
        "anti_loop": {
            "max_retries_per_task": settings.max_retries_per_task,
            "max_peer_questions_per_run": settings.max_peer_questions_per_run,
            "max_peer_hops": settings.max_peer_hops,
            "max_orchestrator_loops": settings.max_orchestrator_loops,
            "max_escalation_attempts": settings.max_escalation_attempts,
        },
        "concurrency": {
            "max_concurrent_workers": settings.max_concurrent_workers,
            "max_concurrent_runs": settings.max_concurrent_runs,
            "max_requests_per_minute": settings.max_requests_per_minute,
            "execution_mode": (
                "celery_redis_worker"
                if (settings.redis_url and settings.task_queue_mode.lower() == "celery")
                else ("redis_queue_worker" if settings.redis_url else "async_semaphore_pool")
            ),
        },
        "timeouts_sec": {
            "tool": settings.tool_timeout_sec,
            "model": settings.model_timeout_sec,
            "peer": settings.peer_timeout_sec,
            "attempt": settings.attempt_timeout_sec,
            "run_total": settings.run_timeout_sec,
        },
        "budget_usd": {
            "default_cap": settings.default_budget_cap_usd,
            "max_per_run": settings.max_cost_usd_per_run,
            "retry_reserve": settings.retry_reserve_usd,
        },
    }
