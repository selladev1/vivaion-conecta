"""Represent psychopedagogy as a regulated activity without a specific council."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0024_psicopedagogia_legal_status"
down_revision = "0023_professional_search_terms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_professional_requirement_classification", "professional_requirements", type_="check")
    op.create_check_constraint(
        "ck_professional_requirement_classification",
        "professional_requirements",
        "classification IN ('regulated_profession','regulated_specialty','regulated_activity','unregulated_activity')",
    )
    requirements = {
        "council_name": "Sem conselho profissional específico previsto na lei vigente",
        "requires_registration": False,
        "required_document_types": ["diploma"],
        "specialty_document_required": False,
        "search_terms": ["psicopedagogia", "psicopedagogo", "psicopedagoga"],
        "guidance": (
            "A Lei nº 15.519/2026 disciplina o exercício da atividade de Psicopedagogia, mas o art. 2º, que previa requisitos de formação, foi vetado e o veto aguarda apreciação do Congresso. "
            "O texto vigente não cria conselho nem exige registro profissional. Para a aprovação de qualidade do Vivaion Conecta, solicitar diploma ou comprovante de formação é critério próprio da plataforma, não requisito legal atribuído à lei. "
            "A equipe deve conferir formação, escopo anunciado, autenticidade documental e eventuais regras profissionais aplicáveis à formação de base."
        ),
    }
    table = sa.table(
        "professional_requirements",
        sa.column("id", sa.Uuid()),
        sa.column("profession_code", sa.String(32)),
        sa.column("version", sa.Integer()),
        sa.column("label", sa.String(100)),
        sa.column("classification", sa.String(24)),
        sa.column("requirements", sa.JSON()),
        sa.column("source_urls", sa.JSON()),
        sa.column("active", sa.Boolean()),
        sa.column("created_by", sa.String(160)),
    )
    bind = op.get_bind()
    old = bind.execute(
        sa.select(table.c.version, table.c.label, table.c.requirements, table.c.source_urls)
        .where(table.c.profession_code == "psicopedagogia", table.c.active.is_(True))
    ).first()
    if old is None:
        return
    next_version = bind.execute(
        sa.select(sa.func.max(table.c.version)).where(table.c.profession_code == "psicopedagogia")
    ).scalar_one() + 1
    bind.execute(
        table.update().where(table.c.profession_code == "psicopedagogia", table.c.active.is_(True)).values(active=False)
    )
    bind.execute(table.insert().values(
        id=uuid.uuid4(), profession_code="psicopedagogia", version=next_version,
        label="Psicopedagogia", classification="regulated_activity", requirements=requirements,
        source_urls=[
            "https://legis.senado.leg.br/norma/43999260/publicacao/44001333",
            "https://www12.senado.leg.br/noticias/materias/2026/09/23/lei-regulamenta-atividade-de-psicopedagogia",
            "https://legis.senado.leg.br/norma/43999657",
        ], active=True, created_by="migration:0024",
    ))


def downgrade() -> None:
    table = sa.table(
        "professional_requirements",
        sa.column("profession_code", sa.String(32)),
        sa.column("version", sa.Integer()),
        sa.column("active", sa.Boolean()),
    )
    bind = op.get_bind()
    bind.execute(table.update().where(
        table.c.profession_code == "psicopedagogia", table.c.version > 1
    ).values(active=False))
    bind.execute(table.update().where(
        table.c.profession_code == "psicopedagogia", table.c.version == 1
    ).values(active=True))
    op.drop_constraint("ck_professional_requirement_classification", "professional_requirements", type_="check")
    op.create_check_constraint(
        "ck_professional_requirement_classification",
        "professional_requirements",
        "classification IN ('regulated_profession','regulated_specialty','unregulated_activity')",
    )
