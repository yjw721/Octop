"""Application service for configuration validation, lifecycle, and rollback."""

from __future__ import annotations

from typing import Any

from octop.infra.asset_review.configuration_validation import (
    ConfigurationSchemaRegistry,
)
from octop.infra.db.repos.asset_review import AssetReviewRepo


class ConfigurationService:
    def __init__(
        self,
        repository: AssetReviewRepo,
        schema_registry: ConfigurationSchemaRegistry,
    ) -> None:
        self._repository = repository
        self._schema_registry = schema_registry

    def validate_revision(
        self,
        revision_id: str,
        *,
        executed_by: int,
    ) -> dict[str, Any]:
        revision = self._repository.get_configuration_revision(revision_id)
        if revision is None:
            raise ValueError("configuration revision not found")
        result = self._schema_registry.validate(
            config_type=str(revision["config_type"]),
            schema_version=int(revision["schema_version"]),
            configuration=revision["configuration"],
        )
        return self._repository.record_configuration_validation(
            revision_id,
            validator_version=result.validator_version,
            passed=result.passed,
            diagnostics=result.diagnostics,
            executed_by=executed_by,
        )

    def start_testing(self, revision_id: str, *, actor_user_id: int) -> dict[str, Any] | None:
        return self._repository.transition_configuration_revision(
            revision_id,
            target_status="testing",
            actor_user_id=actor_user_id,
        )

    def submit_for_approval(
        self, revision_id: str, *, actor_user_id: int, comment: str = ""
    ) -> dict[str, Any] | None:
        return self._repository.transition_configuration_revision(
            revision_id,
            target_status="pending_approval",
            actor_user_id=actor_user_id,
            comment=comment,
        )

    def publish(
        self, revision_id: str, *, approver_user_id: int, comment: str = ""
    ) -> dict[str, Any] | None:
        return self._repository.transition_configuration_revision(
            revision_id,
            target_status="published",
            actor_user_id=approver_user_id,
            comment=comment,
        )

    def rollback_to_revision(
        self,
        source_revision_id: str,
        *,
        created_by: int,
    ) -> dict[str, Any]:
        source = self._repository.get_configuration_revision(source_revision_id)
        if source is None:
            raise ValueError("source configuration revision not found")
        return self._repository.create_configuration_revision(
            owner_user_id=int(source["owner_user_id"]),
            config_type=str(source["config_type"]),
            config_key=str(source["config_key"]),
            configuration=source["configuration"],
            schema_version=int(source["schema_version"]),
            created_by=created_by,
            derived_from_revision_id=source_revision_id,
        )
