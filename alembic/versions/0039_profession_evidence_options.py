"""Add one-of qualification evidence paths to profession rules."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0039_prof_evidence_options"
down_revision = "0038_service_review_attestation"
branch_labels = None
depends_on = None

OPTIONS = {
    "musicoterapia": "Envie ao menos uma comprovação da via de habilitação aplicável: diploma brasileiro reconhecido, diploma estrangeiro revalidado, certificado de pós-graduação concluída até o prazo legal ou outra prova documental de exercício profissional anterior. A equipe confirmará a via, datas e autenticidade; não há aprovação automática nem exigência de conselho específico.",
    "psicomotricidade": "Envie ao menos uma comprovação da via legal aplicável: diploma superior em Psicomotricidade, formação com especialização concluída no prazo transitório legal, prova de exercício anterior à vigência da lei ou diploma estrangeiro revalidado. A equipe confirmará a via, datas e autenticidade; não há aprovação automática nem conselho específico em vigor.",
}


def upgrade() -> None:
    bind = op.get_bind()
    table = sa.table(
        "professional_requirements",
        sa.column("id", sa.Uuid()), sa.column("profession_code", sa.String(32)),
        sa.column("version", sa.Integer()), sa.column("label", sa.String(100)),
        sa.column("classification", sa.String(24)), sa.column("requirements", sa.JSON()),
        sa.column("source_urls", sa.JSON()), sa.column("active", sa.Boolean()),
        sa.column("created_by", sa.String(160)),
    )
    for code, guidance in OPTIONS.items():
        active = bind.execute(sa.select(table).where(
            table.c.profession_code == code, table.c.active.is_(True)
        ).order_by(table.c.version.desc())).mappings().first()
        if active is None:
            raise RuntimeError(f"Missing active professional rule: {code}")
        highest = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code
        )).scalar_one_or_none() or 0
        requirements = dict(active["requirements"] or {})
        requirements["required_document_any_of"] = ["diploma", "specialty_certificate", "other"]
        requirements["guidance"] = guidance
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.active.is_(True)
        ).values(active=False))
        bind.execute(table.insert().values(
            id=uuid.uuid4(), profession_code=code, version=highest + 1,
            label=active["label"], classification=active["classification"],
            requirements=requirements, source_urls=active["source_urls"], active=True,
            created_by="migration:0039",
        ))


def downgrade() -> None:
    # Preserve later operator-authored versions; only revert our own active rows.
    bind = op.get_bind()
    table = sa.table(
        "professional_requirements",
        sa.column("profession_code", sa.String(32)), sa.column("version", sa.Integer()),
        sa.column("active", sa.Boolean()), sa.column("created_by", sa.String(160)),
    )
    for code in OPTIONS:
        created = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code, table.c.created_by == "migration:0039"
        )).scalar_one_or_none()
        if created is None:
            continue
        active = bind.execute(sa.select(table.c.version).where(
            table.c.profession_code == code, table.c.active.is_(True)
        )).scalar_one_or_none()
        if active != created:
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
