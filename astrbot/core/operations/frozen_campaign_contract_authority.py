"""Machine-verifiable authority for the frozen Gate 5B campaign contract."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from astrbot.core.operations.safe_config_loader import (
    TARGET_HASH_ALGORITHM,
    TARGET_NORMALIZATION_VERSION,
)

_PRODUCTION_PACKET_HASH = (
    "4e7fc37dcc1ab8c9e18e7d72fd2d6c5e6ffc94a566c48cb5291bea13dee1eb3b"
)
_PRODUCTION_MANIFEST_HASH = (
    "25e39a52c3336ddda74b4ad03c4066911c04cfa511ba7dfb2619439a9824ecba"
)
_MANIFEST_NAME = "GATE_5B_LIMITED_PRODUCTION_AUTHORIZATION_MANIFEST.json"
_REQUIRED_FIELDS = {
    "schema_version",
    "campaign_hash",
    "contract_hash",
    "target_alias",
    "target_hash",
    "target_hash_algorithm",
    "target_normalization_version",
    "trigger_mode",
    "response_mode",
    "response_constraints_hash",
    "total_budget",
    "per_event_budget",
    "retry_budget",
    "timeout_seconds",
    "stop_conditions_hash",
    "restart_policy_hash",
    "rollback_policy_hash",
    "authorization_packet_hash",
    "authorization_manifest_hash",
}


class FrozenCampaignContractAuthorityError(ValueError):
    """Raised when the frozen authorization manifest cannot be trusted."""


@dataclass(frozen=True, slots=True)
class ExpectedContractBinding:
    """Non-sensitive, immutable Gate 5B values expected at every boundary."""

    campaign_hash: str
    contract_hash: str
    target_hash: str
    target_hash_algorithm: str
    target_normalization_version: str
    response_constraints_hash: str
    trigger_mode: str
    response_mode: str
    total_budget: int
    per_event_budget: int
    retry_budget: int
    timeout_seconds: int
    stop_conditions_hash: str
    restart_policy_hash: str
    rollback_policy_hash: str


@dataclass(frozen=True, slots=True)
class FrozenCampaignContractAuthority:
    """Read-only source for the one frozen Gate 5B Campaign contract."""

    expected: ExpectedContractBinding
    authority_fingerprint: str

    @property
    def expected_campaign_hash(self) -> str:
        """Return the only Campaign digest that may be activated."""

        return self.expected.campaign_hash

    @property
    def expected_contract_hash(self) -> str:
        """Return the only Contract digest that may reach delivery."""

        return self.expected.contract_hash

    @property
    def expected_target_hash(self) -> str:
        """Return the only redacted target digest that may be used."""

        return self.expected.target_hash

    @property
    def expected_target_hash_algorithm(self) -> str:
        """Return the frozen private-target digest algorithm."""

        return self.expected.target_hash_algorithm

    @property
    def expected_target_normalization_version(self) -> str:
        """Return the frozen private-target normalization version."""

        return self.expected.target_normalization_version

    @property
    def expected_response_constraints_hash(self) -> str:
        """Return the frozen bounded-response constraints digest."""

        return self.expected.response_constraints_hash

    @property
    def expected_trigger_mode(self) -> str:
        """Return the frozen explicit-wake trigger mode."""

        return self.expected.trigger_mode

    @property
    def expected_response_mode(self) -> str:
        """Return the frozen bounded-response mode."""

        return self.expected.response_mode

    @property
    def expected_budget_contract(self) -> tuple[int, int, int, int]:
        """Return the frozen total/event/retry/timeout budget tuple."""

        return (
            self.expected.total_budget,
            self.expected.per_event_budget,
            self.expected.retry_budget,
            self.expected.timeout_seconds,
        )

    @property
    def expected_stop_conditions_hash(self) -> str:
        """Return the immutable mandatory-DRAINING conditions digest."""

        return self.expected.stop_conditions_hash

    @property
    def expected_restart_policy_hash(self) -> str:
        """Return the immutable restart-to-SHADOW policy digest."""

        return self.expected.restart_policy_hash

    @property
    def expected_rollback_policy_hash(self) -> str:
        """Return the immutable rollback policy digest."""

        return self.expected.rollback_policy_hash

    @classmethod
    def load_production(cls) -> FrozenCampaignContractAuthority:
        """Load the sole production manifest without parsing the Markdown packet."""

        root = Path(__file__).resolve().parents[3]
        packet_path = (
            root / ".agents" / "GATE_5B_LIMITED_PRODUCTION_AUTHORIZATION_PACKET.md"
        )
        try:
            packet_hash = hashlib.sha256(packet_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise FrozenCampaignContractAuthorityError("PACKET_UNAVAILABLE") from exc
        if packet_hash != _PRODUCTION_PACKET_HASH:
            raise FrozenCampaignContractAuthorityError("PACKET_HASH_INVALID")
        return cls._load(
            root / ".agents" / _MANIFEST_NAME,
            _PRODUCTION_PACKET_HASH,
            expected_manifest_hash=_PRODUCTION_MANIFEST_HASH,
        )

    @classmethod
    def load_for_test(
        cls, manifest_path: Path, authorization_packet_hash: str
    ) -> FrozenCampaignContractAuthority:
        """Load a fixture authority for offline-only test code.

        Args:
            manifest_path: Test-owned manifest location.
            authorization_packet_hash: Expected fixture packet digest.

        Returns:
            A validated test authority.
        """

        return cls._load(manifest_path, authorization_packet_hash)

    @classmethod
    def _load(
        cls,
        manifest_path: Path,
        authorization_packet_hash: str,
        *,
        expected_manifest_hash: str | None = None,
    ) -> FrozenCampaignContractAuthority:
        """Parse and validate one canonical JSON manifest.

        Args:
            manifest_path: Machine-readable manifest path.
            authorization_packet_hash: Independently frozen packet digest.

        Returns:
            The immutable expected binding.

        Raises:
            FrozenCampaignContractAuthorityError: If any validation fails.
        """

        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FrozenCampaignContractAuthorityError("MANIFEST_UNAVAILABLE") from exc
        if not isinstance(payload, dict) or set(payload) != _REQUIRED_FIELDS:
            raise FrozenCampaignContractAuthorityError("MANIFEST_SCHEMA_INVALID")
        provided_hash = payload.pop("authorization_manifest_hash")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        actual_hash = hashlib.sha256(canonical.encode()).hexdigest()
        if provided_hash != actual_hash:
            raise FrozenCampaignContractAuthorityError("MANIFEST_HASH_INVALID")
        if expected_manifest_hash is not None and actual_hash != expected_manifest_hash:
            raise FrozenCampaignContractAuthorityError("MANIFEST_NOT_FROZEN")
        if payload["authorization_packet_hash"] != authorization_packet_hash:
            raise FrozenCampaignContractAuthorityError("PACKET_HASH_INVALID")
        if (
            payload["schema_version"] != 1
            or payload["target_hash_algorithm"] != TARGET_HASH_ALGORITHM
            or payload["target_normalization_version"] != TARGET_NORMALIZATION_VERSION
            or payload["trigger_mode"] != "EXPLICIT_USER_WAKE_FROM_WHITELIST"
            or payload["response_mode"] != "BOUNDED_AGENT_RESPONSE"
            or (
                payload["total_budget"],
                payload["per_event_budget"],
                payload["retry_budget"],
                payload["timeout_seconds"],
            )
            != (3, 1, 0, 15)
        ):
            raise FrozenCampaignContractAuthorityError("MANIFEST_CONTRACT_INVALID")
        digest_values = [
            payload["campaign_hash"],
            payload["contract_hash"],
            payload["target_hash"],
            payload["response_constraints_hash"],
            payload["stop_conditions_hash"],
            payload["restart_policy_hash"],
            payload["rollback_policy_hash"],
            payload["authorization_packet_hash"],
        ]
        if any(
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
            for value in digest_values
        ):
            raise FrozenCampaignContractAuthorityError("MANIFEST_DIGEST_INVALID")
        return cls(
            ExpectedContractBinding(
                campaign_hash=payload["campaign_hash"],
                contract_hash=payload["contract_hash"],
                target_hash=payload["target_hash"],
                target_hash_algorithm=payload["target_hash_algorithm"],
                target_normalization_version=payload["target_normalization_version"],
                response_constraints_hash=payload["response_constraints_hash"],
                trigger_mode=payload["trigger_mode"],
                response_mode=payload["response_mode"],
                total_budget=payload["total_budget"],
                per_event_budget=payload["per_event_budget"],
                retry_budget=payload["retry_budget"],
                timeout_seconds=payload["timeout_seconds"],
                stop_conditions_hash=payload["stop_conditions_hash"],
                restart_policy_hash=payload["restart_policy_hash"],
                rollback_policy_hash=payload["rollback_policy_hash"],
            ),
            authority_fingerprint=actual_hash,
        )

    def matches(
        self,
        *,
        authority_fingerprint: str,
        campaign_hash: str,
        contract_hash: str,
        target_hash: str,
        response_constraints_hash: str,
    ) -> bool:
        """Compare a delivery object to this immutable expected binding."""

        return (
            authority_fingerprint == self.authority_fingerprint
            and campaign_hash == self.expected.campaign_hash
            and contract_hash == self.expected.contract_hash
            and target_hash == self.expected.target_hash
            and response_constraints_hash == self.expected.response_constraints_hash
        )

    def campaign_contract(self):
        """Return the frozen budget contract without accepting caller values."""

        from astrbot.core.operations.limited_campaign import CampaignContract

        return CampaignContract(
            campaign_id_hash=self.expected.campaign_hash,
            contract_hash=self.expected.contract_hash,
            target_hash=self.expected.target_hash,
            total_budget=self.expected.total_budget,
            per_event_budget=self.expected.per_event_budget,
            retry_budget=self.expected.retry_budget,
            timeout_seconds=self.expected.timeout_seconds,
        )
