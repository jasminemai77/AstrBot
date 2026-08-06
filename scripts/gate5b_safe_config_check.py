"""Emit only redacted Gate 5B private-config Authority verification fields."""

from __future__ import annotations

from pathlib import Path

from astrbot.core.operations.frozen_campaign_contract_authority import (
    FrozenCampaignContractAuthority,
)
from astrbot.core.operations.safe_config_loader import verify_private_config_authority


def main() -> int:
    """Run the review-only config verification without exposing private input.

    Returns:
        Zero for a valid Authority-bound configuration and one otherwise.
    """

    try:
        authority = FrozenCampaignContractAuthority.load_production()
        result = verify_private_config_authority(
            Path("data/cmd_config.json"),
            expected_target_hash=authority.expected_target_hash,
            expected_target_hash_algorithm=authority.expected_target_hash_algorithm,
            expected_target_normalization_version=(
                authority.expected_target_normalization_version
            ),
        )
        enabled = (
            "UNKNOWN"
            if result.whitelist_enabled is None
            else str(result.whitelist_enabled).lower()
        )
        count = (
            "UNKNOWN"
            if result.whitelist_entry_count is None
            else str(result.whitelist_entry_count)
        )
        print(f"config_status={result.config_status}")
        print(f"whitelist_enabled={enabled}")
        print(f"whitelist_entry_count={count}")
        print(f"whitelist_shape_valid={str(result.whitelist_shape_valid).lower()}")
        print(
            "target_hash_algorithm_valid="
            f"{str(result.target_hash_algorithm_valid).lower()}"
        )
        print(
            "target_normalization_version_valid="
            f"{str(result.target_normalization_version_valid).lower()}"
        )
        print(
            "authority_target_hash_matches_private_config="
            f"{str(result.authority_target_hash_matches_private_config).lower()}"
        )
        print("sensitive_plaintext_emitted=false")
        if result.reason is not None:
            print(f"reason={result.reason.value}")
        return 0 if result.config_status == "CONFIG_VALID" else 1
    except Exception:
        print("config_status=CONFIG_INVALID")
        print("whitelist_enabled=UNKNOWN")
        print("whitelist_entry_count=UNKNOWN")
        print("whitelist_shape_valid=false")
        print("target_hash_algorithm_valid=false")
        print("target_normalization_version_valid=false")
        print("authority_target_hash_matches_private_config=false")
        print("sensitive_plaintext_emitted=false")
        print("reason=CONFIG_PARSE_FAILED")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
