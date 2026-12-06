from datetime import datetime, timedelta, timezone
import uuid
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.models import (
    Account,
    Base,
    CommercialEntitlement,
    ProfessionalDocument,
    ProfessionalProfile,
    ProfileVersion,
    ProfileVersionDocumentReference,
    StaffMembership,
)
from app.services import profile_drafts
from app.services.profile_drafts import get_profile_draft, profile_documents_for_version, save_profile_draft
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


def test_approved_profile_hydrates_editor_and_first_save_keeps_approved_version(db):
    account, profile = create_professional(db, approved=True)
    approved = db.get(ProfileVersion, profile.approved_version_id)
    grant_active(db, profile)
    approved.content = {
        "display_name": "Dra. Marina", "headline": "Atendimento em linguagem",
        "city": "Cascavel", "state": "PR", "about": "Texto de perfil aprovado.",
    }
    document = ProfessionalDocument(
        id=uuid.uuid4(), profile_version_id=approved.id, object_key="a" * 32,
        sha256="b" * 64, media_type="application/pdf", size_bytes=1024,
        document_type="professional_registration", scan_status="clean",
    )
    db.add(document)
    db.flush()

    hydrated = get_profile_draft(db, account.id)
    assert hydrated["status"] == "approved"
    assert hydrated["version_id"] is None
    assert hydrated["source_version_id"] == str(approved.id)
    assert hydrated["content"]["display_name"] == "Dra. Marina"

    new_content = dict(hydrated["content"], headline="Atendimento em linguagem e CAA")
    saved = save_profile_draft(db, account.id, dict(new_content, profession_code="fono"))
    draft = db.get(ProfileVersion, uuid.UUID(saved["version_id"]))
    assert draft.status == "draft"
    assert profile.approved_version_id == approved.id
    assert public_profile(db, profile.id) == approved.content
    references = db.query(ProfileVersionDocumentReference).filter_by(profile_version_id=draft.id).all()
    assert [item.document_id for item in references] == [document.id]
    assert profile_documents_for_version(db, draft.id) == [document]


def test_unverified_approved_document_is_not_reused(db):
    account, profile = create_professional(db, approved=True)
    approved = db.get(ProfileVersion, profile.approved_version_id)
    document = ProfessionalDocument(
        id=uuid.uuid4(), profile_version_id=approved.id, object_key="c" * 32,
        sha256="d" * 64, media_type="application/pdf", size_bytes=1024,
        document_type="professional_registration", scan_status="quarantined",
    )
    db.add(document)
    db.flush()
    save_profile_draft(db, account.id, {"profession_code": "fono", "display_name": "A name"})
    draft = db.query(ProfileVersion).filter_by(professional_id=profile.id, status="draft").one()
    assert db.query(ProfileVersionDocumentReference).filter_by(profile_version_id=draft.id).count() == 0


def test_new_draft_keeps_clean_documents_referenced_by_the_approved_revision(monkeypatch):
    account = Account(id=uuid.uuid4(), status="active")
    profile = ProfessionalProfile(
        id=uuid.uuid4(), account_id=account.id, profession_code="fono",
        approved_version_id=uuid.uuid4(), professional_status="approved",
    )
    approved = ProfileVersion(
        id=profile.approved_version_id, professional_id=profile.id,
        version_number=3, status="approved",
    )
    original_version_id = uuid.uuid4()
    verified = ProfessionalDocument(
        id=uuid.uuid4(), profile_version_id=original_version_id,
        document_type="professional_registration", scan_status="clean",
    )
    quarantined = ProfessionalDocument(
        id=uuid.uuid4(), profile_version_id=approved.id,
        document_type="other", scan_status="quarantined",
    )
    db = Mock(spec=Session)
    db.scalar.side_effect = [account, profile, approved.version_number]
    db.scalars.return_value.all.side_effect = [[approved], []]
    approved_documents = Mock(return_value=[verified, quarantined])
    monkeypatch.setattr(profile_drafts, "profile_documents_for_version", approved_documents)
    monkeypatch.setattr(profile_drafts, "refresh_student_benefit_entitlement", Mock())

    draft = save_profile_draft(db, account.id, {"profession_code": "fono", "headline": "Perfil atualizado"})

    references = list(db.add_all.call_args.args[0])
    assert [(ref.profile_version_id, ref.document_id) for ref in references] == [
        (uuid.UUID(draft["version_id"]), verified.id),
    ]
    approved_documents.assert_called_once_with(db, approved.id)
    assert draft["version_number"] == 4
    assert profile.approved_version_id == approved.id
    assert verified.profile_version_id == original_version_id
