import pytest

from app.professionals import (
    CommercialStatus,
    Professional,
    ProfessionalStatus,
    VersionStatus,
    public_profile_payload,
)


def approved_professional():
    person = Professional("account-1")
    submitted = person.submit_version({"headline": "Aprovado"})
    person.decide(
        version_number=submitted.number,
        reviewer_id="reviewer-1",
        reviewer_role="reviewer",
        approved=True,
        reason="Documentos conferidos",
        decided_at="2026-11-11T12:00:00Z",
    )
    person.commercial_status = CommercialStatus.SUBSCRIPTION_ACTIVE
    return person


def test_profile_is_not_public_before_professional_and_commercial_approval():
    person = Professional("account-1")
    submitted = person.submit_version({"headline": "Pendente"})
    person.decide(
        version_number=submitted.number,
        reviewer_id="reviewer-1",
        reviewer_role="reviewer",
        approved=True,
        reason="Conferido",
        decided_at="2026-11-11T12:00:00Z",
    )
    assert person.professional_status == ProfessionalStatus.APPROVED
    assert public_profile_payload(person) is None
    person.commercial_status = CommercialStatus.EXEMPTION_ACTIVE
    assert public_profile_payload(person) == {"headline": "Pendente"}


def test_pending_update_does_not_replace_approved_public_version():
    person = approved_professional()
    update = person.submit_version({"headline": "Nova apresentação"})
    assert update.status == VersionStatus.PENDING_REVIEW
    assert public_profile_payload(person) == {"headline": "Aprovado"}


def test_rejected_update_preserves_approved_public_version_and_audit_reason():
    person = approved_professional()
    update = person.submit_version({"headline": "Alteração rejeitada"})
    person.decide(
        version_number=update.number,
        reviewer_id="reviewer-2",
        reviewer_role="reviewer",
        approved=False,
        reason="Ajustar a descrição da qualificação",
        decided_at="2026-11-11T13:00:00Z",
    )
    assert update.decision.reviewer_id == "reviewer-2"
    assert update.decision.reason == "Ajustar a descrição da qualificação"
    assert public_profile_payload(person) == {"headline": "Aprovado"}


def test_expired_commercial_status_and_suspension_hide_profile():
    person = approved_professional()
    person.commercial_status = CommercialStatus.EXPIRED
    assert public_profile_payload(person) is None
    person.commercial_status = CommercialStatus.SUBSCRIPTION_ACTIVE
    person.suspend()
    assert person.professional_status == ProfessionalStatus.SUSPENDED
    assert public_profile_payload(person) is None


def test_only_pending_versions_can_be_decided():
    person = approved_professional()
    with pytest.raises(ValueError, match="pending version"):
        person.decide(
            version_number=1,
            reviewer_id="reviewer-1",
            reviewer_role="reviewer",
            approved=True,
            reason="Segunda decisão inválida",
            decided_at="2026-11-11T14:00:00Z",
        )


def test_audit_fields_are_required_for_human_decision():
    person = Professional("account-1")
    pending = person.submit_version({"headline": "Perfil"})
    with pytest.raises(ValueError, match="required"):
        person.decide(
            version_number=pending.number,
            reviewer_id="",
            reviewer_role="reviewer",
            approved=True,
            reason="Ok",
            decided_at="2026-11-11T14:00:00Z",
        )


def test_only_one_pending_version_can_be_open():
    person = Professional("account-1")
    person.submit_version({"headline": "V1"})
    with pytest.raises(ValueError, match="already awaiting review"):
        person.submit_version({"headline": "V2"})


def test_automated_actor_cannot_make_review_decision():
    person = Professional("account-1")
    pending = person.submit_version({"headline": "Perfil"})
    with pytest.raises(ValueError, match="human reviewer role"):
        person.decide(
            version_number=pending.number,
            reviewer_id="automation",
            reviewer_role="ai",
            approved=True,
            reason="Classificador sugeriu aprovacao",
            decided_at="2026-11-11T15:00:00Z",
        )
