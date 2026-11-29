from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from app.product_app import ProfessionalRequirementInput


def payload(**overrides):
    value = {
        "profession_code": "psicologia",
        "label": "Psicologia",
        "classification": "regulated_profession",
        "council_name": "Conselho Regional de Psicologia",
        "requires_registration": True,
        "required_document_types": ["professional_registration"],
        "guidance": "Conferir formação e inscrição ativa no conselho competente.",
        "source_urls": ["https://example.org/norma"],
    }
    value.update(overrides)
    return value


def test_legacy_professional_requirement_payload_remains_readable():
    assert ProfessionalRequirementInput(**payload()).sources_checked_on is None


def test_source_verification_metadata_requires_date_and_jurisdiction_together():
    with pytest.raises(ValidationError):
        ProfessionalRequirementInput(**payload(sources_checked_on=date.today().isoformat()))
    with pytest.raises(ValidationError):
        ProfessionalRequirementInput(**payload(source_jurisdiction="Brasil · federal"))


def test_source_verification_metadata_accepts_current_date_and_jurisdiction():
    item = ProfessionalRequirementInput(**payload(
        sources_checked_on=date.today().isoformat(),
        source_jurisdiction="Brasil · federal",
    ))
    assert item.source_jurisdiction == "Brasil · federal"


def test_source_verification_metadata_rejects_future_dates():
    future = (date.today() + timedelta(days=1)).isoformat()
    with pytest.raises(ValidationError):
        ProfessionalRequirementInput(**payload(
            sources_checked_on=future,
            source_jurisdiction="Brasil · federal",
        ))
