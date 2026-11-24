"""Add explicit PICS mental-health practices and refresh Fonoaudiologia rules."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0036_mental_health_practices"
down_revision = "0035_flexible_product_types"
branch_labels = None
depends_on = None

PNPIC_SOURCE = "https://bvsms.saude.gov.br/bvs/saudelegis/gm/2017/prt0849_28_03_2017.html"
FONOAUDIOLOGY_SOURCES = [
    "https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_830_26.htm",
    "https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_833_26.htm",
    "https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_861_26.htm",
]

NEW_ACTIVITIES = [
    {
        "profession_code": "arteterapia",
        "label": "Arteterapia · prática integrativa",
        "classification": "unregulated_activity",
        "requirements": {
            "council_name": "Sem conselho profissional específico para a prática na fonte consultada",
            "requires_registration": False,
            "registry_name_required": False,
            "registry_number_required": False,
            "registry_state_required": False,
            "required_document_types": ["specialty_certificate"],
            "specialty_document_required": False,
            "search_terms": ["arteterapia", "arteterapeuta", "terapia pela arte"],
            "guidance": (
                "O Ministério da Saúde inclui a Arteterapia entre as práticas da PNPIC (Portaria nº 849/2017); essa inclusão descreve "
                "uma prática de cuidado e não cria, por si só, conselho profissional ou autorização para atos privativos de outra profissão. "
                "Envie certificado ou diploma da formação específica em foto ou PDF. Se anunciar também uma profissão de base regulamentada, "
                "envie o respectivo registro ativo e identifique esse título separadamente. A equipe deve conferir a formação, o conteúdo da "
                "oferta e os limites da profissão de base; aprovação humana obrigatória."
            ),
        },
        "source_urls": [PNPIC_SOURCE],
    },
    {
        "profession_code": "terapia_comunitaria_integrativa",
        "label": "Terapia Comunitária Integrativa · prática",
        "classification": "unregulated_activity",
        "requirements": {
            "council_name": "Sem conselho profissional específico para a prática na fonte consultada",
            "requires_registration": False,
            "registry_name_required": False,
            "registry_number_required": False,
            "registry_state_required": False,
            "required_document_types": ["specialty_certificate"],
            "specialty_document_required": False,
            "search_terms": ["terapia comunitária integrativa", "terapia comunitária", "TCI"],
            "guidance": (
                "O Ministério da Saúde inclui a Terapia Comunitária Integrativa entre as práticas da PNPIC (Portaria nº 849/2017); essa "
                "inclusão não constitui, por si só, registro em conselho nem amplia o escopo legal de uma profissão. Envie certificado ou "
                "diploma da formação específica em foto ou PDF. Se anunciar também uma profissão de base regulamentada, envie o respectivo "
                "registro ativo e identifique esse título separadamente. A equipe deve conferir a formação, a oferta e seus limites; aprovação "
                "humana obrigatória."
            ),
        },
        "source_urls": [PNPIC_SOURCE],
    },
]


def _table():
    return sa.table(
        "professional_requirements",
        sa.column("id", sa.Uuid()), sa.column("profession_code", sa.String(32)),
        sa.column("version", sa.Integer()), sa.column("label", sa.String(100)),
        sa.column("classification", sa.String(24)), sa.column("requirements", sa.JSON()),
        sa.column("source_urls", sa.JSON()), sa.column("active", sa.Boolean()),
        sa.column("created_by", sa.String(160)),
    )


def _publish(bind, table, code, label, classification, requirements, source_urls, *, update_active=False):
    active = bind.execute(sa.select(table).where(
        table.c.profession_code == code, table.c.active.is_(True)
    )).mappings().first()
    if active is not None and not update_active:
        return
    previous = active or bind.execute(sa.select(table).where(
        table.c.profession_code == code
    ).order_by(table.c.version.desc()).limit(1)).mappings().first()
    highest = bind.execute(sa.select(sa.func.max(table.c.version)).where(
        table.c.profession_code == code
    )).scalar_one_or_none()
    next_version = (highest or 0) + 1
    if active is not None:
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.active.is_(True)
        ).values(active=False))
    bind.execute(table.insert().values(
        id=uuid.uuid4(), profession_code=code, version=next_version,
        label=label or previous["label"],
        classification=classification or previous["classification"],
        requirements=requirements or previous["requirements"],
        source_urls=source_urls or previous["source_urls"],
        active=True, created_by="migration:0036",
    ))


def upgrade() -> None:
    table = _table()
    bind = op.get_bind()
    fono = bind.execute(sa.select(table).where(
        table.c.profession_code == "fono", table.c.active.is_(True)
    )).mappings().first()
    if fono is not None:
        requirements = dict(fono["requirements"] or {})
        requirements.update({
            "council_name": "Conselho Regional de Fonoaudiologia (CREFONO/CRFa)",
            "requires_registration": True,
            "required_document_types": ["professional_registration"],
            "specialty_document_required": False,
            "guidance": (
                "Registro profissional CRFa ativo é obrigatório para a Fonoaudiologia. A Resolução CFFa nº 861/2026 criou a "
                "Especialidade em Saúde Mental, mas seu reconhecimento não é requisito para atuar nesse campo (art. 8º). Se o perfil "
                "anunciar título de especialista, a equipe deve conferir a concessão do título e as regras de divulgação aplicáveis. "
                "A Resolução CFFa nº 833/2026 institui o RQE, com vigência em 1º de janeiro de 2027; não exigir RQE antes dessa data. "
                "Manter o registro CRFa e o título/RQE como evidências distintas. Aprovação humana obrigatória."
            ),
        })
        terms = list(requirements.get("search_terms") or [])
        for term in ["saúde mental", "fonoaudiologia em saúde mental", "comunicação aumentativa e alternativa", "CAA"]:
            if term not in terms:
                terms.append(term)
        requirements["search_terms"] = terms
        sources = list(fono["source_urls"] or [])
        for source in FONOAUDIOLOGY_SOURCES:
            if source not in sources:
                sources.append(source)
        _publish(
            bind, table, "fono", fono["label"], fono["classification"],
            requirements, sources, update_active=True,
        )
    for activity in NEW_ACTIVITIES:
        _publish(
            bind, table, activity["profession_code"], activity["label"],
            activity["classification"], activity["requirements"], activity["source_urls"],
        )


def downgrade() -> None:
    table = _table()
    bind = op.get_bind()
    for code in ["fono", *(item["profession_code"] for item in NEW_ACTIVITIES)]:
        created = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code,
            table.c.created_by == "migration:0036",
        )).scalar_one_or_none()
        if created is None:
            continue
        current = bind.execute(sa.select(table.c.version).where(
            table.c.profession_code == code, table.c.active.is_(True)
        )).scalar_one_or_none()
        if current != created:
            continue
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.version == created
        ).values(active=False))
        previous = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code, table.c.version < created
        )).scalar_one_or_none()
        if previous is not None:
            bind.execute(table.update().where(
                table.c.profession_code == code, table.c.version == previous
            ).values(active=True))
