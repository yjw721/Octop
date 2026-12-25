"""API access-control tests for institution standard packages."""

from __future__ import annotations

from typing import Any, cast

import pytest
from fastapi import HTTPException

from octop.api.routers.asset_review import (
    _standard_item_or_404,
    _standard_package_or_404,
)
from octop.infra.db.repos.asset_review import AssetReviewRepo
from octop.infra.users.identity import User


class _Repo:
    def __init__(self) -> None:
        self.packages = {
            "pkg-owner-7": {"package_id": "pkg-owner-7", "owner_user_id": 7},
            "pkg-owner-8": {"package_id": "pkg-owner-8", "owner_user_id": 8},
        }
        self.items = {
            "item-owner-8": {"item_id": "item-owner-8", "package_id": "pkg-owner-8"}
        }

    def get_standard_package(self, package_id: str) -> dict[str, Any] | None:
        return self.packages.get(package_id)

    def get_standard_item(self, item_id: str) -> dict[str, Any] | None:
        return self.items.get(item_id)


def _user(user_id: int, role: str = "user") -> User:
    return User(
        id=user_id,
        username=f"user-{user_id}",
        role=role,
        display_name=None,
    )


def test_standard_package_access_is_owner_scoped() -> None:
    repo = cast(AssetReviewRepo, _Repo())

    package = _standard_package_or_404(repo, "pkg-owner-7", _user(7))
    assert package["owner_user_id"] == 7
    with pytest.raises(HTTPException) as error:
        _standard_package_or_404(repo, "pkg-owner-8", _user(7))

    assert error.value.status_code == 404
    assert error.value.detail == "standard package not found"


@pytest.mark.parametrize("item_id", ["item-owner-8", "missing-item"])
def test_cross_owner_and_unknown_items_have_identical_not_found_response(
    item_id: str,
) -> None:
    repo = cast(AssetReviewRepo, _Repo())

    with pytest.raises(HTTPException) as error:
        _standard_item_or_404(repo, item_id, _user(7))

    assert error.value.status_code == 404
    assert error.value.detail == "standard item not found"


def test_admin_can_access_another_owners_standard_item() -> None:
    repo = cast(AssetReviewRepo, _Repo())

    item = _standard_item_or_404(repo, "item-owner-8", _user(99, role="admin"))

    assert item["package_id"] == "pkg-owner-8"
