from app.services.professional_review_checks import build_professional_pre_review


def test_complete_profile_is_ready_for_human_review_not_auto_approved():
    result = build_professional_pre_review(
        {"registry_name": "CRP", "registry_number": "12345", "registry_state": "PR"},
        {"version": 2, "source_urls": ["https://example.org/registry"], "requirements": {
            "requires_registration": True,
            "required_document_types": ["diploma", "professional_registration"],
        }},
        [
            {"document_type": "diploma", "scan_status": "clean"},
            {"document_type": "professional_registration", "scan_status": "clean"},
        ],
    )
    assert result["status"] == "ready_for_human_review"
    assert result["requires_human_decision"] is True
    assert result["automatic_approval"] is False
    assert result["external_registry_review"] == "human_required"
    assert all(item["status"] == "pass" for item in result["checks"])


def test_missing_documents_or_registration_fields_require_correction():
    result = build_professional_pre_review(
        {"registry_name": "CRP"},
        {"requirements": {"requires_registration": True, "required_document_types": ["professional_registration"]}},
        [{"document_type": "profile_photo", "scan_status": "clean"}],
    )
    assert result["status"] == "needs_correction"
    assert result["automatic_approval"] is False
    assert {item["key"] for item in result["checks"] if item["status"] == "fail"} >= {
        "professional_evidence", "required_documents", "registration_fields",
    }


def test_quarantined_required_document_waits_for_scan():
    result = build_professional_pre_review(
        {"registry_name": "CRP", "registry_number": "12345", "registry_state": "PR"},
        {"requirements": {"requires_registration": True, "required_document_types": ["professional_registration"]}},
        [{"document_type": "professional_registration", "scan_status": "quarantined"}],
    )
    assert result["status"] == "awaiting_security_scan"
    assert result["requires_human_decision"] is True


def test_one_of_professional_evidence_options_requires_any_clean_allowed_document():
    snapshot = {"requirements": {"required_document_any_of": ["diploma", "specialty_certificate", "other"]}}
    missing = build_professional_pre_review({}, snapshot, [{"document_type": "profile_photo", "scan_status": "clean"}])
    check = next(item for item in missing["checks"] if item["key"] == "alternative_documents")
    assert check["status"] == "fail"

    quarantined = build_professional_pre_review({}, snapshot, [{"document_type": "diploma", "scan_status": "quarantined"}])
    check = next(item for item in quarantined["checks"] if item["key"] == "alternative_documents")
    assert check["status"] == "waiting"

    verified = build_professional_pre_review({}, snapshot, [{"document_type": "specialty_certificate", "scan_status": "clean"}])
    check = next(item for item in verified["checks"] if item["key"] == "alternative_documents")
    assert check["status"] == "pass"
    assert verified["requires_human_decision"] is True
    assert verified["automatic_approval"] is False


def test_specialty_requirement_needs_both_text_and_clean_certificate():
    result = build_professional_pre_review(
        {"specialty_registration": "Psiquiatria"},
        {"requirements": {"required_document_types": ["specialty_certificate"], "specialty_document_required": True}},
        [{"document_type": "specialty_certificate", "scan_status": "clean"}],
    )
    assert result["status"] == "ready_for_human_review"
    specialty = next(item for item in result["checks"] if item["key"] == "specialty_evidence")
    assert specialty["status"] == "pass"
