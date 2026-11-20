"""Refresh regulated mental-health and public-health profession requirements."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0030_prof_catalog_legal"
down_revision = "0029_student_completion_topics"
branch_labels = None
depends_on = None

UPDATES = {
    "psicomotricidade": {
        "classification": "regulated_profession",
        "council_name": "Não há conselho profissional específico em vigor",
        "requires_registration": False,
        "required_document_types": [],
        "guidance": (
            "A Lei nº 13.794/2019 regula a profissão de psicomotricista. A equipe deve validar manualmente uma das vias do art. 2º: "
            "diploma de curso superior em Psicomotricidade; pós-graduação em Saúde ou Educação com especialização em Psicomotricidade "
            "concluída no prazo de 48 meses após a promulgação da lei (prazo encerrado em janeiro de 2023); exercício comprovado "
            "de atividade de psicomotricidade até o início da vigência da lei; ou diploma estrangeiro revalidado. Os dispositivos que "
            "criariam registro e conselhos profissionais foram vetados e mantidos, portanto não exigir registro em conselho específico. "
            "Solicitar diploma, certificado, histórico ou comprovação de exercício conforme a via, em foto ou PDF. A decisão de habilitação "
            "é sempre humana; o uso da psicomotricidade por outros profissionais de saúde não autoriza reivindicar o título de psicomotricista."
        ),
        "source_urls": [
            "https://www2.camara.leg.br/legin/fed/lei/2019/lei-13794-3-janeiro-2019-787596-publicacaooriginal-157216-pl.html",
            "https://www2.camara.leg.br/legin/fed/lei/2019/lei-13794-3-janeiro-2019-787596-veto-157217-pl.html",
        ],
    },
    "musicoterapia": {
        "classification": "regulated_profession",
        "council_name": "Não há conselho profissional específico previsto na Lei nº 14.842/2024",
        "requires_registration": False,
        "required_document_types": [],
        "guidance": (
            "A Lei nº 14.842/2024 permite exercer como musicoterapeuta a quem tem graduação brasileira reconhecida em Musicoterapia; "
            "graduação estrangeira revalidada; pós-graduação lato sensu em Musicoterapia concluída até 11 de abril de 2026 (prazo de "
            "24 meses já encerrado); ou comprovação de atuação como musicoterapeuta por pelo menos cinco anos até o início da vigência "
            "da lei. A equipe deve validar manualmente a via e a documentação correspondente, em foto ou PDF. Não exigir registro em "
            "conselho profissional específico; os dispositivos da lei que tratariam de conselho/código foram vetados. Não aprovar apenas "
            "por autodeclaração."
        ),
        "source_urls": [
            "https://www2.camara.leg.br/legin/fed/lei/2024/lei-14842-11-abril-2024-795494-publicacaooriginal-171525-pl.html",
            "https://www2.camara.leg.br/legin/fed/lei/2024/lei-14842-11-abril-2024-795494-veto-171526-pl.html",
        ],
    },
}

SANITARISTA = {
    "profession_code": "sanitarista",
    "label": "Sanitarista · Saúde Coletiva",
    "classification": "regulated_profession",
    "requirements": {
        "council_name": "Ministério da Saúde · SGTES / SIRP-MS (órgão de registro no SUS; não é conselho)",
        "requires_registration": True,
        "registry_name_required": False,
        "registry_number_required": False,
        "registry_state_required": False,
        "required_document_types": ["professional_registration"],
        "specialty_document_required": False,
        "search_terms": ["sanitarista", "saúde coletiva", "saúde pública", "vigilância em saúde"],
        "guidance": (
            "A Lei nº 14.725/2023 regula a profissão e exige registro prévio no SUS. Desde a regulamentação pelo Decreto nº 12.921/2026, "
            "o órgão competente é o Ministério da Saúde, por meio da SGTES, com emissão pelo SIRP-MS; não há conselho profissional. "
            "Confirme manualmente a regularidade do registro e a correspondência do titular no sistema oficial. A lei prevê vias de "
            "habilitação por graduação ou pós-graduação em Saúde Coletiva/Saúde Pública, diploma estrangeiro revalidado, residência médica "
            "ou multiprofissional, especialização reconhecida, ou experiência correlata mínima de cinco anos até 16/11/2023 com formação "
            "superior. Solicite o documento oficial de registro e, quando necessário para validar a via, diploma, certificado, histórico ou "
            "comprovação de experiência em foto ou PDF. A aprovação é humana. A categoria cobre atuação em saúde coletiva, vigilância, "
            "gestão, planejamento e promoção da saúde; o título, isoladamente, não habilita a anunciar psicoterapia ou outro atendimento "
            "clínico privativo de profissão distinta."
        ),
    },
    "source_urls": [
        "https://legis.senado.leg.br/norma/37832115/publicacao/37834367",
        "https://legis.senado.leg.br/norma/43017180/publicacao/43021758",
        "https://degerts.unasus.gov.br/sirp-ms/sanitarista/registro",
    ],
}


def _table():
    return sa.table(
        "professional_requirements",
        sa.column("id", sa.Uuid()), sa.column("profession_code", sa.String(32)),
        sa.column("version", sa.Integer()), sa.column("label", sa.String(100)),
        sa.column("classification", sa.String(24)), sa.column("requirements", sa.JSON()),
        sa.column("source_urls", sa.JSON()), sa.column("active", sa.Boolean()),
        sa.column("created_by", sa.String(160)),
    )


def _append_version(bind, table, code, *, label=None, classification=None,
                    requirements=None, source_urls=None, skip_existing=False):
    active = bind.execute(sa.select(table).where(
        table.c.profession_code == code, table.c.active.is_(True)
    )).mappings().first()
    if active is not None and skip_existing:
        return
    if active is None and code in UPDATES:
        return
    previous = active or bind.execute(sa.select(table).where(
        table.c.profession_code == code
    ).order_by(table.c.version.desc()).limit(1)).mappings().first()
    # A previous downgrade retains inactive historical versions for audit.
    # Allocate above all versions, not only above the currently active one.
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
        active=True, created_by="migration:0030",
    ))


def upgrade() -> None:
    table = _table()
    bind = op.get_bind()
    for code, update in UPDATES.items():
        row = bind.execute(sa.select(table).where(
            table.c.profession_code == code, table.c.active.is_(True)
        )).mappings().first()
        if row is None:
            continue
        requirements = dict(row["requirements"] or {})
        requirements.update({key: update[key] for key in (
            "council_name", "requires_registration", "required_document_types"
        )})
        requirements["guidance"] = update["guidance"]
        _append_version(
            bind, table, code, classification=update["classification"],
            requirements=requirements, source_urls=update["source_urls"],
        )
    _append_version(
        bind, table, SANITARISTA["profession_code"], label=SANITARISTA["label"],
        classification=SANITARISTA["classification"], requirements=SANITARISTA["requirements"],
        source_urls=SANITARISTA["source_urls"], skip_existing=True,
    )


def downgrade() -> None:
    table = _table()
    bind = op.get_bind()
    for code in (*UPDATES.keys(), SANITARISTA["profession_code"]):
        created = bind.execute(sa.select(table.c.version).where(
            table.c.profession_code == code, table.c.created_by == "migration:0030"
        ).order_by(table.c.version.desc()).limit(1)).scalar_one_or_none()
        if created is None:
            continue
        current_active = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code, table.c.active.is_(True)
        )).scalar_one_or_none()
        if current_active != created:
            continue
        bind.execute(table.update().where(
            table.c.profession_code == code, table.c.version == created
        ).values(active=False))
        previous = bind.execute(sa.select(sa.func.max(table.c.version)).where(
            table.c.profession_code == code, table.c.version < created,
            table.c.created_by != "migration:0030",
        )).scalar_one_or_none()
        if previous is not None:
            bind.execute(table.update().where(
                table.c.profession_code == code, table.c.version == previous
            ).values(active=True))
