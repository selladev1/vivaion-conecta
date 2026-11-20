"""Add human-reviewed psychomotricity and music therapy requirements."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0025_profession_additions"
down_revision = "0024_psicopedagogia_legal_status"
branch_labels = None
depends_on = None

REQUIREMENTS = [
    (
        "psicomotricidade", "Psicomotricidade", "regulated_activity",
        {
            "council_name": "Não há conselho profissional específico configurado",
            "requires_registration": False,
            "required_document_types": ["diploma"],
            "specialty_document_required": False,
            "search_terms": ["psicomotricidade", "psicomotricista"],
            "guidance": (
                "A Lei nº 13.794/2019 regulamenta a profissão. A equipe deve conferir manualmente uma das vias do art. 2º: "
                "diploma superior em Psicomotricidade; ou pós-graduação nas áreas de Saúde/Educação com especialização em "
                "Psicomotricidade obtida dentro do prazo legal de 48 meses após a promulgação; ou exercício comprovado "
                "até o início da vigência da lei; ou diploma estrangeiro revalidado. O prazo da via de especialização já "
                "se encerrou; ela só se aplica a quem concluiu no prazo. Não exigir registro em conselho específico. "
                "Aceitar foto ou PDF legível e manter a decisão de habilitação exclusivamente humana."
            ),
        },
        ["https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2019/lei/L13794.htm"],
    ),
    (
        "musicoterapia", "Musicoterapia", "regulated_activity",
        {
            "council_name": "Não há conselho profissional específico configurado",
            "requires_registration": False,
            "required_document_types": ["diploma"],
            "specialty_document_required": False,
            "search_terms": ["musicoterapia", "musicoterapeuta", "terapeuta musical"],
            "guidance": (
                "A Lei nº 14.842/2024 regulamenta a profissão de musicoterapeuta e prevê vias de qualificação que incluem "
                "graduação reconhecida, diploma estrangeiro revalidado, formação de pós-graduação dentro do prazo de "
                "transição legal e comprovação de exercício profissional anterior nos termos da lei. O avaliador humano "
                "deve identificar a via aplicável e conferir a documentação correspondente; o arquivo pode ser foto ou PDF. "
                "Não aprovar apenas pela autodeclaração nem inferir conselho ou registro não previsto na regra cadastrada."
            ),
        },
        ["https://normas.leg.br/?urn=urn%3Alex%3Abr%3Afederal%3Alei%3A2024-04-11%3B14842"],
    ),
]


def upgrade() -> None:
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
    for code, label, classification, requirements, sources in REQUIREMENTS:
        versions = bind.execute(
            sa.select(sa.func.max(table.c.version)).where(table.c.profession_code == code)
        ).scalar_one()
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.active.is_(True)
        ).values(active=False))
        bind.execute(table.insert().values(
            id=uuid.uuid4(), profession_code=code,
            version=(versions or 0) + 1, label=label,
            classification=classification, requirements=requirements,
            source_urls=sources, active=True,
            created_by="migration:0025",
        ))


def downgrade() -> None:
    table = sa.table(
        "professional_requirements",
        sa.column("profession_code", sa.String(32)), sa.column("version", sa.Integer()),
        sa.column("active", sa.Boolean()), sa.column("created_by", sa.String(160)),
    )
    bind = op.get_bind()
    for code in [item[0] for item in REQUIREMENTS]:
        created = bind.execute(sa.select(table.c.version).where(
            table.c.profession_code == code, table.c.active.is_(True),
            table.c.created_by == "migration:0025",
        )).scalar_one_or_none()
        if created is None:
            continue  # A later administrative decision is never overwritten.
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.version == created
        ).values(active=False))
        previous = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code, table.c.version < created,
            table.c.created_by.not_in(['migration:0025', 'migration:0026', 'migration:0030']),
        )).scalar_one_or_none()
        if previous is not None:
            bind.execute(table.update().where(
                table.c.profession_code == code, table.c.version == previous
            ).values(active=True))
