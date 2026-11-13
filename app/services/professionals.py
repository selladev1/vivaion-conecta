"""Transactional persistence operations for profile review and publication."""
from datetime import datetime, timezone
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    CommercialEntitlement,
    ProfessionalProfile,
    ProfileVersion,
    ReviewDecision,
    StaffMembership,
)


ACTIVE_COMMERCIAL_STATES = {"subscription_active", "exemption_active"}


def submit_profile_version(session: Session, professional_id: uuid.UUID,
                           content: dict[str, Any]) -> ProfileVersion:
    """Create a pending snapshot; never mutate the currently approved snapshot."""
    profile = session.scalar(
        select(ProfessionalProfile)
        .where(ProfessionalProfile.id == professional_id)
        .with_for_update()
    )
    if profile is None:
        raise LookupError("Professional profile not found")
    pending_exists = session.scalar(
        select(ProfileVersion.id).where(
            ProfileVersion.professional_id == professional_id,
            ProfileVersion.status == "pending_review",
        ).limit(1)
    )
    if pending_exists:
        raise ValueError("A profile version is already awaiting review")
    latest = session.scalar(
        select(func.max(ProfileVersion.version_number)).where(
            ProfileVersion.professional_id == professional_id
        )
    ) or 0
    version = ProfileVersion(
        id=uuid.uuid4(),
        professional_id=professional_id,
        version_number=latest + 1,
        content=dict(content),
        status="pending_review",
        submitted_at=datetime.now(timezone.utc),
    )
    session.add(version)
    if profile.approved_version_id is None and not profile.suspended:
        profile.professional_status = "pending"
    session.flush()
    return version


def decide_profile_version(session: Session, *, professional_id: uuid.UUID,
                           version_id: uuid.UUID, reviewer_account_id: uuid.UUID,
                           decision: str, reason: str) -> ProfileVersion:
    """Only an active staff membership may decide; caller must supply session identity."""
    membership = session.scalar(
        select(StaffMembership)
        .join(Account, StaffMembership.account_id == Account.id)
        .where(
            StaffMembership.account_id == reviewer_account_id,
            StaffMembership.active.is_(True),
            Account.status == "active",
        )
    )
    if membership is None:
        raise PermissionError("Active human reviewer membership is required")
    if decision not in {"approved", "rejected", "changes_requested"}:
        raise ValueError("Unsupported review decision")
    if not reason.strip():
        raise ValueError("A decision reason is required")

    profile = session.scalar(
        select(ProfessionalProfile)
        .where(ProfessionalProfile.id == professional_id)
        .with_for_update()
    )
    version = session.scalar(
        select(ProfileVersion)
        .where(
            ProfileVersion.id == version_id,
            ProfileVersion.professional_id == professional_id,
        )
        .with_for_update()
    )
    if profile is None or version is None:
        raise LookupError("Profile version not found")
    if version.status != "pending_review":
        raise ValueError("Only a pending version can be reviewed")

    version.status = "approved" if decision == "approved" else "rejected"
    session.add(ReviewDecision(
        id=uuid.uuid4(),
        profile_version_id=version.id,
        reviewer_account_id=reviewer_account_id,
        reviewer_role=membership.role,
        decision=decision,
        reason=reason.strip(),
        decided_at=datetime.now(timezone.utc),
    ))
    if decision == "approved":
        profile.approved_version_id = version.id
        profile.professional_status = "suspended" if profile.suspended else "approved"
    elif decision == "rejected" and profile.approved_version_id is None:
        profile.professional_status = "rejected"
    session.flush()
    return version


def public_profile(session: Session, professional_id: uuid.UUID,
                   *, now: datetime | None = None) -> dict[str, Any] | None:
    """Apply professional, account, commercial and suspension gates in one query."""
    now = now or datetime.now(timezone.utc)
    row = session.execute(
        select(ProfileVersion.content)
        .join(ProfessionalProfile, ProfileVersion.id == ProfessionalProfile.approved_version_id)
        .join(Account, ProfessionalProfile.account_id == Account.id)
        .where(
            ProfessionalProfile.id == professional_id,
            ProfessionalProfile.professional_status == "approved",
            ProfessionalProfile.suspended.is_(False),
            Account.status == "active",
            ProfileVersion.status == "approved",
            select(CommercialEntitlement.id).where(
                CommercialEntitlement.professional_id == professional_id,
                CommercialEntitlement.status.in_(ACTIVE_COMMERCIAL_STATES),
                CommercialEntitlement.starts_at <= now,
                (CommercialEntitlement.expires_at.is_(None) |
                 (CommercialEntitlement.expires_at > now)),
            ).exists(),
        )
    ).scalar_one_or_none()
    return dict(row) if row is not None else None
