"""Allow route-specific evidence for regulated activity reviews."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0026_profession_evidence"
down_revision = "0025_profession_additions"
branch_labels = None
depends_on = None

GUIDANCE = {
    "psicomotricidade": (
        "A Lei nº 13.794/2019 regulamenta a profissão. A equipe deve conferir manualmente uma das vias do art. 2º: "
        "diploma superior em Psicomotricidade; ou pós-graduação nas áreas de Saúde/Educação com especialização em "
        "Psicomotricidade obtida dentro do prazo legal de 48 meses após a promulgação; ou exercício comprovado "
        "até o início da vigência da lei; ou diploma estrangeiro revalidado. O prazo da via de especialização já "
        "se encerrou; ela só se aplica a quem concluiu no prazo. Envie a evidência correspondente à sua via (diploma, "
        "certificado, histórico ou comprovação de exercício) em foto ou PDF, usando “Outro documento” quando necessário. "
        "A equipe fará a validação humana; não exigir registro em conselho específico."
    ),
    "musicoterapia": (
        "A Lei nº 14.842/2024 regulamenta a profissão de musicoterapeuta e prevê vias de qualificação que incluem "
        "graduação reconhecida, diploma estrangeiro revalidado, formação de pós-graduação dentro do prazo de "
        "transição legal e comprovação de exercício profissional anterior nos termos da lei. Envie evidência da via "
        "aplicável (diploma, certificado ou comprovação de exercício) em foto ou PDF, usando “Outro documento” quando "
        "necessário. A equipe deve validar manualmente a regra vigente e a documentação; não aprovar apenas pela "
        "autodeclaração nem inferir conselho ou registro não previsto na regra cadastrada."
    ),
}


def upgrade() -> None:
    table = sa.table(
        "professional_requirements",
        sa.column("id", sa.Uuid()), sa.column("profession_code", sa.String(32)),
        sa.column("version", sa.Integer()), sa.column("label", sa.String(100)),
        sa.column("classification", sa.String(24)), sa.column("requirements", sa.JSON()),
        sa.column("source_urls", sa.JSON()), sa.column("active", sa.Boolean()),
        sa.column("created_by", sa.String(160)),
    )
    bind = op.get_bind()
    for code, guidance in GUIDANCE.items():
        row = bind.execute(sa.select(table).where(
            table.c.profession_code == code, table.c.active.is_(True)
        )).mappings().first()
        if row is None:
            continue
        requirements = dict(row["requirements"] or {})
        requirements["required_document_types"] = []
        requirements["guidance"] = guidance
        next_version = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code
        )).scalar_one() + 1
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.active.is_(True)
        ).values(active=False))
        bind.execute(table.insert().values(
            id=uuid.uuid4(), profession_code=code, version=next_version,
            label=row["label"], classification=row["classification"],
            requirements=requirements, source_urls=row["source_urls"],
            active=True, created_by="migration:0026",
        ))


def downgrade() -> None:
    table = sa.table(
        "professional_requirements",
        sa.column("profession_code", sa.String(32)), sa.column("version", sa.Integer()),
        sa.column("active", sa.Boolean()), sa.column("created_by", sa.String(160)),
    )
    bind = op.get_bind()
    for code in GUIDANCE:
        created = bind.execute(sa.select(table.c.version).where(
            table.c.profession_code == code, table.c.active.is_(True),
            table.c.created_by == "migration:0026",
        )).scalar_one_or_none()
        if created is None:
            continue  # A later administrative decision is never overwritten.
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.version == created
        ).values(active=False))
        previous = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code, table.c.version < created,
            table.c.created_by.not_in(['migration:0026', 'migration:0030']),
        )).scalar_one_or_none()
        if previous is not None:
            bind.execute(table.update().where(
                table.c.profession_code == code, table.c.version == previous
            ).values(active=True))
