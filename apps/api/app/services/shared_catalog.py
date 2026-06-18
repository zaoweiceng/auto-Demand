import hashlib
import re
import unicodedata
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SharedResource


def normalize_shared_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    return re.sub(r"\s+", " ", normalized)


def shared_identity(
    category: str,
    name: str,
    signature: str = "",
    details: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    invocation_identity = signature
    if category.startswith("external_") and not invocation_identity:
        invocation_identity = str((details or {}).get("location", ""))
    return (
        normalize_shared_text(category),
        normalize_shared_text(name),
        normalize_shared_text(invocation_identity),
    )


def shared_stable_key(
    category: str,
    name: str,
    signature: str = "",
    details: dict[str, Any] | None = None,
) -> str:
    identity = "\x1f".join(shared_identity(category, name, signature, details))
    digest = hashlib.sha256(identity.encode()).hexdigest()[:32]
    return f"semantic:{normalize_shared_text(category) or 'other'}:{digest}"


def find_shared_resource(
    resources: list[SharedResource],
    category: str,
    name: str,
    signature: str = "",
    details: dict[str, Any] | None = None,
) -> SharedResource | None:
    identity = shared_identity(category, name, signature, details)
    return next(
        (
            resource
            for resource in resources
            if shared_identity(
                resource.category,
                resource.name,
                resource.signature,
                resource.details,
            )
            == identity
        ),
        None,
    )


def consolidate_shared_resources(db: Session, project_id: str) -> list[SharedResource]:
    resources = list(
        db.scalars(
            select(SharedResource)
            .where(SharedResource.project_id == project_id)
            .order_by(SharedResource.created_at, SharedResource.id)
        ).all()
    )
    groups: dict[tuple[str, str, str], list[SharedResource]] = {}
    for resource in resources:
        groups.setdefault(
            shared_identity(
                resource.category,
                resource.name,
                resource.signature,
                resource.details,
            ),
            [],
        ).append(resource)

    changed = False
    source_priority = {"manual": 3, "repository": 2, "design": 1}
    for group in groups.values():
        keeper = max(
            group,
            key=lambda item: (
                source_priority.get(item.source, 0),
                item.implementation_status == "implemented",
                len(item.description),
            ),
        )
        providers = {item.provider for item in group if item.provider}
        descriptions = [item.description for item in group if item.description]
        details: dict[str, Any] = dict(keeper.details or {})
        if len(providers) > 1:
            details["providers"] = sorted(providers)
        keeper.provider = keeper.provider or next(iter(providers), "")
        keeper.description = max(descriptions, key=len, default=keeper.description)
        keeper.implementation_status = (
            "implemented"
            if any(item.implementation_status == "implemented" for item in group)
            else "planned"
        )
        keeper.details = details
        for duplicate in group:
            if duplicate.id != keeper.id:
                db.delete(duplicate)
                changed = True
        expected_key = shared_stable_key(
            keeper.category,
            keeper.name,
            keeper.signature,
            keeper.details,
        )
        if keeper.stable_key != expected_key:
            keeper.stable_key = expected_key
            changed = True
    if changed:
        db.flush()
    return [
        max(
            group,
            key=lambda item: (
                source_priority.get(item.source, 0),
                item.implementation_status == "implemented",
                len(item.description),
            ),
        )
        for group in groups.values()
    ]
