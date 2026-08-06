"""Single-candidate Gate 5B response generation without delivery authority."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from time import time
from typing import Any

from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)


@dataclass(frozen=True, slots=True)
class ResponseCandidate:
    """One in-memory response candidate bound to a current wake event."""

    event_hash: str
    target_hash: str
    campaign_hash: str
    contract_hash: str
    authority_fingerprint: str
    runtime_instance_hash: str
    candidate_hash: str
    candidate_length: int
    generated_for_current_event: bool
    _candidate_text: str = field(repr=False)
    _consumed: bool = field(default=False, init=False, repr=False)

    def consume_for_runtime(
        self, authority: FrozenCampaignContractAuthority, event_hash: str
    ) -> str | None:
        """Consume the text only when its immutable binding remains valid.

        Args:
            authority: The one authority owned by the Runtime Path.
            event_hash: The ingress-derived current event identity.

        Returns:
            Candidate text for the single immediate in-memory validation chain,
            or ``None`` when the candidate does not belong to that chain.
        """

        if (
            self._consumed
            or not self.generated_for_current_event
            or self.event_hash != event_hash
            or self.authority_fingerprint != authority.authority_fingerprint
            or self.campaign_hash != authority.expected_campaign_hash
            or self.contract_hash != authority.expected_contract_hash
            or self.target_hash != authority.expected_target_hash
            or not self._candidate_text
            or self._candidate_text.isspace()
            or self.candidate_length != len(self._candidate_text)
            or self.candidate_hash
            != hashlib.sha256(self._candidate_text.encode()).hexdigest()
        ):
            return None
        object.__setattr__(self, "_consumed", True)
        return self._candidate_text


class BoundedAgentResponseProvider:
    """Generate at most one non-delivery candidate for each current live event."""

    def __init__(
        self,
        authority: FrozenCampaignContractAuthority,
        *,
        provider_supplier,
        runtime_instance_hash_supplier,
        maximum_event_age_seconds: int = 30,
    ) -> None:
        """Bind the provider to one lifecycle-owned runtime and authority.

        Args:
            authority: Sole frozen Campaign authority.
            provider_supplier: Returns the current lifecycle chat provider.
            runtime_instance_hash_supplier: Reads the current runtime binding.
            maximum_event_age_seconds: Maximum permitted age for a live event.
        """

        self._authority = authority
        self._provider_supplier = provider_supplier
        self._runtime_instance_hash_supplier = runtime_instance_hash_supplier
        self._maximum_event_age_seconds = maximum_event_age_seconds
        self._provider = provider_supplier()
        self._provider_identity = (
            id(self._provider) if self._provider is not None else 0
        )
        self._runtime_instance_hash = runtime_instance_hash_supplier()
        self._generated_event_hashes: set[str] = set()

    @property
    def response_provider_present(self) -> bool:
        """Return whether Lifecycle composed one provider object."""

        return self._provider is not None

    @property
    def response_provider_current(self) -> bool:
        """Return whether the lifecycle provider identity has remained current."""

        return (
            self._provider is not None
            and self._provider_supplier() is self._provider
            and id(self._provider) == self._provider_identity
        )

    @property
    def response_provider_bound_to_runtime(self) -> bool:
        """Return whether the captured runtime binding still matches."""

        return bool(
            self._runtime_instance_hash
            and self._runtime_instance_hash_supplier() == self._runtime_instance_hash
        )

    @property
    def response_provider_side_effect_free(self) -> bool:
        """Declare the provider's candidate-only boundary contract."""

        return True

    @property
    def ready(self) -> bool:
        """Return whether the provider is safe to use before an event claim."""

        return (
            self.response_provider_present
            and self.response_provider_current
            and self.response_provider_bound_to_runtime
            and self.response_provider_side_effect_free
        )

    async def generate_candidate(
        self, event: Any, event_hash: str
    ) -> ResponseCandidate | None:
        """Generate one visible candidate without calling any delivery surface.

        Args:
            event: The current pipeline event already admitted by the ingress.
            event_hash: Stable ingress-derived identity for that event.

        Returns:
            One in-memory candidate, or ``None`` without a retry or side effect.
        """

        created_at = getattr(event, "created_at", 0)
        message_id = str(
            getattr(getattr(event, "message_obj", None), "message_id", "")
        ).strip()
        prompt = str(getattr(event, "message_str", "") or "")
        if (
            not self.ready
            or not isinstance(created_at, (int, float))
            or created_at > time()
            or time() - created_at > self._maximum_event_age_seconds
            or getattr(event, "is_wake", False) is not True
            or getattr(event, "is_at_or_wake_command", False) is not True
            or getattr(event, "is_background", False)
            or getattr(event, "is_reconnect_replay", False)
            or getattr(event, "is_startup_replay", False)
            or not message_id
            or not prompt
            or prompt.isspace()
            or event_hash in self._generated_event_hashes
        ):
            return None
        self._generated_event_hashes.add(event_hash)
        try:
            response = await self._provider.text_chat(
                prompt=prompt,
                session_id=str(getattr(event, "unified_msg_origin", "") or ""),
                func_tool=None,
                request_max_retries=1,
            )
        except Exception:
            return None
        text = str(getattr(response, "completion_text", "") or "")
        if not text or text.isspace():
            return None
        return ResponseCandidate(
            event_hash=event_hash,
            target_hash=self._authority.expected_target_hash,
            campaign_hash=self._authority.expected_campaign_hash,
            contract_hash=self._authority.expected_contract_hash,
            authority_fingerprint=self._authority.authority_fingerprint,
            runtime_instance_hash=self._runtime_instance_hash,
            candidate_hash=hashlib.sha256(text.encode()).hexdigest(),
            candidate_length=len(text),
            generated_for_current_event=True,
            _candidate_text=text,
        )
