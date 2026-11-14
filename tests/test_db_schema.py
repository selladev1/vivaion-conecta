import pytest
from sqlalchemy import create_engine

from app.db.models import Base, BenefitRule, ProfessionalProfile, ProfileVersion, StudentProductBenefit
from app.db.session import create_product_engine


def test_product_metadata_creates_complete_isolated_schema_on_sqlite():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    assert set(Base.metadata.tables) == {
        "accounts",
        "external_identities",
        "staff_memberships",
        "professional_profiles",
        "profile_versions",
        "review_decisions",
        "professional_documents",
        "commercial_entitlements",
        "benefit_rules",
        "provider_events",
        "audit_events",
        "account_credentials",
        "email_verification_tokens",
        "account_sessions",
        "password_setup_tokens",
        "student_affiliations",
        "student_product_benefits",
        "student_course_completions",
        "email_outbox",
        "dashboard_admin_requests",
        "gamification_configs",
        "gamification_point_ledger",
        "gamification_badge_ledger",
        "account_referral_codes",
        "referral_attributions",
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
