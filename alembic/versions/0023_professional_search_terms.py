"""Add explicit deterministic search aliases to the profession catalog."""
from alembic import op
import sqlalchemy as sa

revision = "0023_professional_search_terms"
down_revision = "0022_professional_requirements"
branch_labels = None
depends_on = None

TERMS = {
    "fono": ["fonoaudiologia", "fonoaudiólogo", "fonoaudióloga", "fono"],
    "psi": ["psicologia", "psicólogo", "psicóloga"],
    "to": ["terapia ocupacional", "terapeuta ocupacional"],
    "nutri": ["nutrição", "nutricionista"],
    "fisio": ["fisioterapia", "fisioterapeuta"],
    "medicina": ["psiquiatria", "psiquiatra"],
    "assistente_social": ["assistente social", "serviço social"],
    "enfermagem": ["enfermagem", "enfermeiro", "enfermeira"],
    "psicopedagogia": ["psicopedagogia", "psicopedagogo", "psicopedagoga"],
    "psicanalise": ["psicanálise", "psicanalista"],
    "psicoterapia": ["psicoterapia", "psicoterapeuta"],
}


def upgrade() -> None:
    table = sa.table("professional_requirements", sa.column("profession_code", sa.String()), sa.column("version", sa.Integer()), sa.column("requirements", sa.JSON()))
    bind = op.get_bind()
    for code, terms in TERMS.items():
        row = bind.execute(sa.select(table.c.requirements).where(table.c.profession_code == code, table.c.version == 1)).first()
        if row is None:
            continue
        requirements = dict(row[0] or {})
        requirements["search_terms"] = terms
        bind.execute(table.update().where(table.c.profession_code == code, table.c.version == 1).values(requirements=requirements))


def downgrade() -> None:
    table = sa.table("professional_requirements", sa.column("profession_code", sa.String()), sa.column("version", sa.Integer()), sa.column("requirements", sa.JSON()))
    bind = op.get_bind()
    for code in TERMS:
        row = bind.execute(sa.select(table.c.requirements).where(table.c.profession_code == code, table.c.version == 1)).first()
        if row is None:
            continue
        requirements = dict(row[0] or {})
        requirements.pop("search_terms", None)
        bind.execute(table.update().where(table.c.profession_code == code, table.c.version == 1).values(requirements=requirements))
