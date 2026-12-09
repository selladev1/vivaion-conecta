import pytest
from pathlib import Path
from sqlalchemy import create_engine

from app.db.models import Base, BenefitRule, CommercialCheckoutAttempt, ProfessionalProfile, ProfileVersion, StudentProductBenefit
from app.db.session import create_product_engine


def test_product_metadata_creates_complete_isolated_schema_on_sqlite():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    assert set(Base.metadata.tables) == {
        "account_billing_profiles", "account_contacts", "account_credentials",
        "account_notifications", "account_referral_codes", "account_sessions", "accounts",
        "audit_events", "benefit_rules", "commercial_checkout_attempts", "commercial_entitlements",
        "commercial_payments", "commercial_subscription_operations", "commercial_subscription_policies",
        "commercial_subscriptions", "dashboard_admin_requests", "dashboard_reviewer_links", "email_outbox",
        "paid_cycle_credits", "paid_cycle_credit_events",
        "email_verification_tokens", "external_identities", "gamification_badge_ledger",
        "gamification_configs", "gamification_point_ledger", "password_reset_tokens",
        "password_setup_tokens", "professional_documents", "professional_profiles",
        "professional_requirements", "profile_versions", "provider_events", "referral_attributions",
        "review_decisions", "service_review_invitations", "service_reviews", "staff_memberships",
        "student_affiliations", "student_benefit_ledger_entries", "student_course_catalog_mappings", "student_course_completions",
        "student_product_benefits", "profile_version_document_references", "vivaion_logout_events",
    }


def test_product_database_rejects_sqlite_and_other_dialects():
    with pytest.raises(RuntimeError, match="isolated PostgreSQL"):
        create_product_engine("sqlite:///demo.sqlite3")
    with pytest.raises(RuntimeError, match="isolated PostgreSQL"):
        create_product_engine("postgresql://user:password@localhost/conecta")


def test_database_constraints_encode_version_ownership_and_unconfigured_benefits():
    profile_constraints = {c.name for c in ProfessionalProfile.__table__.constraints}
    version_constraints = {c.name for c in ProfileVersion.__table__.constraints}
    benefit_constraints = {c.name for c in BenefitRule.__table__.constraints}
    assert "fk_professional_approved_version" in profile_constraints
    assert "uq_profile_version_owner" in version_constraints
    assert "ck_exemption_duration_configured" in benefit_constraints
    assert "ck_benefit_months" in benefit_constraints
    assert "ck_benefit_single_duration_unit" in benefit_constraints
    assert "uq_student_benefit_source" in {c.name for c in StudentProductBenefit.__table__.constraints}


def test_checkout_attempt_provider_constraint_supports_appmax_and_eduzz():
    constraints = {constraint.name: str(constraint.sqltext)
                   for constraint in CommercialCheckoutAttempt.__table__.constraints
                   if getattr(constraint, "sqltext", None) is not None}
    assert "appmax" in constraints["ck_checkout_attempt_provider"]
    assert "eduzz" in constraints["ck_checkout_attempt_provider"]


def test_alembic_revision_ids_fit_postgresql_version_column():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    revisions = ScriptDirectory.from_config(config).walk_revisions()
    assert all(len(revision.revision) <= 32 for revision in revisions)
