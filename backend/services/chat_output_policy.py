"""Output guardrail boundary shared by the chat lifecycle and Transcript Agent."""

from backend.configs.settings import Settings, get_settings
from backend.dtos.chat_pipeline import ChatPipelineResult
from backend.providers.contracts.guardrail import GuardrailResult
from backend.providers.guardrail_provider import (
    GuardrailProvider,
    get_guardrail_provider,
    safe_guardrail_check,
)


class ChatOutputPolicyService:
    def __init__(
        self,
        provider: GuardrailProvider | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider = provider or get_guardrail_provider()

    def verify(
        self,
        result: ChatPipelineResult,
        *,
        meeting_id: str,
        turn_id: str,
    ) -> GuardrailResult:
        return safe_guardrail_check(
            self.provider,
            kind="answer",
            text=result.answer,
            metadata={
                "meetingId": meeting_id,
                "turnId": turn_id,
                "hasCitations": bool(result.citations),
                "claimVerificationPassed": True,
                "verifiedEvidenceRefCount": len(result.citations),
                "evidenceState": result.evidence_state,
            },
            strict_mode=True,
        )
