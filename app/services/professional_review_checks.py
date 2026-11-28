"""Deterministic pre-review checks; never replace human professional approval."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


EVIDENCE_TYPES = {"diploma", "professional_registration", "specialty_certificate", "other"}
VALID_DOCUMENT_TYPES = EVIDENCE_TYPES | {"profile_photo"}


def build_professional_pre_review(
    content: Mapping[str, Any] | None,
    requirements_snapshot: Mapping[str, Any] | None,
    documents: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Summarize completeness and file-scan state for an administrator.

    This performs only deterministic checks against the submitted snapshot. It
    does not verify an external registry, assess professional competence, or
    approve/reject a profile; every profile still requires a human decision.
    """
    content = content if isinstance(content, Mapping) else {}
    snapshot = requirements_snapshot if isinstance(requirements_snapshot, Mapping) else {}
    requirements = snapshot.get("requirements")
    requirements = requirements if isinstance(requirements, Mapping) else {}
    safe_documents = [doc for doc in documents if isinstance(doc, Mapping)]
    document_types = {
        str(doc.get("document_type", "")).strip()
        for doc in safe_documents
        if str(doc.get("document_type", "")).strip() in VALID_DOCUMENT_TYPES
    }
    clean_types = {
        str(doc.get("document_type", "")).strip()
        for doc in safe_documents
        if doc.get("scan_status") == "clean"
        and str(doc.get("document_type", "")).strip() in VALID_DOCUMENT_TYPES
    }
    scan_states = {str(doc.get("scan_status", "")).strip().lower() for doc in safe_documents}
    checks: list[dict[str, str]] = []

    def add(key: str, label: str, status: str, detail: str) -> None:
        checks.append({"key": key, "label": label, "status": status, "detail": detail})

    if not safe_documents:
        add("documents", "Documentos profissionais", "fail", "Nenhum arquivo foi enviado para esta versão.")
    elif "rejected" in scan_states:
        add("documents", "Verificação dos arquivos", "fail", "Há arquivo bloqueado pela verificação de segurança.")
    elif scan_states != {"clean"}:
        add("documents", "Verificação dos arquivos", "waiting", "Aguarde a verificação de segurança de todos os arquivos.")
    else:
        add("documents", "Verificação dos arquivos", "pass", "Todos os arquivos desta versão passaram pela verificação de segurança.")

    if clean_types.intersection(EVIDENCE_TYPES):
        add("professional_evidence", "Comprovação profissional", "pass", "Há ao menos um documento profissional verificado.")
    elif document_types.intersection(EVIDENCE_TYPES):
        add("professional_evidence", "Comprovação profissional", "waiting", "A comprovação foi enviada e aguarda verificação de segurança.")
    else:
        add("professional_evidence", "Comprovação profissional", "fail", "É necessária uma comprovação profissional; foto de perfil não substitui documento.")

    required_docs = requirements.get("required_document_types", [])
    required_docs = [str(item) for item in required_docs] if isinstance(required_docs, list) else []
    missing_docs = sorted(set(required_docs) - document_types)
    unverified_required_docs = sorted((set(required_docs) & document_types) - clean_types)
    if missing_docs:
        add("required_documents", "Documentos exigidos pela profissão", "fail", "Faltam: " + ", ".join(missing_docs) + ".")
    elif unverified_required_docs:
        add("required_documents", "Documentos exigidos pela profissão", "waiting", "Aguardam verificação: " + ", ".join(unverified_required_docs) + ".")
    elif required_docs:
        add("required_documents", "Documentos exigidos pela profissão", "pass", "Todos os tipos de documento exigidos estão verificados.")
    else:
        add("required_documents", "Documentos exigidos pela profissão", "pass", "A regra vigente não exige tipos adicionais de documento.")

    any_of_docs = requirements.get("required_document_any_of", [])
    any_of_docs = [str(item) for item in any_of_docs] if isinstance(any_of_docs, list) else []
    if any_of_docs:
        present_options = set(any_of_docs).intersection(document_types)
        clean_options = set(any_of_docs).intersection(clean_types)
        if not present_options:
            add("alternative_documents", "Comprovação por uma das vias aceitas", "fail", "Envie ao menos um destes tipos: " + ", ".join(any_of_docs) + ".")
        elif not clean_options:
            add("alternative_documents", "Comprovação por uma das vias aceitas", "waiting", "A comprovação escolhida aguarda verificação de segurança.")
        else:
            add("alternative_documents", "Comprovação por uma das vias aceitas", "pass", "Há uma comprovação de uma das vias aceitas verificada.")

    if requirements.get("requires_registration"):
        required_fields = []
        if requirements.get("registry_name_required", True):
            required_fields.append("registry_name")
        if requirements.get("registry_number_required", True):
            required_fields.append("registry_number")
        if requirements.get("registry_state_required", True):
            required_fields.append("registry_state")
        missing_fields = [field for field in required_fields if not str(content.get(field, "")).strip()]
        if missing_fields:
            add("registration_fields", "Dados do conselho profissional", "fail", "Campos ausentes: " + ", ".join(missing_fields) + ".")
        else:
            add("registration_fields", "Dados do conselho profissional", "pass", "Os campos obrigatórios foram informados; o registro ainda precisa de conferência humana na fonte oficial.")
    else:
        add("registration_fields", "Dados do conselho profissional", "pass", "A regra congelada para esta profissão não exige registro em conselho.")

    if requirements.get("specialty_document_required"):
        has_specialty = bool(str(content.get("specialty_registration", "")).strip())
        if "specialty_certificate" not in document_types:
            add("specialty_evidence", "Comprovação de especialidade", "fail", "Informe a qualificação e envie o certificado exigido.")
        elif "specialty_certificate" not in clean_types:
            add("specialty_evidence", "Comprovação de especialidade", "waiting", "O certificado aguarda verificação de segurança.")
        elif not has_specialty:
            add("specialty_evidence", "Comprovação de especialidade", "fail", "Informe a qualificação correspondente ao certificado.")
        else:
            add("specialty_evidence", "Comprovação de especialidade", "pass", "A qualificação foi informada e o arquivo foi verificado.")

    external_review = "human_required"
    failures = any(item["status"] == "fail" for item in checks)
    waiting = any(item["status"] == "waiting" for item in checks)
    status = "needs_correction" if failures else "awaiting_security_scan" if waiting else "ready_for_human_review"
    sources = snapshot.get("source_urls", [])
    if not isinstance(sources, list):
        sources = []
    safe_sources = [url.strip() for url in sources if isinstance(url, str) and url.strip().startswith("https://")][:10]
    return {
        "status": status,
        "checks": checks,
        "external_registry_review": external_review,
        "requires_human_decision": True,
        "automatic_approval": False,
        "requirements_version": snapshot.get("version"),
        "sources": safe_sources,
    }
