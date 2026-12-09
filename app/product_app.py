"""Isolated product API. The existing demo app remains a separate application."""
from collections import defaultdict, deque
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import httpx
import ipaddress
import json
import logging
import os
import secrets
import uuid
from email.utils import parseaddr
import re
import threading
import time
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, and_, or_, func, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.db.session import create_product_engine, create_session_factory
from app.commercial_access import commercial_entitlement_accessible
from app.db.models import (
    Account, AccountBillingProfile, AccountContact, AccountCredential, AccountSession, VivaionLogoutEvent, AccountNotification, AccountReferralCode, AuditEvent, BenefitRule, CommercialCheckoutAttempt, CommercialEntitlement, CommercialPayment, CommercialSubscription, CommercialSubscriptionOperation, CommercialSubscriptionPolicy, DashboardAdminRequest, DashboardReviewerLink, EmailOutbox, EmailVerificationToken, ExternalIdentity, GamificationBadgeEvent, GamificationConfig, GamificationPointEntry, PasswordSetupToken, PasswordResetToken, ReferralAttribution, ServiceReview, ServiceReviewInvitation,
    ProfessionalDocument, ProfessionalProfile, ProfessionalRequirement, ProfileVersion, ProfileVersionDocumentReference, ProviderEvent, ReviewDecision, StaffMembership,
    StudentAffiliation, StudentCourseCatalogMapping, StudentCourseCompletion, StudentProductBenefit, StudentBenefitLedgerEntry, PaidCycleCredit, PaidCycleCreditEvent,
)
from app.taxonomy import PROFESSIONS, AUDIENCES, TOPICS, normalize, phrase, privacy_violation
from app.search import search_catalog
from app.services.profile_drafts import get_profile_draft, profile_documents_for_version, save_profile_draft
from app.services.readiness import database_schema_ready, expected_product_revisions
from app.services.student_course_mappings import resolve_course_search_topics
from app.services import eduzz_api
from app.services.paid_balance import PaidBalanceReviewRequired, balance_snapshot, reconcile_paid_credits
from app.services.student_benefits import (
    BENEFIT_TIMEZONE, apply_student_product_event, calculate_student_benefit_period,
    refresh_student_benefit_entitlement, revoke_student_products_on_consent_withdrawal,
    valid_product_type,
)
from app.services.gamification import award_points_for_event, compensate_points, evaluate_badges_for_event, reconcile_historical_course_completion_badge, reconcile_historical_course_completion_points, revoke_access_badges
from app.services.email_outbox import derive_password_setup_token, password_setup_secret, process_email_outbox
from app.services.documents import MAX_DOCUMENT_BYTES, detect_media_type, remove_private_document, scan_private_file, store_private_document
from app.services.professionals import decide_profile_version, submit_profile_version
from app.services.professional_review_checks import build_professional_pre_review
from app.services.vivaion_identity import IdentityResolutionError, link_vivaion_identity, resolve_vivaion_identity
from app.services.identity_cpf_match import match_account, verify_match_request
from app.services.vivaion_backchannel_logout import VivaionLogoutJwksUnavailable, verify_vivaion_logout_token
from app.services.vivaion_oidc import load_vivaion_oidc_settings, register_vivaion_oidc_client
from app.services.auth import (
    authenticate,
    check_csrf,
    create_pending_account,
    create_session,
    get_session,
    hash_password,
    verify_email,
)


logger = logging.getLogger(__name__)


class VerificationMailer(Protocol):
    def send_verification(self, email: str, token: str) -> None: ...
    def send_password_setup(self, email: str, token: str) -> None: ...
    def send_password_reset(self, email: str, token: str) -> None: ...
    def send_benefit_expiry(self, email: str, payload: dict) -> None: ...


class MailerUnavailable(RuntimeError):
    pass


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def add_calendar_month(value: datetime) -> datetime:
    """Project one monthly billing period without depending on provider nextDue."""
    next_month = value.month % 12 + 1
    next_year = value.year + (1 if value.month == 12 else 0)
    next_day = min(value.day, monthrange(next_year, next_month)[1])
    return value.replace(year=next_year, month=next_month, day=next_day)


def normalize_valid_cpf(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) != 11 or len(set(digits)) == 1:
        raise ValueError("CPF inválido")
    for length in (9, 10):
        checksum = sum(int(digits[index]) * (length + 1 - index) for index in range(length))
        digit = (checksum * 10) % 11
        if digit == 10:
            digit = 0
        if digit != int(digits[length]):
            raise ValueError("CPF inválido")
    return digits


def cpf_fingerprint(digits: str) -> str:
    secret = os.getenv("VIVAION_WEBHOOK_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("CPF fingerprint key is unavailable")
    return hmac.new(secret.encode("utf-8"), b"vivaion-conecta-cpf:v1:" + digits.encode("ascii"), hashlib.sha256).hexdigest()


class BillingIdentityInput(StrictModel):
    full_name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=8, max_length=24)
    cpf: str = Field(min_length=11, max_length=20)
    consent: bool

    @field_validator("full_name")
    @classmethod
    def normalized_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Nome inválido")
        return value

    @field_validator("phone")
    @classmethod
    def normalized_phone(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value)
        if value.strip().startswith("+"):
            digits = digits
        elif digits.startswith("0"):
            digits = digits.lstrip("0")
        if not 8 <= len(digits) <= 15 or digits.startswith("0"):
            raise ValueError("Telefone inválido")
        return "+" + digits

    @field_validator("cpf")
    @classmethod
    def valid_cpf(cls, value: str) -> str:
        return normalize_valid_cpf(value)


class RegistrationInput(StrictModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=12, max_length=128)
    referral_code: str | None = Field(default=None, min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("email")
    @classmethod
    def valid_email_shape(cls, value: str) -> str:
        value = value.strip()
        parsed = parseaddr(value)[1]
        if parsed != value or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", value):
            raise ValueError("Invalid email")
        return value.casefold()


class LoginInput(StrictModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class VerifyInput(StrictModel):
    token: str = Field(min_length=32, max_length=128)


class SetPasswordInput(StrictModel):
    token: str = Field(min_length=32, max_length=128)
    password: str = Field(min_length=12, max_length=128)


class PasswordResetRequestInput(StrictModel):
    email: str = Field(min_length=5, max_length=320)

    @field_validator("email")
    @classmethod
    def valid_email_shape(cls, value: str) -> str:
        value = value.strip()
        parsed = parseaddr(value)[1]
        if parsed != value or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", value):
            raise ValueError("Invalid email")
        return value.casefold()


class PasswordResetInput(StrictModel):
    token: str = Field(min_length=32, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=12, max_length=128)


class ProfessionalDraftInput(StrictModel):
    profession_code: str
    display_name: str = Field(min_length=2, max_length=100)
    headline: str = Field(min_length=8, max_length=160)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=2)
    about: str = Field(min_length=20, max_length=1200)
    education: str = Field(default="", max_length=800)
    experience: str = Field(default="", max_length=800)
    modes: list[str] = Field(default_factory=list, max_length=3)
    audiences: list[str] = Field(default_factory=list, max_length=4)
    topics: list[str] = Field(default_factory=list, max_length=30)
    accepting: bool = False
    public_contact_whatsapp: str = Field(default="", max_length=24)
    public_contact_consent: bool = False
    public_photo_consent: bool = False
    registry_name: str = Field(default="", max_length=80)
    registry_number: str = Field(default="", max_length=80)
    registry_state: str = Field(default="", max_length=2)
    specialty_registration: str = Field(default="", max_length=160)

    @field_validator("profession_code")
    @classmethod
    def known_profession(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", value):
            raise ValueError("Invalid profession code")
        return value

    @field_validator("display_name", "headline", "city", "state", "about")
    @classmethod
    def normalized_text(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Value is required")
        return value

    @field_validator("state")
    @classmethod
    def state_code(cls, value: str) -> str:
        value = value.upper()
        if not re.fullmatch(r"[A-Z]{2}", value):
            raise ValueError("Use the two-letter state code")
        return value

    @field_validator("modes", "audiences", "topics")
    @classmethod
    def validated_discovery_tags(cls, values: list[str], info) -> list[str]:
        allowed = {
            "modes": {"online", "presencial", "hibrido"},
            "audiences": set(AUDIENCES),
            "topics": set(TOPICS),
        }[info.field_name]
        normalized = [value.strip().lower() for value in values]
        if any(value not in allowed for value in normalized):
            raise ValueError("Escolha apenas as opções disponíveis no catálogo")
        return list(dict.fromkeys(normalized))

    @field_validator("education", "experience")
    @classmethod
    def normalized_optional_profile_text(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("public_contact_whatsapp")
    @classmethod
    def normalized_public_whatsapp(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        international = value.startswith("+")
        digits = re.sub(r"\D", "", value)
        if not international and len(digits) in {10, 11}:
            digits = "55" + digits
        if not digits.isdigit() or not 8 <= len(digits) <= 15:
            raise ValueError("Informe um WhatsApp válido, com DDI quando necessário")
        return "+" + digits

    @model_validator(mode="after")
    def public_contact_requires_explicit_consent(self):
        if self.public_contact_consent and not self.public_contact_whatsapp:
            raise ValueError("Informe o WhatsApp antes de autorizar sua publicação")
        return self

    @field_validator("registry_name", "registry_number", "specialty_registration")
    @classmethod
    def normalized_optional_registry_text(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("registry_state")
    @classmethod
    def registry_state_code(cls, value: str) -> str:
        value = value.strip().upper()
        if value and not re.fullmatch(r"[A-Z]{2}", value):
            raise ValueError("Use a two-letter state code for the registry")
        return value


class ReviewDecisionInput(StrictModel):
    professional_id: str
    version_id: str
    decision: str
    reason: str = Field(min_length=5, max_length=2000)

    @field_validator("professional_id", "version_id")
    @classmethod
    def uuid_fields(cls, value: str) -> str:
        return str(uuid.UUID(value))


class ServiceReviewInvitationInput(StrictModel):
    completed_service: bool

    @field_validator("completed_service")
    @classmethod
    def require_attestation(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Confirme que o atendimento foi concluído")
        return value


def normalize_phone_e164(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) in {10, 11}:
        digits = "55" + digits
    if not re.fullmatch(r"[1-9][0-9]{7,14}", digits):
        raise ValueError("Informe um telefone válido com DDD")
    return "+" + digits


class ServiceReviewSubmissionInput(StrictModel):
    token: str = Field(min_length=32, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    stars: int = Field(ge=1, le=5)
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=320)
    phone: str = Field(min_length=8, max_length=24)
    cpf: str = Field(min_length=11, max_length=20)
    password: str | None = Field(default=None, min_length=12, max_length=128)
    privacy_consent: bool
    confirm_service_received: bool

    @field_validator("confirm_service_received")
    @classmethod
    def require_completed_service_confirmation(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Confirme que você recebeu o atendimento informado")
        return value

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if len(normalized) < 2:
            raise ValueError("Informe seu nome completo")
        return normalized

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip()
        parsed = parseaddr(value)[1]
        if parsed != value or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", value):
            raise ValueError("E-mail inválido")
        return value.casefold()

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str) -> str:
        return normalize_phone_e164(value)

    @field_validator("cpf")
    @classmethod
    def normalize_cpf(cls, value: str) -> str:
        return normalize_valid_cpf(value)

    @field_validator("privacy_consent")
    @classmethod
    def require_privacy_consent(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("É necessário aceitar o aviso de privacidade para enviar a avaliação")
        return value


class ServiceReviewDecisionInput(StrictModel):
    review_id: str
    decision: str
    reason: str = Field(default="", max_length=500)

    @field_validator("review_id")
    @classmethod
    def valid_review_id(cls, value: str) -> str:
        return str(uuid.UUID(value))

    @field_validator("decision")
    @classmethod
    def valid_review_decision(cls, value: str) -> str:
        if value not in {"approved", "rejected"}:
            raise ValueError("Decisão inválida")
        return value

    @field_validator("reason")
    @classmethod
    def normalize_review_reason(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if len(normalized) < 8:
            raise ValueError("Informe um motivo com pelo menos 8 caracteres")
        return normalized


class ProfessionalSuspensionInput(StrictModel):
    professional_id: str
    suspended: bool
    reason: str = Field(min_length=8, max_length=2000)

    @field_validator("professional_id")
    @classmethod
    def valid_professional_id(cls, value: str) -> str:
        return str(uuid.UUID(value))

    @field_validator("reason")
    @classmethod
    def normalize_suspension_reason(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 8:
            raise ValueError("Informe um motivo com pelo menos 8 caracteres")
        return value


class BenefitRuleInput(StrictModel):
    product_reference: str
    duration_months: int = Field(ge=1, le=120)

    @field_validator("product_reference")
    @classmethod
    def valid_product_reference(cls, value: str) -> str:
        value = value.strip().lower()
        if not valid_product_type(value):
            raise ValueError("Use um código de natureza em snake_case com até 32 caracteres")
        return value


class AppmaxEventResolutionInput(StrictModel):
    event_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: str = Field(pattern=r"^(confirm_full_refund|confirm_partial_refund|confirm_chargeback|acknowledge_no_financial_change)$")
    reason: str = Field(min_length=12, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_resolution_reason(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 12:
            raise ValueError("Registre um motivo de conciliação com pelo menos 12 caracteres")
        return value


class AppmaxSubscriptionEventResolutionInput(AppmaxEventResolutionInput):
    decision: str = Field(pattern=r"^(record_verified_payment_without_access|acknowledge_no_financial_change)$")


class EduzzEventReconciliationInput(StrictModel):
    event_id: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9._:-]+$")
    reason: str = Field(min_length=12, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_resolution_reason(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if len(normalized) < 12:
            raise ValueError("Registre um motivo de conciliação com pelo menos 12 caracteres")
        return normalized


class EduzzPauseVerificationInput(StrictModel):
    operation_id: uuid.UUID
    reason: str = Field(min_length=12, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_pause_reason(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if len(normalized) < 12:
            raise ValueError("Registre um motivo de confirmação com pelo menos 12 caracteres")
        return normalized


class SubscriptionPolicyInput(StrictModel):
    monthly_price_cents: int = Field(ge=100, le=1_000_000)
    grace_days: int = Field(default=60, ge=60, le=60)
    pause_during_student_benefit: bool = True

    @field_validator("pause_during_student_benefit")
    @classmethod
    def preserve_student_benefit_pause(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("A cobrança deve pausar durante o benefício Student")
        return value


class SubscriptionCheckoutStartInput(StrictModel):
    idempotency_key: str = Field(min_length=36, max_length=36)
    ip: str = Field(min_length=7, max_length=45)
    cpf: str = Field(min_length=11, max_length=20)

    @field_validator("idempotency_key")
    @classmethod
    def valid_idempotency_key(cls, value: str) -> str:
        return str(uuid.UUID(value))

    @field_validator("ip")
    @classmethod
    def valid_checkout_ip(cls, value: str) -> str:
        try:
            return str(ipaddress.ip_address(value.strip()))
        except ValueError as exc:
            raise ValueError("IP inválido") from exc

    @field_validator("cpf")
    @classmethod
    def valid_checkout_cpf(cls, value: str) -> str:
        return normalize_valid_cpf(value)


class EduzzCheckoutStartInput(StrictModel):
    idempotency_key: str = Field(min_length=36, max_length=36)

    @field_validator("idempotency_key")
    @classmethod
    def valid_idempotency_key(cls, value: str) -> str:
        return str(uuid.UUID(value))


class SubscriptionCheckoutPaymentInput(StrictModel):
    token: str | None = Field(default=None, min_length=16, max_length=256, pattern=r"^[A-Za-z0-9_-]+$")
    cpf: str = Field(min_length=11, max_length=20)
    holder_name: str = Field(default="", max_length=120)

    @field_validator("cpf")
    @classmethod
    def valid_checkout_payment_cpf(cls, value: str) -> str:
        return normalize_valid_cpf(value)

    @field_validator("holder_name")
    @classmethod
    def normalize_checkout_holder(cls, value: str) -> str:
        value = " ".join(value.split())
        if value and len(value) < 2:
            raise ValueError("Nome do titular inválido")
        return value


class DashboardReviewerLinkInput(StrictModel):
    conecta_account_id: uuid.UUID


class EmptyAdminInput(StrictModel):
    pass


class EduzzRecurrenceAttestationInput(StrictModel):
    confirmed: bool


class GamificationConfigInput(StrictModel):
    config_type: str
    config_key: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    title: str = Field(min_length=2, max_length=160)
    payload: dict

    @field_validator("config_type")
    @classmethod
    def valid_config_type(cls, value: str) -> str:
        if value not in {"rule", "badge"}:
            raise ValueError("Invalid configuration type")
        return value


class StudentCourseCatalogMappingInput(StrictModel):
    course_title: str = Field(min_length=2, max_length=255)
    search_topics: list[str] = Field(min_length=1, max_length=30)

    @field_validator("course_title")
    @classmethod
    def normalize_course_title(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Informe o nome público do curso")
        return value

    @field_validator("search_topics")
    @classmethod
    def normalize_search_topics(cls, values: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(" ".join(value.split()) for value in values))
        if not normalized or any(len(value) < 2 or len(value) > 80 for value in normalized):
            raise ValueError("Informe de 1 a 30 temas com 2 a 80 caracteres")
        return normalized


class GamificationLedgerSearchInput(StrictModel):
    page: int = Field(default=1, ge=1, le=10_000)
    page_size: int = Field(default=50, ge=1, le=100)
    event_key: str | None = Field(default=None, min_length=1, max_length=80)
    email: str | None = Field(default=None, min_length=5, max_length=320)
    from_at: datetime | None = None
    to_at: datetime | None = None

    @field_validator("event_key")
    @classmethod
    def valid_event_key(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,79}", value.strip().lower()):
            raise ValueError("Evento inválido")
        return value.strip().lower() if value is not None else None

    @field_validator("email")
    @classmethod
    def normalize_email_filter(cls, value: str | None) -> str | None:
        return value.strip().casefold() if value is not None else None

    @field_validator("from_at", "to_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Informe a data com fuso horário")
        return value.astimezone(timezone.utc) if value is not None else None

class ProfessionalRequirementInput(StrictModel):
    profession_code: str = Field(min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9_]+$")
    label: str = Field(min_length=2, max_length=100)
    classification: str
    council_name: str = Field(max_length=160)
    requires_registration: bool
    registry_name_required: bool | None = None
    registry_number_required: bool | None = None
    registry_state_required: bool | None = None
    required_document_types: list[str] = Field(default_factory=list, max_length=4)
    required_document_any_of: list[str] = Field(default_factory=list, max_length=4)
    specialty_document_required: bool = False
    guidance: str = Field(min_length=8, max_length=1000)
    source_urls: list[str] = Field(min_length=1, max_length=10)
    sources_checked_on: date | None = None
    source_jurisdiction: str | None = Field(default=None, max_length=120)
    search_terms: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("classification")
    @classmethod
    def validate_classification(cls, value: str) -> str:
        if value not in {"regulated_profession", "regulated_specialty", "regulated_activity", "unregulated_activity"}:
            raise ValueError("Invalid classification")
        return value

    @field_validator("required_document_types")
    @classmethod
    def validate_document_types(cls, values: list[str]) -> list[str]:
        allowed = {"diploma", "professional_registration", "specialty_certificate", "other"}
        if len(values) != len(set(values)) or any(value not in allowed for value in values):
            raise ValueError("Invalid document requirement")
        return values

    @field_validator("required_document_any_of")
    @classmethod
    def validate_document_any_of(cls, values: list[str]) -> list[str]:
        allowed = {"diploma", "professional_registration", "specialty_certificate", "other"}
        if len(values) != len(set(values)) or any(value not in allowed for value in values):
            raise ValueError("Invalid alternative document requirement")
        return values

    @field_validator("search_terms")
    @classmethod
    def validate_search_terms(cls, values: list[str]) -> list[str]:
        cleaned = [" ".join(value.split()) for value in values]
        if any(len(value) < 2 or len(value) > 80 for value in cleaned) or len({value.casefold() for value in cleaned}) != len(cleaned):
            raise ValueError("Search terms must be unique phrases from 2 to 80 characters")
        return cleaned

    @field_validator("source_urls")
    @classmethod
    def validate_sources(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values]
        if len(cleaned) != len(set(cleaned)) or any(not value.startswith("https://") or len(value) > 500 for value in cleaned):
            raise ValueError("Use unique HTTPS sources")
        return cleaned

    @model_validator(mode="after")
    def consistent_requirements(self):
        # A regulated profession can have statutory qualification requirements
        # without a mandatory professional council or registration system.
        if self.classification == "regulated_activity" and self.requires_registration:
            raise ValueError("Atividade regulamentada sem conselho específico não pode exigir registro de conselho")
        if self.requires_registration and (not self.council_name.strip() or "professional_registration" not in self.required_document_types):
            raise ValueError("Registro obrigatório exige conselho informado e documento de registro")
        if self.specialty_document_required and "specialty_certificate" not in self.required_document_types:
            raise ValueError("Comprovante de especialidade precisa constar nos documentos obrigatórios")
        if self.classification == "regulated_specialty" and not self.specialty_document_required:
            raise ValueError("Especialidade regulamentada deve exigir comprovante específico")
        jurisdiction = " ".join((self.source_jurisdiction or "").split())
        if bool(self.sources_checked_on) != bool(jurisdiction):
            raise ValueError("Informe a jurisdição e a data de conferência das fontes em conjunto")
        if jurisdiction and len(jurisdiction) < 2:
            raise ValueError("Informe uma jurisdição válida para as fontes")
        if self.sources_checked_on and self.sources_checked_on > date.today():
            raise ValueError("A data de conferência das fontes não pode estar no futuro")
        return self


class GamificationPublishInput(StrictModel):
    config_id: str
    effective_at: datetime | None = None

    @field_validator("config_id")
    @classmethod
    def valid_config_id(cls, value: str) -> str:
        return str(uuid.UUID(value))


class GamificationCorrectionInput(StrictModel):
    entry_id: str
    reason: str = Field(min_length=8, max_length=2000)

    @field_validator("entry_id")
    @classmethod
    def valid_entry_id(cls, value: str) -> str:
        return str(uuid.UUID(value))


class PublicSearchInput(StrictModel):
    query: str = Field(default="", max_length=600)
    profession: str = Field(default="", max_length=32)
    city: str = Field(default="", max_length=120)
    page: int = Field(default=1, ge=1, le=1000)
    page_size: int = Field(default=12, ge=1, le=24)

    @field_validator("profession")
    @classmethod
    def known_profession_or_empty(cls, value: str) -> str:
        value = value.strip().lower()
        if value and not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", value):
            raise ValueError("Invalid profession code")
        return value


class RequestLimiter:
    """Small development guard; production requires a shared rate limiter."""
    def __init__(self, max_clients: int = 2048):
        self.max_clients = max_clients
        self.events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, client: str, route: str, limit: int) -> bool:
        now = time.monotonic()
        key = (client, route)
        with self.lock:
            if key not in self.events and len(self.events) >= self.max_clients:
                for old_key in [k for k, values in self.events.items()
                                if not values or values[-1] <= now - 60]:
                    self.events.pop(old_key, None)
                if len(self.events) >= self.max_clients:
                    return False
            bucket = self.events[key]
            while bucket and bucket[0] <= now - 60:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True


class ProductRequestGuard(BaseHTTPMiddleware):
    def __init__(self, app, *, origins: set[str], limiter: RequestLimiter, secure: bool):
        super().__init__(app)
        self.origins = origins
        self.limiter = limiter
        self.secure = secure

    async def dispatch(self, request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            signed_student_event = request.method == "POST" and request.url.path == "/api/v1/integrations/vivaion/events"
            signed_identity_logout = request.method == "POST" and request.url.path == "/api/v1/auth/backchannel-logout"
            signed_identity_match = request.method == "POST" and request.url.path == "/api/v1/internal/identity/cpf-match"
            signed_eduzz_event = request.method == "POST" and request.url.path == "/api/v1/integrations/eduzz/webhook"
            appmax_event = request.method == "POST" and request.url.path == "/api/v1/integrations/appmax/webhook"
            appmax_validation = request.method == "POST" and request.url.path == "/api/v1/integrations/appmax/validate"
            signed_dashboard_admin = request.url.path.startswith("/api/v1/admin/") and bool(request.headers.get("x-conecta-dashboard-signature"))
            document_upload = request.method == "POST" and request.url.path == "/api/v1/professionals/documents"
            if not signed_student_event and not signed_identity_logout and not signed_identity_match and not signed_eduzz_event and not appmax_event and not appmax_validation and not signed_dashboard_admin and request.headers.get("origin") not in self.origins:
                return JSONResponse({"detail": "Origem não autorizada"}, 403, headers={"Cache-Control": "no-store"})
            if not signed_student_event and not signed_identity_logout and not signed_identity_match and not signed_eduzz_event and not appmax_event and not appmax_validation and not signed_dashboard_admin and request.headers.get("x-conecta-request") != "product":
                return JSONResponse({"detail": "Cabeçalho de requisição ausente"}, 403)
            content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if document_upload:
                if content_type != "application/octet-stream":
                    return JSONResponse({"detail": "Envie o documento como application/octet-stream"}, 415)
                max_body_size = MAX_DOCUMENT_BYTES
            else:
                expected_content_type = "application/x-www-form-urlencoded" if signed_identity_logout else "application/json"
                if content_type != expected_content_type:
                    return JSONResponse({"detail": "Tipo de conteúdo inválido"}, 415)
                max_body_size = 65536 if signed_eduzz_event or appmax_event else 16384
            size = 0
            chunks = []
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_body_size:
                    return JSONResponse({"detail": "Corpo muito grande"}, 413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
            # BaseHTTPMiddleware creates another Request downstream. Scope state
            # keeps the digest of the exact received bytes for body-less handlers too.
            request.state.conecta_body_sha256 = hashlib.sha256(request._body).hexdigest()

        if request.url.path.startswith("/api/v1/"):
            client = request.client.host if request.client else "unknown"
            route = request.url.path.rsplit("/", 1)[-1]
            limits = {"register": 5, "login": 10, "verify-email": 10, "set-password": 5, "request-reset": 3, "reset-password": 5, "events": 60, "webhook": 120, "validate": 5, "draft": 30, "logout": 30, "search": 60, "documents": 8, "submit": 5, "decision": 30, "billing-identity": 5, "checkout": 5, "pay": 5, "invitations": 20, "service-reviews": 5, "link": 5, "consent": 5, "cpf-match": 60}
            if request.method in {"POST", "PUT"} and route in limits and not self.limiter.allow(client, route, limits[route]):
                return JSONResponse({"detail": "Muitas tentativas. Tente novamente em um minuto."}, 429,
                                    headers={"Retry-After": "60", "Cache-Control": "no-store"})

        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/api/v1/auth/vivaion/start" and getattr(request.state, "vivaion_consent_nonce", None):
            nonce = request.state.vivaion_consent_nonce
            response.headers["Content-Security-Policy"] = (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            )
        else:
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        if request.url.path.startswith("/api/"):
            response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        if self.secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response


def _origins(values: set[str] | list[str] | tuple[str, ...] | None) -> set[str]:
    if values is None:
        values = [v.strip() for v in os.getenv("APP_ORIGINS", "").split(",") if v.strip()]
    normalized = {v.rstrip("/") for v in values}
    if not normalized or any(
        urlparse(v).scheme not in {"http", "https"} or not urlparse(v).netloc or
        urlparse(v).path not in {"", "/"} or urlparse(v).query or urlparse(v).fragment
        for v in normalized
    ):
        raise RuntimeError("Product API requires exact APP_ORIGINS")
    return normalized


def eduzz_checkout_configuration() -> tuple[bool, str | None, str | None]:
    """Only expose checkout after an operator has validated the offer and read API."""
    raw_url = os.getenv("CONECTA_EDUZZ_CHECKOUT_URL", "").strip()
    parsed = urlsplit(raw_url)
    if not raw_url or parsed.scheme != "https" or parsed.hostname != "chk.eduzz.com" or parsed.username or parsed.password or parsed.fragment:
        return False, "checkout_not_configured", None
    if not eduzz_api.is_configured():
        return False, "eduzz_api_read_not_configured", None
    if len(os.getenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "").strip()) < 32:
        return False, "receiver_not_configured", None
    if os.getenv("CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED", "").strip().lower() not in {"1", "true", "yes"}:
        return False, "eduzz_offer_homologation_required", None
    return True, None, raw_url


def eduzz_checkout_url_for_attempt(raw_url: str, attempt_id: uuid.UUID) -> str:
    parsed = urlsplit(raw_url)
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key.lower() != "utm_content"]
    query.append(("utm_content", f"vc_{attempt_id.hex}"))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def has_homologated_appmax_checkout(db: Session) -> bool:
    """A sandbox checkout is proven only by a linked, paid Conecta ledger row."""
    completed = db.scalar(
        select(CommercialCheckoutAttempt.id)
        .join(CommercialSubscription, and_(
            CommercialSubscription.provider == CommercialCheckoutAttempt.provider,
            CommercialSubscription.provider_subscription_id == CommercialCheckoutAttempt.provider_subscription_id,
            CommercialSubscription.account_id == CommercialCheckoutAttempt.account_id,
        ))
        .join(CommercialPayment, and_(
            CommercialPayment.subscription_id == CommercialSubscription.id,
            CommercialPayment.provider == CommercialCheckoutAttempt.provider,
            CommercialPayment.provider_order_id == CommercialCheckoutAttempt.provider_order_id,
            CommercialPayment.amount_cents == CommercialCheckoutAttempt.amount_cents,
            CommercialPayment.paid_at.is_not(None),
        ))
        .where(
            CommercialCheckoutAttempt.provider == "appmax",
            CommercialCheckoutAttempt.status == "active",
            CommercialCheckoutAttempt.provider_subscription_id.is_not(None),
        )
        .limit(1)
    )
    return completed is not None


def has_homologated_appmax_paid_webhook(db: Session) -> bool:
    verified = db.scalar(
        select(ProviderEvent.id)
        .where(
            ProviderEvent.provider == "appmax",
            ProviderEvent.processing_status == "processed",
            ProviderEvent.normalized_data["event"].as_string() == "subscription_charge_success",
            ProviderEvent.normalized_data["entitlement_applied"].as_boolean().is_(True),
        )
        .limit(1)
    )
    return verified is not None


def eduzz_relay_health_status() -> str:
    """Return whether the isolated Conecta HML relay responds."""
    try:
        response = httpx.get(
            "http://127.0.0.1:8094/healthz", timeout=httpx.Timeout(0.5, connect=0.2),
            trust_env=False, follow_redirects=False,
        )
        if response.status_code != 200:
            return "unavailable"
        payload = response.json()
        return "healthy" if isinstance(payload, dict) and payload.get("status") == "ok" else "unavailable"
    except (httpx.HTTPError, ValueError):
        return "unavailable"


def eduzz_ingress_health_status() -> str:
    """Probe the existing Vivaion Eduzz webhook process without revealing its config."""
    try:
        response = httpx.get(
            "http://127.0.0.1:3001/health", timeout=httpx.Timeout(0.5, connect=0.2),
            trust_env=False, follow_redirects=False,
        )
        return "healthy" if response.status_code == 200 else "unavailable"
    except httpx.HTTPError:
        return "unavailable"


def create_product_app(*, engine: Engine | None = None, mailer: VerificationMailer | None = None,
                       allowed_origins: set[str] | list[str] | tuple[str, ...] | None = None,
                       environment: str | None = None, secure_cookies: bool | None = None) -> FastAPI:
    """Create the product API; migrations are operator-run and tables are never auto-created."""
    import os
    env = environment or os.getenv("APP_ENV", "development")
    if env not in {"development", "test", "staging", "production"}:
        raise RuntimeError("Unsupported Product API environment")
    canonical_hml_requested = os.getenv("VIVAION_CANONICAL_HML_EVENTS_ENABLED", "").strip().casefold() == "true"
    if env in {"staging", "test"} and canonical_hml_requested:
        canonical_issuer = os.getenv("VIVAION_CANONICAL_HML_ISSUER", "").strip()
        legacy_issuer = os.getenv("VIVAION_STUDENT_ISSUER", "https://student.vivaion.com.br").strip()
        production_issuer = os.getenv("VIVAION_CANONICAL_PRODUCTION_ISSUER", "").strip()
        canonical_secret = os.getenv("VIVAION_CANONICAL_HML_WEBHOOK_SECRET", "")
        legacy_secret = os.getenv("VIVAION_WEBHOOK_SECRET", "")
        production_secret = os.getenv("VIVAION_CANONICAL_PRODUCTION_WEBHOOK_SECRET", "")
        if (not canonical_issuer or canonical_issuer in {legacy_issuer, production_issuer} or len(canonical_secret) < 32
                or hmac.compare_digest(canonical_secret, legacy_secret)
                or hmac.compare_digest(canonical_secret, production_secret)):
            raise RuntimeError("Canonical HML events require a distinct issuer and dedicated signing key")
    canonical_production_requested = (
        os.getenv("VIVAION_CANONICAL_PRODUCTION_EVENTS_ENABLED", "").strip().casefold() == "true"
    )
    if env == "production" and canonical_production_requested:
        canonical_issuer = os.getenv("VIVAION_CANONICAL_PRODUCTION_ISSUER", "").strip()
        legacy_issuer = os.getenv("VIVAION_STUDENT_ISSUER", "https://student.vivaion.com.br").strip()
        hml_issuer = os.getenv("VIVAION_CANONICAL_HML_ISSUER", "").strip()
        canonical_secret = os.getenv("VIVAION_CANONICAL_PRODUCTION_WEBHOOK_SECRET", "")
        legacy_secret = os.getenv("VIVAION_WEBHOOK_SECRET", "")
        hml_secret = os.getenv("VIVAION_CANONICAL_HML_WEBHOOK_SECRET", "")
        if (not canonical_issuer or canonical_issuer in {legacy_issuer, hml_issuer}
                or len(canonical_secret) < 32
                or hmac.compare_digest(canonical_secret, legacy_secret)
                or hmac.compare_digest(canonical_secret, hml_secret)):
            raise RuntimeError("Canonical production events require a distinct issuer and dedicated signing key")
    web_base_path = os.getenv("APP_WEB_BASE_PATH", "").strip()
    if web_base_path and (
        not web_base_path.startswith("/") or web_base_path.endswith("/")
        or ".." in web_base_path or re.search(r"[?#\\]", web_base_path)
    ):
        raise RuntimeError("APP_WEB_BASE_PATH must be an absolute path without a trailing slash")

    def web_redirect_path(path: str) -> str:
        if not path.startswith("/") or path.startswith("//"):
            raise RuntimeError("Frontend redirects must be root-relative paths")
        return f"{web_base_path}{path}"

    secure_environment = env in {"staging", "production"}
    secure = secure_cookies if secure_cookies is not None else secure_environment
    if secure_environment and not secure:
        raise RuntimeError(f"{env.title()} requires Secure cookies")
    origins = _origins(allowed_origins)
    if secure_environment and any(urlparse(origin).scheme != "https" for origin in origins):
        raise RuntimeError(f"{env.title()} origins must use HTTPS")
    if env == "production" and origins != {"https://conecta.vivaion.com.br"}:
        raise RuntimeError("Production APP_ORIGINS must contain only https://conecta.vivaion.com.br")
    if secure_environment and mailer is None:
        raise RuntimeError(f"{env.title()} requires a configured email delivery adapter")
    product_engine = engine or create_product_engine()
    session_factory = create_session_factory(product_engine)
    expected_revisions = expected_product_revisions()

    app = FastAPI(title="Vivaion Conecta Product API", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = product_engine
    app.state.session_factory = session_factory
    app.state.mailer = mailer
    app.state.environment = env
    app.state.secure_cookies = secure
    app.state.web_base_path = web_base_path
    app.state.limiter = RequestLimiter()
    app.add_middleware(ProductRequestGuard, origins=origins, limiter=app.state.limiter, secure=secure)
    oidc_settings = load_vivaion_oidc_settings(
        os.environ, environment=env, allowed_origins=origins,
    )
    app.state.vivaion_oidc_settings = oidc_settings
    app.state.vivaion_oidc_client = register_vivaion_oidc_client(oidc_settings) if oidc_settings else None
    if oidc_settings:
        app.add_middleware(
            SessionMiddleware,
            secret_key=oidc_settings.flow_secret,
            session_cookie="vivaion_oidc_flow",
            max_age=300,
            path="/",
            same_site="lax",
            https_only=secure,
        )

    def verify_dashboard_admin_request(request: Request, permission: str) -> tuple[str, str] | None:
        header_names = (
            "x-conecta-dashboard-timestamp", "x-conecta-dashboard-request-id",
            "x-conecta-dashboard-actor", "x-conecta-dashboard-permission",
            "x-conecta-dashboard-signature",
        )
        supplied = [request.headers.get(name, "").strip() for name in header_names]
        if not any(supplied):
            return None
        timestamp, request_id, actor_id, granted_permission, signature = supplied
        secret = os.getenv("CONECTA_ADMIN_HMAC_SECRET", "").strip()
        if len(secret) < 32:
            raise HTTPException(503, "Integração administrativa não configurada")
        try:
            timestamp_int = int(timestamp)
            uuid.UUID(request_id)
            uuid.UUID(actor_id)
        except (TypeError, ValueError):
            raise HTTPException(401, "Credencial administrativa inválida") from None
        if abs(int(time.time()) - timestamp_int) > 60 or granted_permission != permission:
            raise HTTPException(401, "Credencial administrativa expirada ou sem escopo")
        body_digest = getattr(request.state, "conecta_body_sha256", hashlib.sha256(b"").hexdigest())
        signed_path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        canonical = "\n".join((timestamp, request_id, request.method.upper(), signed_path, body_digest, actor_id, permission))
        if request.method == "POST" and request.url.path in {
            "/api/v1/admin/reviews/decision", "/api/v1/admin/service-reviews/decision",
        }:
            linked_account = request.headers.get("x-conecta-dashboard-reviewer-conecta-account", "").strip()
            if linked_account != "unlinked":
                try:
                    linked_account = str(uuid.UUID(linked_account))
                except (TypeError, ValueError):
                    raise HTTPException(403, "Vínculo verificado do avaliador necessário") from None
            canonical += "\nreviewer_conecta_account=" + linked_account
        expected = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise HTTPException(401, "Assinatura administrativa inválida")
        return actor_id, request_id

    def record_dashboard_admin_request(db: Session, identity: tuple[str, str], permission: str) -> str:
        actor_id, request_id = identity
        db.add(DashboardAdminRequest(request_id=request_id, actor_id=actor_id, permission=permission))
        try:
            db.flush()
        except IntegrityError:
            raise HTTPException(409, "Comando administrativo repetido") from None
        return actor_id

    def validate_profession_filter(db: Session, profession: str | None) -> None:
        if profession is None:
            return
        # The administrative catalog is database-driven. Accept current and historical
        # codes so existing profiles remain filterable after a category is retired.
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", profession):
            raise HTTPException(422, "Profissão de filtro inválida")
        known = db.scalar(select(ProfessionalRequirement.id).where(
            ProfessionalRequirement.profession_code == profession
        ).limit(1))
        # Retain filters for legacy profile categories that predate the catalog.
        if known is None:
            known = db.scalar(select(ProfessionalProfile.id).where(
                ProfessionalProfile.profession_code == profession
            ).limit(1))
        if known is None:
            raise HTTPException(422, "Profissão de filtro inválida")

    def require_admin_actor(db: Session, request: Request, identity: tuple[str, str] | None) -> tuple[str, str | None]:
        if identity is not None:
            return identity[0], identity[1]
        raw_session = request.cookies.get("conecta_session", "")
        result = get_session(db, raw_session) if raw_session else None
        if result is None:
            raise HTTPException(401, "Autenticação necessária")
        _session_row, account = result
        membership = db.scalar(select(StaffMembership).where(
            StaffMembership.account_id == account.id, StaffMembership.active.is_(True)
        ))
        if membership is None:
            raise HTTPException(403, "Acesso de administração necessário")
        return str(account.id), None

    def validate_gamification_payload(config_type: str, payload: dict) -> None:
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 10_000:
            raise HTTPException(422, "A configuração excede o limite permitido")
        if config_type == "rule":
            event_key = payload.get("event_key")
            if event_key not in {"referral.verified", "review.submitted", "review.received", "course.access_released", "course.completed"}:
                raise HTTPException(422, "Evento de gamificação não reconhecido")
            expected_recipient = {
                "referral.verified": "actor",
                "review.submitted": "actor",
                "review.received": "target",
                "course.access_released": "actor",
                "course.completed": "actor",
            }[event_key]
            if payload.get("recipient") != expected_recipient:
                raise HTTPException(422, "O destinatário dos pontos é definido pelo evento verificado")
            points = payload.get("points", payload.get("points_per_star"))
            if not isinstance(points, int) or isinstance(points, bool) or not 1 <= points <= 10_000:
                raise HTTPException(422, "A pontuação precisa ser um inteiro positivo")
            if event_key == "review.received" and "points_per_star" not in payload:
                raise HTTPException(422, "Avaliação recebida precisa configurar pontos por estrela")
            product_reference = payload.get("product_reference")
            if product_reference is not None and not valid_product_type(product_reference):
                raise HTTPException(422, "A natureza do produto da regra não é reconhecida")
        else:
            badge_points = payload.get("points_awarded")
            if not isinstance(badge_points, int) or isinstance(badge_points, bool) or not 1 <= badge_points <= 10_000:
                raise HTTPException(422, "Cada selo precisa conceder de 1 a 10000 pontos")
            criteria = payload.get("criteria")
            if not isinstance(criteria, dict) or criteria.get("type") not in {"points_total", "referral_count", "review_count", "course_access", "course_completion"}:
                raise HTTPException(422, "O selo precisa de um critério compatível")
            threshold = criteria.get("threshold")
            if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 1:
                raise HTTPException(422, "O limite do selo precisa ser um inteiro positivo")
            product_reference = criteria.get("product_reference")
            if product_reference is not None and not valid_product_type(product_reference):
                raise HTTPException(422, "A natureza do produto do selo não é reconhecida")
            if criteria.get("type") == "review_count" and criteria.get("review_scope", "actor") not in {"actor", "target"}:
                raise HTTPException(422, "O critério de avaliações precisa indicar quem avaliou ou quem foi avaliado")
            priority = payload.get("priority", 0)
            if not isinstance(priority, int) or isinstance(priority, bool) or not 0 <= priority <= 1000:
                raise HTTPException(422, "A prioridade do selo precisa estar entre 0 e 1000")
            topics = payload.get("search_topics", [])
            if not isinstance(topics, list) or len(topics) > 30 or any(not isinstance(topic, str) or not topic.strip() or len(topic) > 80 or privacy_violation(topic) for topic in topics):
                raise HTTPException(422, "Os temas de busca do selo são inválidos")
            expected_categories = {
                "course_access": "vivaion_course_access",
                "course_completion": "vivaion_course_completion",
                "referral_count": "referrals",
                "review_count": "reviews",
            }
            expected_category = expected_categories.get(criteria.get("type"))
            category = payload.get("category", expected_category or "custom")
            if category not in {"vivaion_course_access", "vivaion_course_completion", "referrals", "reviews", "contribution", "custom"}:
                raise HTTPException(422, "A categoria do selo não é reconhecida")
            if expected_category and category != expected_category:
                raise HTTPException(422, "A categoria do selo precisa corresponder ao critério escolhido")
            description = payload.get("description", "")
            if not isinstance(description, str) or len(description) > 500:
                raise HTTPException(422, "A descrição do selo deve ter até 500 caracteres")
            icon = payload.get("icon", "award")
            if icon not in {"award", "star", "graduation", "heart", "handshake", "sparkles"}:
                raise HTTPException(422, "O ícone do selo não é reconhecido")
            search_visible = payload.get("search_visible", True)
            if not isinstance(search_visible, bool):
                raise HTTPException(422, "A visibilidade do selo precisa ser verdadeira ou falsa")

    @app.get("/api/v1/healthz", include_in_schema=False)
    def healthz():
        try:
            with product_engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503, headers={"Cache-Control": "no-store"})
        return {"status": "ok"}

    @app.get("/api/v1/readyz", include_in_schema=False)
    def readyz():
        ready = database_schema_ready(product_engine, expected_revisions)
        return JSONResponse(
            {"status": "ready" if ready else "unavailable", "schema_current": ready},
            status_code=200 if ready else 503, headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        return JSONResponse({"detail": "Confira os campos enviados."}, 422, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/admin/professional-requirements")
    def dashboard_admin_professional_requirements(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:requirements:read")
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            rows = db.scalars(select(ProfessionalRequirement).order_by(ProfessionalRequirement.profession_code, ProfessionalRequirement.version.desc()).limit(500)).all()
            return {"items": [{"profession_code": row.profession_code, "version": row.version, "label": row.label, "classification": row.classification, "requirements": row.requirements, "source_urls": row.source_urls, "active": row.active, "created_by": row.created_by, "created_at": row.created_at.isoformat() if row.created_at else None} for row in rows]}

    @app.post("/api/v1/admin/professional-requirements", status_code=201)
    def dashboard_admin_set_professional_requirements(data: ProfessionalRequirementInput, request: Request):
        permission = "conecta:requirements:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext("conecta-profession-requirement:" + data.profession_code))))
            prior = db.scalars(select(ProfessionalRequirement).where(ProfessionalRequirement.profession_code == data.profession_code).order_by(ProfessionalRequirement.version.desc()).with_for_update()).all()
            version = (prior[0].version if prior else 0) + 1
            for item in prior:
                if item.active:
                    item.active = False
            prior_requirements = dict(prior[0].requirements or {}) if prior else {}
            registration_policy = {}
            for flag in ("registry_name_required", "registry_number_required", "registry_state_required"):
                supplied = getattr(data, flag)
                registration_policy[flag] = bool(prior_requirements.get(flag, True) if supplied is None else supplied)
            requirement_data = {"council_name": data.council_name.strip(), "requires_registration": data.requires_registration, **registration_policy, "required_document_types": data.required_document_types, "required_document_any_of": data.required_document_any_of, "specialty_document_required": data.specialty_document_required, "guidance": data.guidance.strip(), "search_terms": data.search_terms, "sources_checked_on": data.sources_checked_on.isoformat() if data.sources_checked_on else None, "source_jurisdiction": " ".join(data.source_jurisdiction.split()) if data.source_jurisdiction else None}
            row = ProfessionalRequirement(profession_code=data.profession_code, version=version, label=" ".join(data.label.split()), classification=data.classification, requirements=requirement_data, source_urls=data.source_urls, active=True, created_by=actor)
            db.add(row)
            db.add(AuditEvent(actor_account_id=None, action="professional.requirement_version_created", target_type="professional_requirement", target_id=f"{data.profession_code}:v{version}", details={"dashboard_actor_id": actor, "request_id": request_id, "classification": data.classification, "existing_submissions_unchanged": True}))
            db.flush()
            return {"profession_code": row.profession_code, "version": row.version, "label": row.label, "active": row.active}

    @app.get("/api/v1/admin/dashboard")
    def dashboard_admin_summary(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:admin:read")
        with session_factory() as db:
            if identity is None:
                raw_session = request.cookies.get("conecta_session", "")
                result = get_session(db, raw_session) if raw_session else None
                if result is None:
                    raise HTTPException(401, "Autenticação necessária")
                _session_row, account = result
                membership = db.scalar(select(StaffMembership).where(
                    StaffMembership.account_id == account.id, StaffMembership.active.is_(True)
                ))
                if membership is None:
                    raise HTTPException(403, "Acesso de administração necessário")
            pending_reviews = db.scalar(select(func.count()).select_from(ProfileVersion).where(ProfileVersion.status == "pending_review")) or 0
            approved_profiles = db.scalar(select(func.count()).select_from(ProfessionalProfile).where(ProfessionalProfile.professional_status == "approved")) or 0
            visible_profiles = db.scalar(
                select(func.count(ProfessionalProfile.id))
                .join(Account, Account.id == ProfessionalProfile.account_id)
                .join(ProfileVersion, ProfileVersion.id == ProfessionalProfile.approved_version_id)
                .where(
                    ProfessionalProfile.professional_status == "approved",
                    ProfessionalProfile.suspended.is_(False),
                    Account.status == "active",
                    ProfileVersion.status == "approved",
                    select(CommercialEntitlement.id).where(
                        CommercialEntitlement.professional_id == ProfessionalProfile.id,
                        commercial_entitlement_accessible(datetime.now(timezone.utc)),
                    ).exists(),
                )
            ) or 0
            active_benefits = db.scalar(select(func.count()).select_from(StudentProductBenefit).where(StudentProductBenefit.status == "active")) or 0
            linked_students = db.scalar(select(func.count()).select_from(StudentAffiliation).where(StudentAffiliation.status == "active")) or 0
            pending_documents = db.scalar(select(func.count()).select_from(ProfessionalDocument).where(ProfessionalDocument.scan_status == "quarantined")) or 0
            pending_service_reviews = db.scalar(select(func.count()).select_from(ServiceReview).where(ServiceReview.status == "pending_review")) or 0
            unlinked_appmax_events = db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "appmax", ProviderEvent.processing_status == "received",
            )) or 0
            unlinked_eduzz_events = db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "eduzz", ProviderEvent.processing_status == "received",
            )) or 0
            subscription_operations_attention = db.scalar(select(func.count()).select_from(CommercialSubscriptionOperation).where(
                CommercialSubscriptionOperation.status.in_(("queued", "retry", "processing", "review")),
            )) or 0
            email_outbox_pending = db.scalar(select(func.count()).select_from(EmailOutbox).where(
                EmailOutbox.status.in_(("pending", "processing")),
            )) or 0
            email_outbox_dead = db.scalar(select(func.count()).select_from(EmailOutbox).where(
                EmailOutbox.status == "dead",
            )) or 0
            email_outbox_recent = db.execute(select(
                EmailOutbox.template, EmailOutbox.status, EmailOutbox.attempt_count,
                EmailOutbox.last_error_code, EmailOutbox.created_at,
                EmailOutbox.next_attempt_at, EmailOutbox.sent_at,
            ).order_by(EmailOutbox.created_at.desc()).limit(20)).all()
            provider_events = db.execute(select(ProviderEvent.processing_status, func.count()).group_by(ProviderEvent.processing_status)).all()
            return {
                "environment": env,
                "pending_reviews": int(pending_reviews),
                "approved_profiles": int(approved_profiles),
                "published_profiles": int(visible_profiles),
                "active_product_benefits": int(active_benefits),
                "linked_students": int(linked_students),
                "quarantined_documents": int(pending_documents),
                "pending_service_reviews": int(pending_service_reviews),
                "unlinked_appmax_events": int(unlinked_appmax_events),
                "unlinked_eduzz_events": int(unlinked_eduzz_events),
                "subscription_operations_attention": int(subscription_operations_attention),
                "email_outbox_pending": int(email_outbox_pending),
                "email_outbox_dead": int(email_outbox_dead),
                "email_outbox_recent": [{
                    "template": row.template, "status": row.status,
                    "attempt_count": int(row.attempt_count), "last_error_code": row.last_error_code,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "next_attempt_at": row.next_attempt_at.isoformat() if row.next_attempt_at else None,
                    "sent_at": row.sent_at.isoformat() if row.sent_at else None,
                } for row in email_outbox_recent],
                "provider_events": {str(status): int(count) for status, count in provider_events},
            }

    @app.get("/api/v1/admin/dashboard-reviewer-links/current")
    def dashboard_reviewer_link_current(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:reviews:read")
        if identity is None:
            raise HTTPException(401, "Sessão administrativa necessária")
        actor = uuid.UUID(identity[0])
        with session_factory() as db:
            link = db.execute(
                select(DashboardReviewerLink, Account.email_normalized, StaffMembership.role)
                .join(Account, Account.id == DashboardReviewerLink.conecta_account_id)
                .join(StaffMembership, StaffMembership.account_id == Account.id)
                .where(
                    DashboardReviewerLink.dashboard_actor_id == actor,
                    StaffMembership.active.is_(True), Account.status == "active",
                )
            ).first()
            if link is None:
                return {"available": True, "mapped": False, "account": None}
            row, email, role = link
            return {"available": True, "mapped": True, "account": {
                "id": str(row.conecta_account_id),
                "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                "role": role,
            }}

    @app.get("/api/v1/admin/dashboard-reviewer-links/accounts")
    def dashboard_reviewer_link_accounts(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:admin:read")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            rows = db.execute(
                select(Account.id, Account.email_normalized, StaffMembership.role)
                .join(StaffMembership, StaffMembership.account_id == Account.id)
                .where(StaffMembership.active.is_(True), Account.status == "active")
                .order_by(StaffMembership.role, Account.email_normalized, Account.id)
                .limit(200)
            ).all()
            return {"items": [{
                "id": str(account_id),
                "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                "role": role,
            } for account_id, email, role in rows], "limit": 200}

    @app.post("/api/v1/admin/dashboard-reviewer-links/current", status_code=200)
    def dashboard_reviewer_link_set_current(data: DashboardReviewerLinkInput, request: Request):
        permission = "conecta:admin:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(401, "Sessão administrativa necessária")
        actor_id, request_id = identity
        actor = uuid.UUID(actor_id)
        with session_factory() as db, db.begin():
            record_dashboard_admin_request(db, (actor_id, request_id), permission)
            target = db.execute(
                select(Account.id, Account.email_normalized, StaffMembership.role)
                .join(StaffMembership, StaffMembership.account_id == Account.id)
                .where(
                    Account.id == data.conecta_account_id,
                    Account.status == "active", StaffMembership.active.is_(True),
                ).with_for_update()
            ).first()
            if target is None:
                raise HTTPException(422, "Escolha uma conta Conecta ativa com vínculo de avaliador")
            conflict = db.scalar(select(DashboardReviewerLink.dashboard_actor_id).where(
                DashboardReviewerLink.conecta_account_id == data.conecta_account_id,
                DashboardReviewerLink.dashboard_actor_id != actor,
            ))
            if conflict is not None:
                raise HTTPException(409, "Esta conta Conecta já está vinculada a outro operador")
            link = db.get(DashboardReviewerLink, actor)
            previous = str(link.conecta_account_id) if link else None
            unchanged = previous == str(data.conecta_account_id)
            if not unchanged:
                if link is None:
                    link = DashboardReviewerLink(
                        dashboard_actor_id=actor, conecta_account_id=data.conecta_account_id,
                        linked_by_dashboard_actor_id=actor,
                    )
                    db.add(link)
                else:
                    link.conecta_account_id = data.conecta_account_id
                    link.linked_by_dashboard_actor_id = actor
                    link.updated_at = datetime.now(timezone.utc)
                db.add(AuditEvent(
                    id=uuid.uuid4(), actor_account_id=None,
                    action="dashboard.reviewer_link.created" if previous is None else "dashboard.reviewer_link.changed",
                    target_type="dashboard_actor", target_id=actor_id,
                    details={"dashboard_actor_id": actor_id, "previous_conecta_account_id": previous,
                             "conecta_account_id": str(data.conecta_account_id), "dashboard_request_id": request_id},
                ))
            email = target.email_normalized
            role = target.role
        return {"available": True, "mapped": True, "unchanged": unchanged, "account": {
            "id": str(data.conecta_account_id),
            "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
            "role": role,
        }}

    @app.post("/api/v1/admin/dashboard-reviewer-links/current/unlink", status_code=200)
    def dashboard_reviewer_link_unset_current(_data: EmptyAdminInput, request: Request):
        permission = "conecta:admin:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(401, "Sessão administrativa necessária")
        actor_id, request_id = identity
        actor = uuid.UUID(actor_id)
        with session_factory() as db, db.begin():
            record_dashboard_admin_request(db, (actor_id, request_id), permission)
            link = db.scalar(select(DashboardReviewerLink).where(
                DashboardReviewerLink.dashboard_actor_id == actor,
            ).with_for_update())
            previous = str(link.conecta_account_id) if link else None
            if link is not None:
                db.delete(link)
                db.add(AuditEvent(
                    id=uuid.uuid4(), actor_account_id=None, action="dashboard.reviewer_link.removed",
                    target_type="dashboard_actor", target_id=actor_id,
                    details={"dashboard_actor_id": actor_id, "previous_conecta_account_id": previous,
                             "dashboard_request_id": request_id},
                ))
        return {"available": True, "mapped": False, "removed": previous is not None}

    @app.get("/api/v1/admin/benefits")
    def dashboard_admin_benefits(
        request: Request, page: int = 1, page_size: int = 25, email: str | None = None,
    ):
        identity = verify_dashboard_admin_request(request, "conecta:benefits:read")
        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(422, "Página inválida")
        normalized_email = (email or "").strip().casefold()
        if normalized_email and (len(normalized_email) > 320 or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", normalized_email)):
            raise HTTPException(422, "E-mail de filtro inválido")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            statement = select(StudentProductBenefit, Account.email_normalized).join(
                Account, Account.id == StudentProductBenefit.account_id,
            )
            if normalized_email:
                statement = statement.where(func.lower(Account.email_normalized) == normalized_email)
            total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
            rows = db.execute(
                statement.order_by(StudentProductBenefit.updated_at.desc(), StudentProductBenefit.id.desc())
                .offset((page - 1) * page_size).limit(page_size)
            ).all()
            counts = db.execute(select(StudentProductBenefit.status, func.count()).group_by(StudentProductBenefit.status)).all()
            rules = db.scalars(select(BenefitRule).where(BenefitRule.provider == "vivaion_student").order_by(
                BenefitRule.product_reference, BenefitRule.version.desc()).limit(200)).all()
            entitlements = db.execute(
                select(CommercialEntitlement, Account.email_normalized)
                .join(ProfessionalProfile, ProfessionalProfile.id == CommercialEntitlement.professional_id)
                .join(Account, Account.id == ProfessionalProfile.account_id)
                .order_by(CommercialEntitlement.created_at.desc()).limit(100)
            ).all()
            entitlement_counts = db.execute(select(CommercialEntitlement.status, func.count()).group_by(CommercialEntitlement.status)).all()
            return {
                "totals": {str(status): int(count) for status, count in counts},
                "rules": [{"product_reference": row.product_reference, "version": row.version,
                           "duration_months": row.duration_months, "active": bool(row.active),
                           "created_at": row.created_at.isoformat() if row.created_at else None}
                          for row in rules],
                "commercial_totals": {str(status): int(count) for status, count in entitlement_counts},
                "commercial_items": [{"professional_id": str(item.professional_id),
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "status": item.status, "source": item.source,
                    "starts_at": item.starts_at.isoformat(),
                    "expires_at": item.expires_at.isoformat() if item.expires_at else None,
                    "rule_version": item.rule_version}
                    for item, email in entitlements],
                "items": [{
                    "benefit_id": str(benefit.id), "account_id": str(benefit.account_id),
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "product_type": benefit.product_type, "status": benefit.status,
                    "purchased_at": benefit.purchased_at.isoformat(),
                    "access_released_at": benefit.access_released_at.isoformat(),
                    "benefit_months": benefit.benefit_months, "benefit_fraction": float(benefit.benefit_fraction),
                    "rule_version": benefit.rule_version,
                    "source_reference_prefix": benefit.source_reference[:12],
                    "source_changed_at": benefit.source_changed_at.isoformat(),
                    "updated_at": benefit.updated_at.isoformat() if benefit.updated_at else None,
                } for benefit, email in rows],
                "items_pagination": {
                    "page": page, "page_size": page_size, "total": total,
                    "pages": (total + page_size - 1) // page_size,
                },
            }

    @app.post("/api/v1/admin/benefits/rules", status_code=201)
    def dashboard_admin_set_benefit_rule(data: BenefitRuleInput, request: Request):
        permission = "conecta:benefits:write"
        identity = verify_dashboard_admin_request(request, permission)
        with session_factory() as db:
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext("conecta-benefit-rule:" + data.product_reference))))
            existing = db.scalars(select(BenefitRule).where(
                BenefitRule.provider == "vivaion_student",
                BenefitRule.product_reference == data.product_reference,
                BenefitRule.benefit_type == "exemption",
            ).order_by(BenefitRule.version.desc()).with_for_update()).all()
            next_version = (existing[0].version if existing else 0) + 1
            for rule in existing:
                if rule.active:
                    rule.active = False
            row = BenefitRule(
                provider="vivaion_student", product_reference=data.product_reference,
                benefit_type="exemption", duration_months=data.duration_months,
                duration_days=None, version=next_version, active=True,
            )
            db.add(row)
            db.add(AuditEvent(actor_account_id=None, action="benefit.rule_version_created",
                              target_type="benefit_rule", target_id=f"{data.product_reference}:v{next_version}",
                              details={"dashboard_actor_id": actor, "request_id": request_id,
                                       "duration_months": data.duration_months,
                                       "existing_benefits_unchanged": True}))
            db.commit()
            return {"product_reference": row.product_reference, "version": row.version,
                    "duration_months": row.duration_months, "active": row.active}


    @app.get("/api/v1/admin/subscriptions")
    def dashboard_admin_subscriptions(request: Request, subscription_page: int = 1,
                                      payment_page: int = 1, event_page: int = 1,
                                      operation_page: int = 1, page_size: int = 50):
        if min(subscription_page, payment_page, event_page, operation_page, page_size) < 1 or page_size > 100:
            raise HTTPException(422, "Parâmetros de paginação inválidos")
        identity = verify_dashboard_admin_request(request, "conecta:subscriptions:read")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            policies = db.scalars(select(CommercialSubscriptionPolicy).order_by(
                CommercialSubscriptionPolicy.version.desc()).limit(100)).all()
            entitlement_counts = db.execute(select(
                CommercialEntitlement.status, func.count()
            ).group_by(CommercialEntitlement.status)).all()
            subscription_total = int(db.scalar(select(func.count()).select_from(CommercialSubscription)) or 0)
            subscription_rows = db.execute(
                select(CommercialSubscription, Account.email_normalized)
                .join(Account, Account.id == CommercialSubscription.account_id)
                .order_by(CommercialSubscription.updated_at.desc())
                .limit(page_size).offset((subscription_page - 1) * page_size)
            ).all()
            payment_total = int(db.scalar(select(func.count()).select_from(CommercialPayment)) or 0)
            payment_rows = db.execute(
                select(CommercialPayment, CommercialSubscription.provider_subscription_id, Account.email_normalized)
                .join(CommercialSubscription, CommercialSubscription.id == CommercialPayment.subscription_id)
                .join(Account, Account.id == CommercialSubscription.account_id)
                .order_by(CommercialPayment.created_at.desc())
                .limit(page_size).offset((payment_page - 1) * page_size)
            ).all()
            subscription_counts = db.execute(select(
                CommercialSubscription.status, func.count()
            ).group_by(CommercialSubscription.status)).all()
            credit_rows = db.scalars(select(PaidCycleCredit).order_by(
                PaidCycleCredit.captured_at.desc(), PaidCycleCredit.id.desc()).limit(200)).all()
            credit_event_total = int(db.scalar(select(func.count()).select_from(PaidCycleCreditEvent)) or 0)
            from app.services.subscription_sync import balance_release_homologated
            appmax_attention_condition = and_(
                ProviderEvent.provider == "appmax",
                ProviderEvent.processing_status == "received",
            )
            unlinked_appmax_count = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                appmax_attention_condition,
            )) or 0)
            unlinked_appmax_rows = db.scalars(select(ProviderEvent).where(
                appmax_attention_condition,
            ).order_by(ProviderEvent.received_at.desc())
                .limit(page_size).offset((event_page - 1) * page_size)).all()
            eduzz_attention_condition = and_(
                ProviderEvent.provider == "eduzz",
                ProviderEvent.processing_status == "received",
            )
            unlinked_eduzz_count = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                eduzz_attention_condition,
            )) or 0)
            unlinked_eduzz_rows = db.scalars(select(ProviderEvent).where(
                eduzz_attention_condition,
            ).order_by(ProviderEvent.received_at.desc())
                .limit(page_size).offset((event_page - 1) * page_size)).all()
            eduzz_event_counts = db.execute(select(
                ProviderEvent.processing_status, func.count()
            ).where(ProviderEvent.provider == "eduzz").group_by(ProviderEvent.processing_status)).all()
            eduzz_attempt_by_id: dict[str, tuple[str, str]] = {}
            eduzz_attempt_by_contract: dict[str, tuple[str, str]] = {}
            attempt_ids: set[uuid.UUID] = set()
            contract_ids = {
                str((row.normalized_data or {}).get("contract_id"))
                for row in unlinked_eduzz_rows
                if (row.normalized_data or {}).get("contract_id")
            }
            for event_row in unlinked_eduzz_rows:
                reference = (event_row.normalized_data or {}).get("checkout_reference")
                if isinstance(reference, str) and reference.startswith("vc_") and len(reference) == 35:
                    try:
                        attempt_ids.add(uuid.UUID(hex=reference[3:]))
                    except ValueError:
                        pass
            if attempt_ids or contract_ids:
                matched_attempt_rows = db.execute(
                    select(CommercialCheckoutAttempt, Account.email_normalized)
                    .join(Account, Account.id == CommercialCheckoutAttempt.account_id)
                    .where(
                        CommercialCheckoutAttempt.provider == "eduzz",
                        or_(
                            CommercialCheckoutAttempt.id.in_(attempt_ids) if attempt_ids else False,
                            CommercialCheckoutAttempt.provider_subscription_id.in_(contract_ids) if contract_ids else False,
                        ),
                    )
                ).all()
                for attempt_row, email in matched_attempt_rows:
                    masked_email = (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***"
                    details = (masked_email, attempt_row.status)
                    eduzz_attempt_by_id[str(attempt_row.id)] = details
                    if attempt_row.provider_subscription_id:
                        eduzz_attempt_by_contract[attempt_row.provider_subscription_id] = details

            def eduzz_admin_event(row: ProviderEvent) -> dict[str, Any]:
                data = row.normalized_data or {}
                reference = data.get("checkout_reference")
                by_reference = None
                if isinstance(reference, str) and reference.startswith("vc_") and len(reference) == 35:
                    try:
                        by_reference = eduzz_attempt_by_id.get(str(uuid.UUID(hex=reference[3:])))
                    except ValueError:
                        by_reference = None
                by_contract = eduzz_attempt_by_contract.get(str(data.get("contract_id") or ""))
                match = by_reference or by_contract
                return {
                    "event_id": row.provider_event_id,
                    "event": data.get("event"),
                    "invoice_id": data.get("invoice_id"),
                    "contract_id": data.get("contract_id"),
                    "product_id": data.get("product_id"),
                    "status": data.get("status"),
                    "reason": data.get("reason"),
                    "checkout_match_status": (
                        data.get("checkout_reference_status")
                        if data.get("checkout_reference_status") in {"unknown_reference", "contract_conflict"}
                        else "matched_api_verification_required" if by_reference else
                        "matched_by_contract_api_verification_required" if by_contract else
                        data.get("checkout_reference_status", "no_checkout_reference")
                    ),
                    "account_email_masked": match[0] if match else None,
                    "checkout_attempt_status": match[1] if match else None,
                    "received_at": row.received_at.isoformat() if row.received_at else None,
                    "processed_at": row.processed_at.isoformat() if row.processed_at else None,
                    "processing_status": row.processing_status,
                }

            eduzz_receiver_configured = len(os.getenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "").strip()) >= 32
            eduzz_api_configured = eduzz_api.is_configured()
            eduzz_checkout_configured = bool(os.getenv("CONECTA_EDUZZ_CHECKOUT_URL", "").strip())
            eduzz_checkout_ready, eduzz_checkout_block_reason, _eduzz_checkout_url = eduzz_checkout_configuration()
            checkout_attention = db.execute(
                select(CommercialCheckoutAttempt, Account.email_normalized)
                .join(Account, Account.id == CommercialCheckoutAttempt.account_id)
                .where(CommercialCheckoutAttempt.status.in_(["initiating", "processing", "review"]))
                .order_by(CommercialCheckoutAttempt.updated_at.asc()).limit(100)
            ).all()
            checkout_attention_count = int(db.scalar(select(func.count()).select_from(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.status.in_(["initiating", "processing", "review"]),
            )) or 0)
            operation_attention = CommercialSubscriptionOperation.status.in_(
                ("queued", "retry", "processing", "review")
            )
            operation_total = int(db.scalar(select(func.count()).select_from(
                CommercialSubscriptionOperation
            ).where(operation_attention)) or 0)
            pause_now = datetime.now(timezone.utc)
            manual_pause_attention = and_(
                CommercialSubscription.provider == "eduzz",
                CommercialSubscriptionOperation.action == "pause",
                CommercialSubscriptionOperation.status == "review",
                CommercialSubscriptionOperation.last_error_code == "eduzz_manual_pause_required",
            )
            manual_pause_count = int(db.scalar(select(func.count())
                .select_from(CommercialSubscriptionOperation)
                .join(CommercialSubscription, CommercialSubscription.id == CommercialSubscriptionOperation.subscription_id)
                .where(manual_pause_attention)) or 0)

            def count_manual_pauses(condition) -> int:
                return int(db.scalar(select(func.count())
                    .select_from(CommercialSubscriptionOperation)
                    .join(CommercialSubscription, CommercialSubscription.id == CommercialSubscriptionOperation.subscription_id)
                    .where(manual_pause_attention, condition)) or 0)

            next_billing = CommercialSubscription.next_billing_at
            manual_pause_deadlines = {
                "overdue": count_manual_pauses(next_billing.is_not(None) & (next_billing < pause_now)),
                "within_24_hours": count_manual_pauses(and_(
                    next_billing.is_not(None), next_billing >= pause_now,
                    next_billing <= pause_now + timedelta(hours=24),
                )),
                "within_7_days": count_manual_pauses(and_(
                    next_billing.is_not(None), next_billing >= pause_now,
                    next_billing <= pause_now + timedelta(days=7),
                )),
                "within_30_days": count_manual_pauses(and_(
                    next_billing.is_not(None), next_billing >= pause_now,
                    next_billing <= pause_now + timedelta(days=30),
                )),
                "without_billing_date": count_manual_pauses(next_billing.is_(None)),
            }
            manual_pause_deadlines["total"] = manual_pause_count
            operation_rows = db.execute(
                select(
                    CommercialSubscriptionOperation,
                    CommercialSubscription.provider_subscription_id,
                    CommercialSubscription.provider,
                    CommercialSubscription.next_billing_at,
                )
                .join(CommercialSubscription, CommercialSubscription.id == CommercialSubscriptionOperation.subscription_id)
                .where(operation_attention)
                # Surface the closest renewal deadline first; an old, low-priority
                # task must not hide a pause due today beyond the first 100 rows.
                .order_by(
                    CommercialSubscription.next_billing_at.asc().nullslast(),
                    CommercialSubscriptionOperation.created_at.asc(),
                    CommercialSubscriptionOperation.id,
                )
                .limit(page_size).offset((operation_page - 1) * page_size)
            ).all()
            operation_counts = db.execute(select(
                CommercialSubscriptionOperation.status, func.count()
            ).group_by(CommercialSubscriptionOperation.status)).all()
            active_policy = next((row for row in policies if row.active), None)
            from app.services.appmax_api import is_checkout_configured, is_configured
            appmax_webhook_configured = is_configured()
            appmax_checkout_ready = bool(is_checkout_configured() and active_policy is not None)
            appmax_checkout_homologated = has_homologated_appmax_checkout(db)
            appmax_webhook_homologated = has_homologated_appmax_paid_webhook(db)
            return {
                "policy": ({
                    "version": active_policy.version,
                    "monthly_price_cents": active_policy.monthly_price_cents,
                    "grace_days": active_policy.grace_days,
                    "pause_during_student_benefit": active_policy.pause_during_student_benefit,
                    "created_at": active_policy.created_at.isoformat() if active_policy.created_at else None,
                } if active_policy else None),
                "policy_history": [{
                    "version": row.version,
                    "monthly_price_cents": row.monthly_price_cents,
                    "grace_days": row.grace_days,
                    "pause_during_student_benefit": row.pause_during_student_benefit,
                    "active": row.active,
                    "changed_by": row.changed_by,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                } for row in policies],
                "commercial_entitlements": {str(status): int(count) for status, count in entitlement_counts},
                "subscription_totals": {str(status): int(count) for status, count in subscription_counts},
                "paid_balance": {
                    "provider_release_homologated": balance_release_homologated(),
                    "release_requires_live_sandbox_acceptance": True,
                    "credit_event_total": credit_event_total,
                    "items": [balance_snapshot(row, now=datetime.now(timezone.utc)) for row in credit_rows],
                    "limit": 200,
                },
                "subscriptions": [{
                    "id": str(row.id),
                    "account_email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "provider": row.provider,
                    "provider_subscription_id": row.provider_subscription_id,
                    "status": row.status,
                    "provider_status": row.provider_status,
                    "monthly_price_cents": row.monthly_price_cents,
                    "policy_version": row.policy_version,
                    "current_period_starts_at": row.current_period_starts_at.isoformat() if row.current_period_starts_at else None,
                    "current_period_ends_at": row.current_period_ends_at.isoformat() if row.current_period_ends_at else None,
                    "next_billing_at": row.next_billing_at.isoformat() if row.next_billing_at else None,
                    "paused_until": row.paused_until.isoformat() if row.paused_until else None,
                    "benefit_pause_active": row.benefit_pause_active,
                    "benefit_pause_until": row.benefit_pause_until.isoformat() if row.benefit_pause_until else None,
                    "canceled_at": row.canceled_at.isoformat() if row.canceled_at else None,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                } for row, email in subscription_rows],
                "eduzz_manual_pause_attention": manual_pause_deadlines,
                "subscription_operations_pagination": {
                    "page": operation_page,
                    "pages": max(1, (operation_total + page_size - 1) // page_size),
                    "total": operation_total,
                },
                "subscription_operations": [{
                    "id": str(row.id),
                    "provider_subscription_id": provider_id,
                    "provider": provider,
                    "next_billing_at": next_billing_at.isoformat() if next_billing_at else None,
                    "action": row.action,
                    "status": row.status,
                    "desired_until": row.desired_until.isoformat() if row.desired_until else None,
                    "attempts": row.attempts,
                    "next_attempt_at": row.next_attempt_at.isoformat() if row.next_attempt_at else None,
                    "last_error_code": row.last_error_code,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                } for row, provider_id, provider, next_billing_at in operation_rows],
                "subscription_operation_totals": {str(status): int(count) for status, count in operation_counts},
                "subscription_sync": {
                    "enabled": os.getenv("CONECTA_APPMAX_BENEFIT_SYNC_ENABLED", "").strip().lower() in {"1", "true", "yes"},
                    "provider": "appmax_sandbox",
                    "configuration_ready": appmax_webhook_configured,
                },
                "unlinked_appmax_events": [{
                    "event_id": row.provider_event_id,
                    "subscription_id": (row.normalized_data or {}).get("subscription_id"),
                    "order_id": (row.normalized_data or {}).get("order_id"),
                    "event": (row.normalized_data or {}).get("event"),
                    "event_type": (row.normalized_data or {}).get("event_type", "subscription"),
                    "reason": (row.normalized_data or {}).get("reason"),
                    "verified_status": (row.normalized_data or {}).get("verified_order_status", (row.normalized_data or {}).get("verified_status")),
                    "received_at": row.received_at.isoformat() if row.received_at else None,
                } for row in unlinked_appmax_rows],
                "unlinked_appmax_count": unlinked_appmax_count,
                "unlinked_eduzz_events": [eduzz_admin_event(row) for row in unlinked_eduzz_rows],
                "unlinked_eduzz_count": unlinked_eduzz_count,
                "eduzz_event_totals": {str(status): int(count) for status, count in eduzz_event_counts},
                "eduzz_integration": {
                    "selected_provider": os.getenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax").strip().lower(),
                    "product_id": "3161694",
                    "receiver_configured": eduzz_receiver_configured,
                    "ingress_status": eduzz_ingress_health_status(),
                    "relay_status": eduzz_relay_health_status(),
                    "api_read_configured": eduzz_api_configured,
                    "checkout_configured": eduzz_checkout_configured,
                    "checkout_url_configured": eduzz_checkout_configured,
                    "checkout_ready": eduzz_checkout_ready,
                    "checkout_block_reason": eduzz_checkout_block_reason,
                    "checkout_homologated": os.getenv("CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED", "").strip().lower() in {"1", "true", "yes"},
                    "events_received": sum(int(count) for _status, count in eduzz_event_counts),
                    "events_pending_review": unlinked_eduzz_count,
                    "status": (
                        "receiver_not_configured" if not eduzz_receiver_configured else
                        "api_read_not_configured" if not eduzz_api_configured else
                        "checkout_not_configured" if not eduzz_checkout_configured else
                        eduzz_checkout_block_reason if not eduzz_checkout_ready and eduzz_checkout_block_reason else
                        "reconciliation_pending" if unlinked_eduzz_count else
                        "awaiting_first_event"
                    ),
                    "entitlements_automated": False,
                },
                "eduzz_events_pagination": {
                    "page": event_page, "page_size": page_size, "total": unlinked_eduzz_count,
                    "pages": max(1, (unlinked_eduzz_count + page_size - 1) // page_size),
                },
                "appmax_events_pagination": {
                    "page": event_page, "page_size": page_size, "total": unlinked_appmax_count,
                    "pages": max(1, (unlinked_appmax_count + page_size - 1) // page_size),
                },
                "subscriptions_pagination": {
                    "page": subscription_page, "page_size": page_size, "total": subscription_total,
                    "pages": max(1, (subscription_total + page_size - 1) // page_size),
                },
                "payments_pagination": {
                    "page": payment_page, "page_size": page_size, "total": payment_total,
                    "pages": max(1, (payment_total + page_size - 1) // page_size),
                },
                "checkout_attention_count": checkout_attention_count,
                "checkout_attention": [{
                    "attempt_id": str(row.id),
                    "account_email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "provider_order_id": row.provider_order_id,
                    "status": row.status,
                    "amount_cents": row.amount_cents,
                    "policy_version": row.policy_version,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                } for row, email in checkout_attention],
                "payments": [{
                    "id": str(row.id),
                    "account_email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "provider": row.provider,
                    "provider_order_id": row.provider_order_id,
                    "provider_subscription_id": provider_subscription_id,
                    "amount_cents": row.amount_cents,
                    "refunded_amount_cents": row.refunded_amount_cents,
                    "currency": row.currency,
                    "status": row.status,
                    "paid_at": row.paid_at.isoformat() if row.paid_at else None,
                    "period_starts_at": row.period_starts_at.isoformat() if row.period_starts_at else None,
                    "period_ends_at": row.period_ends_at.isoformat() if row.period_ends_at else None,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                } for row, provider_subscription_id, email in payment_rows],
                "ledger_limit": page_size,
                "billing_provider": {
                    "provider": "appmax",
                    "configured": appmax_webhook_configured,
                    "checkout_configured": is_checkout_configured(),
                    "status": (
                        "awaiting_sandbox_credentials" if not appmax_webhook_configured else
                        "awaiting_checkout_configuration" if not is_checkout_configured() else
                        "awaiting_commercial_policy" if active_policy is None else
                        "sandbox_checkout_and_webhook_homologated" if appmax_checkout_homologated and appmax_webhook_homologated else
                        "sandbox_checkout_homologated_webhook_pending" if appmax_checkout_homologated else
                        "sandbox_checkout_ready_for_homologation"
                    ),
                    "verified_webhook_ledger": True,
                    "checkout_ready": appmax_checkout_ready,
                    "checkout_homologated": appmax_checkout_homologated,
                    "webhook_homologated": appmax_webhook_homologated,
                    "entitlements_automated": False,
                    "unlinked_events": unlinked_appmax_count,
                },
                "note": "O checkout só cria assinatura e acesso após a Appmax confirmar pedido, valor e assinatura. Eventos de estorno e contestação ficam em fila e exigem conciliação humana com MFA e auditoria. A homologação de cobrança real e a automação integral de ciclos e pausa por benefício ainda dependem de credenciais e escopos sandbox.",
            }

    @app.get("/api/v1/admin/subscriptions/paid-balance/events")
    def dashboard_paid_balance_events(request: Request, page: int = 1,
                                      page_size: int = 50, subscription_id: str | None = None):
        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(422, "Parâmetros de paginação inválidos")
        try:
            subscription_uuid = uuid.UUID(subscription_id) if subscription_id else None
        except ValueError:
            raise HTTPException(422, "Assinatura inválida") from None
        identity = verify_dashboard_admin_request(request, "conecta:subscriptions:read")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            query = select(PaidCycleCreditEvent, PaidCycleCredit.subscription_id).join(
                PaidCycleCredit, PaidCycleCredit.id == PaidCycleCreditEvent.credit_id,
            )
            count_query = select(func.count()).select_from(PaidCycleCreditEvent).join(
                PaidCycleCredit, PaidCycleCredit.id == PaidCycleCreditEvent.credit_id,
            )
            if subscription_uuid is not None:
                query = query.where(PaidCycleCredit.subscription_id == subscription_uuid)
                count_query = count_query.where(PaidCycleCredit.subscription_id == subscription_uuid)
            total = int(db.scalar(count_query) or 0)
            rows = db.execute(query.order_by(
                PaidCycleCreditEvent.occurred_at.desc(), PaidCycleCreditEvent.id.desc(),
            ).limit(page_size).offset((page - 1) * page_size)).all()
            return {
                "page": page, "page_size": page_size, "total": total,
                "pages": (total + page_size - 1) // page_size,
                "items": [{
                    "credit_id": str(event.credit_id),
                    "subscription_id": str(sub_id),
                    "action": event.action, "reason": event.reason,
                    "previous_seconds": event.previous_seconds,
                    "remaining_seconds": event.remaining_seconds,
                    "old_release_at": event.old_release_at.isoformat() if event.old_release_at else None,
                    "new_release_at": event.new_release_at.isoformat() if event.new_release_at else None,
                    "occurred_at": event.occurred_at.isoformat(),
                } for event, sub_id in rows],
            }

    @app.post("/api/v1/admin/subscriptions/appmax-events/resolve")
    async def dashboard_admin_resolve_appmax_event(data: AppmaxEventResolutionInput, request: Request):
        permission = "conecta:subscriptions:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        with session_factory() as db:
            pending_event = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "appmax",
                ProviderEvent.provider_event_id == data.event_id,
                ProviderEvent.processing_status == "received",
            ))
            if pending_event is None:
                raise HTTPException(409, "Evento inexistente ou já conciliado")
            pending_data = dict(pending_event.normalized_data or {})
            pending_order_id = str(pending_data.get("order_id", ""))
            if (pending_data.get("upstream_verified") is not True
                    or pending_data.get("event_type") != "order"
                    or not pending_order_id.isdigit()):
                raise HTTPException(409, "Somente pedidos verificados pela API Appmax podem ser conciliados nesta fila")
        from app.services.appmax_api import (AppmaxConfigurationError, AppmaxVerificationError,
                                              verify_appmax_order_event)
        try:
            current_appmax_state = await verify_appmax_order_event({
                "site_id": os.getenv("APPMAX_SANDBOX_SITE_ID", "").strip(),
                "app_id": os.getenv("APPMAX_SANDBOX_APP_ID", "").strip(),
            }, pending_order_id)
        except AppmaxConfigurationError:
            raise HTTPException(503, "Integração Appmax HML não configurada") from None
        except AppmaxVerificationError:
            raise HTTPException(503, "Não foi possível confirmar novamente o pedido na Appmax") from None
        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                provider_subscription_id = db.scalar(
                    select(CommercialSubscription.provider_subscription_id)
                    .join(CommercialPayment, CommercialPayment.subscription_id == CommercialSubscription.id)
                    .where(CommercialPayment.provider == "appmax",
                           CommercialPayment.provider_order_id == pending_order_id)
                )
                if provider_subscription_id:
                    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"appmax:subscription:{provider_subscription_id}"))))
            event_row = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "appmax",
                ProviderEvent.provider_event_id == data.event_id,
                ProviderEvent.processing_status == "received",
            ).with_for_update())
            if event_row is None:
                raise HTTPException(409, "Evento inexistente ou já conciliado")
            normalized = dict(event_row.normalized_data or {})
            if normalized.get("upstream_verified") is not True or normalized.get("event_type") != "order":
                raise HTTPException(409, "Somente pedidos verificados pela API Appmax podem ser conciliados nesta fila")
            event_name = str(normalized.get("event", ""))
            order_id = str(normalized.get("order_id", ""))
            if str(normalized.get("order_id", "")) != pending_order_id:
                raise HTTPException(409, "O vínculo do pedido mudou durante a conciliação")
            verified_status = str(current_appmax_state.get("order_status", "")).strip().lower()
            amount_cents = current_appmax_state.get("order_amount_cents")
            if not order_id.isdigit():
                raise HTTPException(409, "Pedido sem identificador válido; mantenha o evento em revisão")
            now = datetime.now(timezone.utc)
            outcome = "reviewed_no_financial_change"
            payment_id = None
            if data.decision == "acknowledge_no_financial_change":
                if event_name not in {"order_paid", "order_approved"} or verified_status not in {"aprovado", "integrado"}:
                    raise HTTPException(409, "Só é possível encerrar sem ajuste um pedido aprovado ou integrado")
                payment = db.scalar(select(CommercialPayment).where(
                    CommercialPayment.provider == "appmax",
                    CommercialPayment.provider_order_id == order_id,
                ).with_for_update())
                if (payment is None or payment.status not in {"paid", "partially_refunded"}
                        or not isinstance(amount_cents, int) or payment.amount_cents - payment.refunded_amount_cents != amount_cents):
                    raise HTTPException(409, "O ledger do Conecta ainda não corresponde ao valor aprovado na Appmax")
                payment_id = str(payment.id)
            else:
                payment = db.scalar(select(CommercialPayment).where(
                    CommercialPayment.provider == "appmax",
                    CommercialPayment.provider_order_id == order_id,
                ).with_for_update())
                if payment is None:
                    raise HTTPException(409, "Pedido ainda não está vinculado a um pagamento do Conecta")
                subscription = db.scalar(select(CommercialSubscription).where(
                    CommercialSubscription.id == payment.subscription_id,
                    CommercialSubscription.provider == "appmax",
                ).with_for_update())
                if subscription is None:
                    raise HTTPException(409, "Pagamento sem assinatura Appmax vinculada")
                if data.decision == "confirm_full_refund":
                    if event_name != "order_refund" or verified_status != "estornado":
                        raise HTTPException(409, "A API Appmax não confirma estorno integral para este evento")
                    if payment.status not in {"paid", "partially_refunded"}:
                        raise HTTPException(409, "O pagamento não está em estado conciliável para estorno")
                    payment.refunded_amount_cents = payment.amount_cents
                    payment.status = "refunded"
                    outcome = "full_refund_confirmed"
                elif data.decision == "confirm_partial_refund":
                    if event_name != "order_partial_refund" or not isinstance(amount_cents, int):
                        raise HTTPException(409, "O evento não tem estado e valor líquido verificados para estorno parcial")
                    refund_cents = payment.amount_cents - amount_cents
                    if not 0 < refund_cents < payment.amount_cents:
                        raise HTTPException(409, "O valor líquido Appmax não comprova um estorno parcial válido")
                    if payment.status not in {"paid", "partially_refunded"}:
                        raise HTTPException(409, "O pagamento não está em estado conciliável para estorno parcial")
                    payment.refunded_amount_cents = refund_cents
                    payment.status = "partially_refunded"
                    outcome = "partial_refund_confirmed"
                elif data.decision == "confirm_chargeback":
                    if event_name not in {"order_chargeback_in_treatment", "order_chargeback_gain"} or "chargeback" not in verified_status:
                        raise HTTPException(409, "A API Appmax não confirma contestação para este pedido")
                    if payment.status not in {"paid", "partially_refunded", "chargeback_pending"}:
                        raise HTTPException(409, "O pagamento não está em estado conciliável para contestação")
                    payment.status = "chargeback_won" if event_name == "order_chargeback_gain" else "chargeback_pending"
                    outcome = payment.status
                payment.updated_at = now
                payment_id = str(payment.id)
                historical_payment = bool(
                    payment.paid_at is not None and subscription.current_period_starts_at is not None
                    and payment.paid_at < subscription.current_period_starts_at
                )
                entitlement = None
                if subscription.professional_id is not None:
                    entitlement = db.scalar(select(CommercialEntitlement).where(
                        CommercialEntitlement.professional_id == subscription.professional_id,
                        CommercialEntitlement.source == "subscription",
                        CommercialEntitlement.source_reference == subscription.provider_subscription_id,
                    ).with_for_update())
                if data.decision == "confirm_chargeback" and event_name == "order_chargeback_gain" and not historical_payment:
                    if (subscription.current_period_ends_at is not None
                            and subscription.current_period_ends_at > now and entitlement is not None):
                        subscription.status = "active"
                        entitlement.status = "subscription_active"
                        entitlement.starts_at = subscription.current_period_starts_at or now
                        entitlement.expires_at = subscription.current_period_ends_at
                        outcome = "chargeback_won_access_restored_for_paid_period"
                    else:
                        subscription.status = "review"
                        if entitlement is not None:
                            entitlement.status = "revoked"
                elif not historical_payment:
                    subscription.status = "review"
                    if entitlement is not None:
                        entitlement.status = "revoked"
                subscription.updated_at = now
            normalized["verified_order_status"] = verified_status
            normalized["verified_amount_cents"] = amount_cents
            normalized["reverified_at"] = now.isoformat()
            normalized["reason"] = "admin_reconciled"
            normalized["resolution"] = {
                "decision": data.decision, "outcome": outcome, "reason": data.reason,
                "dashboard_actor_id": actor, "resolved_at": now.isoformat(),
                "payment_id": payment_id,
            }
            event_row.normalized_data = normalized
            event_row.processing_status = "processed"
            event_row.processed_at = now
            db.add(AuditEvent(
                actor_account_id=None, action="appmax.order_event_reconciled",
                target_type="provider_event", target_id=data.event_id,
                details={"dashboard_actor_id": actor, "request_id": request_id,
                         "decision": data.decision, "outcome": outcome,
                         "order_id": order_id, "payment_id": payment_id,
                         "reason": data.reason},
            ))
            return {"event_id": data.event_id, "status": "processed", "outcome": outcome}

    @app.post("/api/v1/admin/subscriptions/appmax-subscription-events/resolve")
    async def dashboard_admin_resolve_subscription_event(data: AppmaxSubscriptionEventResolutionInput, request: Request):
        permission = "conecta:subscriptions:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        with session_factory() as db:
            pending = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "appmax", ProviderEvent.provider_event_id == data.event_id,
                ProviderEvent.processing_status == "received",
            ))
            if pending is None:
                raise HTTPException(409, "Evento inexistente ou já conciliado")
            source = dict(pending.normalized_data or {})
            subscription_id = str(source.get("subscription_id", ""))
            order_id = str(source.get("order_id", ""))
            event_name = source.get("event")
            if (source.get("upstream_verified") is not True
                    or event_name not in {"subscription_charge_success", "subscription_charge_failed"}
                    or not subscription_id.isdigit() or not order_id.isdigit()):
                raise HTTPException(409, "Evento de cobrança verificado necessário")
            if data.decision == "record_verified_payment_without_access" and event_name != "subscription_charge_success":
                raise HTTPException(409, "Somente cobrança aprovada pode registrar pagamento")
        from app.services.appmax_api import (
            AppmaxConfigurationError, AppmaxVerificationError, verify_appmax_event, verify_appmax_order_event,
        )
        envelope = {
            "site_id": os.getenv("APPMAX_SANDBOX_SITE_ID", "").strip(),
            "app_id": os.getenv("APPMAX_SANDBOX_APP_ID", "").strip(),
            "event": event_name,
        }
        try:
            verified = (
                await verify_appmax_event(envelope, subscription_id, order_id)
                if data.decision == "record_verified_payment_without_access"
                else await verify_appmax_order_event(envelope, order_id)
            )
        except AppmaxConfigurationError:
            raise HTTPException(503, "Integração Appmax HML não configurada") from None
        except AppmaxVerificationError:
            raise HTTPException(503, "Não foi possível confirmar novamente a cobrança na Appmax") from None
        with session_factory() as db, db.begin():
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"appmax:subscription:{subscription_id}"))))
            row = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "appmax", ProviderEvent.provider_event_id == data.event_id,
                ProviderEvent.processing_status == "received",
            ).with_for_update())
            if row is None:
                raise HTTPException(409, "Evento inexistente ou já conciliado")
            current = dict(row.normalized_data or {})
            if any(current.get(key) != source.get(key) for key in ("subscription_id", "order_id", "event")):
                raise HTTPException(409, "O vínculo da cobrança mudou durante a conciliação")
            actor = record_dashboard_admin_request(db, identity, permission)
            subscription = db.scalar(select(CommercialSubscription).where(
                CommercialSubscription.provider == "appmax",
                CommercialSubscription.provider_subscription_id == subscription_id,
            ).with_for_update())
            if subscription is None:
                raise HTTPException(409, "Assinatura ainda não vinculada a uma conta do Conecta")
            payment = db.scalar(select(CommercialPayment).where(
                CommercialPayment.provider == "appmax", CommercialPayment.provider_order_id == order_id,
            ).with_for_update())
            if payment is not None and payment.subscription_id != subscription.id:
                raise HTTPException(409, "Pedido já associado a outra assinatura")
            amount = verified.get("order_amount_cents")
            order_status = str(verified.get("order_status", "")).lower()
            now = datetime.now(timezone.utc)
            if data.decision == "record_verified_payment_without_access":
                if type(amount) is not int or amount != subscription.monthly_price_cents or order_status not in {"aprovado", "integrado"}:
                    raise HTTPException(409, "Valor ou estado da cobrança não corresponde à política vinculada")
                if payment is not None and (payment.paid_at is not None or payment.status not in {"pending", "failed"} or payment.refunded_amount_cents):
                    if payment.status != "paid" or payment.amount_cents != amount or payment.refunded_amount_cents:
                        raise HTTPException(409, "O pagamento consolidado exige conciliação própria de estorno ou contestação")
                    outcome = "payment_already_recorded_without_access_change"
                else:
                    if payment is None:
                        payment = CommercialPayment(
                            id=uuid.uuid4(), subscription_id=subscription.id, provider="appmax",
                            provider_order_id=order_id, amount_cents=amount,
                            refunded_amount_cents=0, currency="BRL", status="paid",
                        )
                        db.add(payment)
                    payment.amount_cents = amount
                    payment.status = "paid"
                    # These timestamps record confirmation, not an invented provider
                    # cycle. A paused/canceled subscription receives no new access.
                    payment.paid_at = now
                    payment.settled_at = now
                    payment.period_starts_at = None
                    payment.period_ends_at = None
                    outcome = "payment_recorded_without_access"
            else:
                if payment is None or type(amount) is not int:
                    raise HTTPException(409, "O ledger precisa de um pagamento e valor líquido verificados")
                matches = (
                    payment.status in {"paid", "partially_refunded"}
                    and order_status in {"aprovado", "integrado"}
                    and amount == payment.amount_cents - payment.refunded_amount_cents
                ) or (
                    payment.status == "refunded" and order_status == "estornado"
                    and payment.refunded_amount_cents == payment.amount_cents and amount == 0
                ) or (
                    payment.status in {"chargeback_pending", "chargeback_won"}
                    and "chargeback" in order_status
                )
                if not matches:
                    raise HTTPException(409, "O estado verificado ainda diverge do ledger; mantenha a revisão")
                outcome = "reviewed_no_financial_change"
            db.flush()
            current.update({
                "reason": "admin_reconciled", "reverified_at": now.isoformat(),
                "verified_order_status": order_status, "verified_amount_cents": amount,
                "resolution": {
                    "decision": data.decision, "outcome": outcome, "reason": data.reason,
                    "dashboard_actor_id": actor, "payment_id": str(payment.id), "resolved_at": now.isoformat(),
                    "access_changed": False, "subscription_state_changed": False,
                    "period_verified": payment.period_starts_at is not None and payment.period_ends_at is not None,
                },
            })
            row.normalized_data = current
            row.processing_status = "processed"
            row.processed_at = now
            db.add(AuditEvent(
                action="appmax.subscription_event_reconciled", target_type="provider_event",
                target_id=data.event_id, details={
                    "dashboard_actor_id": actor, "request_id": identity[1],
                    "decision": data.decision, "outcome": outcome, "reason": data.reason,
                    "payment_id": str(payment.id), "access_changed": False,
                },
            ))
            return {
                "event_id": data.event_id, "status": "processed", "outcome": outcome,
                "payment_id": str(payment.id), "access_changed": False, "subscription_state_changed": False,
            }

    @app.post("/api/v1/admin/subscriptions/eduzz-events/reconcile", status_code=200)
    async def dashboard_admin_reconcile_eduzz_invoice(data: EduzzEventReconciliationInput, request: Request):
        permission = "conecta:subscriptions:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")

        with session_factory() as db:
            event = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "eduzz",
                ProviderEvent.provider_event_id == data.event_id,
                ProviderEvent.processing_status == "received",
            ))
            if event is None:
                raise HTTPException(409, "Evento Eduzz inexistente ou já conciliado")
            source = dict(event.normalized_data or {})
            reference = str(source.get("checkout_reference") or "")
            contract_id = str(source.get("contract_id") or "")
            invoice_id = str(source.get("invoice_id") or "")
            paid_at_raw = source.get("paid_at")
            created_at_raw = source.get("created_at")
            reference_status = str(source.get("checkout_reference_status") or "")
            if (source.get("event") != "myeduzz.invoice_paid" or not invoice_id
                    or not isinstance(paid_at_raw, str)):
                raise HTTPException(409, "É necessária uma fatura paga com data de pagamento correspondente")
            attempt_uuid = None
            attempt = None
            if reference_status == "matched_api_verification_required" and re.fullmatch(r"vc_[0-9a-f]{32}", reference):
                try:
                    attempt_uuid = uuid.UUID(hex=reference[3:])
                except ValueError:
                    raise HTTPException(409, "Referência da tentativa inválida") from None
                attempt_query = select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.id == attempt_uuid,
                    CommercialCheckoutAttempt.provider == "eduzz",
                    CommercialCheckoutAttempt.status == "review",
                )
                if contract_id:
                    attempt_query = attempt_query.where(
                        CommercialCheckoutAttempt.provider_subscription_id == contract_id)
                else:
                    attempt_query = attempt_query.where(
                        CommercialCheckoutAttempt.provider_subscription_id.is_(None))
                attempt = db.scalar(attempt_query)
            renewal_subscription = db.scalar(select(CommercialSubscription).where(
                CommercialSubscription.provider == "eduzz",
                CommercialSubscription.provider_subscription_id == contract_id,
            )) if contract_id else None
            renewal_mode = attempt is None and renewal_subscription is not None and reference_status in {
                "matched_by_contract_api_verification_required", "attempt_not_open",
            }
            if attempt is None and not renewal_mode:
                raise HTTPException(409, "Tentativa inicial ou assinatura Eduzz existente não corresponde ao evento recebido")
            snapshot = {key: source.get(key) for key in (
                "event", "checkout_reference", "checkout_reference_status", "contract_id",
                "invoice_id", "paid_at", "created_at",
            )}

        from app.services import eduzz_api
        if not eduzz_api.is_configured():
            raise HTTPException(503, "Credencial OAuth de leitura Eduzz do Conecta não configurada")
        if not contract_id:
            if not isinstance(created_at_raw, str):
                raise HTTPException(409, "A fatura ainda não tem contrato e não trouxe a data de criação para localizá-lo")
            try:
                contract_id = await eduzz_api.find_subscription_by_first_invoice(invoice_id, created_at_raw)
            except eduzz_api.EduzzApiError:
                raise HTTPException(503, "A API Eduzz ainda não vinculou esta fatura a uma assinatura verificável") from None
        try:
            verified_subscription = await eduzz_api.verify_subscription(contract_id)
            verified_invoice = await eduzz_api.verify_invoice(contract_id, invoice_id)
        except eduzz_api.EduzzApiError:
            raise HTTPException(503, "Não foi possível confirmar contrato e fatura na API Eduzz") from None

        if (verified_subscription.subscription_id != contract_id
                or verified_invoice.subscription_id != contract_id
                or verified_invoice.invoice_id != invoice_id
                or not verified_subscription.product_verified
                or not verified_invoice.product_verified
                or verified_invoice.status != "paid"):
            raise HTTPException(409, "A API Eduzz não confirma contrato, produto 3161694 e fatura paga")
        if (verified_subscription.status != "upToDate"
                or verified_subscription.frequency_type != "monthly"
                or verified_subscription.frequency_value != 1
                or verified_subscription.price_currency != "BRL"
                or verified_invoice.currency != "BRL"
                or verified_subscription.price_value is None
                or verified_invoice.amount is None):
            raise HTTPException(409, "A API Eduzz não confirma uma assinatura mensal em reais")
        try:
            paid_at = datetime.fromisoformat(paid_at_raw.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(409, "O evento Eduzz não forneceu uma data de pagamento válida") from None
        if paid_at.tzinfo is None or paid_at.utcoffset() is None:
            raise HTTPException(409, "O evento Eduzz não forneceu uma data de pagamento com fuso horário")
        paid_at = paid_at.astimezone(timezone.utc)
        billing_period_end_source = "provider_next_due"
        if verified_subscription.next_due_at:
            try:
                next_due_at = datetime.fromisoformat(verified_subscription.next_due_at.replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(409, "A API Eduzz retornou uma próxima data de cobrança inválida") from None
            if (next_due_at.tzinfo is None or next_due_at.utcoffset() is None
                    or next_due_at <= paid_at):
                raise HTTPException(409, "A próxima data Eduzz não comprova um período futuro após o pagamento")
            next_due_at = next_due_at.astimezone(timezone.utc)
        else:
            # The paid webhook and API-verified monthly contract are sufficient
            # to grant one calendar month. Future renewals still require a new
            # paid invoice; currentDue is never mistaken for the next renewal.
            next_due_at = add_calendar_month(paid_at)
            billing_period_end_source = "calculated_from_paid_at"
        verified_amount_cents = int(verified_invoice.amount * 100)
        verified_monthly_cents = int(verified_subscription.price_value * 100)

        if renewal_mode:
            now = datetime.now(timezone.utc)
            if paid_at > now + timedelta(minutes=5) or paid_at < now - timedelta(days=90):
                raise HTTPException(409, "A data de pagamento Eduzz está fora do período aceito para conciliação")
            with session_factory() as db, db.begin():
                actor, request_id = require_admin_actor(db, request, identity)
                if request_id:
                    record_dashboard_admin_request(db, (actor, request_id), permission)
                if db.bind is not None and db.bind.dialect.name == "postgresql":
                    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"eduzz:subscription:{contract_id}"))))
                event = db.scalar(select(ProviderEvent).where(
                    ProviderEvent.provider == "eduzz", ProviderEvent.provider_event_id == data.event_id,
                    ProviderEvent.processing_status == "received",
                ).with_for_update())
                subscription = db.scalar(select(CommercialSubscription).where(
                    CommercialSubscription.provider == "eduzz",
                    CommercialSubscription.provider_subscription_id == contract_id,
                ).with_for_update())
                if event is None or subscription is None:
                    raise HTTPException(409, "Evento Eduzz ou assinatura já conciliado; atualize a fila")
                current = dict(event.normalized_data or {})
                if any(current.get(key) != value for key, value in snapshot.items()):
                    raise HTTPException(409, "Os dados do evento mudaram durante a consulta")
                if (subscription.status not in {"active", "past_due"}
                        or subscription.professional_id is None
                        or verified_amount_cents != subscription.monthly_price_cents
                        or verified_monthly_cents != subscription.monthly_price_cents):
                    raise HTTPException(409, "Assinatura, situação ou valor diverge do ledger local")
                payment = db.scalar(select(CommercialPayment).where(
                    CommercialPayment.provider == "eduzz",
                    CommercialPayment.provider_order_id == invoice_id,
                ).with_for_update())
                if payment is not None:
                    if (payment.subscription_id != subscription.id or payment.status != "paid"
                            or payment.amount_cents != verified_amount_cents
                            or payment.refunded_amount_cents != 0):
                        raise HTTPException(409, "Fatura já registrada com assinatura, estado ou valor divergente")
                    current.update({
                        "reason": "duplicate_invoice_reconciled", "reverified_at": now.isoformat(),
                        "resolution": {"outcome": "duplicate_paid_invoice", "dashboard_actor_id": actor,
                                       "resolved_at": now.isoformat(), "payment_id": str(payment.id),
                                       "subscription_id": str(subscription.id), "access_changed": False},
                    })
                    event.normalized_data = current
                    event.processing_status = "processed"
                    event.processed_at = now
                    db.add(AuditEvent(
                        action="eduzz.invoice_duplicate_reconciled", target_type="provider_event",
                        target_id=data.event_id, details={"dashboard_actor_id": actor, "request_id": request_id,
                            "reason": data.reason, "payment_id": str(payment.id), "access_changed": False},
                    ))
                    return {"event_id": data.event_id, "status": "processed", "duplicate": True,
                            "payment_id": str(payment.id), "access_changed": False}

                benefit_active = db.scalar(select(CommercialEntitlement.id).where(
                    CommercialEntitlement.professional_id == subscription.professional_id,
                    CommercialEntitlement.source == "student_link",
                    CommercialEntitlement.status == "exemption_active",
                    CommercialEntitlement.starts_at <= now,
                    or_(CommercialEntitlement.expires_at.is_(None), CommercialEntitlement.expires_at > now),
                ).limit(1)) is not None
                held_credit = db.scalar(select(PaidCycleCredit.id).where(
                    PaidCycleCredit.subscription_id == subscription.id,
                    PaidCycleCredit.state.in_(("held", "consuming")),
                    PaidCycleCredit.remaining_seconds > 0,
                    PaidCycleCredit.release_at > now,
                ).limit(1)) is not None
                if subscription.benefit_pause_active or benefit_active or held_credit:
                    raise HTTPException(409, "Há benefício ou saldo protegido ativo; não concilie uma cobrança recorrente sem revisão financeira")

                period_start = paid_at
                previous_period_end = subscription.current_period_ends_at or subscription.next_billing_at
                if previous_period_end is not None:
                    previous_period_end = previous_period_end.replace(tzinfo=timezone.utc) if previous_period_end.tzinfo is None else previous_period_end.astimezone(timezone.utc)
                    period_start = max(period_start, previous_period_end)
                if billing_period_end_source == "calculated_from_paid_at" and period_start > paid_at:
                    next_due_at = add_calendar_month(period_start)
                    billing_period_end_source = "calculated_from_period_start"
                if next_due_at <= period_start or next_due_at <= now:
                    raise HTTPException(409, "O período mensal calculado não é futuro após a fatura paga")
                payment = CommercialPayment(
                    id=uuid.uuid4(), subscription_id=subscription.id, provider="eduzz",
                    provider_order_id=invoice_id, amount_cents=verified_amount_cents,
                    refunded_amount_cents=0, currency="BRL", status="paid", paid_at=paid_at,
                    settled_at=paid_at, period_starts_at=period_start, period_ends_at=next_due_at,
                )
                db.add(payment)
                subscription.status = "active"
                subscription.provider_status = "upToDate"
                subscription.current_period_starts_at = period_start
                subscription.current_period_ends_at = next_due_at
                subscription.next_billing_at = next_due_at
                subscription.last_verified_at = now
                entitlement = db.scalar(select(CommercialEntitlement).where(
                    CommercialEntitlement.professional_id == subscription.professional_id,
                    CommercialEntitlement.source == "subscription",
                    CommercialEntitlement.source_reference == contract_id,
                ).with_for_update())
                if entitlement is None:
                    entitlement = CommercialEntitlement(
                        id=uuid.uuid4(), professional_id=subscription.professional_id,
                        status="subscription_active", source="subscription", source_reference=contract_id,
                        starts_at=period_start, expires_at=next_due_at, rule_version=subscription.policy_version,
                    )
                    db.add(entitlement)
                else:
                    entitlement.status = "subscription_active"
                    entitlement.expires_at = next_due_at
                    entitlement.rule_version = subscription.policy_version
                current.update({
                    "reason": "admin_reconciled_renewal", "reverified_at": now.isoformat(),
                    "verified_invoice_status": verified_invoice.status,
                    "verified_amount_cents": verified_amount_cents,
                    "verified_subscription_status": verified_subscription.status,
                    "verified_product_ids": list(verified_subscription.product_ids),
                    "billing_period_end_source": billing_period_end_source,
                    "resolution": {"outcome": "paid_renewal_linked", "dashboard_actor_id": actor,
                                   "resolved_at": now.isoformat(), "payment_id": str(payment.id),
                                   "subscription_id": str(subscription.id), "access_changed": False},
                })
                event.normalized_data = current
                event.processing_status = "processed"
                event.processed_at = now
                db.add(AuditEvent(
                    action="eduzz.invoice_renewal_reconciled", target_type="provider_event",
                    target_id=data.event_id, details={"dashboard_actor_id": actor, "request_id": request_id,
                        "reason": data.reason, "subscription_id": str(subscription.id),
                        "payment_id": str(payment.id), "amount_cents": verified_amount_cents,
                        "billing_period_end_source": billing_period_end_source,
                        "access_changed": False},
                ))
                return {"event_id": data.event_id, "status": "processed", "renewal": True,
                        "subscription_id": str(subscription.id), "payment_id": str(payment.id),
                        "access_changed": False}

        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"eduzz:subscription:{contract_id}"))))
            event = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "eduzz",
                ProviderEvent.provider_event_id == data.event_id,
                ProviderEvent.processing_status == "received",
            ).with_for_update())
            attempt = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.id == attempt_uuid,
                CommercialCheckoutAttempt.provider == "eduzz",
            ).with_for_update())
            if event is None or attempt is None:
                raise HTTPException(409, "Evento ou tentativa já foi conciliado")
            current = dict(event.normalized_data or {})
            if any(current.get(key) != value for key, value in snapshot.items()):
                raise HTTPException(409, "A referência da compra mudou durante a consulta")
            if (attempt.provider_subscription_id not in {None, contract_id} or attempt.status != "review"
                    or verified_amount_cents != attempt.amount_cents
                    or verified_monthly_cents != attempt.amount_cents):
                raise HTTPException(409, "Valor ou estado do contrato diverge da tentativa e da política congelada")
            attempt.provider_subscription_id = contract_id
            other_active = db.scalar(select(CommercialSubscription.id).where(
                CommercialSubscription.account_id == attempt.account_id,
                CommercialSubscription.status.in_(["active", "paused", "past_due"]),
                CommercialSubscription.provider_subscription_id != contract_id,
            ).limit(1))
            if other_active is not None:
                raise HTTPException(409, "A conta já possui outra assinatura ativa; mantenha o caso em revisão")

            subscription = db.scalar(select(CommercialSubscription).where(
                CommercialSubscription.provider == "eduzz",
                CommercialSubscription.provider_subscription_id == contract_id,
            ).with_for_update())
            if subscription is not None and subscription.account_id != attempt.account_id:
                raise HTTPException(409, "Contrato Eduzz já está associado a outra conta Conecta")
            if subscription is None:
                subscription = CommercialSubscription(
                    id=uuid.uuid4(), account_id=attempt.account_id,
                    professional_id=attempt.professional_id, provider="eduzz",
                    provider_subscription_id=contract_id, status="active", provider_status="upToDate",
                    monthly_price_cents=attempt.amount_cents, policy_version=attempt.policy_version,
                    current_period_starts_at=paid_at, current_period_ends_at=next_due_at,
                    next_billing_at=next_due_at, last_verified_at=datetime.now(timezone.utc),
                )
                db.add(subscription)
                db.flush()
            payment = db.scalar(select(CommercialPayment).where(
                CommercialPayment.provider == "eduzz",
                CommercialPayment.provider_order_id == invoice_id,
            ).with_for_update())
            if payment is not None and payment.subscription_id != subscription.id:
                raise HTTPException(409, "Fatura Eduzz já está associada a outra assinatura")
            if payment is None:
                payment = CommercialPayment(
                    id=uuid.uuid4(), subscription_id=subscription.id, provider="eduzz",
                    provider_order_id=invoice_id, amount_cents=verified_amount_cents,
                    refunded_amount_cents=0, currency="BRL", status="paid",
                    paid_at=paid_at, settled_at=paid_at,
                    period_starts_at=paid_at, period_ends_at=next_due_at,
                )
                db.add(payment)
            elif (payment.status != "paid" or payment.amount_cents != verified_amount_cents
                    or payment.refunded_amount_cents != 0):
                raise HTTPException(409, "Fatura já registrada com estado ou valor divergente")

            entitlement = db.scalar(select(CommercialEntitlement).where(
                CommercialEntitlement.professional_id == attempt.professional_id,
                CommercialEntitlement.source == "subscription",
                CommercialEntitlement.source_reference == contract_id,
            ).with_for_update())
            if entitlement is None:
                db.add(CommercialEntitlement(
                    id=uuid.uuid4(), professional_id=attempt.professional_id,
                    status="subscription_active", source="subscription",
                    source_reference=contract_id, starts_at=paid_at,
                    expires_at=next_due_at, rule_version=attempt.policy_version,
                ))
            else:
                entitlement.status = "subscription_active"
                entitlement.starts_at = paid_at
                entitlement.expires_at = next_due_at
                entitlement.rule_version = attempt.policy_version
            attempt.status = "active"
            attempt.updated_at = datetime.now(timezone.utc)
            current.update({
                "contract_id": contract_id,
                "contract_link_source": current.get("contract_link_source") or "first_invoice_api",
                "reason": "admin_reconciled",
                "reverified_at": datetime.now(timezone.utc).isoformat(),
                "verified_invoice_status": verified_invoice.status,
                "verified_amount_cents": verified_amount_cents,
                "verified_subscription_status": verified_subscription.status,
                "verified_product_ids": list(verified_subscription.product_ids),
                "billing_period_end_source": billing_period_end_source,
                "resolution": {
                    "outcome": "subscription_and_paid_invoice_linked",
                    "dashboard_actor_id": actor, "resolved_at": datetime.now(timezone.utc).isoformat(),
                    "payment_id": str(payment.id), "subscription_id": str(subscription.id),
                    "access_changed": True,
                },
            })
            event.normalized_data = current
            event.processing_status = "processed"
            event.processed_at = datetime.now(timezone.utc)
            db.add(AuditEvent(
                action="eduzz.invoice_reconciled", target_type="provider_event", target_id=data.event_id,
                details={"dashboard_actor_id": actor, "request_id": request_id,
                         "reason": data.reason, "subscription_id": str(subscription.id),
                         "payment_id": str(payment.id), "amount_cents": verified_amount_cents,
                         "billing_period_end_source": billing_period_end_source,
                         "access_changed": True},
            ))
            from app.services.subscription_sync import queue_benefit_subscription_sync
            benefit_start, benefit_until, _rule_version = calculate_student_benefit_period(db, attempt.account_id)
            queue_benefit_subscription_sync(
                db, attempt.account_id, benefit_until, starts_at=benefit_start,
                now=datetime.now(timezone.utc),
            )
            return {
                "event_id": data.event_id, "status": "processed",
                "subscription_id": str(subscription.id), "payment_id": str(payment.id),
                "access_changed": True,
            }

    @app.post("/api/v1/admin/subscriptions/eduzz-operations/verify-pause", status_code=200)
    async def dashboard_admin_verify_eduzz_pause(data: EduzzPauseVerificationInput, request: Request):
        permission = "conecta:subscriptions:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")

        with session_factory() as db:
            operation = db.get(CommercialSubscriptionOperation, data.operation_id)
            if (operation is None or operation.action != "pause" or operation.status != "review"
                    or operation.last_error_code != "eduzz_manual_pause_required"):
                raise HTTPException(409, "Pendência de suspensão Eduzz não encontrada ou já resolvida")
            subscription = db.get(CommercialSubscription, operation.subscription_id)
            if subscription is None or subscription.provider != "eduzz" or not subscription.provider_subscription_id:
                raise HTTPException(409, "Assinatura Eduzz não corresponde à pendência")
            subscription_id = subscription.provider_subscription_id

        from app.services import eduzz_api
        if not eduzz_api.is_configured():
            raise HTTPException(503, "Credencial OAuth de leitura Eduzz do Conecta não configurada")
        try:
            verified = await eduzz_api.verify_subscription(subscription_id)
        except eduzz_api.EduzzApiError:
            raise HTTPException(503, "Não foi possível confirmar a suspensão na API Eduzz") from None
        if (verified.subscription_id != subscription_id or not verified.product_verified
                or verified.status != "suspended" or verified.interruption_type != "suspend"):
            raise HTTPException(409, "A API Eduzz não confirma suspensão deste contrato do Conecta")
        # A pausa não comprova que faturas emitidas antes dela deixaram de ser
        # cobradas. Não transforme o ciclo em saldo protegido quando a API ainda
        # mostra cobranças pendentes ou não informa esse total.
        if verified.pending_charges != 0:
            raise HTTPException(
                409,
                "A Eduzz ainda informa cobrança pendente ou não verificável; confira as faturas no MyEduzz e mantenha a operação em revisão financeira",
            )
        try:
            invoices_clear = await eduzz_api.verify_no_pending_invoices(subscription_id)
        except eduzz_api.EduzzApiError:
            raise HTTPException(503, "Não foi possível conferir a lista de faturas da Eduzz") from None
        if not invoices_clear:
            raise HTTPException(
                409,
                "A Eduzz lista fatura aberta ou situação financeira não finalizada; confira no MyEduzz e mantenha a operação em revisão financeira",
            )

        try:
            due_raw = verified.next_due_at or verified.current_due_at
            provider_due = datetime.fromisoformat((due_raw or "").replace("Z", "+00:00"))
            pause_raw = verified.interruption_at
            provider_paused_at = datetime.fromisoformat((pause_raw or "").replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(409, "A API Eduzz não forneceu o vencimento ou o horário de suspensão") from None
        if (provider_due.tzinfo is None or provider_due.utcoffset() is None
                or provider_paused_at.tzinfo is None or provider_paused_at.utcoffset() is None):
            raise HTTPException(409, "A API Eduzz não forneceu fuso horário para as datas da suspensão")
        provider_due = provider_due.astimezone(timezone.utc)
        provider_paused_at = provider_paused_at.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if provider_paused_at > now + timedelta(minutes=5) or provider_paused_at < now - timedelta(days=90):
            raise HTTPException(409, "A data de suspensão informada pela Eduzz é inválida ou antiga demais para congelar saldo")

        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"eduzz:subscription:{subscription_id}"))))
            operation = db.get(CommercialSubscriptionOperation, data.operation_id, with_for_update=True)
            subscription = db.get(CommercialSubscription, operation.subscription_id, with_for_update=True) if operation else None
            if (operation is None or subscription is None or operation.status != "review"
                    or operation.last_error_code != "eduzz_manual_pause_required"
                    or subscription.provider != "eduzz" or subscription.provider_subscription_id != subscription_id
                    or subscription.status != "active"):
                raise HTTPException(409, "A pendência mudou durante a confirmação; atualize o painel")

            expected_due = subscription.next_billing_at or subscription.current_period_ends_at
            if expected_due is None:
                raise HTTPException(409, "O ledger não possui vencimento anterior para comparar; encaminhe para revisão financeira")
            expected_due = expected_due.replace(tzinfo=timezone.utc) if expected_due.tzinfo is None else expected_due.astimezone(timezone.utc)
            if abs((provider_due - expected_due).total_seconds()) > 5 * 60:
                raise HTTPException(409, "O vencimento preservado diverge do ledger local; encaminhe para revisão financeira")
            if provider_due <= provider_paused_at:
                raise HTTPException(409, "A API não confirma tempo pago restante após a suspensão")

            from app.services.paid_balance import (
                PaidBalanceReviewRequired, capture_paid_cycle_credit, reconcile_paid_credits,
            )
            try:
                with db.begin_nested():
                    capture_paid_cycle_credit(db, subscription, operation.desired_until, now=provider_paused_at)
                    subscription.status = "paused"
                    subscription.provider_status = verified.status
                    subscription.paused_at = provider_paused_at
                    subscription.paused_until = provider_due
                    subscription.next_billing_at = provider_due
                    subscription.benefit_pause_active = True
                    subscription.benefit_pause_until = operation.desired_until
                    subscription.last_verified_at = now
                    reconcile_paid_credits(
                        db, subscription, operation.desired_until, now=now,
                    )
            except PaidBalanceReviewRequired:
                raise HTTPException(409, "O saldo pago não pode ser congelado com segurança; mantenha em revisão financeira") from None

            operation.status = "completed"
            operation.last_error_code = None
            operation.completed_at = now
            operation.updated_at = now
            db.add(AuditEvent(
                action="eduzz.manual_pause_verified", target_type="subscription_operation",
                target_id=str(operation.id),
                details={"dashboard_actor_id": actor, "request_id": request_id,
                         "reason": data.reason, "provider_subscription_id": subscription_id,
                         "provider_status": verified.status, "provider_paused_at": provider_paused_at.isoformat(),
                         "provider_due_at": provider_due.isoformat(),
                         "benefit_until": operation.desired_until.isoformat() if operation.desired_until else None},
            ))
            return {"operation_id": str(operation.id), "status": "completed",
                    "provider_status": verified.status, "preserved_due_at": provider_due.isoformat(),
                    "access_changed": False}

    @app.post("/api/v1/admin/subscriptions/policy", status_code=201)
    def dashboard_admin_create_subscription_policy(data: SubscriptionPolicyInput, request: Request):
        permission = "conecta:subscriptions:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        with session_factory() as db:
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext("conecta-subscription-policy"))))
            policies = db.scalars(select(CommercialSubscriptionPolicy).order_by(
                CommercialSubscriptionPolicy.version.desc()).with_for_update()).all()
            next_version = (policies[0].version if policies else 0) + 1
            for policy in policies:
                if policy.active:
                    policy.active = False
            row = CommercialSubscriptionPolicy(
                version=next_version,
                monthly_price_cents=data.monthly_price_cents,
                grace_days=data.grace_days,
                pause_during_student_benefit=data.pause_during_student_benefit,
                active=True,
                changed_by=actor,
            )
            db.add(row)
            db.add(AuditEvent(
                actor_account_id=None,
                action="subscription.policy_version_created",
                target_type="commercial_subscription_policy",
                target_id=f"v{next_version}",
                details={
                    "dashboard_actor_id": actor,
                    "request_id": request_id,
                    "monthly_price_cents": data.monthly_price_cents,
                    "grace_days": data.grace_days,
                    "pause_during_student_benefit": data.pause_during_student_benefit,
                    "existing_entitlements_unchanged": True,
                },
            ))
            db.commit()
            return {
                "version": row.version,
                "monthly_price_cents": row.monthly_price_cents,
                "grace_days": row.grace_days,
                "pause_during_student_benefit": row.pause_during_student_benefit,
                "active": row.active,
            }

    @app.get("/api/v1/admin/audit")
    def dashboard_admin_audit(request: Request, page: int = 1, page_size: int = 50, action: str | None = None):
        identity = verify_dashboard_admin_request(request, "conecta:admin:read")
        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(422, "Página inválida")
        normalized_action = (action or "").strip()
        if len(normalized_action) > 100:
            raise HTTPException(422, "Filtro de ação inválido")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            audit_query = select(AuditEvent)
            if normalized_action:
                audit_query = audit_query.where(AuditEvent.action == normalized_action)
            total = int(db.scalar(select(func.count()).select_from(audit_query.subquery())) or 0)
            offset = (page - 1) * page_size
            rows = db.scalars(
                audit_query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                .offset(offset).limit(page_size)
            ).all()
            return {
                "items": [{
                    "id": str(row.id),
                    "actor_id": str(row.actor_account_id) if row.actor_account_id else str((row.details or {}).get("dashboard_actor_id", "")),
                    "action": row.action,
                    "target_type": row.target_type,
                    "target_id": row.target_id,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                } for row in rows],
                "page": page,
                "page_size": page_size,
                "total": total,
                "pages": (total + page_size - 1) // page_size,
            }

    @app.get("/api/v1/admin/integrations/eduzz/offer-validation")
    async def dashboard_admin_eduzz_offer_validation(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:subscriptions:read")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
        if not eduzz_api.is_configured():
            return {
                "status": "oauth_credentials_pending",
                "message": "Crie um aplicativo Eduzz dedicado com escopos de leitura de assinaturas e produtos.",
                "catalog_validation": None,
            }
        try:
            result = await eduzz_api.verify_product_offer()
        except eduzz_api.EduzzApiError:
            return {
                "status": "provider_read_failed",
                "message": "A consulta Eduzz falhou ou o aplicativo não tem os escopos de leitura necessários.",
                "catalog_validation": None,
            }
        if result["catalog_validation_passed"]:
            status = "catalog_validated"
            message = "Produto, oferta e recorrência mensal conferidos pela API."
        elif result["catalog_details_passed"] and not result["monthly_recurrence_data_available"]:
            status = "catalog_pending_manual_recurrence"
            message = (
                "Produto, preço e oferta conferem. A API de catálogo Eduzz não informa a periodicidade; "
                "confirme a cobrança mensal no MyEduzz. O checkout continua fechado."
            )
        else:
            status = "catalog_mismatch"
            message = "Há divergência no produto, preço, oferta, checkout ou recorrência; revise no MyEduzz."
        with session_factory() as db:
            attestation = db.scalar(select(AuditEvent).where(
                AuditEvent.action == "eduzz.offer_recurrence_attested",
                AuditEvent.target_type == "eduzz_offer",
                AuditEvent.target_id == str(result.get("offer_id") or ""),
            ).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(1)) if result.get("offer_id") else None
            details = dict(attestation.details or {}) if attestation else {}
            attestation_matches = bool(
                result.get("catalog_details_passed")
                and not result.get("monthly_recurrence_data_available")
                and details.get("product_id") == result.get("product_id")
                and details.get("offer_id") == result.get("offer_id")
                and details.get("currency") == result.get("offer_currency") == "BRL"
                and details.get("price") == result.get("offer_price") == "9.90"
                and details.get("recurrence") == "monthly"
            )
            result["manual_recurrence_attestation"] = {
                "verified": attestation_matches,
                "checked_at": attestation.created_at.isoformat() if attestation_matches and attestation.created_at else None,
                "checked_by": details.get("dashboard_actor_id") if attestation_matches else None,
            }
            if attestation_matches:
                message = "Produto, oferta e preço conferem. A recorrência mensal foi confirmada manualmente no MyEduzz; o checkout continua fechado até o teste autorizado."
        return {"status": status, "message": message, "catalog_validation": result}

    @app.post("/api/v1/admin/integrations/eduzz/recurrence-attestation", status_code=201)
    async def dashboard_admin_eduzz_recurrence_attestation(data: EduzzRecurrenceAttestationInput, request: Request):
        permission = "conecta:subscriptions:attest"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso comercial assinado pelo Dashboard necessário")
        if data.confirmed is not True:
            raise HTTPException(422, "Confirme que verificou a periodicidade no MyEduzz")
        if not eduzz_api.is_configured():
            raise HTTPException(503, "OAuth de leitura Eduzz não configurado")
        try:
            result = await eduzz_api.verify_product_offer()
        except eduzz_api.EduzzApiError:
            raise HTTPException(503, "Não foi possível validar novamente a oferta Eduzz") from None
        if not result.get("catalog_details_passed") or result.get("monthly_recurrence_data_available"):
            raise HTTPException(409, "Produto, oferta e preço precisam conferir e a periodicidade deve estar ausente na API")
        if not result.get("offer_id") or result.get("offer_currency") != "BRL" or result.get("offer_price") != "9.90":
            raise HTTPException(409, "A oferta atual não corresponde ao produto mensal de R$ 9,90")
        actor, request_id = identity
        with session_factory() as db, db.begin():
            require_admin_actor(db, request, identity)
            record_dashboard_admin_request(db, identity, permission)
            db.add(AuditEvent(
                actor_account_id=None,
                action="eduzz.offer_recurrence_attested",
                target_type="eduzz_offer",
                target_id=str(result["offer_id"]),
                details={
                    "dashboard_actor_id": actor,
                    "request_id": request_id,
                    "product_id": result["product_id"],
                    "offer_id": result["offer_id"],
                    "currency": result["offer_currency"],
                    "price": result["offer_price"],
                    "recurrence": "monthly",
                    "confirmation_source": "myeduzz_operator_attestation",
                    "checkout_released": False,
                },
            ))
        return {"status": "manual_recurrence_attested", "offer_id": result["offer_id"], "checkout_released": False}

    @app.get("/api/v1/admin/events")
    def dashboard_admin_events(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:admin:read")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            counts = db.execute(select(ProviderEvent.processing_status, func.count()).group_by(ProviderEvent.processing_status)).all()
            rows = db.scalars(select(ProviderEvent).order_by(ProviderEvent.received_at.desc()).limit(100)).all()
            event_type = ProviderEvent.normalized_data["event_type"].as_string()
            student_event_counts = db.execute(
                select(event_type, ProviderEvent.processing_status, func.count())
                .where(ProviderEvent.provider == "vivaion_student")
                .group_by(event_type, ProviderEvent.processing_status)
                .order_by(event_type, ProviderEvent.processing_status)
            ).all()
            course_completion_count = int(db.scalar(select(func.count()).select_from(StudentCourseCompletion)) or 0)
            active_student_links = int(db.scalar(select(func.count()).select_from(StudentAffiliation).where(
                StudentAffiliation.status == "active",
            )) or 0)
            processed_opt_ins = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "vivaion_student",
                ProviderEvent.processing_status == "processed",
                ProviderEvent.normalized_data["event_type"].as_string() == "student.conecta.opted_in",
            )) or 0)
            receiver_configured = (
                len(os.getenv("VIVAION_WEBHOOK_SECRET", "")) >= 32
                and bool(os.getenv("VIVAION_STUDENT_ISSUER", "https://student.vivaion.com.br").strip())
            )
            appmax_events = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "appmax",
            )) or 0)
            unlinked_appmax_count = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "appmax",
                ProviderEvent.processing_status == "received",
            )) or 0)
            eduzz_events = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "eduzz",
            )) or 0)
            unlinked_eduzz_count = int(db.scalar(select(func.count()).select_from(ProviderEvent).where(
                ProviderEvent.provider == "eduzz",
                ProviderEvent.processing_status == "received",
            )) or 0)
            eduzz_receiver_configured = len(os.getenv("CONECTA_EDUZZ_WEBHOOK_SECRET", "").strip()) >= 32
            eduzz_api_configured = eduzz_api.is_configured()
            eduzz_checkout_configured = bool(os.getenv("CONECTA_EDUZZ_CHECKOUT_URL", "").strip())
            eduzz_checkout_ready, eduzz_checkout_block_reason, _eduzz_checkout_url = eduzz_checkout_configuration()
            appmax_receiver_configured = all(os.getenv(key, "").strip() for key in (
                "APPMAX_SANDBOX_CLIENT_ID", "APPMAX_SANDBOX_CLIENT_SECRET",
                "APPMAX_SANDBOX_SITE_ID", "APPMAX_SANDBOX_APP_ID",
            ))
            from app.services.appmax_api import is_checkout_configured
            appmax_active_policy = db.scalar(select(CommercialSubscriptionPolicy.id).where(
                CommercialSubscriptionPolicy.active.is_(True),
            ).limit(1))
            appmax_checkout_ready = bool(is_checkout_configured() and appmax_active_policy is not None)
            appmax_checkout_homologated = has_homologated_appmax_checkout(db)
            appmax_webhook_homologated = has_homologated_appmax_paid_webhook(db)
            integration_status = (
                "not_configured" if not receiver_configured
                else "opt_in_event_seen" if processed_opt_ins > 0
                else "awaiting_student_opt_in"
            )
            latest = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "vivaion_student",
            ).order_by(ProviderEvent.received_at.desc(), ProviderEvent.id.desc()).limit(1))
            billing_status = (
                "awaiting_provider_configuration" if not appmax_receiver_configured
                else "awaiting_checkout_configuration" if not appmax_checkout_ready
                else "awaiting_sandbox_checkout" if not appmax_checkout_homologated
                else "awaiting_verified_webhook" if not appmax_webhook_homologated
                else "reconciliation_pending" if unlinked_appmax_count
                else "sandbox_evidence_recorded"
            )
            from app.services.subscription_sync import appmax_sync_enabled
            return {
                "totals": {str(status): int(count) for status, count in counts},
                "student_event_counts": [{"event_type": str(kind or "unknown"), "status": str(status), "count": int(count)} for kind, status, count in student_event_counts],
                "student_course_completion_count": course_completion_count,
                "eduzz_integration": {
                    "provider": "eduzz",
                    "selected_provider": os.getenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax").strip().lower(),
                    "product_id": "3161694",
                    "receiver_configured": eduzz_receiver_configured,
                    "ingress_status": eduzz_ingress_health_status(),
                    "relay_status": eduzz_relay_health_status(),
                    "api_read_configured": eduzz_api_configured,
                    "checkout_configured": eduzz_checkout_configured,
                    "checkout_url_configured": eduzz_checkout_configured,
                    "checkout_ready": eduzz_checkout_ready,
                    "checkout_block_reason": eduzz_checkout_block_reason,
                    "checkout_homologated": os.getenv("CONECTA_EDUZZ_CHECKOUT_HOMOLOGATED", "").strip().lower() in {"1", "true", "yes"},
                    "events_received": eduzz_events,
                    "unlinked_events": unlinked_eduzz_count,
                    "entitlements_automated": False,
                    "status": (
                        "receiver_not_configured" if not eduzz_receiver_configured else
                        "api_read_not_configured" if not eduzz_api_configured else
                        "checkout_not_configured" if not eduzz_checkout_configured else
                        eduzz_checkout_block_reason if not eduzz_checkout_ready and eduzz_checkout_block_reason else
                        "reconciliation_pending" if unlinked_eduzz_count else
                        "awaiting_first_event"
                    ),
                    "readiness_scope": "configuration_and_minimized_event_inbox",
                },
                "billing_integration": {
                    "provider": "appmax",
                    "receiver_configured": appmax_receiver_configured,
                    "events_received": appmax_events,
                    "verified_webhook_ledger": True,
                    "installation_validation_path": "/api/v1/integrations/appmax/validate",
                    "installation_validation_ready": os.getenv("APPMAX_SANDBOX_NUMERIC_APP_ID", "").strip().isdigit(),
                    "checkout_ready": appmax_checkout_ready,
                    "checkout_homologated": appmax_checkout_homologated,
                    "webhook_homologated": appmax_webhook_homologated,
                    "entitlements_automated": bool(appmax_receiver_configured and appmax_checkout_homologated and appmax_webhook_homologated),
                    "benefit_sync_enabled": appmax_sync_enabled(),
                    "readiness_scope": "configuration_and_database_evidence",
                    "unlinked_events": unlinked_appmax_count,
                    "status": billing_status,
                },
                "integration": {
                    "provider": "vivaion_student",
                    "status": integration_status,
                    "receiver_configured": receiver_configured,
                    "active_student_links": active_student_links,
                    "processed_opt_ins": processed_opt_ins,
                    "consent_backfill_source": "student",
                    "consent_backfill_status": "requires_student_source",
                    "last_event_at": latest.received_at.isoformat() if latest else None,
                    "last_event_status": latest.processing_status if latest else None,
                    "last_event_type": (latest.normalized_data or {}).get("event_type") if latest else None,
                },
                "items": [{
                    "provider": row.provider, "event_id": row.provider_event_id,
                    "status": row.processing_status, "received_at": row.received_at.isoformat(),
                    "processed_at": row.processed_at.isoformat() if row.processed_at else None,
                    "payload_sha256": row.payload_sha256,
                } for row in rows],
                "limit": 100,
            }

    @app.get("/api/v1/admin/student-course-overrides")
    def dashboard_admin_student_course_overrides(request: Request, course_ids: str = ""):
        identity = verify_dashboard_admin_request(request, "conecta:admin:read")
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        raw_ids = [item.strip() for item in course_ids.split(",") if item.strip()]
        if len(raw_ids) > 100:
            raise HTTPException(422, "Consulte até 100 cursos por vez")
        try:
            parsed_ids = list(dict.fromkeys(uuid.UUID(item) for item in raw_ids))
        except ValueError:
            raise HTTPException(422, "Identificador de curso inválido") from None
        if not parsed_ids:
            return {"items": []}
        with session_factory() as db:
            rows = db.scalars(select(StudentCourseCatalogMapping).where(
                StudentCourseCatalogMapping.student_course_id.in_(parsed_ids),
            )).all()
            return {"items": [{
                "student_course_id": str(row.student_course_id), "course_title": row.course_title,
                "search_topics": row.search_topics if isinstance(row.search_topics, list) else [],
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            } for row in rows]}

    @app.put("/api/v1/admin/student-course-overrides/{course_id}")
    def dashboard_admin_student_course_override_save(course_id: uuid.UUID, data: StudentCourseCatalogMappingInput, request: Request):
        permission = "conecta:admin:write"
        identity = verify_dashboard_admin_request(request, permission)
        if identity is None:
            raise HTTPException(403, "Acesso administrativo assinado pelo Dashboard necessário")
        if any(privacy_violation(topic) for topic in data.search_topics):
            raise HTTPException(422, "Os temas de busca não podem conter dados pessoais")
        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            row = db.scalar(select(StudentCourseCatalogMapping).where(
                StudentCourseCatalogMapping.student_course_id == course_id,
            ).with_for_update())
            if row is None:
                row = StudentCourseCatalogMapping(
                    student_course_id=course_id, course_title=data.course_title,
                    search_topics=list(data.search_topics), updated_by=actor,
                )
                db.add(row)
            else:
                row.course_title = data.course_title
                row.search_topics = list(data.search_topics)
                row.updated_by = actor
            historical = db.scalars(select(StudentCourseCompletion).where(
                StudentCourseCompletion.student_course_id == course_id,
            ).with_for_update()).all()
            for completion in historical:
                completion.search_topics = list(data.search_topics)
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=None,
                action="student.course_search_topics.updated", target_type="student_course_catalog_mapping",
                target_id=str(course_id), details={"dashboard_actor_id": actor, "request_id": request_id,
                    "topic_count": len(data.search_topics), "historical_completions_updated": len(historical)},
            ))
            db.flush()
            return {"student_course_id": str(course_id), "course_title": row.course_title,
                    "search_topics": row.search_topics, "historical_completions_updated": len(historical)}

    @app.get("/api/v1/admin/course-completions")
    def dashboard_admin_course_completions(
        request: Request, page: int = 1, page_size: int = 25,
        product_type: str | None = None, email: str | None = None,
    ):
        identity = verify_dashboard_admin_request(request, "conecta:admin:read")
        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(422, "Página inválida")
        normalized_email = (email or "").strip().casefold()
        if normalized_email and (len(normalized_email) > 320 or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", normalized_email)):
            raise HTTPException(422, "E-mail de filtro inválido")
        normalized_type = (product_type or "").strip().lower()
        allowed_types = {"pos_graduacao", "formacao", "curso_livre", "mentoria", "evento", "imersao", "seminario", "outro"}
        if normalized_type and normalized_type not in allowed_types:
            raise HTTPException(422, "Categoria de curso inválida")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            statement = select(StudentCourseCompletion, Account.email_normalized).join(
                Account, Account.id == StudentCourseCompletion.account_id,
            ).outerjoin(
                StudentAffiliation, StudentAffiliation.account_id == StudentCourseCompletion.account_id,
            )
            if normalized_email:
                statement = statement.where(func.lower(Account.email_normalized) == normalized_email)
            if normalized_type:
                statement = statement.where(StudentCourseCompletion.product_type == normalized_type)
            total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
            matching_awards = select(GamificationPointEntry.id).where(
                GamificationPointEntry.account_id == StudentCourseCompletion.account_id,
                GamificationPointEntry.event_key == "course.completed",
                GamificationPointEntry.source_reference == StudentCourseCompletion.source_reference,
            ).correlate(StudentCourseCompletion)
            award_total = select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0)).where(
                GamificationPointEntry.account_id == StudentCourseCompletion.account_id,
                GamificationPointEntry.event_key == "course.completed",
                GamificationPointEntry.source_reference == StudentCourseCompletion.source_reference,
            ).correlate(StudentCourseCompletion).scalar_subquery()
            correction_total = select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0)).where(
                GamificationPointEntry.event_key == "admin.compensation",
                GamificationPointEntry.reversal_of.in_(matching_awards),
            ).correlate(StudentCourseCompletion).scalar_subquery()
            point_total = award_total + correction_total
            has_points = matching_awards.exists()
            rows = db.execute(
                statement.add_columns(
                    point_total.label("course_points"), has_points.label("points_awarded"),
                    func.coalesce(StudentCourseCompletion.completed_at < StudentAffiliation.created_at, False).label("before_student_link"),
                )
                .order_by(StudentCourseCompletion.completed_at.desc(), StudentCourseCompletion.id.desc())
                .offset((page - 1) * page_size).limit(page_size)
            ).all()
            return {
                "items": [{
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "product_type": completion.product_type,
                    "student_course_id": str(completion.student_course_id) if completion.student_course_id else None,
                    "search_topics": completion.search_topics if isinstance(completion.search_topics, list) else [],
                    "completed_at": completion.completed_at.isoformat(),
                    "received_at": completion.created_at.isoformat() if completion.created_at else None,
                    "course_points": int(points or 0),
                    "points_awarded": bool(has_award),
                    "before_student_link": bool(before_student_link),
                    "source_reference_prefix": completion.source_reference[:12],
                } for completion, email, points, has_award, before_student_link in rows],
                "page": page,
                "page_size": page_size,
                "total": total,
                "pages": (total + page_size - 1) // page_size,
            }

    @app.get("/api/v1/admin/gamification")
    def dashboard_admin_gamification(request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:gamification:read")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            configs = db.scalars(select(GamificationConfig).order_by(
                GamificationConfig.config_type, GamificationConfig.config_key, GamificationConfig.version_number.desc()
            ).limit(300)).all()
            verified_referrals = db.scalar(select(func.count()).select_from(ReferralAttribution).where(ReferralAttribution.status == "verified")) or 0
            referral_awards = db.execute(
                select(GamificationPointEntry, Account.email_normalized)
                .join(Account, Account.id == GamificationPointEntry.account_id)
                .where(GamificationPointEntry.event_key == "referral.verified")
                .order_by(GamificationPointEntry.created_at.desc()).limit(100)
            ).all()
            entries = db.execute(
                select(GamificationPointEntry, Account.email_normalized)
                .join(Account, Account.id == GamificationPointEntry.account_id)
                .order_by(GamificationPointEntry.created_at.desc()).limit(100)
            ).all()
            point_entry_ids = [entry.id for entry, _email in entries]
            corrected_point_ids = set(db.scalars(
                select(GamificationPointEntry.reversal_of).where(
                    GamificationPointEntry.reversal_of.in_(point_entry_ids or [uuid.UUID(int=0)])
                )
            ).all())
            badge_rows = db.execute(
                select(GamificationBadgeEvent, Account.email_normalized)
                .join(Account, Account.id == GamificationBadgeEvent.account_id)
                .order_by(GamificationBadgeEvent.created_at.desc()).limit(100)
            ).all()
            total = db.scalar(select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0))) or 0
            return {
                "total_points_issued": int(total),
                "verified_referrals": int(verified_referrals),
                "referral_awards": [{
                    "account_id": str(entry.account_id),
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "source_reference": entry.source_reference,
                    "points_delta": entry.points_delta,
                    "created_at": entry.created_at.isoformat(),
                } for entry, email in referral_awards],
                "configs": [{
                    "id": str(row.id), "type": row.config_type, "key": row.config_key,
                    "version": row.version_number, "status": row.status, "title": row.title,
                    "payload": row.payload, "created_by": row.created_by,
                    "created_at": row.created_at.isoformat(),
                    "published_at": row.published_at.isoformat() if row.published_at else None,
                    "effective_at": row.effective_at.isoformat() if row.effective_at else None,
                } for row in configs],
                "ledger": [{
                    "id": str(entry.id), "account_id": str(entry.account_id),
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "event_key": entry.event_key, "source_reference": entry.source_reference,
                    "rule_key": entry.rule_key, "rule_version": entry.rule_version,
                    "points_delta": entry.points_delta, "reversal_of": str(entry.reversal_of) if entry.reversal_of else None,
                    "corrected": entry.id in corrected_point_ids,
                    "created_at": entry.created_at.isoformat(),
                } for entry, email in entries],
                "badge_ledger": [{
                    "id": str(entry.id), "account_id": str(entry.account_id),
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "badge_key": entry.badge_key, "badge_version": entry.badge_version,
                    "action": entry.action, "source_reference": entry.source_reference,
                    "reversal_of": str(entry.reversal_of) if entry.reversal_of else None,
                    "snapshot": entry.event_snapshot, "created_at": entry.created_at.isoformat(),
                } for entry, email in badge_rows],
            }

    @app.post("/api/v1/admin/gamification/ledger/search")
    def dashboard_admin_search_gamification_ledger(data: GamificationLedgerSearchInput, request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:gamification:read")
        if data.from_at and data.to_at and data.from_at > data.to_at:
            raise HTTPException(422, "O início do período precisa ser anterior ao fim")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            query = select(GamificationPointEntry, Account.email_normalized).join(
                Account, Account.id == GamificationPointEntry.account_id,
            )
            if data.event_key:
                query = query.where(GamificationPointEntry.event_key == data.event_key)
            if data.email:
                query = query.where(Account.email_normalized == data.email)
            if data.from_at:
                query = query.where(GamificationPointEntry.created_at >= data.from_at)
            if data.to_at:
                query = query.where(GamificationPointEntry.created_at <= data.to_at)
            total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
            offset = (data.page - 1) * data.page_size
            rows = db.execute(
                query.order_by(GamificationPointEntry.created_at.desc(), GamificationPointEntry.id.desc())
                .offset(offset).limit(data.page_size)
            ).all()
            entry_ids = [entry.id for entry, _email in rows]
            corrected_ids = set(db.scalars(
                select(GamificationPointEntry.reversal_of).where(
                    GamificationPointEntry.reversal_of.in_(entry_ids or [uuid.UUID(int=0)])
                )
            ).all())
            return {
                "items": [{
                    "id": str(entry.id), "account_id": str(entry.account_id),
                    "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                    "event_key": entry.event_key, "source_reference": entry.source_reference,
                    "rule_key": entry.rule_key, "rule_version": entry.rule_version,
                    "points_delta": entry.points_delta,
                    "reversal_of": str(entry.reversal_of) if entry.reversal_of else None,
                    "corrected": entry.id in corrected_ids,
                    "created_at": entry.created_at.isoformat(),
                } for entry, email in rows],
                "page": data.page, "page_size": data.page_size, "total": total,
                "pages": (total + data.page_size - 1) // data.page_size,
            }

    def save_gamification_config(request: Request, data: GamificationConfigInput, expected_type: str):
        if data.config_type != expected_type:
            raise HTTPException(422, "Tipo de configuração não corresponde à rota")
        validate_gamification_payload(data.config_type, data.payload)
        permission = "conecta:gamification:write"
        identity = verify_dashboard_admin_request(request, permission)
        with session_factory() as db:
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            latest = db.scalar(select(func.max(GamificationConfig.version_number)).where(
                GamificationConfig.config_type == data.config_type,
                GamificationConfig.config_key == data.config_key,
            )) or 0
            row = GamificationConfig(
                config_type=data.config_type, config_key=data.config_key, version_number=int(latest) + 1,
                status="draft", title=data.title.strip(), payload=data.payload, created_by=actor,
            )
            db.add(row)
            db.add(AuditEvent(actor_account_id=None, action="gamification.draft_created", target_type="gamification_config",
                              target_id=f"{data.config_type}:{data.config_key}:v{int(latest)+1}",
                              details={"dashboard_actor_id": actor, "request_id": request_id, "payload_digest": hashlib.sha256(json.dumps(data.payload, sort_keys=True).encode()).hexdigest()}))
            db.commit()
            return {"id": str(row.id), "type": row.config_type, "key": row.config_key, "version": row.version_number, "status": row.status}

    @app.post("/api/v1/admin/gamification/rules", status_code=201)
    def dashboard_admin_create_rule(data: GamificationConfigInput, request: Request):
        return save_gamification_config(request, data, "rule")

    @app.post("/api/v1/admin/gamification/badges", status_code=201)
    def dashboard_admin_create_badge(data: GamificationConfigInput, request: Request):
        return save_gamification_config(request, data, "badge")

    @app.post("/api/v1/admin/gamification/publish")
    def dashboard_admin_publish(data: GamificationPublishInput, request: Request):
        permission = "conecta:gamification:publish"
        identity = verify_dashboard_admin_request(request, permission)
        with session_factory() as db:
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            row = db.get(GamificationConfig, uuid.UUID(data.config_id))
            if row is None:
                raise HTTPException(404, "Configuração não encontrada")
            if row.status != "draft":
                raise HTTPException(409, "Somente rascunhos podem ser publicados")
            validate_gamification_payload(row.config_type, row.payload)
            if data.effective_at is None:
                effective_at = datetime.now(timezone.utc)
            else:
                effective_at = data.effective_at
                if effective_at.tzinfo is None:
                    raise HTTPException(422, "A vigência precisa incluir fuso horário")
                effective_at = effective_at.astimezone(timezone.utc)
                if effective_at < datetime.now(timezone.utc):
                    raise HTTPException(422, "A vigência não pode retroagir sobre eventos anteriores")
            published_at = datetime.now(timezone.utc)
            is_completion_badge = row.config_type == "badge" and row.payload.get("criteria", {}).get("type") == "course_completion"
            is_completion_rule = row.config_type == "rule" and row.payload.get("event_key") == "course.completed"
            if is_completion_badge and effective_at > published_at:
                raise HTTPException(422, "Selos de conclusão com histórico devem entrar em vigor ao serem publicados; publique na data desejada.")
            row.status = "published"
            row.published_at = published_at
            row.effective_at = effective_at
            db.flush()
            historical_awards = 0
            historical_status = "not_applicable"
            historical_points = 0
            historical_points_status = "not_applicable"
            if is_completion_badge:
                historical_awards = reconcile_historical_course_completion_badge(
                    db, config=row, effective_at=effective_at,
                )
                historical_status = "reconciled"
            if is_completion_rule and effective_at <= published_at:
                historical_points = reconcile_historical_course_completion_points(db, effective_at=published_at)
                historical_points_status = "reconciled"
            elif is_completion_rule:
                historical_points_status = "deferred_until_effective"
            db.add(AuditEvent(actor_account_id=None, action="gamification.config_published", target_type="gamification_config",
                              target_id=str(row.id), details={"dashboard_actor_id": actor, "request_id": request_id,
                                                               "config_type": row.config_type, "config_key": row.config_key,
                                                               "version": row.version_number, "effective_at": effective_at.isoformat(),
                                                               "historical_course_completion_awards": historical_awards,
                                                               "historical_course_completion_status": historical_status,
                                                               "historical_course_completion_points": historical_points,
                                                               "historical_course_completion_points_status": historical_points_status}))
            db.commit()
            return {"id": str(row.id), "type": row.config_type, "key": row.config_key,
                    "version": row.version_number, "status": row.status, "effective_at": row.effective_at.isoformat(),
                    "historical_course_completion_awards": historical_awards,
                    "historical_course_completion_status": historical_status,
                    "historical_course_completion_points": historical_points,
                    "historical_course_completion_points_status": historical_points_status}

    @app.post("/api/v1/admin/gamification/reconcile")
    async def dashboard_admin_reconcile_historical_gamification(request: Request):
        await request.body()
        permission = "conecta:gamification:publish"
        identity = verify_dashboard_admin_request(request, permission)
        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            now = datetime.now(timezone.utc)
            configs = db.scalars(select(GamificationConfig).where(
                GamificationConfig.config_type == "badge",
                GamificationConfig.status == "published",
                GamificationConfig.effective_at <= now,
            ).order_by(GamificationConfig.config_key, GamificationConfig.version_number.desc()).limit(300)).all()
            reconciled = 0
            awards = 0
            for config in configs:
                if config.payload.get("criteria", {}).get("type") != "course_completion":
                    continue
                awards += reconcile_historical_course_completion_badge(
                    db, config=config, effective_at=config.effective_at or now,
                )
                reconciled += 1
            historical_points = reconcile_historical_course_completion_points(db, effective_at=now)
            db.add(AuditEvent(
                actor_account_id=None, action="gamification.historical_course_completions_reconciled",
                target_type="gamification", target_id="student-course-completions",
                details={"dashboard_actor_id": actor, "request_id": request_id,
                         "configs_reconciled": reconciled, "historical_badges_awarded": awards,
                         "historical_course_completion_points": historical_points},
            ))
            return {"configs_reconciled": reconciled, "historical_course_completion_awards": awards,
                    "historical_course_completion_points": historical_points}

    @app.post("/api/v1/admin/gamification/points/compensate", status_code=201)
    def dashboard_admin_compensate_points(data: GamificationCorrectionInput, request: Request):
        permission = "conecta:gamification:write"
        identity = verify_dashboard_admin_request(request, permission)
        with session_factory() as db, db.begin():
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            try:
                row = compensate_points(
                    db, entry_id=uuid.UUID(data.entry_id),
                    correction_reference=request_id or str(uuid.uuid4()),
                    reason=data.reason,
                )
            except LookupError:
                raise HTTPException(404, "Lançamento original não encontrado") from None
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            db.add(AuditEvent(
                actor_account_id=None, action="gamification.points_compensated",
                target_type="gamification_point_entry", target_id=str(data.entry_id),
                details={"dashboard_actor_id": actor, "request_id": request_id,
                         "correction_id": str(row.id), "points_delta": row.points_delta,
                         "reason": data.reason.strip()},
            ))
            db.flush()
            return {"correction_id": str(row.id), "original_entry_id": data.entry_id,
                    "points_delta": row.points_delta, "reversal_of": str(row.reversal_of)}

    @app.get("/api/v1/public/catalog")
    def public_catalog():
        now = datetime.now(timezone.utc)
        active_entitlement = select(CommercialEntitlement.id).where(
            CommercialEntitlement.professional_id == ProfessionalProfile.id,
            commercial_entitlement_accessible(now),
        ).exists()
        stmt = select(ProfileVersion.content).join(
            ProfessionalProfile,
            and_(ProfessionalProfile.approved_version_id == ProfileVersion.id,
                 ProfessionalProfile.id == ProfileVersion.professional_id),
        ).join(Account, Account.id == ProfessionalProfile.account_id).where(
            ProfessionalProfile.professional_status == "approved",
            ProfessionalProfile.suspended.is_(False),
            Account.status == "active",
            ProfileVersion.status == "approved",
            active_entitlement,
        )
        with session_factory() as db:
            rows = db.scalars(stmt.limit(5001)).all()
            active_rules = db.scalars(select(ProfessionalRequirement).where(ProfessionalRequirement.active.is_(True)).order_by(ProfessionalRequirement.label)).all()
        if len(rows) > 5000:
            raise HTTPException(503, "Catálogo temporariamente indisponível")
        cities = sorted({
            f"{row.get('city', '').strip()} / {row.get('state', '').strip().upper()}"
            for row in rows if isinstance(row, dict) and row.get("city") and row.get("state")
        })
        professions = {item.profession_code: item.label for item in active_rules}
        return {"professions": professions, "profession_requirements": [{"code": item.profession_code, "label": item.label, "classification": item.classification, "council_name": item.requirements.get("council_name", ""), "requires_registration": bool(item.requirements.get("requires_registration")), "registry_name_required": bool(item.requirements.get("registry_name_required", True)), "registry_number_required": bool(item.requirements.get("registry_number_required", True)), "registry_state_required": bool(item.requirements.get("registry_state_required", True)), "required_document_types": item.requirements.get("required_document_types", []), "required_document_any_of": item.requirements.get("required_document_any_of", []), "specialty_document_required": bool(item.requirements.get("specialty_document_required")), "guidance": item.requirements.get("guidance", "")} for item in active_rules],  "audiences": AUDIENCES, "topics": {key: value["label"] for key, value in TOPICS.items()}, "cities": cities, "has_public_professionals": bool(rows)}

    @app.get("/api/v1/public/professionals/{professional_id}")
    def public_professional_profile(professional_id: str):
        try:
            parsed_id = uuid.UUID(professional_id)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(404, "Perfil não encontrado") from None
        now = datetime.now(timezone.utc)
        active_entitlement = select(CommercialEntitlement.id).where(
            CommercialEntitlement.professional_id == ProfessionalProfile.id,
            commercial_entitlement_accessible(now),
        ).exists()
        stmt = select(ProfessionalProfile, ProfileVersion, StudentAffiliation).join(
            ProfileVersion,
            and_(ProfessionalProfile.approved_version_id == ProfileVersion.id,
                 ProfessionalProfile.id == ProfileVersion.professional_id),
        ).join(Account, Account.id == ProfessionalProfile.account_id).outerjoin(
            StudentAffiliation,
            and_(StudentAffiliation.account_id == Account.id, StudentAffiliation.status == "active"),
        ).where(
            ProfessionalProfile.id == parsed_id,
            ProfessionalProfile.professional_status == "approved",
            ProfessionalProfile.suspended.is_(False),
            Account.status == "active",
            ProfileVersion.status == "approved",
            active_entitlement,
        )
        with session_factory() as db:
            row = db.execute(stmt).first()
            if row is None:
                raise HTTPException(404, "Perfil não encontrado")
            professional, version, affiliation = row
            content = version.content if isinstance(version.content, dict) else {}
            requirement = version.requirements_snapshot if isinstance(version.requirements_snapshot, dict) else {}
            requirement_details = requirement.get("requirements", {}) if isinstance(requirement.get("requirements"), dict) else {}
            registration_verified = bool(requirement_details.get("requires_registration"))
            profession_label = str(requirement.get("label") or PROFESSIONS.get(professional.profession_code, professional.profession_code))[:120]
            topics = [TOPICS[key]["label"] for key in content.get("topics", []) if isinstance(key, str) and key in TOPICS] if isinstance(content.get("topics", []), list) else []
            audiences = [AUDIENCES[key] for key in content.get("audiences", []) if isinstance(key, str) and key in AUDIENCES] if isinstance(content.get("audiences", []), list) else []
            has_student_product = db.scalar(select(StudentProductBenefit.id).where(
                StudentProductBenefit.account_id == professional.account_id,
                StudentProductBenefit.provider == "vivaion_student",
                StudentProductBenefit.status == "active",
            ).limit(1)) is not None
            points = db.scalar(select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0)).where(
                GamificationPointEntry.account_id == professional.account_id
            )) or 0
            badge_alias = GamificationBadgeEvent
            revoked_alias = GamificationBadgeEvent.__table__.alias("revoked_public_profile_badge")
            active_badge = ~select(revoked_alias.c.id).where(
                revoked_alias.c.action == "revoked",
                revoked_alias.c.reversal_of == badge_alias.id,
            ).exists()
            grants = db.scalars(select(badge_alias).where(
                badge_alias.account_id == professional.account_id,
                badge_alias.action == "awarded",
                active_badge,
            ).order_by(badge_alias.created_at.desc()).limit(100)).all()
            badges = []
            for grant in grants:
                snapshot = grant.event_snapshot if isinstance(grant.event_snapshot, dict) else {}
                if snapshot.get("search_visible", True) is False:
                    continue
                badges.append({
                    "title": str(snapshot.get("badge_title", grant.badge_key))[:160],
                    "description": str(snapshot.get("badge_description", ""))[:500],
                    "category": str(snapshot.get("badge_category", "custom"))[:40],
                    "icon": str(snapshot.get("badge_icon", "award"))[:24],
                    "kind": str((snapshot.get("criteria") or {}).get("type", ""))[:40] if isinstance(snapshot.get("criteria", {}), dict) else "",
                })
            contact_whatsapp = content.get("public_contact_whatsapp", "") if content.get("public_contact_consent") is True else ""
            if not isinstance(contact_whatsapp, str) or not re.fullmatch(r"\+[1-9][0-9]{7,14}", contact_whatsapp):
                contact_whatsapp = ""
            reused_photo = select(ProfileVersionDocumentReference.document_id).where(
                ProfileVersionDocumentReference.profile_version_id == version.id,
                ProfileVersionDocumentReference.document_id == ProfessionalDocument.id,
            ).exists()
            photo_document = db.scalar(select(ProfessionalDocument).where(
                or_(ProfessionalDocument.profile_version_id == version.id, reused_photo),
                ProfessionalDocument.document_type == "profile_photo",
                ProfessionalDocument.scan_status == "clean",
                ProfessionalDocument.media_type.in_(["image/jpeg", "image/png"]),
            ).order_by(ProfessionalDocument.created_at.desc()).limit(1)) if content.get("public_photo_consent") is True else None
            return {
                "id": str(professional.id),
                "name": str(content.get("display_name", ""))[:100],
                "photo_url": f"/api/v1/public/professionals/{professional.id}/photo" if photo_document else None,
                "profession": professional.profession_code,
                "profession_label": profession_label,
                "headline": str(content.get("headline", ""))[:160],
                "about": str(content.get("about", ""))[:1200],
                "education": str(content.get("education", ""))[:800],
                "experience": str(content.get("experience", ""))[:800],
                "city": str(content.get("city", ""))[:100],
                "state": str(content.get("state", ""))[:2].upper(),
                "topics": topics[:30],
                "audiences": audiences[:20],
                "modes": [v for v in content.get("modes", []) if v in {"online", "presencial", "hibrido"}] if isinstance(content.get("modes", []), list) else [],
                "accepting": bool(content.get("accepting", False)),
                "registration_verified": registration_verified,
                "is_vivaion_student": bool(affiliation and has_student_product),
                "badges": badges[:20],
                "gamification_points": max(0, int(points)),
                "public_contact_whatsapp": contact_whatsapp or None,
            }

    @app.get("/api/v1/public/professionals/{professional_id}/photo")
    def public_professional_photo(professional_id: str):
        try:
            parsed_id = uuid.UUID(professional_id)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(404, "Imagem não encontrada") from None
        now = datetime.now(timezone.utc)
        active_entitlement = select(CommercialEntitlement.id).where(
            CommercialEntitlement.professional_id == ProfessionalProfile.id,
            commercial_entitlement_accessible(now),
        ).exists()
        reused_photo = select(ProfileVersionDocumentReference.document_id).where(
            ProfileVersionDocumentReference.profile_version_id == ProfileVersion.id,
            ProfileVersionDocumentReference.document_id == ProfessionalDocument.id,
        ).exists()
        stmt = select(ProfessionalDocument).join(
            ProfessionalProfile, ProfessionalProfile.id == parsed_id,
        ).join(
            ProfileVersion, ProfileVersion.id == ProfessionalProfile.approved_version_id,
        ).join(Account, Account.id == ProfessionalProfile.account_id).where(
            ProfessionalProfile.professional_status == "approved",
            ProfessionalProfile.suspended.is_(False),
            Account.status == "active",
            ProfileVersion.status == "approved",
            ProfileVersion.content["public_photo_consent"].as_boolean().is_(True),
            or_(ProfessionalDocument.profile_version_id == ProfileVersion.id, reused_photo),
            ProfessionalDocument.document_type == "profile_photo",
            ProfessionalDocument.scan_status == "clean",
            ProfessionalDocument.media_type.in_(["image/jpeg", "image/png"]),
            active_entitlement,
        ).order_by(ProfessionalDocument.created_at.desc()).limit(1)
        with session_factory() as db:
            document = db.scalar(stmt)
            if document is None or not re.fullmatch(r"[a-f0-9]{32}", document.object_key):
                raise HTTPException(404, "Imagem não encontrada")
            root = Path(os.getenv("CONECTA_DOCUMENT_STORAGE", "/var/lib/vivaion-conecta/private-documents"))
            try:
                if root.is_symlink():
                    raise OSError("unsafe storage root")
                resolved_root = root.resolve(strict=True)
                candidate = resolved_root / document.object_key
                if candidate.is_symlink():
                    raise OSError("unsafe image path")
                path = candidate.resolve(strict=True)
            except OSError:
                raise HTTPException(404, "Imagem não encontrada") from None
            if path != candidate or path.parent != resolved_root or not path.is_file():
                raise HTTPException(404, "Imagem não encontrada")
            if path.stat().st_size != document.size_bytes or path.stat().st_size > MAX_DOCUMENT_BYTES:
                raise HTTPException(404, "Imagem não encontrada")
            image = path.read_bytes()
            if hashlib.sha256(image).hexdigest() != document.sha256:
                raise HTTPException(404, "Imagem não encontrada")
            media_type = document.media_type
        return Response(image, media_type=media_type, headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        })

    @app.post("/api/v1/public/search")
    def public_search(data: PublicSearchInput):
        profession_filter = data.profession
        with session_factory() as db:
            active_rules = db.scalars(select(ProfessionalRequirement).where(ProfessionalRequirement.active.is_(True))).all()
            if data.profession and not any(item.profession_code == data.profession for item in active_rules):
                raise HTTPException(422, "Área profissional indisponível")
        if not profession_filter and data.query.strip():
            normalized_query = normalize(data.query)
            for item in active_rules:
                configured_terms = item.requirements.get("search_terms", [])
                fallback_terms = PROFESSIONS.get(item.profession_code, "")
                aliases = [item.profession_code.replace("_", " "), item.label, fallback_terms, *configured_terms]
                if any(term and phrase(normalized_query, normalize(str(term))) for term in aliases):
                    profession_filter = item.profession_code
                    break
        now = datetime.now(timezone.utc)
        active_entitlement = select(CommercialEntitlement.id).where(
            CommercialEntitlement.professional_id == ProfessionalProfile.id,
            commercial_entitlement_accessible(now),
        ).exists()
        student_has_product = select(StudentProductBenefit.id).where(
            StudentProductBenefit.account_id == ProfessionalProfile.account_id,
            StudentProductBenefit.provider == "vivaion_student",
            StudentProductBenefit.status == "active",
        ).exists()
        stmt = select(ProfessionalProfile, ProfileVersion, StudentAffiliation, student_has_product).join(
            ProfileVersion,
            and_(ProfessionalProfile.approved_version_id == ProfileVersion.id,
                 ProfessionalProfile.id == ProfileVersion.professional_id),
        ).join(Account, Account.id == ProfessionalProfile.account_id).outerjoin(
            StudentAffiliation,
            and_(StudentAffiliation.account_id == Account.id, StudentAffiliation.status == "active"),
        ).where(
            ProfessionalProfile.professional_status == "approved",
            ProfessionalProfile.suspended.is_(False),
            Account.status == "active",
            ProfileVersion.status == "approved",
            active_entitlement,
        ).order_by(ProfessionalProfile.id).limit(5001)
        with session_factory() as db:
            rows = db.execute(stmt).all()
        if len(rows) > 5000:
            raise HTTPException(503, "Busca temporariamente indisponível")

        profiles = []
        for professional, version, affiliation, has_student_entitlement in rows:
            content = version.content if isinstance(version.content, dict) else {}
            profiles.append({
                "id": str(professional.id),
                "name": str(content.get("display_name", ""))[:100],
                "profession": professional.profession_code,
                "headline": str(content.get("headline", ""))[:160],
                "bio": str(content.get("about", ""))[:1200],
                "city": str(content.get("city", ""))[:100],
                "state": str(content.get("state", ""))[:2].upper(),
                "modes": [v for v in content.get("modes", []) if v in {"online", "presencial", "hibrido"}] if isinstance(content.get("modes", []), list) else [],
                "audiences": [v for v in content.get("audiences", []) if v in AUDIENCES] if isinstance(content.get("audiences", []), list) else [],
                "topics": [v for v in content.get("topics", []) if v in TOPICS] if isinstance(content.get("topics", []), list) else [],
                "accepting": bool(content.get("accepting", False)),
                "is_vivaion_student": bool(affiliation and has_student_entitlement),
                "_account_id": str(professional.account_id),
            })
        account_ids = {uuid.UUID(profile["_account_id"]) for profile in profiles}
        if account_ids:
            with session_factory() as db:
                totals = db.execute(
                    select(GamificationPointEntry.account_id, func.coalesce(func.sum(GamificationPointEntry.points_delta), 0))
                    .where(GamificationPointEntry.account_id.in_(account_ids))
                    .group_by(GamificationPointEntry.account_id)
                ).all()
                points_by_account = {str(account_id): max(0, int(points)) for account_id, points in totals}
                for profile in profiles:
                    profile["gamification_points"] = points_by_account.get(profile["_account_id"], 0)
                badge_alias = GamificationBadgeEvent
                revoked_alias = GamificationBadgeEvent.__table__.alias("revoked_badge")
                active_badge_exists = ~select(revoked_alias.c.id).where(
                    revoked_alias.c.action == "revoked",
                    revoked_alias.c.reversal_of == badge_alias.id,
                ).exists()
                grants = db.scalars(
                    select(badge_alias).where(
                        badge_alias.account_id.in_(account_ids),
                        badge_alias.action == "awarded",
                        active_badge_exists,
                    ).order_by(badge_alias.created_at.desc()).limit(25000)
                ).all()
                profile_by_account = {profile["_account_id"]: profile for profile in profiles}
                for grant in grants:
                    profile = profile_by_account.get(str(grant.account_id))
                    if profile is None:
                        continue
                    snapshot = grant.event_snapshot if isinstance(grant.event_snapshot, dict) else {}
                    criteria = snapshot.get("criteria", {})
                    if snapshot.get("search_visible", True) is False:
                        continue
                    badge = {
                        "key": grant.badge_key, "version": grant.badge_version,
                        "title": snapshot.get("badge_title", grant.badge_key),
                        "description": snapshot.get("badge_description", ""),
                        "category": snapshot.get("badge_category", "custom"),
                        "icon": snapshot.get("badge_icon", "award"),
                        "priority": int(snapshot.get("priority", 0) or 0),
                        "search_topics": snapshot.get("search_topics", []),
                        "kind": criteria.get("type"),
                    }
                    profile.setdefault("_course_badges", []).append(badge)
                    profile.setdefault("badges", []).append(badge["title"])
                for profile in profiles:
                    profile.setdefault("gamification_points", 0)
                    profile.setdefault("badges", [])
        return search_catalog(
            profiles, query=data.query, profession=profession_filter,
            city=data.city, page=data.page, page_size=data.page_size,
        )

    @app.post("/api/v1/integrations/appmax/validate", status_code=200)
    async def validate_appmax_installation(request: Request):
        # Appmax's installation health check is unsigned. Restrict it to the numeric
        # app ID configured by Vivaion; never persist credentials from this request.
        try:
            payload = json.loads(await request.body())
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(422, "Payload de validação Appmax inválido") from None
        app_id = payload.get("app_id") if isinstance(payload, dict) else None
        configured_app_id = os.getenv("APPMAX_SANDBOX_NUMERIC_APP_ID", "").strip()
        if not configured_app_id.isdigit():
            raise HTTPException(503, "ID numérico do app Appmax HML ainda não configurado")
        if isinstance(app_id, bool) or not isinstance(app_id, int) or app_id <= 0:
            raise HTTPException(422, "O app_id numérico é obrigatório")
        if str(app_id) != configured_app_id:
            raise HTTPException(403, "Appmax app_id não autorizado")
        from app.services.appmax_api import rotate_sandbox_external_id
        try:
            external_id = rotate_sandbox_external_id()
        except (OSError, ValueError):
            raise HTTPException(503, "Não foi possível persistir o external_id da instalação Appmax") from None
        return JSONResponse(
            {"external_id": external_id, "alias": "Vivaion Conecta HML"},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/integrations/appmax/webhook", status_code=202)
    async def receive_appmax_webhook(request: Request):
        # Appmax webhooks are unsigned. Never grant or revoke access from their body alone:
        # callbacks are checked against the authenticated sandbox API first.
        from app.services.appmax_api import (AppmaxConfigurationError, AppmaxVerificationError,
            verify_appmax_event, verify_appmax_order_event)
        try:
            event = json.loads(await request.body())
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(422, "Evento inválido") from None
        if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
            raise HTTPException(422, "Evento inválido")
        event_name = event.get("event")
        event_type = event.get("event_type")
        data = event["data"]
        supported_events = {
            "subscription_created", "subscription_cancelation", "subscription_paused",
            "subscription_resumed", "subscription_charge_success", "subscription_charge_failed",
        }
        supported_order_events = {
            "order_refund", "order_partial_refund", "order_chargeback_in_treatment",
            "order_chargeback_gain", "order_paid", "order_approved",
        }
        if event_type == "order" and event_name in supported_order_events:
            try:
                order_id = str(int(data.get("order_id", 0)))
                if int(order_id) <= 0 or len(order_id) > 32:
                    raise ValueError
            except (ValueError, TypeError, OverflowError):
                raise HTTPException(422, "Identificador do pedido inválido") from None
            raw_body = await request.body()
            digest = hashlib.sha256(raw_body).hexdigest()
            event_id = hashlib.sha256(f"{event_name}:{order_id}:{digest}".encode("utf-8")).hexdigest()
            try:
                verification = await verify_appmax_order_event(event, order_id)
            except AppmaxConfigurationError:
                raise HTTPException(503, "Integração Appmax HML não configurada") from None
            except AppmaxVerificationError:
                raise HTTPException(503, "Não foi possível confirmar o pedido na Appmax") from None
            with session_factory() as db, db.begin():
                if db.bind is not None and db.bind.dialect.name == "postgresql":
                    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"appmax:{event_id}"))))
                stored = db.scalar(select(ProviderEvent).where(
                    ProviderEvent.provider == "appmax", ProviderEvent.provider_event_id == event_id,
                ).with_for_update())
                if stored is not None:
                    return {"accepted": True, "outcome": "duplicate"}
                db.add(ProviderEvent(
                    id=uuid.uuid4(), provider="appmax", provider_event_id=event_id,
                    payload_sha256=digest, processing_status="received",
                    normalized_data={
                        "event": event_name, "event_type": "order", "order_id": order_id,
                        "verified_order_status": verification.get("order_status"),
                        "verified_amount_cents": verification.get("order_amount_cents"),
                        "upstream_verified": True, "reason": "order_event_requires_reconciliation",
                    },
                ))
                return {"accepted": True, "outcome": "verified_order_queued_for_reconciliation"}
        if event_type != "subscription" or event_name not in supported_events:
            return {"accepted": True, "outcome": "unsupported_event_ignored"}
        try:
            subscription_id = str(int(data.get("subscription_id", 0)))
            if int(subscription_id) <= 0 or len(subscription_id) > 32:
                raise ValueError
            order_raw = data.get("order_id")
            order_id = str(int(order_raw)) if order_raw is not None else ""
            if order_id and (int(order_id) <= 0 or len(order_id) > 32):
                raise ValueError
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(422, "Identificador de assinatura inválido") from None
        raw_body = await request.body()
        digest = hashlib.sha256(raw_body).hexdigest()
        # Charge identity is stable even when Appmax changes envelope metadata
        # between deliveries. State-change callbacks can legitimately repeat.
        idempotency_material = f"{event_name}:{subscription_id}:{order_id}"
        if event_name not in {"subscription_charge_success", "subscription_charge_failed"}:
            idempotency_material += ":" + digest
        event_id = hashlib.sha256(idempotency_material.encode("utf-8")).hexdigest()
        try:
            verification = await verify_appmax_event(event, subscription_id, order_id)
        except AppmaxConfigurationError:
            raise HTTPException(503, "Integração Appmax HML não configurada") from None
        except AppmaxVerificationError:
            # Fail closed while returning a retryable status; do not record a
            # state that has not been confirmed by Appmax's authenticated API.
            raise HTTPException(503, "Não foi possível confirmar o evento Appmax") from None

        with session_factory() as db, db.begin():
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"appmax:{event_id}"))))
                # Serialize event linking with checkout finalization. If checkout wins,
                # the event sees the subscription; if the webhook wins, checkout links
                # its verified creation event after persisting the subscription.
                db.execute(select(func.pg_advisory_xact_lock(
                    func.hashtext(f"appmax:subscription:{subscription_id}"),
                )))
            stored = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "appmax",
                ProviderEvent.provider_event_id == event_id,
            ).with_for_update())
            if stored is not None:
                return {"accepted": True, "outcome": "duplicate"}

            subscription = db.scalar(select(CommercialSubscription).where(
                CommercialSubscription.provider == "appmax",
                CommercialSubscription.provider_subscription_id == subscription_id,
            ).with_for_update())
            normalized = {
                "event": event_name,
                "event_type": "subscription",
                "subscription_id": subscription_id,
                "order_id": order_id or None,
                "verified_status": verification.get("subscription_status"),
                "order_status": verification.get("order_status"),
                "upstream_verified": True,
                "entitlement_applied": False,
                "reason": "subscription_not_linked_to_account" if subscription is None else "billing_event_processed",
            }
            provider_event = ProviderEvent(
                id=uuid.uuid4(), provider="appmax", provider_event_id=event_id,
                payload_sha256=digest, normalized_data=normalized,
                processing_status="received" if subscription is None else "processed",
                processed_at=None if subscription is None else datetime.now(timezone.utc),
            )
            db.add(provider_event)
            if subscription is None:
                return {"accepted": True, "outcome": "recorded_unlinked_review_required"}

            now = datetime.now(timezone.utc)
            if event_name in {"subscription_charge_success", "subscription_charge_failed", "subscription_resumed"}:
                benefit_start, benefit_until, _rule_version = calculate_student_benefit_period(db, subscription.account_id)
                active_benefit_until = (
                    benefit_until if benefit_start and benefit_start <= now and benefit_until and benefit_until > now
                    else None
                )
                try:
                    credit_until = reconcile_paid_credits(db, subscription, active_benefit_until, now=now)
                except PaidBalanceReviewRequired:
                    # Preserve a verified but ambiguous gateway event for human
                    # reconciliation. Never re-bill, auto-extend or erase grants.
                    provider_event.processing_status = "received"
                    provider_event.processed_at = None
                    normalized["reason"] = "paid_credit_sources_require_review"
                    normalized["entitlement_applied"] = False
                    provider_event.normalized_data = normalized
                    return {"accepted": True, "outcome": "paid_balance_requires_financial_review"}
                if ((active_benefit_until is not None and active_benefit_until > now)
                        or (credit_until is not None and credit_until > now)):
                    # An unexpected remote resume or charge is a financial fact
                    # requiring reconciliation, never permission to erase held time.
                    provider_event.processing_status = "received"
                    provider_event.processed_at = None
                    normalized["reason"] = (
                        "unexpected_provider_resume_during_protection" if event_name == "subscription_resumed"
                        else "unexpected_charge_during_protected_balance"
                    )
                    normalized["entitlement_applied"] = False
                    provider_event.normalized_data = normalized
                    if event_name == "subscription_resumed":
                        # Remote resumption may be collecting again; preserve
                        # local entitlement and queue a safe re-pause when the
                        # verified upstream state is active.
                        subscription.provider_status = str(verification.get("subscription_status") or "")[:32]
                        from app.services.subscription_sync import queue_benefit_subscription_sync
                        queue_benefit_subscription_sync(db, subscription.account_id, benefit_until, starts_at=benefit_start, now=now)
                    return {"accepted": True, "outcome": "protected_balance_requires_reconciliation"}
            upstream_status = verification.get("subscription_status")
            if event_name in {"subscription_charge_success", "subscription_charge_failed"}:
                if not order_id:
                    raise HTTPException(503, "Cobrança confirmada sem pedido válido")
                previous_payment = db.scalar(select(CommercialPayment).where(
                    CommercialPayment.provider == "appmax",
                    CommercialPayment.provider_order_id == order_id,
                ).with_for_update())
                if previous_payment is not None and previous_payment.subscription_id != subscription.id:
                    raise HTTPException(409, "Pedido já associado a outra assinatura")
                if previous_payment is not None and (
                    previous_payment.paid_at is not None
                    or previous_payment.status not in {"pending", "failed"}
                    or previous_payment.refunded_amount_cents > 0
                ):
                    same_paid_fact = (
                        event_name == "subscription_charge_success"
                        and previous_payment.status == "paid"
                        and previous_payment.refunded_amount_cents == 0
                        and verification.get("order_amount_cents") == previous_payment.amount_cents
                    )
                    provider_event.processing_status = "ignored" if same_paid_fact else "received"
                    provider_event.processed_at = now if same_paid_fact else None
                    provider_event.normalized_data = {
                        **normalized,
                        "reason": "paid_order_already_recorded" if same_paid_fact else "settled_payment_requires_reconciliation",
                    }
                    return {"accepted": True, "outcome": "payment_preserved" if same_paid_fact else "recorded_payment_review_required"}
            if event_name == "subscription_charge_success" and str(upstream_status).lower() not in {"active"}:
                # A paid callback is not authorization to resume a paused or
                # canceled subscription. Resolve this fact through reconciliation.
                provider_event.processing_status = "received"
                provider_event.processed_at = None
                provider_event.normalized_data = {**normalized, "reason": "paid_subscription_state_requires_reconciliation"}
                return {"accepted": True, "outcome": "recorded_subscription_review_required"}
            subscription.provider_status = str(upstream_status)[:32] if upstream_status else None
            subscription.last_verified_at = now
            if event_name in {"subscription_created", "subscription_resumed"}:
                subscription.status = "active"
                subscription.paused_at = None
                subscription.paused_until = None
            elif event_name == "subscription_paused":
                subscription.status = "paused"
                subscription.paused_at = now
            elif event_name == "subscription_cancelation":
                subscription.status = "canceled"
                subscription.canceled_at = now
                subscription.benefit_pause_active = False
                subscription.benefit_pause_until = None
                db.query(CommercialSubscriptionOperation).filter(
                    CommercialSubscriptionOperation.subscription_id == subscription.id,
                    CommercialSubscriptionOperation.status.in_(("queued", "retry")),
                ).update({
                    CommercialSubscriptionOperation.status: "superseded",
                    CommercialSubscriptionOperation.updated_at: now,
                }, synchronize_session=False)
            elif event_name == "subscription_charge_failed":
                subscription.status = "past_due"
                # Keep one auditable payment attempt per provider order, even when
                # the charge failed. Its amount is the policy amount expected by
                # Conecta because Appmax does not verify a paid value for failures.
                payment = db.scalar(select(CommercialPayment).where(
                    CommercialPayment.provider == "appmax",
                    CommercialPayment.provider_order_id == order_id,
                ).with_for_update())
                if payment is None:
                    payment = CommercialPayment(
                        id=uuid.uuid4(), subscription_id=subscription.id,
                        provider="appmax", provider_order_id=order_id,
                        amount_cents=subscription.monthly_price_cents,
                        refunded_amount_cents=0, currency="BRL", status="failed",
                    )
                    db.add(payment)
                else:
                    if payment.subscription_id != subscription.id:
                        raise HTTPException(409, "Pedido já associado a outra assinatura")
                    payment.amount_cents = subscription.monthly_price_cents
                    payment.refunded_amount_cents = 0
                    payment.status = "failed"
                    payment.paid_at = None
                    payment.settled_at = None
                    payment.period_starts_at = None
                    payment.period_ends_at = None
                if subscription.professional_id is not None:
                    overdue_entitlement = db.scalar(select(CommercialEntitlement).where(
                        CommercialEntitlement.professional_id == subscription.professional_id,
                        CommercialEntitlement.source == "subscription",
                        CommercialEntitlement.source_reference == subscription_id,
                    ).with_for_update())
                    if overdue_entitlement is not None:
                        overdue_entitlement.status = "payment_pending"
            elif event_name == "subscription_charge_success":
                amount_cents = verification.get("order_amount_cents")
                if type(amount_cents) is not int or amount_cents != subscription.monthly_price_cents or not order_id:
                    raise HTTPException(503, "Cobrança confirmada com valor divergente da política vinculada")
                next_charge_raw = verification.get("next_charge_at")
                try:
                    next_charge = datetime.fromisoformat(str(next_charge_raw)) if next_charge_raw else None
                except ValueError:
                    next_charge = None
                if next_charge is not None and (next_charge.tzinfo is None or next_charge.utcoffset() is None):
                    raise HTTPException(503, "Data da próxima cobrança sem fuso horário verificável")
                if next_charge is None or next_charge <= now:
                    raise HTTPException(503, "Cobrança confirmada sem período futuro verificável")
                if str(upstream_status).lower() in {"cancelled", "canceled"}:
                    subscription.status = "canceled"
                    subscription.canceled_at = subscription.canceled_at or now
                else:
                    subscription.status = "active"
                    subscription.canceled_at = None
                subscription.paused_at = None
                subscription.paused_until = None
                subscription.current_period_starts_at = now
                subscription.current_period_ends_at = next_charge
                subscription.next_billing_at = next_charge
                payment = db.scalar(select(CommercialPayment).where(
                    CommercialPayment.provider == "appmax",
                    CommercialPayment.provider_order_id == order_id,
                ).with_for_update())
                if payment is None:
                    payment = CommercialPayment(
                        id=uuid.uuid4(), subscription_id=subscription.id,
                        provider="appmax", provider_order_id=order_id,
                        amount_cents=amount_cents, refunded_amount_cents=0,
                        currency="BRL", status="paid", paid_at=now, settled_at=now,
                        period_starts_at=now, period_ends_at=next_charge,
                    )
                    db.add(payment)
                else:
                    if payment.subscription_id != subscription.id:
                        raise HTTPException(409, "Pedido já associado a outra assinatura")
                    payment.amount_cents = amount_cents
                    payment.refunded_amount_cents = 0
                    payment.status = "paid"
                    payment.paid_at = now
                    payment.settled_at = now
                    payment.period_starts_at = now
                    payment.period_ends_at = next_charge
                if subscription.professional_id is not None:
                    entitlement = db.scalar(select(CommercialEntitlement).where(
                        CommercialEntitlement.professional_id == subscription.professional_id,
                        CommercialEntitlement.source == "subscription",
                        CommercialEntitlement.source_reference == subscription_id,
                    ).with_for_update())
                    if entitlement is None:
                        entitlement = CommercialEntitlement(
                            id=uuid.uuid4(), professional_id=subscription.professional_id,
                            status="subscription_active", source="subscription",
                            source_reference=subscription_id, starts_at=now,
                            expires_at=next_charge, rule_version=subscription.policy_version,
                        )
                        db.add(entitlement)
                    else:
                        entitlement.status = "subscription_active"
                        entitlement.starts_at = now
                        entitlement.expires_at = next_charge
                        entitlement.rule_version = subscription.policy_version
                    normalized["entitlement_applied"] = True
                    normalized["reason"] = "verified_paid_charge_applied"
            elif event_name not in {"subscription_charge_failed"}:
                normalized["reason"] = "verified_subscription_state_only"
            provider_event.normalized_data = normalized
            subscription.updated_at = now
        return {"accepted": True, "outcome": "billing_ledger_updated"}

    @app.post("/api/v1/integrations/vivaion/events", status_code=202)
    async def receive_vivaion_event(request: Request):
        raw_body = await request.body()
        try:
            preview = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            preview = None
        canonical_fields_by_type = {
            "student.conecta.opted_in": {
                "event_id", "event_type", "issuer", "subject", "consent_version", "consented_at",
            },
            "student.conecta.revoked": {
                "event_id", "event_type", "issuer", "subject", "revoked_at",
            },
        }
        canonical_product_field_shapes = {
            event_type: (
                {
                    "event_id", "event_type", "issuer", "subject", "source_reference",
                    "product_type", "purchased_at", "changed_at",
                },
                {
                    "event_id", "event_type", "issuer", "subject", "source_reference",
                    "product_type", "access_released_at", "changed_at",
                },
            )
            for event_type in ("student.conecta.product_granted", "student.conecta.product_revoked")
        }
        preview_event_type = preview.get("event_type") if isinstance(preview, dict) else None
        canonical_is_production = env == "production"
        canonical_issuer_config = os.getenv(
            "VIVAION_CANONICAL_PRODUCTION_ISSUER" if canonical_is_production
            else "VIVAION_CANONICAL_HML_ISSUER", "",
        ).strip()
        legacy_issuer_config = os.getenv("VIVAION_STUDENT_ISSUER", "https://student.vivaion.com.br").strip()
        canonical_shape = (
            isinstance(preview, dict)
            and isinstance(preview_event_type, str)
            and (
                (preview_event_type in canonical_fields_by_type
                 and set(preview) == canonical_fields_by_type[preview_event_type])
                or (preview_event_type in canonical_product_field_shapes
                    and set(preview) in canonical_product_field_shapes[preview_event_type])
            )
        )
        if canonical_shape and preview_event_type in {
            "student.conecta.product_granted", "student.conecta.product_revoked",
        }:
            # Legacy product events always carry UUID subjects. The exact
            # canonical envelope permits opaque OIDC subjects and is selected
            # by either its pinned issuer or its non-UUID subject.
            try:
                uuid.UUID(str(preview.get("subject", "")))
                opaque_product_subject = False
            except (ValueError, TypeError, AttributeError):
                opaque_product_subject = True
            canonical_shape = (
                preview.get("issuer") == canonical_issuer_config or opaque_product_subject
            )
        if canonical_shape and preview_event_type == "student.conecta.revoked":
            # The legacy and canonical revocation envelopes share field names;
            # issuer distinguishes their contracts and therefore their HMAC keys.
            canonical_shape = preview.get("issuer") == canonical_issuer_config
        canonical_enabled = (
            ((
                env == "production"
                and os.getenv("VIVAION_CANONICAL_PRODUCTION_EVENTS_ENABLED", "").strip().casefold() == "true"
            )
            or (
                env in {"staging", "test"}
                and os.getenv("VIVAION_CANONICAL_HML_EVENTS_ENABLED", "").strip().casefold() == "true"
            ))
            and bool(canonical_issuer_config)
            and canonical_issuer_config != legacy_issuer_config
        )
        if canonical_shape:
            # Canonical HML and production contracts have independent gates and
            # keys. Never authenticate either with the legacy Student secret.
            canonical_secret_name = (
                "VIVAION_CANONICAL_PRODUCTION_WEBHOOK_SECRET" if canonical_is_production
                else "VIVAION_CANONICAL_HML_WEBHOOK_SECRET"
            )
            secret = os.getenv(canonical_secret_name, "") if canonical_enabled else ""
        else:
            secret = os.getenv("VIVAION_WEBHOOK_SECRET", "")
        if len(secret) < 32:
            raise HTTPException(503, "Integração temporariamente indisponível")
        timestamp_text = request.headers.get("x-vivaion-timestamp", "")
        signature_header = request.headers.get("x-vivaion-signature", "")
        try:
            timestamp = int(timestamp_text)
        except ValueError:
            raise HTTPException(401, "Assinatura inválida") from None
        if abs(int(time.time()) - timestamp) > 300:
            raise HTTPException(401, "Assinatura expirada")
        expected = hmac.new(secret.encode(), timestamp_text.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
        if not signature_header.startswith("v1=") or len(signature_header) != 67:
            raise HTTPException(401, "Assinatura inválida")
        supplied = signature_header[3:]
        if not hmac.compare_digest(expected, supplied):
            raise HTTPException(401, "Assinatura inválida")
        try:
            event = json.loads(raw_body)
            event_id = str(uuid.UUID(str(event["event_id"])))
            event_type = event["event_type"]
            issuer = event["issuer"]
            subject = str(event["subject"]) if canonical_shape else str(uuid.UUID(str(event["subject"])))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            raise HTTPException(422, "Evento inválido") from None
        if not isinstance(event_type, str):
            raise HTTPException(422, "Tipo de evento inválido")
        expected_issuer = (
            canonical_issuer_config if canonical_shape else legacy_issuer_config
        )
        if canonical_shape and (not canonical_enabled or not expected_issuer):
            raise HTTPException(503, "Integração temporariamente indisponível")
        if canonical_shape and (not isinstance(event.get("issuer"), str) or not isinstance(event.get("subject"), str)):
            raise HTTPException(422, "Evento canônico inválido")
        if issuer != expected_issuer:
            raise HTTPException(401, "Emissor inválido")
        if (canonical_enabled and not canonical_shape
                and event_type == "student.conecta.opted_in"):
            # Once the canonical receiver is enabled, legacy opt-in events must
            # not provision accounts outside the exact OIDC identity guard.
            # Legacy revocations remain accepted below so existing consent can
            # still be withdrawn during the migration window.
            raise HTTPException(409, "Adesão legada desativada; evento canônico necessário")
        course_topics: list[str] = []
        student_course_id: uuid.UUID | None = None
        if event_type == "student.conecta.opted_in":
            if canonical_shape:
                required = {"event_id", "event_type", "issuer", "subject", "consent_version", "consented_at"}
                try:
                    source_changed_at = datetime.fromisoformat(str(event.get("consented_at", "")).replace("Z", "+00:00"))
                except ValueError:
                    raise HTTPException(422, "Evento de adesão inválido") from None
                if (set(event) != required or not isinstance(subject, str) or not subject or len(subject) > 500
                        or not isinstance(event.get("consent_version"), str) or not event["consent_version"]
                        or len(event["consent_version"]) > 64 or source_changed_at.tzinfo is None):
                    raise HTTPException(422, "Evento de adesão inválido")
                source_changed_at = source_changed_at.astimezone(timezone.utc)
                email = None
            else:
                required = {"event_id", "event_type", "issuer", "subject", "email", "email_verified", "consent_version", "consented_at"}
                allowed = required | {"cpf_fingerprint"}
                email = str(event.get("email", "")).strip().casefold()
                incoming_cpf_fingerprint = event.get("cpf_fingerprint")
                try:
                    source_changed_at = datetime.fromisoformat(str(event.get("consented_at", "")).replace("Z", "+00:00"))
                except ValueError:
                    raise HTTPException(422, "Evento de adesão inválido") from None
                if (set(event) not in (required, allowed) or not isinstance(event.get("email_verified"), bool)
                        or (incoming_cpf_fingerprint is not None and (not isinstance(incoming_cpf_fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", incoming_cpf_fingerprint)))
                        or not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", email)
                        or not isinstance(event.get("consent_version"), str)
                        or not event["consent_version"] or len(event["consent_version"]) > 64
                        or source_changed_at.tzinfo is None):
                    raise HTTPException(422, "Evento de adesão inválido")
                source_changed_at = source_changed_at.astimezone(timezone.utc)
        elif event_type in {"student.conecta.product_granted", "student.conecta.product_revoked"}:
            base_fields = {"event_id", "event_type", "issuer", "subject", "source_reference", "product_type", "changed_at"}
            product_fields = set(event) - {"search_topics"}
            canonical_product_fields = canonical_product_field_shapes[event_type]
            allowed_product_fields = (
                base_fields | {"access_released_at"}, base_fields | {"purchased_at"},
                base_fields | {"access_released_at", "benefit_fraction"},
                base_fields | {"purchased_at", "benefit_fraction"},
            )
            if (canonical_shape and set(event) not in canonical_product_fields) or (
                not canonical_shape and product_fields not in allowed_product_fields
            ):
                raise HTTPException(422, "Evento de produto inválido")
            course_topics = event.get("search_topics", [])
            if (not isinstance(course_topics, list) or len(course_topics) > 30
                    or any(not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 80 or privacy_violation(topic) for topic in course_topics)):
                raise HTTPException(422, "Temas do curso inválidos")
            course_topics = list(dict.fromkeys(topic.strip() for topic in course_topics))
            source_reference = str(event.get("source_reference", ""))
            product_type = event.get("product_type")
            released_text = event.get("access_released_at", event.get("purchased_at", ""))
            try:
                access_released_at = datetime.fromisoformat(str(released_text).replace("Z", "+00:00"))
                source_changed_at = datetime.fromisoformat(str(event.get("changed_at", "")).replace("Z", "+00:00"))
                benefit_fraction = Decimal(str(event.get("benefit_fraction", "1")))
            except (ValueError, InvalidOperation):
                raise HTTPException(422, "Evento de produto inválido") from None
            if (not re.fullmatch(r"[a-f0-9]{64}", source_reference)
                    or not isinstance(product_type, str)
                    or not valid_product_type(product_type)
                    or (canonical_shape and (not subject or len(subject) > 500))
                    or access_released_at.tzinfo is None or source_changed_at.tzinfo is None
                    or not benefit_fraction.is_finite() or benefit_fraction <= 0 or benefit_fraction > 1):
                raise HTTPException(422, "Evento de produto inválido")
            access_released_at = access_released_at.astimezone(timezone.utc)
            source_changed_at = source_changed_at.astimezone(timezone.utc)
            email = None
        elif event_type == "student.conecta.course_completed":
            required = {"event_id", "event_type", "issuer", "subject", "source_reference", "product_type", "completed_at", "changed_at"}
            completion_fields = set(event) - {"search_topics"}
            if completion_fields not in (required, required | {"course_id"}):
                raise HTTPException(422, "Evento de conclusão inválido")
            if event.get("course_id") is not None:
                try:
                    student_course_id = uuid.UUID(str(event["course_id"]))
                except (ValueError, TypeError):
                    raise HTTPException(422, "Identificador do curso Student inválido") from None
            course_topics = event.get("search_topics", [])
            if (not isinstance(course_topics, list) or len(course_topics) > 30
                    or any(not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 80 or privacy_violation(topic) for topic in course_topics)):
                raise HTTPException(422, "Temas do curso inválidos")
            course_topics = list(dict.fromkeys(topic.strip() for topic in course_topics))
            source_reference = str(event.get("source_reference", ""))
            product_type = event.get("product_type")
            try:
                completed_at = datetime.fromisoformat(str(event.get("completed_at", "")).replace("Z", "+00:00"))
                source_changed_at = datetime.fromisoformat(str(event.get("changed_at", "")).replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(422, "Evento de conclusão inválido") from None
            if (not re.fullmatch(r"[a-f0-9]{64}", source_reference)
                    or not isinstance(product_type, str)
                    or not valid_product_type(product_type)
                    or completed_at.tzinfo is None or source_changed_at.tzinfo is None):
                raise HTTPException(422, "Evento de conclusão inválido")
            completed_at = completed_at.astimezone(timezone.utc)
            source_changed_at = source_changed_at.astimezone(timezone.utc)
            email = None
        elif event_type == "student.conecta.revoked":
            required = canonical_fields_by_type[event_type] if canonical_shape else {
                "event_id", "event_type", "issuer", "subject", "revoked_at",
            }
            if (set(event) != required
                    or (canonical_shape and (not subject or len(subject) > 500))):
                raise HTTPException(422, "Evento de revogação inválido")
            try:
                source_changed_at = datetime.fromisoformat(str(event["revoked_at"]).replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(422, "Evento de revogação inválido") from None
            if source_changed_at.tzinfo is None:
                raise HTTPException(422, "Evento de revogação inválido")
            source_changed_at = source_changed_at.astimezone(timezone.utc)
            email = None
        else:
            raise HTTPException(422, "Tipo de evento inválido")

        def event_result(stored: ProviderEvent, outcome: str) -> dict[str, bool | str]:
            if canonical_shape:
                stored.normalized_data = {**stored.normalized_data, "original_outcome": outcome}
            return {"accepted": True, "outcome": outcome}

        digest = hashlib.sha256(raw_body).hexdigest()
        setup_event_id = None
        email_secret = None
        outcome = "accepted"
        with session_factory() as db, db.begin():
            # Serialize a Student identity even before its first affiliation exists.
            # A revocation delivered first must remain effective against stale opt-ins.
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext("conecta-student:" + issuer + ":" + subject))))
            stored = db.scalar(select(ProviderEvent).where(
                ProviderEvent.provider == "vivaion_student",
                ProviderEvent.provider_event_id == event_id,
            ).with_for_update())
            duplicate = stored is not None
            if stored is not None and not hmac.compare_digest(stored.payload_sha256, digest):
                raise HTTPException(409, "Identificador de evento reutilizado")
            if duplicate and stored.processing_status in {"processed", "ignored"}:
                # A Student retry must not rotate an activation token or repeat
                # enrollment-side effects after the event was durably handled.
                if canonical_shape:
                    original_outcome = stored.normalized_data.get("original_outcome")
                    if isinstance(original_outcome, str) and original_outcome:
                        return {"accepted": True, "outcome": "duplicate", "original_outcome": original_outcome}
                return {"accepted": True, "outcome": "duplicate"}
            if stored is None:
                stored = ProviderEvent(
                    id=uuid.uuid4(), provider="vivaion_student", provider_event_id=event_id,
                    payload_sha256=digest,
                    normalized_data={
                        "event_type": event_type, "issuer": issuer, "subject": subject,
                        "source_changed_at": source_changed_at.isoformat(),
                        "cpf_fingerprint_present": bool(event.get("cpf_fingerprint")),
                        **({"consent_version": event["consent_version"]} if event_type == "student.conecta.opted_in" else {}),
                    },
                    processing_status="received",
                )
                db.add(stored)
                db.flush()

            identity_query = select(ExternalIdentity).where(
                ExternalIdentity.issuer == issuer,
                ExternalIdentity.subject == subject,
            )
            if canonical_shape:
                identity_query = identity_query.where(ExternalIdentity.provider == "vivaion_oidc")
            identity = db.scalar(identity_query.with_for_update())
            if event_type == "student.conecta.opted_in" and (identity is None or canonical_shape):
                revocation_filter = (
                    ProviderEvent.provider == "vivaion_student",
                    ProviderEvent.processing_status == "processed",
                    ProviderEvent.normalized_data["issuer"].as_string() == issuer,
                    ProviderEvent.normalized_data["subject"].as_string() == subject,
                    ProviderEvent.normalized_data["event_type"].as_string() == "student.conecta.revoked",
                )
                latest_revocation = db.scalar(select(func.max(
                    ProviderEvent.normalized_data["source_changed_at"].as_string()
                )).where(*revocation_filter))
                unknown_revocation = db.scalar(select(ProviderEvent.id).where(
                    *revocation_filter,
                    ProviderEvent.normalized_data["source_changed_at"].as_string().is_(None),
                ).limit(1))
                revoked_at = datetime.fromisoformat(latest_revocation) if latest_revocation else None
                if unknown_revocation is not None or (revoked_at is not None and source_changed_at <= revoked_at):
                    stored.processing_status = "ignored"
                    stored.normalized_data = {
                        **stored.normalized_data,
                        "reason": "prior_revocation_requires_review" if unknown_revocation is not None else "opt_in_superseded_by_revocation",
                    }
                    stored.processed_at = datetime.now(timezone.utc)
                    return event_result(stored, "ignored_revoked_student_opt_in")
            if event_type == "student.conecta.revoked":
                if identity is not None:
                    affiliation = db.get(StudentAffiliation, identity.account_id)
                    previous_change = affiliation.source_changed_at if affiliation is not None else None
                    if previous_change is not None and previous_change.tzinfo is None:
                        previous_change = previous_change.replace(tzinfo=timezone.utc)
                    if affiliation is not None and (previous_change is None or source_changed_at >= previous_change):
                        # Consent withdrawal is authoritative even if it arrives
                        # after a product update carrying a later source timestamp.
                        reversed_products = revoke_student_products_on_consent_withdrawal(
                            db, account_id=identity.account_id, event_id=event_id,
                            revoked_at=source_changed_at,
                        )
                        affiliation.status = "revoked"
                        affiliation.last_event_id = event_id
                        affiliation.source_changed_at = source_changed_at
                        for product_type, source_reference, reversal_id in reversed_products:
                            revoke_access_badges(
                                db, account_id=identity.account_id,
                                product_reference=product_type,
                                source_reference=source_reference,
                                event_reference=reversal_id,
                            )
                        refresh_student_benefit_entitlement(db, identity.account_id)
                        db.query(CommercialEntitlement).filter(
                            CommercialEntitlement.professional_id.in_(
                                select(ProfessionalProfile.id).where(
                                    ProfessionalProfile.account_id == identity.account_id
                                )
                            ),
                            CommercialEntitlement.source == "student_link",
                            CommercialEntitlement.status == "exemption_active",
                        ).update({CommercialEntitlement.status: "revoked"}, synchronize_session=False)
                stored.processing_status = "processed"
                stored.processed_at = datetime.now(timezone.utc)
            elif event_type in {"student.conecta.product_granted", "student.conecta.product_revoked"}:
                account = db.get(Account, identity.account_id) if identity is not None else None
                affiliation = db.get(StudentAffiliation, identity.account_id) if identity is not None else None
                if account is None or affiliation is None or affiliation.status != "active":
                    stored.processing_status = "ignored"
                    stored.normalized_data = {**stored.normalized_data, "reason": "no_active_student_link"}
                    outcome = "ignored_no_active_student_link"
                else:
                    try:
                        outcome = apply_student_product_event(
                            db, account_id=account.id, event_id=event_id,
                            source_reference=source_reference, product_type=product_type,
                            access_released_at=access_released_at, changed_at=source_changed_at,
                            active=event_type == "student.conecta.product_granted",
                            benefit_fraction=benefit_fraction,
                        )
                    except ValueError:
                        raise HTTPException(422, "Evento de produto inválido") from None
                    stored.processing_status = "ignored" if outcome.startswith("ignored") else "processed"
                    if not outcome.startswith("ignored"):
                        if event_type == "student.conecta.product_granted":
                            try:
                                award_points_for_event(
                                    db, account_id=account.id, event_key="course.access_released",
                                    source_reference=source_reference,
                                    context={"product_reference": product_type}, at=access_released_at,
                                )
                            except LookupError:
                                # No course-points rule is configured yet; access and benefit remain valid.
                                pass
                            evaluate_badges_for_event(
                                db, account_id=account.id, event_key="course.access_released",
                                source_reference=f"{source_reference}:{event_id}", product_reference=product_type,
                                purchase_reference=source_reference, course_topics=course_topics, at=access_released_at,
                            )
                        elif event_type == "student.conecta.product_revoked":
                            revoke_access_badges(
                                db, account_id=account.id, product_reference=product_type,
                                source_reference=source_reference, event_reference=event_id,
                            )
                stored.processed_at = datetime.now(timezone.utc)
            elif event_type == "student.conecta.course_completed":
                course_topics = resolve_course_search_topics(
                    db, student_course_id=student_course_id, source_topics=course_topics,
                )
                account = db.get(Account, identity.account_id) if identity is not None else None
                affiliation = db.get(StudentAffiliation, identity.account_id) if identity is not None else None
                if account is None or affiliation is None or affiliation.status != "active":
                    stored.processing_status = "ignored"
                    stored.normalized_data = {**stored.normalized_data, "reason": "no_active_student_link"}
                    outcome = "ignored_no_active_student_link"
                else:
                    completion = db.scalar(select(StudentCourseCompletion).where(
                        StudentCourseCompletion.provider == "vivaion_student",
                        StudentCourseCompletion.source_reference == source_reference,
                    ).with_for_update())
                    if completion is not None and completion.account_id != account.id:
                        raise HTTPException(409, "Referência de conclusão já vinculada")
                    previous_change = completion.source_changed_at if completion is not None else None
                    if previous_change is not None and previous_change.tzinfo is None:
                        previous_change = previous_change.replace(tzinfo=timezone.utc)
                    if previous_change is not None and source_changed_at < previous_change:
                        stored.processing_status = "ignored"
                        stored.normalized_data = {**stored.normalized_data, "reason": "stale_completion_event"}
                        stored.processed_at = datetime.now(timezone.utc)
                        return event_result(stored, "ignored_stale_completion_event")
                    if completion is None:
                        db.add(StudentCourseCompletion(
                            id=uuid.uuid4(), account_id=account.id, provider="vivaion_student",
                            source_reference=source_reference, student_course_id=student_course_id,
                            search_topics=course_topics, product_type=product_type,
                            completed_at=completed_at, source_changed_at=source_changed_at,
                            last_event_id=event_id,
                        ))
                    elif previous_change is None or source_changed_at >= previous_change:
                        completion.student_course_id = student_course_id or completion.student_course_id
                        completion.search_topics = course_topics
                        completion.product_type = product_type
                        completion.completed_at = completed_at
                        completion.source_changed_at = source_changed_at
                        completion.last_event_id = event_id
                    linked_at = affiliation.source_changed_at
                    if linked_at.tzinfo is None:
                        linked_at = linked_at.replace(tzinfo=timezone.utc)
                    historical_completion = completed_at < linked_at
                    award_at = datetime.now(timezone.utc) if historical_completion else completed_at
                    completion_context = {
                        "product_reference": product_type,
                        "historical_reconciliation": historical_completion,
                        "historical_completion_at": completed_at.isoformat(),
                    }
                    try:
                        award_points_for_event(
                            db, account_id=account.id, event_key="course.completed",
                            source_reference=source_reference,
                            context=completion_context, at=award_at,
                        )
                    except LookupError:
                        # Course points remain opt-in through an explicitly published admin rule.
                        pass
                    evaluate_badges_for_event(
                        db, account_id=account.id, event_key="course.completed",
                        source_reference=source_reference, product_reference=product_type,
                        course_topics=course_topics, at=award_at,
                    )
                    stored.processing_status = "processed"
                    outcome = "course_completion_recorded"
                stored.processed_at = datetime.now(timezone.utc)
            else:
                if canonical_shape:
                    account = db.get(Account, identity.account_id) if identity is not None else None
                    if account is None or account.status != "active":
                        stored.processing_status = "ignored"
                        stored.normalized_data = {**stored.normalized_data, "reason": "manual_link_required"}
                        stored.processed_at = datetime.now(timezone.utc)
                        return event_result(stored, "manual_link_required")
                    affiliation = db.get(StudentAffiliation, account.id)
                    if affiliation is not None and (affiliation.issuer != issuer or affiliation.subject != subject):
                        stored.processing_status = "ignored"
                        stored.normalized_data = {**stored.normalized_data, "reason": "manual_link_required"}
                        stored.processed_at = datetime.now(timezone.utc)
                        return event_result(stored, "manual_link_required")
                    if affiliation is None:
                        db.add(StudentAffiliation(
                            account_id=account.id, issuer=issuer, subject=subject,
                            status="active", last_event_id=event_id,
                            source_changed_at=source_changed_at,
                        ))
                    else:
                        previous_change = affiliation.source_changed_at
                        if previous_change.tzinfo is None:
                            previous_change = previous_change.replace(tzinfo=timezone.utc)
                        if source_changed_at > previous_change:
                            affiliation.status = "active"
                            affiliation.last_event_id = event_id
                            affiliation.source_changed_at = source_changed_at
                    stored.processing_status = "processed"
                    stored.processed_at = datetime.now(timezone.utc)
                    return event_result(stored, "canonical_identity_linked")
                else:
                    account = db.get(Account, identity.account_id) if identity is not None else None
                if account is not None and incoming_cpf_fingerprint and account.cpf_fingerprint and not hmac.compare_digest(account.cpf_fingerprint, incoming_cpf_fingerprint):
                    stored.processing_status = "ignored"
                    stored.normalized_data = {**stored.normalized_data, "reason": "identity_fingerprint_mismatch"}
                    stored.processed_at = datetime.now(timezone.utc)
                    outcome = "manual_link_required"
                    account = None
                if account is None and identity is None and incoming_cpf_fingerprint:
                    account = db.scalar(select(Account).where(Account.cpf_fingerprint == incoming_cpf_fingerprint).with_for_update())
                if account is None and identity is None:
                    email_account = db.scalar(select(Account).where(Account.email_normalized == email).with_for_update())
                    if email_account is not None:
                        # An email match does not prove ownership of an existing
                        # Conecta account. Its owner must establish the fingerprint
                        # through the authenticated linking flow first.
                        if incoming_cpf_fingerprint and hmac.compare_digest(email_account.cpf_fingerprint or "", incoming_cpf_fingerprint):
                            account = email_account
                        else:
                            stored.processing_status = "ignored"
                            stored.normalized_data = {**stored.normalized_data, "reason": "existing_account_requires_explicit_link"}
                            stored.processed_at = datetime.now(timezone.utc)
                            outcome = "manual_link_required"
                    else:
                        account = Account(
                            id=uuid.uuid4(), email_normalized=email, status="pending_verification",
                            cpf_fingerprint=incoming_cpf_fingerprint,
                        )
                        db.add(account)
                        db.flush()
                if account is not None and incoming_cpf_fingerprint:
                    other_fingerprint_account = db.scalar(select(Account.id).where(
                        Account.cpf_fingerprint == incoming_cpf_fingerprint,
                        Account.id != account.id,
                    ).with_for_update())
                    if (account.cpf_fingerprint and not hmac.compare_digest(account.cpf_fingerprint, incoming_cpf_fingerprint)) or other_fingerprint_account is not None:
                        stored.processing_status = "ignored"
                        stored.normalized_data = {**stored.normalized_data, "reason": "identity_fingerprint_mismatch"}
                        stored.processed_at = datetime.now(timezone.utc)
                        outcome = "manual_link_required"
                        account = None
                    else:
                        account.cpf_fingerprint = incoming_cpf_fingerprint
                if account is not None:
                    current_affiliation = db.get(StudentAffiliation, account.id)
                    if current_affiliation is not None and (current_affiliation.issuer != issuer or current_affiliation.subject != subject):
                        stored.processing_status = "ignored"
                        stored.normalized_data = {**stored.normalized_data, "reason": "account_already_linked"}
                        stored.processed_at = datetime.now(timezone.utc)
                        outcome = "manual_link_required"
                        account = None
                if account is not None and account.status in {"blocked", "closed"}:
                    stored.processing_status = "ignored"
                    stored.normalized_data = {**stored.normalized_data, "reason": "matched_account_unavailable"}
                    stored.processed_at = datetime.now(timezone.utc)
                    outcome = "manual_link_required"
                    account = None
                if account is not None and identity is None:
                    db.add(ExternalIdentity(
                        id=uuid.uuid4(), account_id=account.id, issuer=issuer,
                        subject=subject, provider="vivaion_student",
                    ))
                if account is not None:
                    affiliation = db.get(StudentAffiliation, account.id)
                    if affiliation is None:
                        affiliation = StudentAffiliation(
                            account_id=account.id, issuer=issuer, subject=subject,
                            status="active", last_event_id=event_id,
                            source_changed_at=source_changed_at,
                        )
                        db.add(affiliation)
                    else:
                        previous_change = affiliation.source_changed_at
                        if previous_change.tzinfo is None:
                            previous_change = previous_change.replace(tzinfo=timezone.utc)
                        # Revocation wins a timestamp tie; only a later consent
                        # may reactivate an existing affiliation.
                        if source_changed_at > previous_change:
                            repaired: list[tuple[str, str, str]] = []
                            if affiliation.status == "revoked":
                                # A previous receiver version may have revoked the
                                # affiliation but retained active purchase rows.
                                # A new consent alone must never restore them.
                                repaired = revoke_student_products_on_consent_withdrawal(
                                    db, account_id=account.id,
                                    event_id=f"consent-repair:{event_id}", revoked_at=previous_change,
                                )
                                for product_type, source_reference, reversal_id in repaired:
                                    revoke_access_badges(
                                        db, account_id=account.id,
                                        product_reference=product_type,
                                        source_reference=source_reference,
                                        event_reference=reversal_id,
                                    )
                            affiliation.status = "active"
                            affiliation.last_event_id = event_id
                            affiliation.source_changed_at = source_changed_at
                            if repaired:
                                refresh_student_benefit_entitlement(db, account.id)
                    stored.processing_status = "processed"
                    stored.processed_at = datetime.now(timezone.utc)
                    credential = db.get(AccountCredential, account.id)
                    if account.status == "pending_verification" and credential is None and affiliation.status == "active":
                        try:
                            email_secret = password_setup_secret()
                        except RuntimeError:
                            raise HTTPException(503, "Envio de convite indisponível") from None
                        raw_setup_token = derive_password_setup_token(event_id, email_secret)
                        setup_hash = hashlib.sha256(raw_setup_token.encode()).hexdigest()
                        queued_at = datetime.now(timezone.utc)
                        db.merge(PasswordSetupToken(
                            account_id=account.id, token_hash=setup_hash,
                            expires_at=queued_at + timedelta(hours=24), consumed_at=None,
                        ))
                        existing_email = db.scalar(select(EmailOutbox.id).where(
                            EmailOutbox.provider == "vivaion_student",
                            EmailOutbox.provider_event_id == event_id,
                            EmailOutbox.template == "password_setup",
                        ))
                        if existing_email is None:
                            db.add(EmailOutbox(
                                id=uuid.uuid4(), provider="vivaion_student",
                                provider_event_id=event_id, account_id=account.id,
                                template="password_setup", status="pending", attempt_count=0,
                                next_attempt_at=queued_at,
                            ))
                        setup_event_id = event_id
            if duplicate and stored.processing_status == "ignored":
                outcome = "manual_link_required"
            result = event_result(stored, outcome)

        if setup_event_id is not None and email_secret is not None:
            # The event and invitation are already committed together. SMTP failure is
            # persisted for bounded retry and does not make Student replay side effects.
            process_email_outbox(
                session_factory, app.state.mailer, secret=email_secret,
                limit=1, event_id=setup_event_id,
            )
        return result

    @app.post("/api/v1/auth/request-reset")
    def request_password_reset(data: PasswordResetRequestInput, background_tasks: BackgroundTasks):
        now = datetime.now(timezone.utc)
        raw_token = None
        recipient = None
        with session_factory() as db, db.begin():
            account = db.scalar(select(Account).where(Account.email_normalized == data.email).with_for_update())
            if account is not None and account.status == "active" and db.get(AccountCredential, account.id) is not None:
                # A new request invalidates earlier links and bounds outstanding rows per account.
                prior_tokens = db.scalars(select(PasswordResetToken).where(
                    PasswordResetToken.account_id == account.id,
                    PasswordResetToken.consumed_at.is_(None),
                ).with_for_update()).all()
                for prior in prior_tokens:
                    prior.consumed_at = now
                raw_token = secrets.token_urlsafe(32)
                recipient = account.email_normalized
                db.add(PasswordResetToken(
                    id=uuid.uuid4(), account_id=account.id,
                    token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
                    expires_at=now + timedelta(minutes=30), created_at=now,
                ))
        if raw_token is not None and recipient is not None:
            # Send after the response so request timing does not reveal account existence.
            background_tasks.add_task(app.state.mailer.send_password_reset, recipient, raw_token)
        return {"message": "Se houver uma conta ativa para esse e-mail, enviaremos um link para redefinir a senha."}

    @app.post("/api/v1/auth/reset-password")
    def reset_password(data: PasswordResetInput):
        token_hash = hashlib.sha256(data.token.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc)
        with session_factory() as db, db.begin():
            token = db.scalar(select(PasswordResetToken).where(
                PasswordResetToken.token_hash == token_hash,
            ).with_for_update())
            expires_at = token.expires_at if token is not None else None
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if token is None or token.consumed_at is not None or expires_at <= now:
                raise HTTPException(400, "Link inválido ou expirado")
            account = db.scalar(select(Account).where(Account.id == token.account_id).with_for_update())
            credential = db.get(AccountCredential, account.id) if account is not None else None
            if account is None or account.status != "active" or credential is None:
                raise HTTPException(400, "Link inválido ou expirado")
            credential.password_hash = hash_password(data.password)
            credential.changed_at = now
            token.consumed_at = now
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=account.id,
                action="account.password_reset", target_type="account",
                target_id=str(account.id), details={"method": "email_token"},
            ))
            sessions = db.scalars(select(AccountSession).where(
                AccountSession.account_id == account.id,
                AccountSession.revoked_at.is_(None),
            ).with_for_update()).all()
            for session_row in sessions:
                session_row.revoked_at = now
        return {"ok": True, "message": "Senha redefinida. Entre novamente com sua nova senha."}

    @app.post("/api/v1/auth/set-password")
    def set_password(data: SetPasswordInput):
        token_hash = hashlib.sha256(data.token.encode()).hexdigest()
        now = datetime.now(timezone.utc)
        with session_factory() as db, db.begin():
            token = db.scalar(select(PasswordSetupToken).where(
                PasswordSetupToken.token_hash == token_hash,
            ).with_for_update())
            expires_at = token.expires_at if token is not None else None
            if expires_at is not None and expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if token is None or token.consumed_at is not None or expires_at <= now:
                raise HTTPException(400, "Link inválido ou expirado")
            account = db.scalar(select(Account).where(Account.id == token.account_id).with_for_update())
            if account is None or account.status != "pending_verification" or db.get(AccountCredential, account.id) is not None:
                raise HTTPException(400, "Link inválido ou expirado")
            affiliation = db.get(StudentAffiliation, account.id)
            if affiliation is None or affiliation.status != "active":
                raise HTTPException(400, "Vínculo Vivaion inativo")
            db.add(AccountCredential(account_id=account.id, password_hash=hash_password(data.password)))
            account.status = "active"
            token.consumed_at = now
        return {"ok": True, "message": "Senha definida. Agora entre na sua conta Conecta."}

    @app.get("/api/v1/account/subscription/checkout-config")
    def get_subscription_checkout_config(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        from app.services.appmax_api import is_checkout_configured, sandbox_external_id
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            profile = db.get(AccountBillingProfile, account.id)
            policy = db.scalar(select(CommercialSubscriptionPolicy).where(
                CommercialSubscriptionPolicy.active.is_(True),
            ).order_by(CommercialSubscriptionPolicy.version.desc()).limit(1))
            professional = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.account_id == account.id,
            ))
            now = datetime.now(timezone.utc)
            active_benefit = False
            if professional is not None:
                active_benefit = db.scalar(select(CommercialEntitlement.id).where(
                    CommercialEntitlement.professional_id == professional.id,
                    CommercialEntitlement.source == "student_link",
                    CommercialEntitlement.status == "exemption_active",
                    CommercialEntitlement.starts_at <= now,
                    or_(CommercialEntitlement.expires_at.is_(None), CommercialEntitlement.expires_at > now),
                ).limit(1)) is not None
            active_subscription = db.scalar(select(CommercialSubscription.id).where(
                CommercialSubscription.account_id == account.id,
                CommercialSubscription.status.in_(["active", "paused", "past_due"]),
            ).limit(1)) is not None
            selected_provider = os.getenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax").strip().lower()
            if selected_provider == "eduzz":
                eduzz_ready, eduzz_reason, _checkout_url = eduzz_checkout_configuration()
                enabled = bool(eduzz_ready and policy and professional and not active_benefit and not active_subscription)
                return {
                    "enabled": enabled,
                    "provider": "eduzz",
                    "selected_provider": os.getenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax").strip().lower(),
                    "price_cents": policy.monthly_price_cents if policy else None,
                    "currency": "BRL",
                    "billing_interval": "month",
                    "grace_days": policy.grace_days if policy else 60,
                    "professional_profile_ready": professional is not None,
                    "student_benefit_active": active_benefit,
                    "subscription_already_exists": active_subscription,
                    "reason": (
                        "commercial_policy_missing" if policy is None else
                        "professional_profile_required" if professional is None else
                        "student_benefit_active" if active_benefit else
                        "subscription_already_exists" if active_subscription else
                        eduzz_reason
                    ),
                }
            enabled = bool(is_checkout_configured() and policy and profile and account.cpf_fingerprint
                           and professional and not active_benefit and not active_subscription)
            return {
                "enabled": enabled,
                "provider": "appmax_sandbox",
                "external_id": sandbox_external_id() if is_checkout_configured() else None,
                "script_url": "https://scripts.sandboxappmax.com.br/appmax.min.js" if is_checkout_configured() else None,
                "price_cents": policy.monthly_price_cents if policy else None,
                "currency": "BRL",
                "billing_interval": "month",
                "grace_days": policy.grace_days if policy else 60,
                "billing_identity_ready": bool(profile and account.cpf_fingerprint),
                "professional_profile_ready": professional is not None,
                "student_benefit_active": active_benefit,
                "subscription_already_exists": active_subscription,
                "reason": (
                    "checkout_not_configured" if not is_checkout_configured() else
                    "commercial_policy_missing" if policy is None else
                    "billing_identity_required" if not profile or not account.cpf_fingerprint else
                    "professional_profile_required" if professional is None else
                    "student_benefit_active" if active_benefit else
                    "subscription_already_exists" if active_subscription else None
                ),
            }

    @app.post("/api/v1/account/subscription/eduzz-checkout", status_code=201)
    def start_eduzz_subscription_checkout(data: EduzzCheckoutStartInput, request: Request):
        if os.getenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax").strip().lower() != "eduzz":
            raise HTTPException(404, "Checkout Eduzz não selecionado")
        ready, reason, configured_url = eduzz_checkout_configuration()
        if not ready or configured_url is None:
            raise HTTPException(503, reason or "Checkout Eduzz ainda não homologado")
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        now = datetime.now(timezone.utc)
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if account.status != "active":
                raise HTTPException(403, "Confirme seu e-mail antes de contratar")
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            db.scalar(select(Account.id).where(Account.id == account.id).with_for_update())
            professional = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.account_id == account.id,
            ).with_for_update())
            if professional is None:
                raise HTTPException(409, "Salve primeiro seu rascunho profissional")
            policy = db.scalar(select(CommercialSubscriptionPolicy).where(
                CommercialSubscriptionPolicy.active.is_(True),
            ).order_by(CommercialSubscriptionPolicy.version.desc()).limit(1).with_for_update())
            if policy is None:
                raise HTTPException(503, "Política comercial ainda não configurada")
            active_benefit = db.scalar(select(CommercialEntitlement.id).where(
                CommercialEntitlement.professional_id == professional.id,
                CommercialEntitlement.source == "student_link",
                CommercialEntitlement.status == "exemption_active",
                CommercialEntitlement.starts_at <= now,
                or_(CommercialEntitlement.expires_at.is_(None), CommercialEntitlement.expires_at > now),
            ).limit(1))
            if active_benefit is not None:
                raise HTTPException(409, "Seu benefício Vivaion cobre o período atual; não é necessário iniciar uma cobrança")
            active_subscription = db.scalar(select(CommercialSubscription.id).where(
                CommercialSubscription.account_id == account.id,
                CommercialSubscription.status.in_(["active", "paused", "past_due"]),
            ).limit(1))
            if active_subscription is not None:
                raise HTTPException(409, "Esta conta já possui uma assinatura Conecta")
            existing = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.account_id == account.id,
                CommercialCheckoutAttempt.idempotency_key == data.idempotency_key,
            ).with_for_update())
            if existing is not None:
                if existing.provider == "eduzz" and existing.status == "payment_pending":
                    return {
                        "attempt_id": str(existing.id), "status": existing.status,
                        "amount_cents": existing.amount_cents,
                        "checkout_url": eduzz_checkout_url_for_attempt(configured_url, existing.id),
                    }
                raise HTTPException(409, "Esta tentativa de checkout já foi usada; atualize a situação antes de tentar novamente")
            pending = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.account_id == account.id,
                CommercialCheckoutAttempt.status.in_(["initiating", "payment_pending", "processing", "authorized", "review"]),
            ).order_by(CommercialCheckoutAttempt.updated_at.desc()).limit(1).with_for_update())
            if pending is not None:
                if pending.provider == "eduzz" and pending.status == "payment_pending":
                    return {
                        "attempt_id": str(pending.id), "status": pending.status,
                        "amount_cents": pending.amount_cents,
                        "checkout_url": eduzz_checkout_url_for_attempt(configured_url, pending.id),
                    }
                raise HTTPException(409, "Já existe um checkout em andamento nesta conta")
            attempt = CommercialCheckoutAttempt(
                id=uuid.uuid4(), account_id=account.id, professional_id=professional.id,
                provider="eduzz", idempotency_key=data.idempotency_key,
                status="payment_pending", amount_cents=policy.monthly_price_cents,
                policy_version=policy.version,
            )
            db.add(attempt)
            db.flush()
            return {
                "attempt_id": str(attempt.id), "status": attempt.status,
                "amount_cents": attempt.amount_cents,
                "checkout_url": eduzz_checkout_url_for_attempt(configured_url, attempt.id),
            }

    @app.post("/api/v1/account/subscription/eduzz-checkout/{attempt_id}/continue")
    def continue_eduzz_subscription_checkout(attempt_id: str, request: Request):
        if os.getenv("CONECTA_SUBSCRIPTION_PROVIDER", "appmax").strip().lower() != "eduzz":
            raise HTTPException(404, "Checkout Eduzz não selecionado")
        ready, reason, configured_url = eduzz_checkout_configuration()
        if not ready or configured_url is None:
            raise HTTPException(503, reason or "Checkout Eduzz ainda não homologado")
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        try:
            parsed_attempt_id = uuid.UUID(attempt_id)
        except ValueError:
            raise HTTPException(404, "Checkout não encontrado") from None
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            attempt = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.id == parsed_attempt_id,
                CommercialCheckoutAttempt.account_id == account.id,
                CommercialCheckoutAttempt.provider == "eduzz",
            ))
            if attempt is None:
                raise HTTPException(404, "Checkout não encontrado")
            if attempt.status != "payment_pending":
                raise HTTPException(409, "Este checkout não está aguardando pagamento")
            return {
                "attempt_id": str(attempt.id), "status": attempt.status,
                "checkout_url": eduzz_checkout_url_for_attempt(configured_url, attempt.id),
            }

    @app.post("/api/v1/account/subscription/checkout", status_code=201)
    async def start_subscription_checkout(data: SubscriptionCheckoutStartInput, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        from app.services.appmax_api import AppmaxCheckoutError, AppmaxConfigurationError, create_customer_and_order, is_checkout_configured
        if not is_checkout_configured():
            raise HTTPException(503, "Checkout Appmax HML ainda não está configurado")
        try:
            fingerprint = cpf_fingerprint(data.cpf)
        except RuntimeError:
            raise HTTPException(503, "Checkout temporariamente indisponível") from None
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if account.status != "active":
                raise HTTPException(403, "Confirme seu e-mail antes de contratar")
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            if not account.cpf_fingerprint or not hmac.compare_digest(account.cpf_fingerprint, fingerprint):
                raise HTTPException(409, "O CPF não corresponde ao vínculo protegido desta conta")
            # Serialize checkout creation per account so two tabs cannot create two provider orders.
            db.scalar(select(Account.id).where(Account.id == account.id).with_for_update())
            billing = db.get(AccountBillingProfile, account.id)
            if billing is None:
                raise HTTPException(409, "Cadastre seus dados privados de cobrança antes de contratar")
            professional = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.account_id == account.id,
            ).with_for_update())
            if professional is None:
                raise HTTPException(409, "Salve primeiro seu rascunho profissional")
            policy = db.scalar(select(CommercialSubscriptionPolicy).where(
                CommercialSubscriptionPolicy.active.is_(True),
            ).order_by(CommercialSubscriptionPolicy.version.desc()).limit(1).with_for_update())
            if policy is None:
                raise HTTPException(503, "Política comercial ainda não configurada")
            now = datetime.now(timezone.utc)
            benefit = db.scalar(select(CommercialEntitlement.id).where(
                CommercialEntitlement.professional_id == professional.id,
                CommercialEntitlement.source == "student_link",
                CommercialEntitlement.status == "exemption_active",
                CommercialEntitlement.starts_at <= now,
                or_(CommercialEntitlement.expires_at.is_(None), CommercialEntitlement.expires_at > now),
            ).limit(1))
            if benefit is not None:
                raise HTTPException(409, "Seu benefício Vivaion cobre o período atual; não é necessário iniciar uma cobrança")
            active_subscription = db.scalar(select(CommercialSubscription.id).where(
                CommercialSubscription.account_id == account.id,
                CommercialSubscription.status.in_(["active", "paused", "past_due"]),
            ).limit(1))
            if active_subscription is not None:
                raise HTTPException(409, "Esta conta já possui uma assinatura Conecta")
            existing = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.account_id == account.id,
                CommercialCheckoutAttempt.idempotency_key == data.idempotency_key,
            ).with_for_update())
            if existing is not None:
                if existing.status in {"payment_pending", "authorized"} and existing.provider_order_id:
                    return {"attempt_id": str(existing.id), "order_id": existing.provider_order_id,
                            "status": existing.status, "amount_cents": existing.amount_cents}
                raise HTTPException(409, "Este checkout já foi iniciado; atualize o estado antes de tentar novamente")
            active_attempt = db.scalar(select(CommercialCheckoutAttempt.id).where(
                CommercialCheckoutAttempt.account_id == account.id,
                CommercialCheckoutAttempt.status.in_(["initiating", "payment_pending", "processing", "authorized", "review"]),
            ).limit(1))
            if active_attempt is not None:
                raise HTTPException(409, "Já existe um checkout em andamento nesta conta")
            attempt = CommercialCheckoutAttempt(
                id=uuid.uuid4(), account_id=account.id, professional_id=professional.id,
                provider="appmax", idempotency_key=data.idempotency_key,
                status="initiating", amount_cents=policy.monthly_price_cents,
                policy_version=policy.version,
            )
            db.add(attempt)
            attempt_id = attempt.id
            email = account.email_normalized
            full_name = billing.full_name
            phone = billing.phone_e164
            amount_cents = policy.monthly_price_cents
        try:
            provider_order = await create_customer_and_order(
                email=email, full_name=full_name, phone=phone, document_number=data.cpf,
                ip=data.ip, amount_cents=amount_cents,
            )
        except (AppmaxCheckoutError, AppmaxConfigurationError):
            with session_factory() as db, db.begin():
                failed_attempt = db.scalar(select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.id == attempt_id,
                ).with_for_update())
                if failed_attempt is not None and failed_attempt.status == "initiating":
                    failed_attempt.status = "review"
            raise HTTPException(503, "Não foi possível preparar a cobrança; a solicitação ficou registrada para reconciliação segura") from None
        with session_factory() as db, db.begin():
            saved_attempt = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.id == attempt_id,
            ).with_for_update())
            if saved_attempt is None or saved_attempt.status != "initiating":
                raise HTTPException(409, "O checkout precisa de conciliação administrativa")
            saved_attempt.provider_customer_id = provider_order["customer_id"]
            saved_attempt.provider_order_id = provider_order["order_id"]
            saved_attempt.status = "payment_pending"
        return {"attempt_id": str(attempt_id), "order_id": provider_order["order_id"],
                "status": "payment_pending", "amount_cents": amount_cents}

    @app.get("/api/v1/account/subscription/checkout/{attempt_id}")
    def get_subscription_checkout_attempt(attempt_id: str, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        try:
            parsed_attempt_id = uuid.UUID(attempt_id)
        except ValueError:
            raise HTTPException(404, "Checkout não encontrado") from None
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            attempt = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.id == parsed_attempt_id,
                CommercialCheckoutAttempt.account_id == account.id,
            ))
            if attempt is None:
                raise HTTPException(404, "Checkout não encontrado")
            return {"attempt_id": str(attempt.id), "status": attempt.status,
                    "amount_cents": attempt.amount_cents}

    @app.post("/api/v1/account/subscription/checkout/{attempt_id}/pay", status_code=202)
    async def pay_subscription_checkout(attempt_id: str, data: SubscriptionCheckoutPaymentInput, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        from app.services.appmax_api import (AppmaxCheckoutError, AppmaxConfigurationError,
            charge_card_order, create_subscription_from_order, get_appmax_order)
        try:
            parsed_attempt_id = uuid.UUID(attempt_id)
            fingerprint = cpf_fingerprint(data.cpf)
        except (ValueError, RuntimeError):
            raise HTTPException(422, "Checkout inválido") from None
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            if not account.cpf_fingerprint or not hmac.compare_digest(account.cpf_fingerprint, fingerprint):
                raise HTTPException(409, "O CPF não corresponde ao vínculo protegido desta conta")
            attempt = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.id == parsed_attempt_id,
                CommercialCheckoutAttempt.account_id == account.id,
            ).with_for_update())
            if attempt is None:
                raise HTTPException(404, "Checkout não encontrado")
            if attempt.status == "active":
                return {"attempt_id": str(attempt.id), "status": "active", "message": "Assinatura Conecta ativa"}
            if attempt.status not in {"payment_pending", "authorized"} or not attempt.provider_customer_id or not attempt.provider_order_id:
                raise HTTPException(409, "Este checkout não está pronto para pagamento")
            checkout_attempt_status = attempt.status
            if checkout_attempt_status == "payment_pending" and (not data.token or len(data.holder_name) < 2):
                raise HTTPException(422, "Token e nome do titular são obrigatórios para iniciar o pagamento")
            attempt.status = "processing"
            checkout_order_id = attempt.provider_order_id
            checkout_customer_id = attempt.provider_customer_id
            checkout_amount_cents = attempt.amount_cents
            checkout_account_id = attempt.account_id
            checkout_professional_id = attempt.professional_id
            checkout_policy_version = attempt.policy_version
            holder_name = data.holder_name
        try:
            if checkout_attempt_status == "payment_pending":
                upstream_status = await charge_card_order(
                    customer_id=checkout_customer_id, order_id=checkout_order_id,
                    token=data.token, document_number=data.cpf, holder_name=holder_name,
                )
            else:
                # Authorized payments may settle asynchronously; reconcile by querying Appmax,
                # never charge the card again when the user only checks the payment status.
                verified_order = await get_appmax_order(checkout_order_id)
                upstream_status = str(verified_order.get("status", "")).strip().lower()
        except (AppmaxCheckoutError, AppmaxConfigurationError):
            with session_factory() as db, db.begin():
                row = db.scalar(select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.id == parsed_attempt_id,
                ).with_for_update())
                if row is not None and row.status != "active":
                    row.status = "review"
            raise HTTPException(503, "O estado do pagamento precisa ser confirmado com segurança antes de uma nova tentativa") from None
        if upstream_status not in {"aprovado", "integrado"}:
            status = "authorized" if upstream_status in {"autorizado", "pendente", "pendente_integracao", "pendente_integracao_em_analise"} else "failed"
            with session_factory() as db, db.begin():
                row = db.scalar(select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.id == parsed_attempt_id,
                ).with_for_update())
                if row is not None and row.status != "active":
                    row.status = status
            return {"attempt_id": str(parsed_attempt_id), "status": status,
                    "message": "Pagamento em análise; o acesso será ativado após a confirmação da Appmax" if status == "authorized" else "A Appmax não confirmou o pagamento"}
        try:
            provider_subscription = await create_subscription_from_order(checkout_order_id)
            order = await get_appmax_order(checkout_order_id)
            if str(order.get("status", "")).strip().lower() not in {"aprovado", "integrado"}:
                raise AppmaxCheckoutError("Paid order verification failed")
            paid_cents = order.get("total_paid")
            if not isinstance(paid_cents, int) or paid_cents != checkout_amount_cents:
                raise AppmaxCheckoutError("Paid order amount does not match the approved policy")
            next_charge_raw = provider_subscription.get("next_charge_at")
            try:
                next_charge_at = datetime.fromisoformat(next_charge_raw) if next_charge_raw else None
            except ValueError:
                next_charge_at = None
            now = datetime.now(timezone.utc)
            if next_charge_at is not None and (next_charge_at.tzinfo is None or next_charge_at.utcoffset() is None):
                raise AppmaxCheckoutError("Provider billing timestamp lacks a verified timezone")
            if next_charge_at is None or next_charge_at <= now:
                raise AppmaxCheckoutError("Provider did not verify a future paid billing period")
        except (AppmaxCheckoutError, AppmaxConfigurationError):
            with session_factory() as db, db.begin():
                row = db.scalar(select(CommercialCheckoutAttempt).where(
                    CommercialCheckoutAttempt.id == parsed_attempt_id,
                ).with_for_update())
                if row is not None and row.status != "active":
                    row.status = "review"
            raise HTTPException(202, "Pagamento aprovado; a ativação da assinatura está em conciliação segura") from None

        with session_factory() as db, db.begin():
            row = db.scalar(select(CommercialCheckoutAttempt).where(
                CommercialCheckoutAttempt.id == parsed_attempt_id,
            ).with_for_update())
            if row is None or row.account_id != checkout_account_id:
                raise HTTPException(409, "Checkout precisa de conciliação administrativa")
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(select(func.pg_advisory_xact_lock(func.hashtext(
                    f"appmax:subscription:{provider_subscription['subscription_id']}",
                ))))
            existing_subscription = db.scalar(select(CommercialSubscription).where(
                CommercialSubscription.provider == "appmax",
                CommercialSubscription.provider_subscription_id == provider_subscription["subscription_id"],
            ).with_for_update())
            if existing_subscription is None:
                subscription = CommercialSubscription(
                    id=uuid.uuid4(), account_id=checkout_account_id,
                    professional_id=checkout_professional_id, provider="appmax",
                    provider_subscription_id=provider_subscription["subscription_id"],
                    status="active", provider_status=provider_subscription["status"],
                    monthly_price_cents=checkout_amount_cents, policy_version=checkout_policy_version,
                    current_period_starts_at=now, current_period_ends_at=next_charge_at,
                    next_billing_at=next_charge_at, last_verified_at=now,
                )
                db.add(subscription)
                db.flush()
                db.add(CommercialPayment(
                    id=uuid.uuid4(), subscription_id=subscription.id, provider="appmax",
                    provider_order_id=checkout_order_id, amount_cents=paid_cents,
                    refunded_amount_cents=0, currency="BRL", status="paid",
                    paid_at=now, settled_at=now,
                    period_starts_at=now, period_ends_at=next_charge_at,
                ))
                entitlement = db.scalar(select(CommercialEntitlement).where(
                    CommercialEntitlement.professional_id == checkout_professional_id,
                    CommercialEntitlement.source == "subscription",
                    CommercialEntitlement.source_reference == provider_subscription["subscription_id"],
                ).with_for_update())
                if entitlement is None:
                    db.add(CommercialEntitlement(
                        id=uuid.uuid4(), professional_id=checkout_professional_id,
                        status="subscription_active", source="subscription",
                        source_reference=provider_subscription["subscription_id"],
                        starts_at=now, expires_at=next_charge_at,
                        rule_version=checkout_policy_version,
                    ))
                row.provider_subscription_id = provider_subscription["subscription_id"]
                row.status = "active"
                row.updated_at = now
                db.add(AuditEvent(
                    actor_account_id=checkout_account_id, action="commercial.subscription_checkout_completed",
                    target_type="commercial_subscription", target_id=provider_subscription["subscription_id"],
                    details={"provider": "appmax", "checkout_attempt_id": str(row.id),
                             "policy_version": checkout_policy_version, "amount_cents": paid_cents},
                ))
            elif existing_subscription.account_id == checkout_account_id:
                row.provider_subscription_id = existing_subscription.provider_subscription_id
                row.status = "active"
            else:
                row.status = "review"
                raise HTTPException(409, "A assinatura precisa de conciliação administrativa")

            linked_subscription = subscription if existing_subscription is None else existing_subscription
            unlinked_events = db.scalars(select(ProviderEvent).where(
                ProviderEvent.provider == "appmax",
                ProviderEvent.processing_status == "received",
                ProviderEvent.normalized_data["subscription_id"].as_string()
                == provider_subscription["subscription_id"],
            ).with_for_update()).all()
            for provider_event in unlinked_events:
                event_data = provider_event.normalized_data if isinstance(provider_event.normalized_data, dict) else {}
                if (event_data.get("event") == "subscription_created"
                        and event_data.get("verified_status") == "active"
                        and event_data.get("upstream_verified") is True):
                    provider_event.normalized_data = {
                        **event_data,
                        "local_subscription_id": str(linked_subscription.id),
                        "entitlement_applied": True,
                        "reason": "subscription_created_linked_after_checkout",
                    }
                    provider_event.processing_status = "processed"
                    provider_event.processed_at = now
        return {"attempt_id": str(parsed_attempt_id), "status": "active",
                "subscription_id": provider_subscription["subscription_id"],
                "next_billing_at": next_charge_at.isoformat()}

    @app.get("/api/v1/account/billing-identity")
    def get_billing_identity(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            profile = db.get(AccountBillingProfile, account.id)
            return {
                "configured": profile is not None and bool(account.cpf_fingerprint),
                "full_name": profile.full_name if profile else "",
                "phone": profile.phone_e164 if profile else "",
                "cpf_configured": bool(account.cpf_fingerprint),
                "consent_version": profile.consent_version if profile else None,
            }

    @app.put("/api/v1/account/billing-identity")
    def save_billing_identity(data: BillingIdentityInput, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        if data.consent is not True:
            raise HTTPException(422, "Confirme o uso dos dados para cobrança")
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if account.status != "active":
                raise HTTPException(403, "Confirme seu e-mail antes de cadastrar os dados de cobrança")
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            try:
                fingerprint = cpf_fingerprint(data.cpf)
            except RuntimeError:
                raise HTTPException(503, "Cadastro de cobrança temporariamente indisponível") from None
            collision = db.scalar(select(Account.id).where(
                Account.cpf_fingerprint == fingerprint, Account.id != account.id,
            ).with_for_update())
            if collision is not None:
                raise HTTPException(409, "Este CPF já está vinculado a outra conta Conecta")
            if account.cpf_fingerprint and not hmac.compare_digest(account.cpf_fingerprint, fingerprint):
                raise HTTPException(409, "O CPF não corresponde ao vínculo já protegido desta conta")
            account.cpf_fingerprint = fingerprint
            profile = db.get(AccountBillingProfile, account.id)
            now = datetime.now(timezone.utc)
            if profile is None:
                profile = AccountBillingProfile(
                    account_id=account.id, full_name=data.full_name, phone_e164=data.phone,
                    consent_version="conecta-billing-identity-v1", consented_at=now,
                )
                db.add(profile)
            else:
                profile.full_name = data.full_name
                profile.phone_e164 = data.phone
                profile.consent_version = "conecta-billing-identity-v1"
                profile.consented_at = now
            db.add(AuditEvent(
                actor_account_id=account.id, action="account.billing_identity_saved",
                target_type="account_billing_profile", target_id=str(account.id),
                details={"cpf_storage": "hmac_fingerprint_only", "consent_version": profile.consent_version},
            ))
        return {"ok": True, "configured": True, "message": "Dados privados de cobrança salvos; o CPF não foi armazenado em claro."}

    @app.post("/api/v1/account/student-link")
    def link_student_identity():
        raise HTTPException(
            410,
            "O vínculo manual por CPF foi desativado. Conecte sua identidade Vivaion pelo painel da conta.",
        )

    @app.post("/api/v1/professionals/reviews/invitations", status_code=201)
    def create_service_review_invitation(data: ServiceReviewInvitationInput, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        now = datetime.now(timezone.utc)
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Entre na sua conta profissional")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            profile = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.account_id == account.id,
            ).with_for_update())
            if profile is None or profile.professional_status != "approved" or profile.suspended or profile.approved_version_id is None:
                raise HTTPException(403, "Somente um perfil aprovado e ativo pode convidar para avaliação")
            entitled = db.scalar(select(CommercialEntitlement.id).where(
                CommercialEntitlement.professional_id == profile.id,
                commercial_entitlement_accessible(now),
            ).limit(1))
            if entitled is None:
                raise HTTPException(403, "A condição comercial do perfil precisa estar ativa")
            base_url = str(os.environ.get("APP_PUBLIC_URL", "")).rstrip("/")
            if not base_url:
                raise HTTPException(503, "Link de avaliação indisponível")
            token = secrets.token_urlsafe(32)
            invitation = ServiceReviewInvitation(
                id=uuid.uuid4(), professional_id=profile.id, issuer_account_id=account.id,
                token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
                service_completed_at=now, status="active", expires_at=now + timedelta(days=30),
                created_at=now,
            )
            db.add(invitation)
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=account.id,
                action="service_review.invitation_created", target_type="service_review_invitation",
                target_id=str(invitation.id), details={"professional_id": str(profile.id), "attested_service_completed": True},
            ))
            db.flush()
            return {"invitation_id": str(invitation.id), "review_url": f"{base_url}/avaliar/{token}", "expires_at": invitation.expires_at.isoformat()}

    @app.get("/api/v1/public/service-reviews/{token}")
    def public_service_review_invitation(token: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
            raise HTTPException(404, "Link de avaliação inválido ou expirado")
        now = datetime.now(timezone.utc)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with session_factory() as db:
            row = db.execute(
                select(ServiceReviewInvitation, ProfessionalProfile, ProfileVersion)
                .join(ProfessionalProfile, ProfessionalProfile.id == ServiceReviewInvitation.professional_id)
                .join(ProfileVersion, and_(
                    ProfileVersion.id == ProfessionalProfile.approved_version_id,
                    ProfileVersion.professional_id == ProfessionalProfile.id,
                ))
                .where(
                    ServiceReviewInvitation.token_hash == token_hash,
                    ServiceReviewInvitation.status == "active",
                    ServiceReviewInvitation.expires_at > now,
                    ProfessionalProfile.professional_status == "approved",
                    ProfessionalProfile.suspended.is_(False),
                )
            ).first()
            if row is None:
                raise HTTPException(404, "Link de avaliação inválido ou expirado")
            invitation, profile, version = row
            content = version.content if isinstance(version.content, dict) else {}
            return {
                "professional": {
                    "display_name": content.get("display_name", "Profissional Vivaion Conecta"),
                    "profession_code": profile.profession_code,
                    "city": content.get("city"), "state": content.get("state"),
                },
                "expires_at": invitation.expires_at.isoformat(),
                "privacy": "Sua nota fica privada e passa por moderação. O Conecta não publica comentários nem a identidade de quem avaliou.",
            }

    @app.post("/api/v1/public/service-reviews", status_code=202)
    def submit_service_review(data: ServiceReviewSubmissionInput, request: Request):
        now = datetime.now(timezone.utc)
        token_hash = hashlib.sha256(data.token.encode("utf-8")).hexdigest()
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        session_result = None
        with session_factory() as db:
            session_result = get_session(db, raw_session) if raw_session else None
        if session_result is not None:
            # Re-load and lock all state in the write transaction below.
            logged_in_account_id = session_result[1].id
        else:
            logged_in_account_id = None

        if logged_in_account_id is None and data.password is None:
            # Same generic response for an already registered address and an invalid
            # duplicate identity; the page then offers the ordinary Conecta login.
            return {"ok": True, "status": "check_email_or_sign_in", "message": "Se os dados permitirem, enviaremos a confirmação. Se você já tem conta, entre e envie a avaliação pelo mesmo link."}

        try:
            fingerprint = cpf_fingerprint(data.cpf)
        except RuntimeError:
            raise HTTPException(503, "Cadastro temporariamente indisponível") from None

        mail_token = None
        duplicate_identity = False
        with session_factory() as db, db.begin():
            invitation = db.scalar(select(ServiceReviewInvitation).where(
                ServiceReviewInvitation.token_hash == token_hash,
            ).with_for_update())
            expiry = invitation.expires_at if invitation is not None else None
            if expiry is not None and expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if (invitation is None or invitation.status not in {"active", "claimed"}
                    or expiry <= now or (invitation.status == "claimed" and invitation.claimed_account_id != logged_in_account_id)):
                raise HTTPException(404, "Link de avaliação inválido ou expirado")
            profile = db.get(ProfessionalProfile, invitation.professional_id)
            if profile is None or profile.account_id == logged_in_account_id:
                raise HTTPException(409, "Não foi possível enviar esta avaliação")

            if logged_in_account_id is None:
                email_account = db.scalar(select(Account).where(Account.email_normalized == data.email).with_for_update())
                cpf_account = db.scalar(select(Account).where(Account.cpf_fingerprint == fingerprint).with_for_update())
                if email_account is not None or cpf_account is not None:
                    duplicate_identity = True
                else:
                    account, mail_token = create_pending_account(db, data.email, data.password or "")
                    account.cpf_fingerprint = fingerprint
                    reviewer_id = account.id
                    db.add(AccountContact(
                        account_id=account.id, full_name=data.full_name, phone_e164=data.phone,
                        consent_version="service-review-v1", consented_at=now, updated_at=now,
                    ))
                    invitation.status = "claimed"
                    invitation.claimed_account_id = account.id
                    invitation.claimed_at = now
                    review = ServiceReview(
                        id=uuid.uuid4(), invitation_id=invitation.id, professional_id=profile.id,
                        reviewer_account_id=account.id, stars=data.stars, status="pending_email",
                        email_verified_at=None, submitted_at=now, created_at=now,
                        service_recipient_confirmed=data.confirm_service_received,
                    )
                    db.add(review)
                    db.add(AuditEvent(
                        id=uuid.uuid4(), actor_account_id=account.id,
                        action="service_review.submitted_pending_email", target_type="service_review",
                        target_id=str(review.id), details={"professional_id": str(profile.id), "stars": data.stars, "raw_cpf_stored": False, "service_recipient_confirmed": data.confirm_service_received},
                    ))
            else:
                session_row = db.get(AccountSession, session_result[0].id, with_for_update=True)
                session_expires = session_row.expires_at if session_row is not None else None
                if session_expires is not None and session_expires.tzinfo is None:
                    session_expires = session_expires.replace(tzinfo=timezone.utc)
                if (session_row is None or session_row.account_id != logged_in_account_id
                        or session_row.revoked_at is not None or session_expires <= now
                        or not check_csrf(session_row, csrf_cookie, csrf_header)):
                    raise HTTPException(403, "Sessão expirada ou token CSRF inválido")
                reviewer = db.scalar(select(Account).where(Account.id == logged_in_account_id).with_for_update())
                if reviewer is None or reviewer.status != "active" or reviewer.email_normalized != data.email:
                    raise HTTPException(409, "Entre na conta correspondente ao e-mail informado")
                if reviewer.cpf_fingerprint and not hmac.compare_digest(reviewer.cpf_fingerprint, fingerprint):
                    raise HTTPException(409, "Não foi possível confirmar os dados da conta")
                collision = db.scalar(select(Account.id).where(
                    Account.cpf_fingerprint == fingerprint, Account.id != reviewer.id,
                ).with_for_update())
                if collision is not None:
                    raise HTTPException(409, "Não foi possível confirmar os dados da conta")
                reviewer.cpf_fingerprint = fingerprint
                contact = db.get(AccountContact, reviewer.id)
                if contact is None:
                    db.add(AccountContact(
                        account_id=reviewer.id, full_name=data.full_name, phone_e164=data.phone,
                        consent_version="service-review-v1", consented_at=now, updated_at=now,
                    ))
                else:
                    contact.full_name = data.full_name
                    contact.phone_e164 = data.phone
                    contact.consent_version = "service-review-v1"
                    contact.consented_at = now
                    contact.updated_at = now
                recent = db.scalar(select(ServiceReview.id).where(
                    ServiceReview.reviewer_account_id == reviewer.id,
                    ServiceReview.professional_id == profile.id,
                    ServiceReview.status.in_(["pending_email", "pending_review", "approved"]),
                    ServiceReview.created_at >= now - timedelta(days=30),
                ).limit(1))
                if recent is not None:
                    raise HTTPException(429, "Você já enviou uma avaliação recente para este profissional")
                invitation.status = "used"
                invitation.claimed_account_id = reviewer.id
                invitation.claimed_at = now
                invitation.used_at = now
                review = ServiceReview(
                    id=uuid.uuid4(), invitation_id=invitation.id, professional_id=profile.id,
                    reviewer_account_id=reviewer.id, stars=data.stars, status="pending_review",
                    email_verified_at=now, submitted_at=now, created_at=now,
                    service_recipient_confirmed=data.confirm_service_received,
                )
                db.add(review)
                db.add(AuditEvent(
                    id=uuid.uuid4(), actor_account_id=reviewer.id,
                    action="service_review.submitted", target_type="service_review",
                    target_id=str(review.id), details={"professional_id": str(profile.id), "stars": data.stars, "service_recipient_confirmed": data.confirm_service_received},
                ))

            if mail_token is not None:
                if app.state.mailer is None:
                    raise HTTPException(503, "Confirmação por e-mail indisponível")
                try:
                    app.state.mailer.send_verification(data.email, mail_token)
                except Exception:
                    raise HTTPException(503, "Não foi possível enviar a confirmação por e-mail") from None

        if duplicate_identity:
            return {"ok": True, "status": "check_email_or_sign_in", "message": "Se os dados permitirem, enviaremos a confirmação. Se você já tem conta, entre e envie a avaliação pelo mesmo link."}
        if mail_token is not None:
            return {"ok": True, "status": "email_verification_required", "message": "Confira seu e-mail para confirmar a conta. Sua avaliação só seguirá para moderação depois dessa confirmação."}
        return {"ok": True, "status": "pending_moderation", "message": "Obrigado. Sua avaliação foi enviada para moderação e ainda não está pública."}

    @app.post("/api/v1/referrals/code")
    def create_referral_link(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            if account.status != "active":
                raise HTTPException(403, "A conta precisa estar ativa")
            row = db.get(AccountReferralCode, account.id)
            if row is None:
                row = AccountReferralCode(account_id=account.id, code=secrets.token_urlsafe(24))
                db.add(row)
                db.flush()
            base = str(os.environ.get("APP_PUBLIC_URL", "")).rstrip("/")
            if not base:
                raise HTTPException(503, "Link de indicação indisponível")
            return {"code": row.code, "referral_url": f"{base}/conta?mode=register&ref={row.code}"}

    @app.post("/api/v1/auth/register", status_code=202)
    def register(data: RegistrationInput):
        if app.state.vivaion_oidc_settings is not None:
            raise HTTPException(
                409,
                "Crie sua conta com a identidade Vivaion para manter um único acesso.",
            )
        if app.state.environment in {"staging", "production"}:
            raise HTTPException(
                503,
                "O cadastro depende da identidade Vivaion e está temporariamente indisponível.",
            )
        if app.state.mailer is None:
            raise HTTPException(503, "Cadastro temporariamente indisponível")
        try:
            with session_factory() as db, db.begin():
                account, token = create_pending_account(db, data.email, data.password)
                if data.referral_code:
                    code = db.scalar(select(AccountReferralCode).where(AccountReferralCode.code == data.referral_code).with_for_update())
                    if code is not None and code.account_id != account.id:
                        referrer = db.get(Account, code.account_id)
                        if referrer is not None and referrer.status == "active":
                            db.add(ReferralAttribution(
                                id=uuid.uuid4(), referrer_account_id=referrer.id, referred_account_id=account.id,
                                referral_code=code.code, status="pending",
                            ))
                try:
                    app.state.mailer.send_verification(account.email_normalized, token)
                except Exception:
                    raise MailerUnavailable from None
        except IntegrityError:
            # Keep the response indistinguishable for an already registered address.
            pass
        except MailerUnavailable:
            raise HTTPException(503, "Não foi possível enviar a confirmação") from None
        return {"message": "Se o endereço puder ser cadastrado, enviaremos instruções de confirmação."}

    @app.post("/api/v1/auth/verify-email")
    def confirm_email(data: VerifyInput):
        with session_factory() as db, db.begin():
            token_hash = hashlib.sha256(data.token.encode("utf-8")).hexdigest()
            verification = db.scalar(select(EmailVerificationToken).where(EmailVerificationToken.token_hash == token_hash).with_for_update())
            verified = verify_email(db, data.token)
            if verified and verification is not None:
                pending_service_review = db.scalar(select(ServiceReview).where(
                    ServiceReview.reviewer_account_id == verification.account_id,
                    ServiceReview.status == "pending_email",
                ).with_for_update())
                if pending_service_review is not None:
                    pending_service_review.status = "pending_review"
                    pending_service_review.email_verified_at = datetime.now(timezone.utc)
                    invitation = db.scalar(select(ServiceReviewInvitation).where(
                        ServiceReviewInvitation.id == pending_service_review.invitation_id,
                    ).with_for_update())
                    if invitation is not None and invitation.status == "claimed":
                        invitation.status = "used"
                        invitation.used_at = datetime.now(timezone.utc)
                    db.add(AuditEvent(
                        id=uuid.uuid4(), actor_account_id=verification.account_id,
                        action="service_review.email_verified", target_type="service_review",
                        target_id=str(pending_service_review.id), details={"professional_id": str(pending_service_review.professional_id)},
                    ))
                attribution = db.scalar(select(ReferralAttribution).where(
                    ReferralAttribution.referred_account_id == verification.account_id,
                    ReferralAttribution.status == "pending",
                ).with_for_update())
                if attribution is not None:
                    now = datetime.now(timezone.utc)
                    attribution.status = "verified"
                    attribution.verified_at = now
                    try:
                        award_points_for_event(
                            db, account_id=attribution.referrer_account_id, event_key="referral.verified",
                            source_reference=str(attribution.id), at=now,
                        )
                    except LookupError:
                        pass
                    evaluate_badges_for_event(
                        db, account_id=attribution.referrer_account_id, event_key="referral.verified",
                        source_reference=str(attribution.id), at=now,
                    )
        if not verified:
            raise HTTPException(400, "Link de confirmação inválido ou expirado")
        return {"ok": True, "message": "E-mail confirmado. Entre para continuar."}

    @app.post("/api/v1/auth/login")
    def login(data: LoginInput, response: Response):
        with session_factory() as db, db.begin():
            account = authenticate(db, data.email, data.password)
            if account is None:
                raise HTTPException(401, "E-mail ou senha inválidos")
            raw_session, raw_csrf, _row = create_session(db, account.id)
            account_id = str(account.id)
        response.set_cookie(
            "conecta_session", raw_session, max_age=12 * 60 * 60,
            httponly=True, secure=secure, samesite="lax", path="/",
        )
        response.set_cookie(
            "conecta_csrf", raw_csrf, max_age=12 * 60 * 60,
            httponly=False, secure=secure, samesite="lax", path="/",
        )
        return {"account_id": account_id}

    @app.get("/api/v1/auth/vivaion/start")
    async def vivaion_oidc_start(request: Request):
        client = request.app.state.vivaion_oidc_client
        settings = request.app.state.vivaion_oidc_settings
        if client is None or settings is None:
            raise HTTPException(503, "A conexão Vivaion ainda não está disponível")
        request.session.clear()
        nonce = secrets.token_urlsafe(24)
        request.state.vivaion_consent_nonce = nonce
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            authenticated = bool(raw_session and get_session(db, raw_session))

        if authenticated:
            html = f"""<!doctype html>
<html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Conectar conta existente — Vivaion Conecta</title>
<style nonce="{nonce}">body{{font:16px system-ui,sans-serif;background:#071d3b;color:#f5f8ff;margin:0;min-height:100vh;display:grid;place-items:center}}main{{max-width:600px;margin:24px;padding:32px;border:1px solid #385677;border-radius:18px;background:#0c2b4d}}h1{{font-size:1.7rem}}p{{line-height:1.6}}button{{border:0;border-radius:8px;padding:13px 18px;background:#ffad69;color:#082342;font-weight:700;cursor:pointer}}button:disabled{{opacity:.55;cursor:not-allowed}}a{{color:#b5d8ee;margin-left:16px}}#status{{color:#ffc0a9}}label{{display:flex;gap:10px;align-items:flex-start;margin:22px 0;line-height:1.5}}label input{{margin-top:4px}}</style>
<main><p>VIVAION CONECTA</p><h1>Conecte sua conta existente</h1>
<p>Detectamos uma sessão ativa do Conecta neste navegador. Se esta é a conta que você quer manter, autorize associá-la à sua identidade Vivaion. Vamos confirmar sua identidade Vivaion antes de salvar o vínculo.</p>
<p>O Conecta não receberá sua senha Vivaion. Esta ação não cria outra conta, não transfere dados entre contas e não concede consentimento de marketing. Se o vínculo já pertencer a outra conta, ele será preservado e a conexão será recusada.</p>
<label><input id="consent" type="checkbox">Autorizo associar minha identidade Vivaion a esta conta Conecta.</label>
<p id="status" role="status"></p><button id="continue" type="button" disabled>Conectar conta existente</button><a href="/api/v1/auth/vivaion/cancel">Cancelar</a></main>
<script nonce="{nonce}">
const button=document.querySelector('#continue'), consent=document.querySelector('#consent'), status=document.querySelector('#status');
consent.addEventListener('change',()=>{{button.disabled=!consent.checked}});
button.addEventListener('click',async()=>{{if(!consent.checked)return;button.disabled=true;status.textContent='Conectando com a Vivaion…';try{{const csrf=document.cookie.split('; ').find(part=>part.startsWith('conecta_csrf='))?.slice('conecta_csrf='.length);if(!csrf)throw new Error();const response=await fetch('/api/v1/auth/vivaion/link',{{method:'POST',credentials:'same-origin',headers:{{'Content-Type':'application/json','X-Conecta-Request':'product','X-CSRF-Token':decodeURIComponent(csrf)}},body:JSON.stringify({{consent:true}})}});const data=await response.json();if(!response.ok||!data.authorization_url)throw new Error();window.location.assign(data.authorization_url)}}catch{{button.disabled=!consent.checked;status.textContent='Não foi possível iniciar agora. Atualize a página e tente novamente.'}}}});
</script></html>"""
        else:
            consent_token = secrets.token_urlsafe(32)
            request.session["vivaion_signup_consent_token"] = consent_token
            html = f"""<!doctype html>
<html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Conectar com Vivaion</title>
<style nonce="{nonce}">body{{font:16px system-ui,sans-serif;background:#071d3b;color:#f5f8ff;margin:0;min-height:100vh;display:grid;place-items:center}}main{{max-width:600px;margin:24px;padding:32px;border:1px solid #385677;border-radius:18px;background:#0c2b4d}}h1{{font-size:1.7rem}}p{{line-height:1.6}}button{{border:0;border-radius:8px;padding:13px 18px;background:#ffad69;color:#082342;font-weight:700;cursor:pointer}}a{{color:#b5d8ee;margin-left:16px}}#status{{color:#ffc0a9}}</style>
<main><p>VIVAION CONECTA</p><h1>Entrar com sua conta Vivaion</h1>
<p>Ao continuar, você autoriza a Vivaion a entrar no Conecta com sua identidade verificada. Se ainda não existir uma conta Conecta vinculada, será criada uma conta básica e vazia para você.</p>
<p>Essa conta não cria perfil profissional, matrícula, acesso acadêmico, publicação nem consentimento de marketing. Sua senha não será copiada ou compartilhada com o Conecta.</p>
<p id="status" role="status"></p><button id="continue" type="button">Continuar e autorizar</button><a href="/api/v1/auth/vivaion/cancel">Cancelar</a></main>
<script nonce="{nonce}">
const button=document.querySelector('#continue'), status=document.querySelector('#status');
button.addEventListener('click',async()=>{{button.disabled=true;status.textContent='Conectando com a Vivaion…';try{{const response=await fetch('/api/v1/auth/vivaion/consent',{{method:'POST',credentials:'same-origin',headers:{{'Content-Type':'application/json','X-Conecta-Request':'product'}},body:JSON.stringify({{consent_token:'{consent_token}'}})}});const data=await response.json();if(!response.ok||!data.authorization_url)throw new Error();window.location.assign(data.authorization_url)}}catch{{button.disabled=false;status.textContent='Não foi possível iniciar agora. Atualize a página e tente novamente.'}}}});
</script></html>"""
        response = HTMLResponse(html)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/v1/auth/vivaion/cancel")
    async def vivaion_oidc_signup_cancel(request: Request):
        request.session.clear()
        response = RedirectResponse(web_redirect_path("/conta"), status_code=303)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/v1/auth/vivaion/consent")
    async def vivaion_oidc_signup_consent(request: Request):
        client = request.app.state.vivaion_oidc_client
        settings = request.app.state.vivaion_oidc_settings
        if client is None or settings is None:
            raise HTTPException(503, "A conexão Vivaion ainda não está disponível")
        data = await request.json()
        consent_token = data.get("consent_token") if isinstance(data, dict) else None
        expected_token = request.session.get("vivaion_signup_consent_token")
        if (not isinstance(consent_token, str) or not isinstance(expected_token, str)
                or not hmac.compare_digest(consent_token, expected_token)):
            raise HTTPException(403, "Confirmação necessária. Atualize a página e tente novamente.")
        request.session.pop("vivaion_signup_consent_token", None)
        request.session["vivaion_oidc_signup_consent"] = True
        authorization = await client.authorize_redirect(request, settings.redirect_uri)
        return JSONResponse({"authorization_url": authorization.headers["location"]})

    @app.post("/api/v1/auth/vivaion/link")
    async def vivaion_oidc_link_start(request: Request):
        client = request.app.state.vivaion_oidc_client
        settings = request.app.state.vivaion_oidc_settings
        if client is None or settings is None:
            raise HTTPException(503, "A conexão Vivaion ainda não está disponível")
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        with session_factory() as db:
            current = get_session(db, raw_session) if raw_session else None
            if current is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = current
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Validação de segurança necessária")
            data = await request.json()
            if not isinstance(data, dict) or data.get("consent") is not True:
                raise HTTPException(400, "Confirme a conexão para continuar")
            request.session["vivaion_link_target_account_id"] = str(account.id)
            request.session["vivaion_link_session_id"] = str(session_row.id)

        authorization = await client.authorize_redirect(request, settings.redirect_uri)
        return JSONResponse({"authorization_url": authorization.headers["location"]})

    @app.get("/api/v1/auth/vivaion/callback")
    async def vivaion_oidc_callback(request: Request):
        client = request.app.state.vivaion_oidc_client
        settings = request.app.state.vivaion_oidc_settings
        if client is None or settings is None:
            raise HTTPException(503, "A conexão Vivaion ainda não está disponível")
        link_target_id = request.session.pop("vivaion_link_target_account_id", None)
        link_session_id = request.session.pop("vivaion_link_session_id", None)
        signup_consented = request.session.pop("vivaion_oidc_signup_consent", False) is True
        raw_session = raw_csrf = None
        try:
            token = await client.authorize_access_token(request)
            claims = token.get("userinfo")
            if claims is None or not isinstance(claims, dict):
                raise ValueError("OIDC_USERINFO_MISSING")
            if link_target_id or link_session_id:
                if not link_target_id or not link_session_id:
                    raise IdentityResolutionError("IDENTITY_LINK_SESSION_INVALID")
                current_token = request.cookies.get("conecta_session", "")
                with session_factory() as db, db.begin():
                    current = get_session(db, current_token) if current_token else None
                    if (current is None or str(current[1].id) != link_target_id
                            or str(current[0].id) != link_session_id):
                        raise IdentityResolutionError("IDENTITY_LINK_SESSION_INVALID")
                    link_vivaion_identity(
                        db, claims, expected_issuer=settings.issuer,
                        target_account_id=link_target_id,
                    )
                response = RedirectResponse(web_redirect_path("/conta/painel?auth=linked"), status_code=303)
            else:
                if not signup_consented:
                    raise IdentityResolutionError("IDENTITY_CONSENT_REQUIRED")
                with session_factory() as db, db.begin():
                    resolution = resolve_vivaion_identity(
                        db, claims, expected_issuer=settings.issuer,
                    )
                    raw_session, raw_csrf, _row = create_session(db, resolution.account.id)
                response = RedirectResponse(web_redirect_path("/"), status_code=303)
        except IdentityResolutionError as exc:
            logger.info("Vivaion OIDC callback rejected: %s", exc.code)
            safe_code = "account_link_required" if exc.code in {
                "IDENTITY_ACCOUNT_LINK_REQUIRED", "IDENTITY_CPF_COVERAGE_INDETERMINATE",
            } else "unavailable"
            response = RedirectResponse(web_redirect_path(f"/conta?auth={safe_code}"), status_code=303)
        except Exception as exc:
            logger.warning("Vivaion OIDC callback failed (%s)", type(exc).__name__)
            response = RedirectResponse(web_redirect_path("/conta?auth=unavailable"), status_code=303)

        if raw_session and raw_csrf:
            response.set_cookie(
                "conecta_session", raw_session, max_age=12 * 60 * 60,
                httponly=True, secure=secure, samesite="lax", path="/",
            )
            response.set_cookie(
                "conecta_csrf", raw_csrf, max_age=12 * 60 * 60,
                httponly=False, secure=secure, samesite="lax", path="/",
            )
        response.delete_cookie("vivaion_oidc_flow", path="/")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.post("/api/v1/internal/identity/cpf-match")
    async def internal_identity_cpf_match(request: Request):
        if os.getenv("VIVAION_IDENTITY_CPF_MATCH_INDEX_READY", "") != "1":
            raise HTTPException(503, "Matcher de identidade ainda não está habilitado")
        secret = os.getenv("VIVAION_IDENTITY_CPF_MATCH_SECRET", "")
        issuer = os.getenv("VIVAION_IDENTITY_ISSUER", "").strip()
        other_secrets = {
            os.getenv("VIVAION_CPF_MATCH_HMAC_KEY", "").lower(),
            os.getenv("VIVAION_WEBHOOK_SECRET", "").lower(),
            os.getenv("VIVAION_OIDC_CLIENT_SECRET", "").lower(),
        }
        if (not re.fullmatch(r"[a-fA-F0-9]{64,}", secret) or not issuer
                or secret.lower() in other_secrets):
            raise HTTPException(503, "Matcher de identidade não está configurado")
        raw_body = await request.body()
        timestamp = request.headers.get("x-vivaion-identity-timestamp", "")
        signature = request.headers.get("x-vivaion-identity-signature", "")
        if not verify_match_request(raw_body, timestamp, signature, secret):
            raise HTTPException(401, "Assinatura de identidade inválida")
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HTTPException(400, "Solicitação de identidade inválida") from None
        try:
            with session_factory() as db:
                uncovered = db.scalar(select(Account.id).where(
                    Account.status == "active",
                    Account.cpf_fingerprint.is_not(None),
                    Account.cpf_match_fingerprint.is_(None),
                ).limit(1))
                if uncovered is not None:
                    raise HTTPException(503, "Índice de correspondência ainda não cobre as contas existentes")
                result = match_account(db, payload, expected_issuer=issuer)
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Vivaion identity CPF matcher failed (%s)", type(exc).__name__)
            raise HTTPException(503, "Correspondência de identidade temporariamente indisponível") from None
        response = JSONResponse({"result": result})
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/v1/auth/vivaion/status")
    def vivaion_oidc_status(request: Request):
        oidc_enabled = request.app.state.vivaion_oidc_settings is not None
        local_signup_allowed = request.app.state.environment in {"development", "test"}
        return {"enabled": oidc_enabled, "signup_available": oidc_enabled or local_signup_allowed}

    @app.get("/api/v1/auth/me")
    def me(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            identity_linked = db.scalar(select(ExternalIdentity.id).where(
                ExternalIdentity.account_id == account.id,
                ExternalIdentity.provider == "vivaion_oidc",
            ).limit(1)) is not None
            return {
                "account_id": str(account.id),
                "email": account.email_normalized,
                "vivaion_identity": {
                    "enabled": request.app.state.vivaion_oidc_settings is not None,
                    "linked": identity_linked,
                },
            }

    @app.get("/api/v1/account/overview")
    def account_overview(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        now = datetime.now(timezone.utc)
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            affiliation = db.get(StudentAffiliation, account.id)
            starts_at, expires_at, _rule_version = calculate_student_benefit_period(db, account.id)
            point_rows = db.scalars(
                select(GamificationPointEntry).where(GamificationPointEntry.account_id == account.id)
                .order_by(GamificationPointEntry.created_at.desc(), GamificationPointEntry.id.desc()).limit(20)
            ).all()
            points_total = int(db.scalar(
                select(func.coalesce(func.sum(GamificationPointEntry.points_delta), 0))
                .where(GamificationPointEntry.account_id == account.id)
            ) or 0)
            grants = db.scalars(
                select(GamificationBadgeEvent).where(
                    GamificationBadgeEvent.account_id == account.id,
                    GamificationBadgeEvent.action == "awarded",
                    ~GamificationBadgeEvent.id.in_(select(GamificationBadgeEvent.reversal_of).where(
                        GamificationBadgeEvent.action == "revoked",
                        GamificationBadgeEvent.reversal_of.is_not(None),
                    )),
                ).order_by(GamificationBadgeEvent.created_at.desc()).limit(100)
            ).all()
            products = db.scalars(select(StudentProductBenefit).where(
                StudentProductBenefit.account_id == account.id,
                StudentProductBenefit.provider == "vivaion_student",
                StudentProductBenefit.status == "active",
            ).order_by(StudentProductBenefit.access_released_at.desc()).limit(100)).all()
            completions = db.scalars(select(StudentCourseCompletion).where(
                StudentCourseCompletion.account_id == account.id,
                StudentCourseCompletion.provider == "vivaion_student",
            ).order_by(StudentCourseCompletion.completed_at.desc()).limit(100)).all()
            referrals = int(db.scalar(select(func.count()).select_from(ReferralAttribution).where(
                ReferralAttribution.referrer_account_id == account.id,
                ReferralAttribution.status == "verified",
            )) or 0)
            my_credits = db.scalars(select(PaidCycleCredit)
                .join(CommercialSubscription, CommercialSubscription.id == PaidCycleCredit.subscription_id)
                .where(CommercialSubscription.account_id == account.id)
                .order_by(PaidCycleCredit.captured_at.desc()).limit(20)).all()
            starts = starts_at.astimezone(timezone.utc) if starts_at else None
            expires = expires_at.astimezone(timezone.utc) if expires_at else None
            linked = bool(affiliation and affiliation.status == "active")
            benefit_status = (
                "scheduled" if starts and starts > now and expires and expires > starts else
                "active" if starts and starts <= now and expires and expires > now else
                "expired" if expires and expires <= now else
                "none"
            )
            local_today = now.astimezone(BENEFIT_TIMEZONE).date()
            days_until_start = (
                max(0, (starts.astimezone(BENEFIT_TIMEZONE).date() - local_today).days)
                if benefit_status == "scheduled" and starts else None
            )
            days_remaining = (
                max(0, (expires.astimezone(BENEFIT_TIMEZONE).date() - local_today).days)
                if expires else None
            )
            return {
                "account": {"email": account.email_normalized, "status": account.status},
                "student": {
                    "linked": linked,
                    "benefit_status": benefit_status,
                    "benefit_starts_at": starts.isoformat() if starts else None,
                    "benefit_days_until_start": days_until_start,
                    "benefit_expires_at": expires.isoformat() if expires else None,
                    "benefit_days_remaining": days_remaining,
                },
                "gamification": {
                    "points_total": max(0, points_total),
                    "verified_referrals": referrals,
                    "points_history": [{
                        "event_key": row.event_key, "points_delta": row.points_delta,
                        "title": (row.award_snapshot or {}).get("rule_title") or (row.award_snapshot or {}).get("badge_title") or row.event_key,
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                    } for row in point_rows],
                    "badges": [{
                        "key": row.badge_key, "title": (row.event_snapshot or {}).get("badge_title", row.badge_key),
                        "description": (row.event_snapshot or {}).get("badge_description", ""),
                        "category": (row.event_snapshot or {}).get("badge_category", "custom"),
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                    } for row in grants],
                },
                "paid_balance": [{
                    "remaining_seconds": balance_snapshot(row, now=now)["remaining_seconds"],
                    "protected_until": balance_snapshot(row, now=now)["protected_until"],
                    "state": row.state,
                } for row in my_credits],
                "student_products": [{
                    "nature": item.product_type, "released_at": item.access_released_at.isoformat(),
                    "benefit_months": item.benefit_months,
                } for item in products],
                "course_completions": [{
                    "nature": item.product_type, "completed_at": item.completed_at.isoformat(),
                } for item in completions],
            }

    @app.get("/api/v1/account/notifications")
    def account_notifications(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            _starts_at, current_expiry, _rule_version = calculate_student_benefit_period(db, account.id)
            rows = db.scalars(
                select(AccountNotification).where(AccountNotification.account_id == account.id)
                .order_by(AccountNotification.created_at.desc(), AccountNotification.id.desc()).limit(50)
            ).all()
            items = []
            for item in rows:
                if item.category == "benefit_expiry":
                    if current_expiry is None or item.benefit_expires_at is None:
                        continue
                    stored_expiry = item.benefit_expires_at
                    if stored_expiry.tzinfo is None:
                        stored_expiry = stored_expiry.replace(tzinfo=timezone.utc)
                    current = current_expiry if current_expiry.tzinfo else current_expiry.replace(tzinfo=timezone.utc)
                    if stored_expiry.astimezone(timezone.utc) != current.astimezone(timezone.utc):
                        continue
                items.append({
                    "id": str(item.id), "category": item.category, "title": item.title,
                    "message": item.message, "read_at": item.read_at.isoformat() if item.read_at else None,
                    "created_at": item.created_at.isoformat(),
                })
            return {"items": items, "unread_count": sum(1 for item in items if item["read_at"] is None)}

    @app.post("/api/v1/account/notifications/{notification_id}/read")
    def mark_account_notification_read(notification_id: str, request: Request):
        try:
            parsed_id = uuid.UUID(notification_id)
        except ValueError:
            raise HTTPException(404, "Aviso não encontrado") from None
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            item = db.scalar(select(AccountNotification).where(
                AccountNotification.id == parsed_id, AccountNotification.account_id == account.id,
            ).with_for_update())
            if item is None:
                raise HTTPException(404, "Aviso não encontrado")
            item.read_at = item.read_at or datetime.now(timezone.utc)
            return {"ok": True, "read_at": item.read_at.isoformat()}

    @app.get("/api/v1/professionals/draft")
    def read_professional_draft(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            draft = get_profile_draft(db, account.id)
            if draft is None:
                raise HTTPException(404, "Rascunho ainda não iniciado")
            return draft

    @app.put("/api/v1/professionals/draft")
    def write_professional_draft(data: ProfessionalDraftInput, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            active_requirement = db.scalar(select(ProfessionalRequirement).where(ProfessionalRequirement.profession_code == data.profession_code, ProfessionalRequirement.active.is_(True)))
            if active_requirement is None:
                raise HTTPException(422, "Área profissional indisponível para cadastro")
            try:
                return save_profile_draft(db, account.id, data.model_dump())
            except LookupError:
                raise HTTPException(409, "A conta não pode iniciar um rascunho") from None
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None

    @app.get("/api/v1/professionals/status")
    def professional_status(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            _session_row, account = result
            profile = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.account_id == account.id
            ))
            if profile is None:
                return {"professional_status": "not_started", "commercial_status": "unconfigured", "versions": []}
            versions = db.execute(
                select(ProfileVersion.id, ProfileVersion.version_number, ProfileVersion.status,
                       ProfileVersion.submitted_at, ReviewDecision.decision, ReviewDecision.reason)
                .outerjoin(ReviewDecision, ReviewDecision.profile_version_id == ProfileVersion.id)
                .where(ProfileVersion.professional_id == profile.id)
                .order_by(ProfileVersion.version_number.desc())
                .limit(100)
            ).all()
            version_items = []
            for row in versions:
                documents = profile_documents_for_version(db, row.id)
                version_items.append({
                    "version_id": str(row.id), "version_number": row.version_number,
                    "status": row.status, "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
                    "review_decision": row.decision, "review_reason": row.reason,
                    "documents": [{
                        "document_id": str(doc.id), "scan_status": doc.scan_status,
                        "media_type": doc.media_type, "size_bytes": doc.size_bytes,
                        "document_type": doc.document_type,
                        "reused_from_approved_version": doc.profile_version_id != row.id,
                    } for doc in documents],
                })
            entitlement = db.scalar(select(CommercialEntitlement).where(
                CommercialEntitlement.professional_id == profile.id,
                CommercialEntitlement.status.in_(["subscription_active", "exemption_active", "payment_pending"]),
            ).order_by(CommercialEntitlement.created_at.desc()).limit(1))
            course_completions = db.scalars(
                select(StudentCourseCompletion).where(
                    StudentCourseCompletion.account_id == account.id,
                    StudentCourseCompletion.provider == "vivaion_student",
                ).order_by(StudentCourseCompletion.completed_at.desc(), StudentCourseCompletion.source_reference)
                .limit(100)
            ).all()
            product_access = db.scalars(
                select(StudentProductBenefit).where(
                    StudentProductBenefit.account_id == account.id,
                    StudentProductBenefit.provider == "vivaion_student",
                    StudentProductBenefit.status == "active",
                ).order_by(StudentProductBenefit.access_released_at.desc(), StudentProductBenefit.source_reference)
                .limit(100)
            ).all()
            return {
                "professional_id": str(profile.id),
                "professional_status": profile.professional_status,
                "product_access_seals": [{
                    "nature": item.product_type,
                    "status": "access_active",
                    "access_released_at": item.access_released_at.isoformat(),
                    "benefit_months": item.benefit_months,
                } for item in product_access],
                "completed_course_seals": [{
                    "nature": item.product_type,
                    "status": "completed",
                    "completed_at": item.completed_at.isoformat(),
                } for item in course_completions],
                "suspended": profile.suspended,
                "commercial_status": entitlement.status if entitlement else "unconfigured",
                "commercial_expires_at": entitlement.expires_at.isoformat() if entitlement and entitlement.expires_at else None,
                "versions": version_items,
            }

    @app.post("/api/v1/professionals/documents", status_code=202)
    async def upload_professional_document(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        try:
            version_id = uuid.UUID(request.query_params.get("version_id", ""))
        except ValueError:
            raise HTTPException(422, "Versão de perfil inválida") from None
        document_type = request.query_params.get("document_type", "other").strip()
        if document_type not in {"diploma", "professional_registration", "specialty_certificate", "profile_photo", "other"}:
            raise HTTPException(422, "Categoria de documento inválida")
        data = await request.body()
        if not data or len(data) > MAX_DOCUMENT_BYTES:
            raise HTTPException(413, "Documento vazio ou acima do limite de 8 MB")
        if document_type == "profile_photo" and detect_media_type(data) not in {"image/jpeg", "image/png"}:
            raise HTTPException(422, "A foto profissional deve ser JPG ou PNG")
        storage_root = os.getenv("CONECTA_DOCUMENT_STORAGE", "/var/lib/vivaion-conecta/private-documents")
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            owned_version = db.scalar(
                select(ProfileVersion).join(
                    ProfessionalProfile, ProfileVersion.professional_id == ProfessionalProfile.id
                ).where(
                    ProfileVersion.id == version_id,
                    ProfileVersion.status == "draft",
                    ProfessionalProfile.account_id == account.id,
                ).with_for_update()
            )
            if owned_version is None:
                raise HTTPException(404, "Rascunho não encontrado")
            try:
                stored = store_private_document(data, storage_root=storage_root)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            document = ProfessionalDocument(
                id=uuid.uuid4(), profile_version_id=owned_version.id,
                object_key=str(stored["object_key"]), sha256=str(stored["sha256"]),
                media_type=str(stored["media_type"]), size_bytes=int(stored["size_bytes"]),
                document_type=document_type, scan_status=str(stored["scan_status"]),
            )
            db.add(document)
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=account.id,
                action="professional.document_uploaded", target_type="professional_document",
                target_id=str(document.id), details={
                    "media_type": document.media_type, "size_bytes": document.size_bytes,
                    "document_type": document.document_type, "scan_status": document.scan_status,
                },
            ))
            try:
                db.flush()
            except BaseException:
                remove_private_document(storage_root, str(stored["object_key"]))
                raise
            response = {
                "document_id": str(document.id), "scan_status": document.scan_status,
                "document_type": document.document_type,
                "message": "Documento recebido em quarentena; ele não pode ser avaliado até a verificação antivírus."
                    if document.scan_status == "quarantined" else "Documento recebido e verificado.",
            }
        return response

    @app.delete("/api/v1/professionals/documents/{document_id}")
    def delete_professional_document(document_id: str, request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        try:
            parsed_document_id = uuid.UUID(document_id)
        except ValueError:
            raise HTTPException(404, "Documento não encontrado") from None
        object_key = None
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            document = db.scalar(
                select(ProfessionalDocument).join(
                    ProfileVersion, ProfessionalDocument.profile_version_id == ProfileVersion.id
                ).join(
                    ProfessionalProfile, ProfileVersion.professional_id == ProfessionalProfile.id
                ).where(
                    ProfessionalDocument.id == parsed_document_id,
                    ProfileVersion.status == "draft",
                    ProfessionalProfile.account_id == account.id,
                ).with_for_update()
            )
            if document is None:
                raise HTTPException(404, "Documento de rascunho não encontrado")
            object_key = document.object_key
            db.delete(document)
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=account.id,
                action="professional.document_deleted", target_type="professional_document",
                target_id=str(parsed_document_id), details={},
            ))
        if object_key:
            remove_private_document(
                os.getenv("CONECTA_DOCUMENT_STORAGE", "/var/lib/vivaion-conecta/private-documents"),
                object_key,
            )
        return {"ok": True}

    @app.post("/api/v1/professionals/submit", status_code=202)
    def submit_professional_profile(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            profile = db.scalar(select(ProfessionalProfile).where(
                ProfessionalProfile.account_id == account.id
            ).with_for_update())
            if profile is None:
                raise HTTPException(409, "Salve seu perfil antes de enviá-lo para avaliação")
            draft = db.scalar(select(ProfileVersion).where(
                ProfileVersion.professional_id == profile.id,
                ProfileVersion.status == "draft",
            ).order_by(ProfileVersion.version_number.desc()).with_for_update())
            if draft is None:
                raise HTTPException(409, "Não há rascunho disponível para avaliação")
            documents = profile_documents_for_version(db, draft.id)
            if not documents or any(document.scan_status != "clean" for document in documents):
                raise HTTPException(409, "Envie ao menos um documento verificado antes da avaliação")
            active_requirement = db.scalar(select(ProfessionalRequirement).where(ProfessionalRequirement.profession_code == profile.profession_code, ProfessionalRequirement.active.is_(True)))
            if active_requirement is None:
                raise HTTPException(409, "A área profissional precisa de requisitos válidos antes do envio")
            requirements = dict(active_requirement.requirements or {})
            content = dict(draft.content)
            if requirements.get("requires_registration"):
                registration_fields = []
                if requirements.get("registry_name_required", True):
                    registration_fields.append("registry_name")
                if requirements.get("registry_number_required", True):
                    registration_fields.append("registry_number")
                if requirements.get("registry_state_required", True):
                    registration_fields.append("registry_state")
                if not all(str(content.get(field, "")).strip() for field in registration_fields):
                    raise HTTPException(409, "Informe os dados de registro exigidos para sua profissão")
            clean_document_types = {document.document_type for document in documents if document.scan_status == "clean"}
            evidence_document_types = {"diploma", "professional_registration", "specialty_certificate", "other"}
            if not clean_document_types.intersection(evidence_document_types):
                raise HTTPException(409, "Envie ao menos uma comprovação profissional verificada; foto de perfil não substitui diploma, registro, certificado ou outra evidência")
            missing_documents = set(requirements.get("required_document_types", [])) - clean_document_types
            if missing_documents:
                raise HTTPException(409, "Envie os documentos obrigatórios para esta área profissional")
            alternative_documents = set(requirements.get("required_document_any_of", []))
            if alternative_documents and not alternative_documents.intersection(clean_document_types):
                raise HTTPException(409, "Envie ao menos um dos tipos de comprovação aceitos para esta área profissional")
            if requirements.get("specialty_document_required") and (not content.get("specialty_registration", "").strip() or "specialty_certificate" not in clean_document_types):
                raise HTTPException(409, "Informe a qualificação e envie o documento comprobatório exigido")
            snapshot = {"profession_code": active_requirement.profession_code, "version": active_requirement.version, "label": active_requirement.label, "classification": active_requirement.classification, "requirements": requirements, "source_urls": active_requirement.source_urls}
            try:
                version = submit_profile_version(db, profile.id, content, requirements_snapshot=snapshot)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            for document in documents:
                if document.profile_version_id == draft.id:
                    document.profile_version_id = version.id
                else:
                    db.add(ProfileVersionDocumentReference(
                        profile_version_id=version.id, document_id=document.id,
                    ))
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=account.id,
                action="professional.profile_submitted", target_type="profile_version",
                target_id=str(version.id), details={"version_number": version.version_number},
            ))
            db.flush()
            return {"version_id": str(version.id), "version_number": version.version_number, "status": version.status}

    @app.get("/api/v1/admin/reviews")
    def list_pending_reviews(request: Request, page: int = 1, page_size: int = 50,
                             profession: str | None = None):
        identity = verify_dashboard_admin_request(request, "conecta:reviews:read")
        if page < 1 or page > 10000 or page_size < 1 or page_size > 100:
            raise HTTPException(422, "Página ou tamanho inválido")
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db:
            validate_profession_filter(db, profession)
            if identity is None:
                result = get_session(db, raw_session) if raw_session else None
                if result is None:
                    raise HTTPException(401, "Autenticação necessária")
                _session_row, account = result
                membership = db.scalar(select(StaffMembership).where(
                    StaffMembership.account_id == account.id, StaffMembership.active.is_(True)
                ))
                if membership is None:
                    raise HTTPException(403, "Acesso de avaliador necessário")
            query = (
                select(ProfessionalProfile, ProfileVersion)
                .join(ProfileVersion, ProfileVersion.professional_id == ProfessionalProfile.id)
                .where(ProfileVersion.status == "pending_review")
            )
            if profession is not None:
                query = query.where(ProfessionalProfile.profession_code == profession)
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            rows = db.execute(
                query.order_by(ProfileVersion.submitted_at, ProfileVersion.id)
                .offset((page - 1) * page_size).limit(page_size)
            ).all()
            results = []
            for profile, version in rows:
                docs = profile_documents_for_version(db, version.id)
                content = version.content if isinstance(version.content, dict) else {}
                requirement_snapshot = version.requirements_snapshot if isinstance(version.requirements_snapshot, dict) else {}
                automated_review = build_professional_pre_review(
                    content,
                    requirement_snapshot,
                    [{"document_type": doc.document_type, "scan_status": doc.scan_status} for doc in docs],
                )
                results.append({
                    "professional_id": str(profile.id), "version_id": str(version.id),
                    "version_number": version.version_number, "profession_code": profile.profession_code,
                    "requirements_snapshot": requirement_snapshot,
                    "automated_review": automated_review,
                    "submitted_at": version.submitted_at.isoformat() if version.submitted_at else None,
                    "public_profile": {key: content.get(key) for key in (
                        "display_name", "headline", "city", "state", "about", "education", "experience",
                        "modes", "audiences", "topics", "accepting",
                        "public_contact_whatsapp", "public_contact_consent", "public_photo_consent",
                        "registry_name", "registry_number", "registry_state", "specialty_registration",
                    ) if key in content},
                    "documents": {
                        "count": len(docs),
                        "scan_statuses": [doc.scan_status for doc in docs],
                        "items": [{"document_id": str(doc.id), "scan_status": doc.scan_status,
                                   "document_type": doc.document_type,
                                   "reused_from_approved_version": doc.profile_version_id != version.id} for doc in docs],
                    },
                })
            return {"items": results, "page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}

    @app.get("/api/v1/admin/professionals")
    def list_published_professionals_for_admin(
        request: Request, page: int = 1, page_size: int = 50,
        profession: str | None = None, status: str | None = None,
        publication: str | None = None,
    ):
        identity = verify_dashboard_admin_request(request, "conecta:reviews:read")
        if page < 1 or page > 10000 or page_size < 1 or page_size > 100:
            raise HTTPException(422, "Página ou tamanho inválido")
        if status is not None and status not in {"approved", "suspended"}:
            raise HTTPException(422, "Situação profissional inválida")
        if publication is not None and publication not in {"visible", "hidden"}:
            raise HTTPException(422, "Visibilidade inválida")
        with session_factory() as db:
            validate_profession_filter(db, profession)
            require_admin_actor(db, request, identity)
            eligible = ProfessionalProfile.professional_status.in_(["approved", "suspended"])
            commercially_eligible = select(CommercialEntitlement.id).where(
                CommercialEntitlement.professional_id == ProfessionalProfile.id,
                commercial_entitlement_accessible(datetime.now(timezone.utc)),
            ).exists()
            if profession is not None:
                eligible = and_(eligible, ProfessionalProfile.profession_code == profession)
            if status is not None:
                eligible = and_(eligible, ProfessionalProfile.professional_status == status)
            public_gate = and_(
                ProfessionalProfile.professional_status == "approved",
                ProfessionalProfile.suspended.is_(False),
                Account.status == "active", ProfileVersion.status == "approved",
                commercially_eligible,
            )
            if publication == "visible":
                eligible = and_(eligible, public_gate)
            elif publication == "hidden":
                eligible = and_(eligible, ~public_gate)
            query = (
                select(ProfessionalProfile, Account.email_normalized, ProfileVersion.content,
                       Account.status, ProfileVersion.status, commercially_eligible)
                .join(Account, Account.id == ProfessionalProfile.account_id)
                .outerjoin(ProfileVersion, and_(
                    ProfileVersion.id == ProfessionalProfile.approved_version_id,
                    ProfileVersion.professional_id == ProfessionalProfile.id,
                ))
                .where(eligible)
            )
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            rows = db.execute(
                query.order_by(ProfessionalProfile.updated_at.desc(), ProfessionalProfile.id)
                .offset((page - 1) * page_size).limit(page_size)
            ).all()
            return {"items": [{
                "professional_id": str(profile.id),
                "display_name": (content or {}).get("display_name", "Profissional") if isinstance(content, dict) else "Profissional",
                "profession_code": profile.profession_code,
                "city": (content or {}).get("city") if isinstance(content, dict) else None,
                "state": (content or {}).get("state") if isinstance(content, dict) else None,
                "email_masked": (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***",
                "professional_status": profile.professional_status,
                "suspended": bool(profile.suspended),
                "commercial_eligible": bool(commercial_ok),
                "publicly_visible": bool(
                    profile.professional_status == "approved" and not profile.suspended
                    and account_status == "active" and version_status == "approved" and commercial_ok
                ),
                "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
            } for profile, email, content, account_status, version_status, commercial_ok in rows], "page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}

    @app.post("/api/v1/admin/professionals/suspension")
    def set_professional_suspension(data: ProfessionalSuspensionInput, request: Request):
        permission = "conecta:professionals:suspend"
        identity = verify_dashboard_admin_request(request, permission)
        professional_id = uuid.UUID(data.professional_id)
        with session_factory() as db, db.begin():
            if identity is None:
                raw_session = request.cookies.get("conecta_session", "")
                session_result = get_session(db, raw_session) if raw_session else None
                if session_result is None:
                    raise HTTPException(401, "Autenticação necessária")
                session_row, _account = session_result
                if not check_csrf(
                    session_row, request.cookies.get("conecta_csrf", ""),
                    request.headers.get("x-csrf-token", ""),
                ):
                    raise HTTPException(403, "Token CSRF inválido")
            actor, request_id = require_admin_actor(db, request, identity)
            if request_id:
                record_dashboard_admin_request(db, (actor, request_id), permission)
            profile = db.get(ProfessionalProfile, professional_id)
            if profile is None:
                raise HTTPException(404, "Profissional não encontrado")
            if data.suspended:
                if profile.professional_status not in {"approved", "suspended"}:
                    raise HTTPException(409, "Somente um perfil aprovado pode ser suspenso")
                next_status = "suspended"
            else:
                if profile.approved_version_id is None:
                    raise HTTPException(409, "O perfil não possui uma versão aprovada para reativação")
                if profile.professional_status not in {"approved", "suspended"}:
                    raise HTTPException(409, "Somente um perfil aprovado pode ser reativado")
                next_status = "approved"
            previous = profile.professional_status
            profile.professional_status = next_status
            profile.suspended = data.suspended
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=None,
                action="professional.suspended" if data.suspended else "professional.reactivated",
                target_type="professional_profile", target_id=str(profile.id),
                details={
                    "previous_status": previous, "next_status": next_status, "reason": data.reason,
                    "dashboard_actor_id": actor, "dashboard_request_id": request_id,
                },
            ))
            return {"professional_id": str(profile.id), "professional_status": next_status, "suspended": data.suspended}

    @app.post("/api/v1/admin/reviews/decision")
    def decide_pending_review(data: ReviewDecisionInput, request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:reviews:write")
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        professional_id = uuid.UUID(data.professional_id)
        version_id = uuid.UUID(data.version_id)
        with session_factory() as db, db.begin():
            if identity is None:
                result = get_session(db, raw_session) if raw_session else None
                if result is None:
                    raise HTTPException(401, "Autenticação necessária")
                session_row, reviewer = result
                if not check_csrf(session_row, csrf_cookie, csrf_header):
                    raise HTTPException(403, "Token CSRF inválido")
                reviewer_account_id = reviewer.id
                reviewer_dashboard_actor_id = None
                reviewer_role_override = None
                reviewer_dashboard_conecta_account = None
            else:
                reviewer_dashboard_actor_id = record_dashboard_admin_request(db, identity, "conecta:reviews:write")
                reviewer_account_id = None
                reviewer_role_override = "dashboard_reviewer"
                reviewer_dashboard_conecta_account = request.headers.get(
                    "x-conecta-dashboard-reviewer-conecta-account", ""
                ).strip()
            docs = [doc.scan_status for doc in profile_documents_for_version(db, version_id)]
            if data.decision == "approved" and (
                not docs or any(scan_status != "clean" for scan_status in docs)
            ):
                raise HTTPException(409, "Aprovação exige documentos verificados")
            try:
                version = decide_profile_version(
                    db, professional_id=professional_id, version_id=version_id,
                    reviewer_account_id=reviewer_account_id,
                    reviewer_dashboard_actor_id=reviewer_dashboard_actor_id,
                    reviewer_role_override=reviewer_role_override,
                    reviewer_dashboard_conecta_account=reviewer_dashboard_conecta_account,
                    decision=data.decision, reason=data.reason,
                )
            except PermissionError:
                raise HTTPException(403, "Acesso de avaliador necessário") from None
            except LookupError:
                raise HTTPException(404, "Versão pendente não encontrada") from None
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=reviewer_account_id,
                action="professional.review_decided", target_type="profile_version",
                target_id=str(version.id), details={
                    "decision": data.decision, "reviewer_role": reviewer_role_override or "human",
                    "dashboard_actor_id": reviewer_dashboard_actor_id,
                    "dashboard_request_id": identity[1] if identity else None,
                    "reason": data.reason,
                },
            ))
            return {"version_id": str(version.id), "status": version.status, "decision": data.decision}

    @app.get("/api/v1/admin/service-reviews")
    def list_service_review_queue(request: Request, page: int = 1):
        identity = verify_dashboard_admin_request(request, "conecta:reviews:read")
        if page < 1 or page > 10000:
            raise HTTPException(422, "Página inválida")
        with session_factory() as db:
            require_admin_actor(db, request, identity)
            page_size = 50
            query = (
                select(ServiceReview, ProfessionalProfile, ProfileVersion, Account.email_normalized, ServiceReviewInvitation.service_completed_at)
                .join(ProfessionalProfile, ProfessionalProfile.id == ServiceReview.professional_id)
                .join(ProfileVersion, and_(ProfileVersion.id == ProfessionalProfile.approved_version_id, ProfileVersion.professional_id == ProfessionalProfile.id))
                .join(Account, Account.id == ServiceReview.reviewer_account_id)
                .join(ServiceReviewInvitation, ServiceReviewInvitation.id == ServiceReview.invitation_id)
                .where(ServiceReview.status == "pending_review")
                .order_by(ServiceReview.submitted_at, ServiceReview.id)
            )
            total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
            rows = db.execute(query.offset((page - 1) * page_size).limit(page_size)).all()
            items = []
            for review, profile, version, email, service_completed_at in rows:
                content = version.content if isinstance(version.content, dict) else {}
                masked = (email[:1] + "***@" + email.split("@", 1)[1]) if "@" in email else "***"
                items.append({
                    "review_id": str(review.id), "stars": review.stars,
                    "professional_id": str(profile.id),
                    "professional_name": content.get("display_name", "Profissional"),
                    "profession_code": profile.profession_code,
                    "reviewer_email_masked": masked,
                    "service_completed_at": service_completed_at.isoformat(),
                    "service_recipient_confirmed": bool(review.service_recipient_confirmed),
                    "submitted_at": review.submitted_at.isoformat(),
                })
            return {"items": items, "page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size), "public_visibility": "private_until_professional_policy_approval"}

    @app.post("/api/v1/admin/service-reviews/decision")
    def decide_service_review(data: ServiceReviewDecisionInput, request: Request):
        permission = "conecta:reviews:write"
        identity = verify_dashboard_admin_request(request, permission)
        raw_session = request.cookies.get("conecta_session", "")
        with session_factory() as db, db.begin():
            reviewer_id = None
            dashboard_actor_id = None
            if identity is None:
                result = get_session(db, raw_session) if raw_session else None
                if result is None:
                    raise HTTPException(401, "Autenticação necessária")
                session_row, staff_account = result
                if not check_csrf(session_row, request.cookies.get("conecta_csrf", ""), request.headers.get("x-csrf-token", "")):
                    raise HTTPException(403, "Token CSRF inválido")
                membership = db.scalar(select(StaffMembership).where(
                    StaffMembership.account_id == staff_account.id, StaffMembership.active.is_(True)
                ))
                if membership is None:
                    raise HTTPException(403, "Acesso de avaliador necessário")
                dashboard_actor_id = str(staff_account.id)
                reviewer_id = staff_account.id
            else:
                dashboard_actor_id = record_dashboard_admin_request(db, identity, permission)
            review = db.scalar(select(ServiceReview).where(
                ServiceReview.id == uuid.UUID(data.review_id),
                ServiceReview.status == "pending_review",
                ServiceReview.email_verified_at.is_not(None),
            ).with_for_update())
            if review is None:
                raise HTTPException(404, "Avaliação pendente não encontrada")
            target = db.get(ProfessionalProfile, review.professional_id)
            if target is None or target.account_id == review.reviewer_account_id:
                raise HTTPException(409, "Avaliação não pode ser aprovada")
            if identity is not None:
                attested = request.headers.get("x-conecta-dashboard-reviewer-conecta-account", "").strip()
                actor_id = identity[0]
                if (attested in {str(target.account_id), str(review.reviewer_account_id)}
                        or actor_id in {str(target.account_id), str(review.reviewer_account_id)}):
                    raise HTTPException(403, "Conflito de interesse na moderação")
            elif reviewer_id in {target.account_id, review.reviewer_account_id}:
                raise HTTPException(403, "Conflito de interesse na moderação")
            if data.decision == "approved" and not review.service_recipient_confirmed:
                raise HTTPException(409, "O avaliador precisa confirmar que recebeu o atendimento")
            if data.decision == "approved":
                try:
                    award_points_for_event(db, account_id=review.reviewer_account_id, event_key="review.submitted", source_reference=str(review.id), at=datetime.now(timezone.utc))
                    evaluate_badges_for_event(db, account_id=review.reviewer_account_id, event_key="review.submitted", source_reference=str(review.id), at=datetime.now(timezone.utc))
                    award_points_for_event(db, account_id=target.account_id, event_key="review.received", source_reference=str(review.id), multiplier=review.stars, context={"professional_id": str(target.id), "stars": review.stars}, at=datetime.now(timezone.utc))
                    evaluate_badges_for_event(db, account_id=target.account_id, event_key="review.received", source_reference=str(review.id), at=datetime.now(timezone.utc))
                except LookupError:
                    raise HTTPException(409, "Publique regras de pontos para avaliações antes de aprovar") from None
                except ValueError:
                    raise HTTPException(409, "A regra publicada para avaliações está inválida") from None
            review.status = data.decision
            review.moderator_actor_id = dashboard_actor_id
            review.moderation_reason = data.reason or None
            review.decided_at = datetime.now(timezone.utc)
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=reviewer_id,
                action="service_review.moderated", target_type="service_review", target_id=str(review.id),
                details={"decision": data.decision, "stars": review.stars, "dashboard_actor_id": dashboard_actor_id, "reason": data.reason or None, "public_visibility": "private"},
            ))
            return {"review_id": str(review.id), "status": review.status, "points_awarded": data.decision == "approved", "public": False}

    @app.get("/api/v1/admin/documents/{document_id}")
    def download_review_document(document_id: str, request: Request):
        identity = verify_dashboard_admin_request(request, "conecta:reviews:read")
        raw_session = request.cookies.get("conecta_session", "")
        try:
            parsed_document_id = uuid.UUID(document_id)
        except ValueError:
            raise HTTPException(404, "Documento não encontrado") from None
        with session_factory() as db, db.begin():
            reviewer_id = None
            dashboard_actor_id = None
            if identity is None:
                result = get_session(db, raw_session) if raw_session else None
                if result is None:
                    raise HTTPException(401, "Autenticação necessária")
                _session_row, reviewer = result
                membership = db.scalar(select(StaffMembership).where(
                    StaffMembership.account_id == reviewer.id, StaffMembership.active.is_(True)
                ))
                if membership is None:
                    raise HTTPException(403, "Acesso de avaliador necessário")
                reviewer_id = reviewer.id
            else:
                dashboard_actor_id = identity[0]
            document = db.get(ProfessionalDocument, parsed_document_id)
            if document is None:
                raise HTTPException(404, "Documento não encontrado")
            if document.scan_status != "clean":
                raise HTTPException(409, "Documento ainda não passou pela verificação antivírus")
            if not re.fullmatch(r"[a-f0-9]{32}", document.object_key):
                raise HTTPException(404, "Documento não encontrado")
            root = Path(os.getenv(
                "CONECTA_DOCUMENT_STORAGE", "/var/lib/vivaion-conecta/private-documents"
            ))
            try:
                if root.is_symlink():
                    raise OSError("unsafe storage root")
                resolved_root = root.resolve(strict=True)
                candidate = resolved_root / document.object_key
                if candidate.is_symlink():
                    raise HTTPException(404, "Documento não encontrado")
                path = candidate.resolve(strict=True)
            except OSError:
                raise HTTPException(404, "Documento não encontrado") from None
            if path != candidate or path.parent != resolved_root or not path.is_file():
                raise HTTPException(404, "Documento não encontrado")
            try:
                if path.stat().st_size != document.size_bytes or not 0 < document.size_bytes <= MAX_DOCUMENT_BYTES:
                    raise HTTPException(409, "O arquivo não corresponde ao documento verificado")
                with path.open("rb") as source:
                    verified_bytes = source.read(MAX_DOCUMENT_BYTES + 1)
            except OSError:
                raise HTTPException(404, "Documento não encontrado") from None
            if len(verified_bytes) != document.size_bytes or hashlib.sha256(verified_bytes).hexdigest() != document.sha256:
                raise HTTPException(409, "O arquivo não corresponde ao documento verificado")
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=reviewer_id,
                action="professional.document_downloaded", target_type="professional_document",
                target_id=str(document.id), details={"dashboard_actor_id": dashboard_actor_id},
            ))
            media_type = document.media_type
        # Send the verified bytes, not a path that could change after the hash check.
        return Response(verified_bytes, media_type=media_type, headers={
            "Content-Disposition": f'attachment; filename="documento-{parsed_document_id}.bin"',
            "Cache-Control": "no-store",
        })

    @app.post("/api/v1/admin/documents/{document_id}/rescan")
    def rescan_review_document(document_id: str, request: Request):
        permission = "conecta:reviews:write"
        identity = verify_dashboard_admin_request(request, permission)
        raw_session = request.cookies.get("conecta_session", "")
        try:
            parsed_document_id = uuid.UUID(document_id)
        except ValueError:
            raise HTTPException(404, "Documento não encontrado") from None
        with session_factory() as db, db.begin():
            reviewer_id = None
            dashboard_actor_id = None
            if identity is None:
                result = get_session(db, raw_session) if raw_session else None
                if result is None:
                    raise HTTPException(401, "Autenticação necessária")
                session_row, reviewer = result
                if not check_csrf(session_row, request.cookies.get("conecta_csrf", ""), request.headers.get("x-csrf-token", "")):
                    raise HTTPException(403, "Token CSRF inválido")
                membership = db.scalar(select(StaffMembership).where(
                    StaffMembership.account_id == reviewer.id, StaffMembership.active.is_(True)
                ))
                if membership is None:
                    raise HTTPException(403, "Acesso de avaliador necessário")
                reviewer_id = reviewer.id
            else:
                dashboard_actor_id = record_dashboard_admin_request(db, identity, permission)

            document = db.scalar(select(ProfessionalDocument).where(
                ProfessionalDocument.id == parsed_document_id
            ).with_for_update())
            if document is None:
                raise HTTPException(404, "Documento não encontrado")
            if document.scan_status != "quarantined":
                raise HTTPException(409, "Somente documentos em quarentena podem ser reanalisados")
            if not re.fullmatch(r"[a-f0-9]{32}", document.object_key) or not re.fullmatch(r"[a-f0-9]{64}", document.sha256):
                raise HTTPException(404, "Documento não encontrado")

            root = Path(os.getenv("CONECTA_DOCUMENT_STORAGE", "/var/lib/vivaion-conecta/private-documents"))
            try:
                if root.is_symlink():
                    raise OSError("unsafe storage root")
                resolved_root = root.resolve(strict=True)
                candidate = resolved_root / document.object_key
                if candidate.is_symlink():
                    raise OSError("unsafe document path")
                path = candidate.resolve(strict=True)
            except OSError:
                raise HTTPException(404, "Documento não encontrado") from None
            if path != candidate or path.parent != resolved_root or not path.is_file():
                raise HTTPException(404, "Documento não encontrado")
            if path.stat().st_size != document.size_bytes or path.stat().st_size > MAX_DOCUMENT_BYTES:
                raise HTTPException(409, "O arquivo não corresponde ao documento armazenado")

            stored_hash = document.sha256
            if hashlib.sha256(path.read_bytes()).hexdigest() != stored_hash:
                scan_status = "quarantined"
                outcome = "integrity_mismatch"
            else:
                scan_status = scan_private_file(path)
                # Refuse to release a file if it changed while the scanner was reading it.
                if hashlib.sha256(path.read_bytes()).hexdigest() != stored_hash:
                    scan_status = "quarantined"
                    outcome = "integrity_mismatch"
                elif scan_status == "quarantined":
                    outcome = "scanner_unavailable_or_failed"
                else:
                    outcome = "scanned"
            if scan_status not in {"clean", "rejected", "quarantined"}:
                scan_status = "quarantined"
                outcome = "scanner_error"
            document.scan_status = scan_status
            db.add(AuditEvent(
                id=uuid.uuid4(), actor_account_id=reviewer_id,
                action="professional.document_rescanned", target_type="professional_document",
                target_id=str(document.id), details={
                    "dashboard_actor_id": dashboard_actor_id,
                    "dashboard_request_id": identity[1] if identity else None,
                    "result": scan_status,
                    "outcome": outcome,
                    "integrity_verified": outcome != "integrity_mismatch",
                },
            ))
            return {"document_id": str(document.id), "scan_status": scan_status, "outcome": outcome}

    @app.post("/api/v1/auth/backchannel-logout")
    async def vivaion_backchannel_logout(request: Request):
        settings = request.app.state.vivaion_oidc_settings
        if settings is None:
            raise HTTPException(503, "Logout OIDC não configurado")
        raw_body = await request.body()
        if len(raw_body) > 8192:
            raise HTTPException(413, "Corpo muito grande")
        try:
            from urllib.parse import parse_qs
            fields = parse_qs(raw_body.decode("ascii"), keep_blank_values=True, strict_parsing=True)
            tokens = fields.get("logout_token", [])
            if len(fields) != 1 or len(tokens) != 1 or not tokens[0] or len(tokens[0]) > 7000:
                raise ValueError("LOGOUT_FORM_INVALID")
            claims = verify_vivaion_logout_token(
                tokens[0], issuer=settings.issuer, client_id=settings.client_id, allow_loopback_http=settings.allow_loopback_http,
            )
        except VivaionLogoutJwksUnavailable:
            raise HTTPException(503, "Logout temporariamente indisponível") from None
        except Exception:
            raise HTTPException(400, "Logout Token inválido") from None

        digest = hashlib.sha256(str(claims["jti"]).encode("utf-8")).hexdigest()
        expires_at = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
        now = datetime.now(timezone.utc)
        try:
            with session_factory() as db, db.begin():
                if db.get(VivaionLogoutEvent, digest) is None:
                    db.add(VivaionLogoutEvent(jti_sha256=digest, expires_at=expires_at))
                    db.flush()
                    account_ids = db.scalars(select(ExternalIdentity.account_id).where(
                        ExternalIdentity.issuer == settings.issuer,
                        ExternalIdentity.subject == claims["sub"],
                    )).all()
                    if account_ids:
                        db.execute(
                            update(AccountSession)
                            .where(AccountSession.account_id.in_(account_ids), AccountSession.revoked_at.is_(None))
                            .values(revoked_at=now)
                        )
        except Exception as exc:
            logger.warning("Vivaion back-channel logout persistence failed (%s)", type(exc).__name__)
            raise HTTPException(503, "Logout temporariamente indisponível") from None
        return Response(status_code=204)

    @app.post("/api/v1/auth/logout")
    def logout(request: Request):
        raw_session = request.cookies.get("conecta_session", "")
        csrf_cookie = request.cookies.get("conecta_csrf", "")
        csrf_header = request.headers.get("x-csrf-token", "")
        settings = request.app.state.vivaion_oidc_settings
        logout_url = None
        with session_factory() as db, db.begin():
            result = get_session(db, raw_session) if raw_session else None
            if result is None:
                raise HTTPException(401, "Autenticação necessária")
            session_row, account = result
            if not check_csrf(session_row, csrf_cookie, csrf_header):
                raise HTTPException(403, "Token CSRF inválido")
            identity_linked = settings is not None and db.scalar(select(ExternalIdentity.id).where(
                ExternalIdentity.account_id == account.id,
                ExternalIdentity.issuer == settings.issuer,
                ExternalIdentity.provider == "vivaion_oidc",
            ).limit(1)) is not None
            session_row.revoked_at = session_row.revoked_at or datetime.now(timezone.utc)
            if identity_linked:
                state = secrets.token_urlsafe(32)
                request.session.clear()
                request.session["vivaion_logout_state"] = state
                logout_url = settings.issuer + "/logout?" + urlencode({
                    "client_id": settings.client_id,
                    "post_logout_redirect_uri": settings.post_logout_redirect_uri,
                    "state": state,
                })
        result = {"ok": True}
        if logout_url:
            result["logout_url"] = logout_url
        response = JSONResponse(result)
        response.delete_cookie("conecta_session", path="/", httponly=True, secure=secure, samesite="lax")
        response.delete_cookie("conecta_csrf", path="/", httponly=False, secure=secure, samesite="lax")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/api/v1/auth/vivaion/logout-callback")
    def vivaion_logout_callback(request: Request):
        if request.app.state.vivaion_oidc_settings is None:
            raise HTTPException(503, "Logout OIDC não configurado")
        expected_state = request.session.get("vivaion_logout_state")
        supplied_state = request.query_params.get("state", "")
        if (not isinstance(expected_state, str) or not expected_state or len(expected_state) > 512
                or not supplied_state or len(supplied_state) > 512
                or not hmac.compare_digest(expected_state, supplied_state)):
            raise HTTPException(400, "Estado de logout inválido")
        request.session.clear()
        response = RedirectResponse(web_redirect_path("/"), status_code=303)
        response.delete_cookie("conecta_session", path="/", httponly=True, secure=secure, samesite="lax")
        response.delete_cookie("conecta_csrf", path="/", httponly=False, secure=secure, samesite="lax")
        response.delete_cookie("vivaion_oidc_flow", path="/")
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    return app
