from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    Base,
    CommercialEntitlement,
    ProfessionalProfile,
    ProfileVersion,
    StaffMembership,
)
from app.services.profile_drafts import get_profile_draft, save_profile_draft
from app.services.professionals import (
    decide_profile_version,
    public_profile,
    submit_profile_version,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def create_professional(db, *, approved=False):
    account = Account(id=uuid.uuid4(), email_normalized=f"{uuid.uuid4()}@example.test", status="active")
    profile = ProfessionalProfile(
        id=uuid.uuid4(), account_id=account.id, profession_code="fono",
        professional_status="pending", suspended=False,
    )
    db.add_all([account, profile])
    db.flush()
    if approved:
        version = ProfileVersion(
            id=uuid.uuid4(), professional_id=profile.id, version_number=1,
            content={"headline": "Versão aprovada"}, status="approved",
        )
        db.add(version)
        db.flush()
        profile.professional_status = "approved"
        profile.approved_version_id = version.id
    return account, profile


def reviewer(db):
    account = Account(id=uuid.uuid4(), email_normalized=f"{uuid.uuid4()}@example.test", status="active")
    db.add(account)
    db.flush()
    db.add(StaffMembership(account_id=account.id, role="reviewer", active=True))
    db.flush()
    return account


def grant_active(db, profile, *, expires_at=None):
    now = datetime.now(timezone.utc)
    db.add(CommercialEntitlement(
        id=uuid.uuid4(), professional_id=profile.id,
        status="subscription_active", source="subscription",
        starts_at=now - timedelta(minutes=1), expires_at=expires_at,
    ))
    db.flush()


def test_publication_requires_all_gates_and_uses_approved_snapshot(db):
    account, profile = create_professional(db, approved=True)
    assert public_profile(db, profile.id) is None
    grant_active(db, profile)
    assert public_profile(db, profile.id) == {"headline": "Versão aprovada"}

    account.status = "blocked"
    assert public_profile(db, profile.id) is None
    account.status = "active"
    profile.suspended = True
    profile.professional_status = "suspended"
    assert public_profile(db, profile.id) is None


def test_expired_entitlement_hides_profile(db):
    _, profile = create_professional(db, approved=True)
    grant_active(db, profile, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    assert public_profile(db, profile.id) is None


def test_pending_and_rejected_updates_keep_old_public_version(db):
    _, profile = create_professional(db, approved=True)
    grant_active(db, profile)
    old_id = profile.approved_version_id
    pending = submit_profile_version(db, profile.id, {"headline": "Nova versão"})
    assert public_profile(db, profile.id) == {"headline": "Versão aprovada"}
    staff = reviewer(db)
    decide_profile_version(
        db, professional_id=profile.id, version_id=pending.id,
        reviewer_account_id=staff.id, decision="rejected", reason="Corrigir a formação",
    )
    assert profile.approved_version_id == old_id
    assert public_profile(db, profile.id) == {"headline": "Versão aprovada"}


def test_only_staff_members_can_review_and_decision_is_audited(db):
    _, profile = create_professional(db)
    pending = submit_profile_version(db, profile.id, {"headline": "Perfil"})
    non_staff = Account(id=uuid.uuid4(), email_normalized=f"{uuid.uuid4()}@example.test", status="active")
    db.add(non_staff)
    db.flush()
    with pytest.raises(PermissionError, match="human reviewer"):
        decide_profile_version(
            db, professional_id=profile.id, version_id=pending.id,
            reviewer_account_id=non_staff.id, decision="approved", reason="OK",
        )
    staff = reviewer(db)
    decide_profile_version(
        db, professional_id=profile.id, version_id=pending.id,
        reviewer_account_id=staff.id, decision="approved", reason="Registro conferido",
    )
    assert profile.approved_version_id == pending.id
    assert pending.decision.reviewer_account_id == staff.id
    assert pending.decision.reviewer_role == "reviewer"
    assert pending.decision.reason == "Registro conferido"


def test_changes_requested_remains_distinct_and_can_be_corrected(db):
    account, profile = create_professional(db)
    staff = reviewer(db)
    first = submit_profile_version(db, profile.id, {"headline": "Rascunho"})
    decide_profile_version(
        db, professional_id=profile.id, version_id=first.id,
        reviewer_account_id=staff.id, decision="changes_requested", reason="Falta comprovante",
    )
    assert first.status == "changes_requested"
    assert first.decision.reviewed_content == {"headline": "Rascunho"}
    second = submit_profile_version(db, profile.id, {"headline": "Corrigido"})
    assert second.version_number == 2


def test_review_cannot_cross_professional_accounts(db):
    staff = reviewer(db)
    _, first_profile = create_professional(db)
    _, second_profile = create_professional(db)
    first_version = submit_profile_version(db, first_profile.id, {"headline": "Um"})
    with pytest.raises(LookupError, match="not found"):
        decide_profile_version(
            db, professional_id=second_profile.id, version_id=first_version.id,
            reviewer_account_id=staff.id, decision="approved", reason="Não pertence",
        )


def test_professional_with_reviewer_role_cannot_approve_own_profile(db):
    account, profile = create_professional(db)
    db.add(StaffMembership(account_id=account.id, role="reviewer", active=True))
    db.flush()
    version = submit_profile_version(db, profile.id, {"headline": "Perfil próprio"})
    with pytest.raises(PermissionError, match="self|própri|own"):
        decide_profile_version(db, professional_id=profile.id, version_id=version.id,
            reviewer_account_id=account.id, decision="approved", reason="Conferência indevida")
    assert version.status == "pending_review"
    assert profile.approved_version_id is None
