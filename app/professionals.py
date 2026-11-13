"""Professional profile lifecycle and publication policy.

This module contains rules shared by API and admin workflows. It has no
 database or framework dependency so those rules can be exercised independently
 before the production PostgreSQL repository is introduced.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ProfessionalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUSPENDED = "suspended"


class CommercialStatus(StrEnum):
    PAYMENT_PENDING = "payment_pending"
    SUBSCRIPTION_ACTIVE = "subscription_active"
    EXEMPTION_ACTIVE = "exemption_active"
    EXPIRED = "expired"


class VersionStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ReviewDecision:
    reviewer_id: str
    reviewer_role: str
    decision: str
    reason: str
    decided_at: str


@dataclass
class ProfileVersion:
    number: int
    content: dict[str, Any]
    status: VersionStatus = VersionStatus.DRAFT
    decision: ReviewDecision | None = None


@dataclass
class Professional:
    """In-memory aggregate; persistence is supplied by a repository adapter."""

    account_id: str
    professional_status: ProfessionalStatus = ProfessionalStatus.PENDING
    commercial_status: CommercialStatus = CommercialStatus.PAYMENT_PENDING
    suspended: bool = False
    versions: list[ProfileVersion] = field(default_factory=list)
    approved_version: int | None = None

    @property
    def pending_version(self) -> ProfileVersion | None:
        return next((v for v in reversed(self.versions)
                    if v.status == VersionStatus.PENDING_REVIEW), None)

    @property
    def public_version(self) -> ProfileVersion | None:
        if not self.is_publishable or self.approved_version is None:
            return None
        return next((v for v in self.versions
                     if v.number == self.approved_version and
                     v.status == VersionStatus.APPROVED), None)

    @property
    def is_publishable(self) -> bool:
        return (self.professional_status == ProfessionalStatus.APPROVED
                and self.commercial_status in {
                    CommercialStatus.SUBSCRIPTION_ACTIVE,
                    CommercialStatus.EXEMPTION_ACTIVE,
                }
                and not self.suspended)

    def submit_version(self, content: dict[str, Any]) -> ProfileVersion:
        if self.pending_version is not None:
            raise ValueError("A profile version is already awaiting review")
        number = max((v.number for v in self.versions), default=0) + 1
        version = ProfileVersion(number, deepcopy(content), VersionStatus.PENDING_REVIEW)
        self.versions.append(version)
        if self.approved_version is None:
            self.professional_status = ProfessionalStatus.PENDING
        return version

    def decide(self, *, version_number: int, reviewer_id: str, reviewer_role: str,
               approved: bool, reason: str, decided_at: str) -> ProfileVersion:
        version = next((v for v in self.versions if v.number == version_number), None)
        if version is None or version.status != VersionStatus.PENDING_REVIEW:
            raise ValueError("Only a pending version can be reviewed")
        if reviewer_role not in {"reviewer", "admin"}:
            raise ValueError("A human reviewer role is required")
        if not reviewer_id.strip() or not reason.strip() or not decided_at.strip():
            raise ValueError("Reviewer, reason and timestamp are required")
        version.decision = ReviewDecision(
            reviewer_id=reviewer_id,
            reviewer_role=reviewer_role,
            decision="approved" if approved else "rejected",
            reason=reason.strip(),
            decided_at=decided_at,
        )
        if approved:
            version.status = VersionStatus.APPROVED
            self.approved_version = version.number
            self.professional_status = (ProfessionalStatus.SUSPENDED if self.suspended
                                        else ProfessionalStatus.APPROVED)
        else:
            version.status = VersionStatus.REJECTED
            # Rejecting an update does not unpublish the last approved version.
            if self.approved_version is None:
                self.professional_status = ProfessionalStatus.REJECTED
        return version

    def suspend(self) -> None:
        self.suspended = True
        self.professional_status = ProfessionalStatus.SUSPENDED

    def reinstate(self) -> None:
        if self.approved_version is None:
            raise ValueError("A professional without an approved version cannot be reinstated")
        self.suspended = False
        self.professional_status = ProfessionalStatus.APPROVED


def public_profile_payload(professional: Professional) -> dict[str, Any] | None:
    """Return only the approved snapshot when every publication gate is open."""
    version = professional.public_version
    return deepcopy(version.content) if version is not None else None
