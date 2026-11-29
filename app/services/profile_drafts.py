"""Owner-scoped profile drafts. Saving never submits or publishes a profile."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Account, ProfessionalDocument, ProfessionalProfile, ProfileVersion, ProfileVersionDocumentReference
from app.services.student_benefits import refresh_student_benefit_entitlement


def get_profile_draft(session: Session, account_id: uuid.UUID) -> dict[str, Any] | None:
    profile = session.scalar(
        select(ProfessionalProfile).where(ProfessionalProfile.account_id == account_id)
    )
    if profile is None:
        return None
    version = session.scalar(
        select(ProfileVersion)
        .where(ProfileVersion.professional_id == profile.id)
        .order_by(ProfileVersion.version_number.desc())
        .limit(1)
    )
    if version is not None and version.status in {"draft", "changes_requested"}:
        return {
            "professional_id": str(profile.id),
            "version_id": str(version.id),
            "source_version_id": None,
            "version_number": version.version_number,
            "profession_code": profile.profession_code,
            "status": version.status,
            "content": dict(version.content),
        }
    # Hydrate the editor from the currently approved snapshot without exposing an
    # editable version ID. The first save creates a draft and preserves publication.
    approved = session.get(ProfileVersion, profile.approved_version_id) if profile.approved_version_id else None
    if approved is None or approved.status != "approved":
        return None
    return {
        "professional_id": str(profile.id),
        "version_id": None,
        "source_version_id": str(approved.id),
        "version_number": approved.version_number,
        "profession_code": profile.profession_code,
        "status": "approved",
        "content": dict(approved.content),
    }


def profile_documents_for_version(session: Session, version_id: uuid.UUID) -> list[ProfessionalDocument]:
    """Return direct and safely reused documents for a version, oldest first."""
    referenced = select(ProfileVersionDocumentReference.document_id).where(
        ProfileVersionDocumentReference.profile_version_id == version_id
    )
    return list(session.scalars(
        select(ProfessionalDocument).where(
            (ProfessionalDocument.profile_version_id == version_id)
            | ProfessionalDocument.id.in_(referenced)
        ).order_by(ProfessionalDocument.created_at, ProfessionalDocument.id)
    ).all())


def save_profile_draft(session: Session, account_id: uuid.UUID,
                       content: dict[str, Any]) -> dict[str, Any]:
    account = session.scalar(
        select(Account).where(Account.id == account_id).with_for_update()
    )
    if account is None or account.status != "active":
        raise LookupError("Active account required")
    profile = session.scalar(
        select(ProfessionalProfile).where(
            ProfessionalProfile.account_id == account_id
        ).with_for_update()
    )
    if profile is None:
        profile = ProfessionalProfile(
            id=uuid.uuid4(), account_id=account_id,
            profession_code=content["profession_code"],
            professional_status="pending", suspended=False,
        )
        session.add(profile)
        session.flush()
    elif profile.profession_code != content["profession_code"]:
        # The profession belongs to the reviewed profile, so changes need human review.
        raise ValueError("Para alterar a profissão, solicite revisão da equipe Vivaion")

    versions = session.scalars(
        select(ProfileVersion)
        .where(ProfileVersion.professional_id == profile.id)
        .order_by(ProfileVersion.version_number.desc())
        .with_for_update()
    ).all()
    latest = versions[0] if versions else None
    if latest is not None and latest.status == "pending_review":
        raise ValueError("Há uma versão em análise. Aguarde a equipe Vivaion")
    if latest is not None and latest.status in {"draft", "changes_requested"}:
        latest.content = dict(content)
        latest.status = "draft"
        version = latest
    else:
        number = (session.scalar(
            select(func.max(ProfileVersion.version_number)).where(
                ProfileVersion.professional_id == profile.id
            )
        ) or 0) + 1
        version = ProfileVersion(
            id=uuid.uuid4(), professional_id=profile.id,
            version_number=number, content=dict(content), status="draft",
        )
        session.add(version)
        session.flush()
        # Reuse only virus-clean documents from the last approved version. Document
        # rows and file objects stay immutable; these links do not grant public access.
        if profile.approved_version_id is not None:
            clean_ids = session.scalars(select(ProfessionalDocument.id).where(
                ProfessionalDocument.profile_version_id == profile.approved_version_id,
                ProfessionalDocument.scan_status == "clean",
            )).all()
            session.add_all(ProfileVersionDocumentReference(
                profile_version_id=version.id, document_id=document_id,
            ) for document_id in clean_ids)
    session.flush()
    refresh_student_benefit_entitlement(session, account_id)
    return {
        "professional_id": str(profile.id),
        "version_id": str(version.id),
        "source_version_id": None,
        "version_number": version.version_number,
        "profession_code": profile.profession_code,
        "status": "draft",
        "content": dict(version.content),
    }
