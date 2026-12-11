"""SQLAlchemy schema for the Conecta product database (not the demo SQLite)."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    BigInteger,
    Boolean,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email_normalized: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    cpf_fingerprint: Mapped[str | None] = mapped_column(String(64), unique=True)
    cpf_match_fingerprint: Mapped[str | None] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_verification")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    identities: Mapped[list[ExternalIdentity]] = relationship(back_populates="account")
    staff_membership: Mapped[StaffMembership | None] = relationship(back_populates="account", uselist=False)
    professional: Mapped[ProfessionalProfile | None] = relationship(back_populates="account", uselist=False)

    __table_args__ = (CheckConstraint("status IN ('pending_verification','active','blocked','closed')", name="ck_accounts_status"),)


class AccountBillingProfile(Base):
    """Private billing contact; government ID remains only as Account HMAC fingerprint."""
    __tablename__ = "account_billing_profiles"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone_e164: Mapped[str] = mapped_column(String(16), nullable=False)
    consent_version: Mapped[str] = mapped_column(String(40), nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("length(trim(full_name)) BETWEEN 2 AND 120", name="ck_billing_profile_name"),
        CheckConstraint("phone_e164 ~ '^[+][1-9][0-9]{7,14}$'", name="ck_billing_profile_phone").ddl_if(dialect="postgresql"),
    )


class AccountCredential(Base):
    __tablename__ = "account_credentials"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccountContact(Base):
    """Minimum private contact data collected when an account submits a service review."""
    __tablename__ = "account_contacts"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone_e164: Mapped[str] = mapped_column(String(16), nullable=False)
    consent_version: Mapped[str] = mapped_column(String(40), nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (CheckConstraint("length(trim(full_name)) >= 2", name="ck_account_contact_name"),)


class ServiceReviewInvitation(Base):
    """Single-use, expiring link created after the provider attests service completion."""
    __tablename__ = "service_review_invitations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    professional_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("professional_profiles.id", ondelete="RESTRICT"), nullable=False)
    issuer_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    service_completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    claimed_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('active','claimed','used','revoked')", name="ck_service_review_invitation_status"),
        CheckConstraint("(status = 'active' AND claimed_account_id IS NULL AND claimed_at IS NULL AND used_at IS NULL) OR (status = 'claimed' AND claimed_account_id IS NOT NULL AND claimed_at IS NOT NULL AND used_at IS NULL) OR (status = 'used' AND claimed_account_id IS NOT NULL AND claimed_at IS NOT NULL AND used_at IS NOT NULL) OR status = 'revoked'", name="ck_service_review_invitation_claim"),
        Index("ix_service_review_invitation_target", "professional_id", "status", "expires_at"),
    )


class ServiceReview(Base):
    """Private star rating. No narrative or public aggregate is stored/exposed."""
    __tablename__ = "service_reviews"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    invitation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_review_invitations.id", ondelete="RESTRICT"), unique=True, nullable=False)
    professional_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("professional_profiles.id", ondelete="RESTRICT"), nullable=False)
    reviewer_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    stars: Mapped[int] = mapped_column(Integer, nullable=False)
    service_recipient_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_email")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    moderator_actor_id: Mapped[str | None] = mapped_column(String(160))
    moderation_reason: Mapped[str | None] = mapped_column(String(500))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("stars BETWEEN 1 AND 5", name="ck_service_review_stars"),
        CheckConstraint("status IN ('pending_email','pending_review','approved','rejected')", name="ck_service_review_status"),
        CheckConstraint("(status = 'pending_email' AND email_verified_at IS NULL AND decided_at IS NULL) OR (status <> 'pending_email' AND email_verified_at IS NOT NULL)", name="ck_service_review_email"),
        CheckConstraint("(status IN ('approved','rejected') AND decided_at IS NOT NULL AND moderator_actor_id IS NOT NULL) OR (status IN ('pending_email','pending_review') AND decided_at IS NULL AND moderator_actor_id IS NULL)", name="ck_service_review_decision"),
        Index("ix_service_review_queue", "status", "submitted_at", "id"),
        Index("ix_service_review_target", "professional_id", "status", "created_at"),
        Index("ix_service_review_reviewer", "reviewer_account_id", "professional_id", "created_at"),
    )


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_email_verification_account", "account_id", "expires_at"),)


class PasswordSetupToken(Base):
    __tablename__ = "password_setup_tokens"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_password_setup_expiry", "expires_at"),)


class PasswordResetToken(Base):
    """One-use, expiring capability to replace an existing account password."""
    __tablename__ = "password_reset_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_password_reset_account", "account_id", "created_at"), Index("ix_password_reset_expiry", "expires_at"))


class AccountSession(Base):
    __tablename__ = "account_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_account_sessions_account", "account_id", "expires_at"),)


class StaffMembership(Base):
    __tablename__ = "staff_memberships"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), primary_key=True)
    role: Mapped[str] = mapped_column(String(24), nullable=False)
    active: Mapped[bool] = mapped_column(nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    account: Mapped[Account] = relationship(back_populates="staff_membership")
    __table_args__ = (CheckConstraint("role IN ('reviewer','admin')", name="ck_staff_membership_role"),)


class VivaionLogoutEvent(Base):
    __tablename__ = "vivaion_logout_events"

    jti_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_vivaion_logout_events_expires_at", "expires_at"),)


class ExternalIdentity(Base):
    __tablename__ = "external_identities"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(500), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    account: Mapped[Account] = relationship(back_populates="identities")
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_external_identity_issuer_subject"),)


class StudentAffiliation(Base):
    __tablename__ = "student_affiliations"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    issuer: Mapped[str] = mapped_column(String(500), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    last_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("issuer", "subject", name="uq_student_affiliation_issuer_subject"),
        CheckConstraint("status IN ('active','revoked')", name="ck_student_affiliation_status"),
        Index("ix_student_affiliation_status", "status"),
    )


class ProfessionalProfile(Base):
    __tablename__ = "professional_profiles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), unique=True, nullable=False)
    profession_code: Mapped[str] = mapped_column(String(32), nullable=False)
    professional_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    suspended: Mapped[bool] = mapped_column(nullable=False, default=False)
    approved_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    account: Mapped[Account] = relationship(back_populates="professional")
    versions: Mapped[list[ProfileVersion]] = relationship(back_populates="professional", foreign_keys="ProfileVersion.professional_id")
    entitlements: Mapped[list[CommercialEntitlement]] = relationship(back_populates="professional")

    __table_args__ = (
        ForeignKeyConstraint(["approved_version_id", "id"], ["profile_versions.id", "profile_versions.professional_id"], name="fk_professional_approved_version"),
        CheckConstraint("professional_status IN ('pending','approved','rejected','suspended')", name="ck_professional_status"),
        Index("ix_professional_publication", "professional_status", "suspended"),
    )


class ProfileVersion(Base):
    __tablename__ = "profile_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    professional_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("professional_profiles.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    requirements_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    professional: Mapped[ProfessionalProfile] = relationship(back_populates="versions", foreign_keys=[professional_id])
    decision: Mapped[ReviewDecision | None] = relationship(back_populates="version", uselist=False)
    documents: Mapped[list[ProfessionalDocument]] = relationship(back_populates="version")

    __table_args__ = (
        UniqueConstraint("professional_id", "version_number", name="uq_profile_version_number"),
        UniqueConstraint("id", "professional_id", name="uq_profile_version_owner"),
        CheckConstraint("version_number > 0", name="ck_profile_version_positive"),
        CheckConstraint("status IN ('draft','pending_review','changes_requested','approved','rejected')", name="ck_profile_version_status"),
    )


class ProfessionalRequirement(Base):
    """Append-only versions of the professional eligibility guidance catalog."""
    __tablename__ = "professional_requirements"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    profession_code: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    classification: Mapped[str] = mapped_column(String(24), nullable=False)
    requirements: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    source_urls: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    active: Mapped[bool] = mapped_column(nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("profession_code", "version", name="uq_professional_requirement_version"),
        CheckConstraint("version > 0", name="ck_professional_requirement_version"),
        CheckConstraint("classification IN ('regulated_profession','regulated_specialty','regulated_activity','unregulated_activity')", name="ck_professional_requirement_classification"),
        Index("ix_professional_requirement_current", "profession_code", "active", "version"),
    )


class ReviewDecision(Base):
    __tablename__ = "review_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    profile_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profile_versions.id", ondelete="RESTRICT"), unique=True, nullable=False)
    reviewer_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    reviewer_dashboard_actor_id: Mapped[str | None] = mapped_column(String(160))
    reviewer_role: Mapped[str] = mapped_column(String(24), nullable=False)
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(String(2000), nullable=False)
    reviewed_content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    version: Mapped[ProfileVersion] = relationship(back_populates="decision")
    __table_args__ = (
        CheckConstraint("reviewer_role IN ('reviewer','admin','dashboard_admin','dashboard_reviewer')", name="ck_review_human_role"),
        CheckConstraint("(reviewer_account_id IS NULL) <> (reviewer_dashboard_actor_id IS NULL)", name="ck_review_actor_source"),
        CheckConstraint("decision IN ('approved','rejected','changes_requested')", name="ck_review_decision"),
    )


class DashboardAdminRequest(Base):
    __tablename__ = "dashboard_admin_requests"

    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(160), nullable=False)
    permission: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_dashboard_admin_requests_created_at", "created_at"),)


class DashboardReviewerLink(Base):
    """Explicit one-to-one link from a Dashboard operator to an active Conecta reviewer."""
    __tablename__ = "dashboard_reviewer_links"

    dashboard_actor_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    conecta_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    linked_by_dashboard_actor_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("conecta_account_id", name="uq_dashboard_reviewer_conecta_account"),
        Index("ix_dashboard_reviewer_links_updated", "updated_at"),
    )


class GamificationConfig(Base):
    """Versioned admin-authored rules; published payloads are immutable by API contract."""
    __tablename__ = "gamification_configs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    config_type: Mapped[str] = mapped_column(String(16), nullable=False)
    config_key: Mapped[str] = mapped_column(String(80), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_by: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("config_type", "config_key", "version_number", name="uq_gamification_config_version"),
        CheckConstraint("config_type IN ('rule','badge')", name="ck_gamification_config_type"),
        CheckConstraint("status IN ('draft','published','archived')", name="ck_gamification_config_status"),
        CheckConstraint("version_number > 0", name="ck_gamification_config_version"),
        Index("ix_gamification_config_lookup", "config_type", "config_key", "status", "effective_at"),
    )


class AccountReferralCode(Base):
    __tablename__ = "account_referral_codes"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReferralAttribution(Base):
    __tablename__ = "referral_attributions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    referrer_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    referred_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), unique=True, nullable=False)
    referral_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("referrer_account_id <> referred_account_id", name="ck_referral_not_self"),
        CheckConstraint("status IN ('pending','verified','disqualified')", name="ck_referral_status"),
        Index("ix_referral_referrer_status", "referrer_account_id", "status", "created_at"),
    )


class GamificationPointEntry(Base):
    """Append-only point ledger. Corrections are separate compensating entries."""
    __tablename__ = "gamification_point_ledger"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    event_key: Mapped[str] = mapped_column(String(80), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(160), nullable=False)
    rule_key: Mapped[str] = mapped_column(String(80), nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    points_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    award_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    reversal_of: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gamification_point_ledger.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("points_delta <> 0", name="ck_gamification_points_nonzero"),
        CheckConstraint("rule_version > 0", name="ck_gamification_points_rule_version"),
        Index("ix_gamification_ledger_account_created", "account_id", "created_at"),
    )


class GamificationBadgeEvent(Base):
    """Append-only badge award and revocation history."""
    __tablename__ = "gamification_badge_ledger"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    badge_key: Mapped[str] = mapped_column(String(80), nullable=False)
    badge_version: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    event_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    reversal_of: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gamification_badge_ledger.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("badge_version > 0", name="ck_gamification_badge_version"),
        CheckConstraint("action IN ('awarded','revoked')", name="ck_gamification_badge_action"),
        CheckConstraint("(action = 'awarded' AND reversal_of IS NULL) OR (action = 'revoked' AND reversal_of IS NOT NULL)", name="ck_gamification_badge_reversal"),
        Index("ix_gamification_badge_account_created", "account_id", "created_at"),
        Index("ix_gamification_badge_lookup", "account_id", "badge_key", "badge_version", "action"),
    )


class ProfessionalDocument(Base):
    __tablename__ = "professional_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    profile_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("profile_versions.id", ondelete="RESTRICT"), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    media_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    document_type: Mapped[str] = mapped_column(String(40), nullable=False, default="other")
    scan_status: Mapped[str] = mapped_column(String(24), nullable=False, default="quarantined")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    version: Mapped[ProfileVersion] = relationship(back_populates="documents")
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="ck_document_size_positive"),
        CheckConstraint("document_type IN ('diploma','professional_registration','specialty_certificate','profile_photo','other')", name="ck_document_type"),
        CheckConstraint("scan_status IN ('quarantined','clean','rejected')", name="ck_document_scan_status"),
    )


class ProfileVersionDocumentReference(Base):
    """Reuse an immutable, clean document in a later profile version."""
    __tablename__ = "profile_version_document_references"

    profile_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("profile_versions.id", ondelete="CASCADE"), primary_key=True,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professional_documents.id", ondelete="RESTRICT"), primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CommercialEntitlement(Base):
    __tablename__ = "commercial_entitlements"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    professional_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("professional_profiles.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(160))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rule_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    professional: Mapped[ProfessionalProfile] = relationship(back_populates="entitlements")
    __table_args__ = (
        CheckConstraint("status IN ('subscription_active','trialing','exemption_active','payment_pending','expired','revoked')", name="ck_entitlement_status"),
        CheckConstraint("source IN ('subscription','student_link','purchase','manual')", name="ck_entitlement_source"),
        Index("ix_entitlement_active_window", "professional_id", "status", "starts_at", "expires_at"),
    )


class CommercialSubscriptionPolicy(Base):
    """Versioned commercial terms; each edit affects new billing periods only."""
    __tablename__ = "commercial_subscription_policies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    monthly_price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    grace_days: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    pause_during_student_benefit: Mapped[bool] = mapped_column(nullable=False, default=True)
    active: Mapped[bool] = mapped_column(nullable=False, default=True)
    changed_by: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("version > 0", name="ck_subscription_policy_version"),
        CheckConstraint("monthly_price_cents BETWEEN 100 AND 1000000", name="ck_subscription_policy_price"),
        CheckConstraint("grace_days BETWEEN 0 AND 180", name="ck_subscription_policy_grace"),
        Index("ix_subscription_policy_active", "active", "version"),
    )


class CommercialSubscription(Base):
    """Conecta-owned billing state, separate from the provider's event feed."""
    __tablename__ = "commercial_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    professional_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("professional_profiles.id", ondelete="RESTRICT"))
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_subscription_id: Mapped[str] = mapped_column(String(96), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    provider_status: Mapped[str | None] = mapped_column(String(32))
    monthly_price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    current_period_starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_billing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    benefit_pause_active: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="false")
    benefit_pause_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Durable marker set once when an Eduzz trial is granted and never cleared,
    # so one-trial-per-account survives the paid conversion.
    trial_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    payments: Mapped[list[CommercialPayment]] = relationship(back_populates="subscription")
    __table_args__ = (
        UniqueConstraint("provider", "provider_subscription_id", name="uq_commercial_subscription_provider_id"),
        CheckConstraint("provider IN ('appmax','eduzz')", name="ck_commercial_subscription_provider"),
        CheckConstraint("status IN ('pending','active','trialing','paused','past_due','canceled','suspended','expired','review')", name="ck_commercial_subscription_status"),
        CheckConstraint("monthly_price_cents BETWEEN 100 AND 1000000", name="ck_commercial_subscription_price"),
        CheckConstraint("policy_version > 0", name="ck_commercial_subscription_policy_version"),
        CheckConstraint("current_period_ends_at IS NULL OR current_period_starts_at IS NULL OR current_period_ends_at > current_period_starts_at", name="ck_commercial_subscription_period"),
        Index("ix_commercial_subscription_account_status", "account_id", "status", "updated_at"),
        Index("ix_commercial_subscription_due", "status", "next_billing_at"),
        Index("uq_commercial_subscription_one_trial_per_account", "account_id", unique=True,
              postgresql_where=text("trial_started_at IS NOT NULL"),
              sqlite_where=text("trial_started_at IS NOT NULL")),
    )


class CommercialSubscriptionOperation(Base):
    """Durable, idempotent request to synchronize an Appmax subscription."""
    __tablename__ = "commercial_subscription_operations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("commercial_subscriptions.id", ondelete="RESTRICT"), nullable=False)
    operation_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    desired_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    subscription: Mapped[CommercialSubscription] = relationship()
    __table_args__ = (
        CheckConstraint("action IN ('pause','activate','cancel')", name="ck_subscription_operation_action"),
        CheckConstraint("status IN ('queued','processing','retry','completed','review','superseded')", name="ck_subscription_operation_status"),
        CheckConstraint("attempts >= 0", name="ck_subscription_operation_attempts"),
        Index("ix_subscription_operation_due", "status", "next_attempt_at", "created_at"),
        Index("ix_subscription_operation_target", "subscription_id", "status", "created_at"),
    )


class PaidCycleCredit(Base):
    """Frozen paid time remaining when Student eligibility pauses recurring billing.

    The provider's original payment and cycle are immutable source evidence;
    this record records a separate local entitlement, not a gateway schedule.
    """
    __tablename__ = "paid_cycle_credits"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("commercial_subscriptions.id", ondelete="RESTRICT"), nullable=False)
    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("commercial_payments.id", ondelete="RESTRICT"), nullable=False, unique=True)
    source_period_starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_period_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    original_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remaining_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False)
    consumed_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    release_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="held")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("original_seconds > 0 AND remaining_seconds >= 0 AND consumed_seconds >= 0", name="ck_paid_cycle_credit_seconds"),
        CheckConstraint("source_period_ends_at > source_period_starts_at", name="ck_paid_cycle_credit_period"),
        CheckConstraint("state IN ('held','consuming','consumed','void','review')", name="ck_paid_cycle_credit_state"),
        Index("ix_paid_cycle_credit_subscription", "subscription_id", "state", "release_at"),
    )


class PaidCycleCreditEvent(Base):
    """Append-only transitions with stable idempotency keys and no personal data."""
    __tablename__ = "paid_cycle_credit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    credit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paid_cycle_credits.id", ondelete="RESTRICT"), nullable=False)
    event_key: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    previous_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remaining_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False)
    old_release_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    new_release_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(120), nullable=False)
    __table_args__ = (
        CheckConstraint("previous_seconds >= 0 AND remaining_seconds >= 0", name="ck_paid_cycle_event_seconds"),
        Index("ix_paid_cycle_event_credit_time", "credit_id", "occurred_at"),
    )


class CommercialCheckoutAttempt(Base):
    """Minimal server-side link from a Conecta account to a provider checkout."""
    __tablename__ = "commercial_checkout_attempts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    professional_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("professional_profiles.id", ondelete="RESTRICT"))
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="eduzz", server_default="eduzz")
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_customer_id: Mapped[str | None] = mapped_column(String(96))
    provider_order_id: Mapped[str | None] = mapped_column(String(96), unique=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(96), unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="initiating")
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("account_id", "idempotency_key", name="uq_checkout_attempt_account_key"),
        CheckConstraint("provider IN ('appmax','eduzz')", name="ck_checkout_attempt_provider"),
        CheckConstraint("status IN ('initiating','payment_pending','processing','authorized','active','failed','canceled','review')", name="ck_checkout_attempt_status"),
        CheckConstraint("amount_cents BETWEEN 100 AND 1000000", name="ck_checkout_attempt_amount"),
        CheckConstraint("policy_version > 0", name="ck_checkout_attempt_policy_version"),
        Index("ix_checkout_attempt_account_status", "account_id", "status", "updated_at"),
    )


class CommercialPayment(Base):
    """Minimal payment/adjustment ledger; no raw gateway payload or card data."""
    __tablename__ = "commercial_payments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("commercial_subscriptions.id", ondelete="RESTRICT"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_order_id: Mapped[str] = mapped_column(String(96), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    refunded_amount_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="BRL")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    subscription: Mapped[CommercialSubscription] = relationship(back_populates="payments")
    __table_args__ = (
        UniqueConstraint("provider", "provider_order_id", name="uq_commercial_payment_provider_order"),
        CheckConstraint("provider IN ('appmax','eduzz')", name="ck_commercial_payment_provider"),
        CheckConstraint("amount_cents >= 0 AND refunded_amount_cents BETWEEN 0 AND amount_cents", name="ck_commercial_payment_amounts"),
        CheckConstraint("status IN ('pending','paid','failed','partially_refunded','refunded','chargeback_pending','chargeback_lost','chargeback_won')", name="ck_commercial_payment_status"),
        CheckConstraint("period_ends_at IS NULL OR period_starts_at IS NULL OR period_ends_at > period_starts_at", name="ck_commercial_payment_period"),
        Index("ix_commercial_payment_subscription_created", "subscription_id", "created_at"),
        Index("ix_commercial_payment_subscription_period", "subscription_id", "period_ends_at"),
        Index("ix_commercial_payment_status_created", "status", "created_at"),
    )


class BenefitRule(Base):
    __tablename__ = "benefit_rules"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    product_reference: Mapped[str] = mapped_column(String(160), nullable=False)
    benefit_type: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_days: Mapped[int | None] = mapped_column(Integer)
    duration_months: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("provider", "product_reference", "version", name="uq_benefit_rule_version"),
        CheckConstraint("benefit_type IN ('exemption','subscription_credit')", name="ck_benefit_type"),
        CheckConstraint("duration_days IS NULL OR duration_days > 0", name="ck_benefit_duration"),
        CheckConstraint("duration_months IS NULL OR duration_months > 0", name="ck_benefit_months"),
        CheckConstraint("duration_days IS NULL OR duration_months IS NULL", name="ck_benefit_single_duration_unit"),
        CheckConstraint("benefit_type <> 'exemption' OR duration_days IS NOT NULL OR duration_months IS NOT NULL", name="ck_exemption_duration_configured"),
    )


class ProviderEvent(Base):
    __tablename__ = "provider_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    processing_status: Mapped[str] = mapped_column(String(24), nullable=False, default="received")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id", name="uq_provider_event"),
        CheckConstraint("processing_status IN ('received','processed','ignored','failed')", name="ck_provider_event_status"),
    )


class StudentBenefitLedgerEntry(Base):
    """Append-only accounting snapshots for Student benefit grants and reversals."""
    __tablename__ = "student_benefit_ledger_entries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    source_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    product_type: Mapped[str] = mapped_column(String(32), nullable=False)
    benefit_months: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_fraction: Mapped[Decimal | None] = mapped_column(Numeric(6, 5))
    new_fraction: Mapped[Decimal] = mapped_column(Numeric(6, 5), nullable=False)
    consumed_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    duration_delta_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    effective_duration_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint("action IN ('grant','partial_refund','revocation','compensation')", name="ck_student_benefit_ledger_action"),
        CheckConstraint("benefit_months > 0", name="ck_student_benefit_ledger_months"),
        CheckConstraint("consumed_seconds >= 0 AND effective_duration_seconds >= 0", name="ck_student_benefit_ledger_durations"),
        CheckConstraint("new_fraction >= 0 AND new_fraction <= 1", name="ck_student_benefit_ledger_fraction"),
        Index("ix_student_benefit_ledger_account_source", "account_id", "source_reference", "recorded_at"),
    )


class StudentCourseCatalogMapping(Base):
    """Conecta-owned search metadata keyed by the upstream Student course UUID."""
    __tablename__ = "student_course_catalog_mappings"

    student_course_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    course_title: Mapped[str] = mapped_column(String(255), nullable=False)
    search_topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    updated_by: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("length(trim(course_title)) BETWEEN 2 AND 255", name="ck_student_course_mapping_title"),
        Index("ix_student_course_mapping_updated", "updated_at"),
    )


class StudentCourseCompletion(Base):
    __tablename__ = "student_course_completions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(64), nullable=False)
    student_course_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    search_topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    product_type: Mapped[str] = mapped_column(String(32), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("provider", "source_reference", name="uq_student_course_completion_source"),
        CheckConstraint("provider = 'vivaion_student'", name="ck_student_course_completion_provider"),
        CheckConstraint("length(product_type) BETWEEN 2 AND 32 AND product_type = lower(product_type)", name="ck_student_course_completion_type"),
        Index("ix_student_course_completion_account", "account_id", "completed_at"),
    )


class EmailOutbox(Base):
    __tablename__ = "email_outbox"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    template: Mapped[str] = mapped_column(String(40), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id", "template", name="uq_email_outbox_provider_event_template"),
        CheckConstraint("provider IN ('vivaion_student','conecta_notifications')", name="ck_email_outbox_provider"),
        CheckConstraint("template IN ('password_setup','benefit_expiry')", name="ck_email_outbox_template"),
        CheckConstraint("status IN ('pending','processing','sent','dead')", name="ck_email_outbox_status"),
        CheckConstraint("attempt_count >= 0", name="ck_email_outbox_attempts"),
        Index("ix_email_outbox_pending", "status", "next_attempt_at", "created_at"),
    )


class AccountNotification(Base):
    __tablename__ = "account_notifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    notification_key: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(String(1000), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    benefit_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("account_id", "notification_key", name="uq_account_notification_key"),
        CheckConstraint("category IN ('benefit_expiry')", name="ck_account_notification_category"),
        Index("ix_account_notifications_account_created", "account_id", "created_at"),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(80), nullable=False)
    target_id: Mapped[str] = mapped_column(String(160), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StudentProductBenefit(Base):
    __tablename__ = "student_product_benefits"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(64), nullable=False)
    product_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    purchased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    access_released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    benefit_fraction: Mapped[Decimal] = mapped_column(Numeric(6, 5), nullable=False, default=Decimal("1"))
    source_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    benefit_months: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("provider", "source_reference", name="uq_student_benefit_source"),
        CheckConstraint("provider = 'vivaion_student'", name="ck_student_benefit_provider"),
        CheckConstraint("length(product_type) BETWEEN 2 AND 32 AND product_type = lower(product_type)", name="ck_student_benefit_product_type"),
        CheckConstraint("benefit_fraction > 0 AND benefit_fraction <= 1", name="ck_student_benefit_fraction"),
        CheckConstraint("status IN ('active','revoked')", name="ck_student_benefit_status"),
        CheckConstraint("benefit_months > 0", name="ck_student_benefit_months_positive"),
        Index("ix_student_benefit_account_release", "account_id", "status", "access_released_at"),
    )
