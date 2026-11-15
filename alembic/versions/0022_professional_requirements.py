"""Versioned professional requirements and submission snapshots."""
from alembic import op
import sqlalchemy as sa
import uuid

revision = "0022_professional_requirements"
down_revision = "0021_subscription_ops"
branch_labels = None
depends_on = None

SEED = [
    ("fono", "Fonoaudiologia", "regulated_profession", {"council_name":"Conselho Regional de Fonoaudiologia (CREFONO/CRFa)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Registro profissional ativo; título de especialista é uma informação distinta e deve ser comprovado quando anunciado."}, ["https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_830_26.htm", "https://fonoaudiologia.org.br/resolucoes/resolucoes_html/CFFa_N_833_26.htm"]),
    ("psi", "Psicologia", "regulated_profession", {"council_name":"Conselho Regional de Psicologia (CRP)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Exige inscrição ativa no CRP. Título de especialista é separado da inscrição profissional."}, ["https://site.cfp.org.br/fale-conosco/administrativo-e-financeiro/duvidas-sobre-inscricao-no-crp/"]),
    ("to", "Terapia Ocupacional", "regulated_profession", {"council_name":"Conselho Regional de Fisioterapia e Terapia Ocupacional (CREFITO)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Exige registro profissional no CREFITO; especialidade declarada deve ser conferida separadamente."}, ["https://www.coffito.gov.br/nsite/?page_id=34301&paged=21", "https://www.coffito.gov.br/nsite/?p=1636"]),
    ("nutri", "Nutrição", "regulated_profession", {"council_name":"Conselho Regional de Nutrição (CRN)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Exige inscrição profissional no CRN."}, ["https://www.cfn.org.br/index.php/sem-categoria/legacy-1441/"]),
    ("fisio", "Fisioterapia", "regulated_profession", {"council_name":"Conselho Regional de Fisioterapia e Terapia Ocupacional (CREFITO)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Exige registro profissional no CREFITO; especialidade declarada deve ser conferida separadamente."}, ["https://www.coffito.gov.br/nsite/?page_id=34301&paged=21"]),
    ("medicina", "Medicina · Psiquiatria", "regulated_specialty", {"council_name":"Conselho Regional de Medicina (CRM)","requires_registration":True,"required_document_types":["professional_registration","specialty_certificate"],"specialty_document_required":True,"guidance":"Registro médico ativo e RQE para anunciar-se como especialista em Psiquiatria."}, ["https://portal.cfm.org.br/?page_id=156910"]),
    ("assistente_social", "Serviço Social", "regulated_profession", {"council_name":"Conselho Regional de Serviço Social (CRESS)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Exige registro profissional no CRESS. A plataforma não atribui competência clínica fora das regras profissionais."}, ["https://www.cfess.org.br/visualizar/menu/local/registro-profissional"]),
    ("enfermagem", "Enfermagem em Saúde Mental", "regulated_profession", {"council_name":"Conselho Regional de Enfermagem (COREN)","requires_registration":True,"required_document_types":["professional_registration"],"specialty_document_required":False,"guidance":"Registro ativo no COREN. A especialização em saúde mental deve ser conferida quando anunciada; a regra não a torna requisito universal para toda atuação de enfermagem."}, ["https://www.cofen.gov.br/resolucao-cofen-no-678-2021/"]),
    ("psicopedagogia", "Psicopedagogia", "unregulated_activity", {"council_name":"Sem conselho profissional específico configurado","requires_registration":False,"required_document_types":[],"specialty_document_required":False,"guidance":"Atividade sem conselho profissional específico nesta configuração; avaliação humana de formação e escopo continua obrigatória. Não presumir requisito legal de formação."}, ["https://www.congressonacional.leg.br/materias/vetos/-/veto/detalhe/18749"]),
    ("psicanalise", "Psicanálise", "unregulated_activity", {"council_name":"Sem conselho profissional específico configurado","requires_registration":False,"required_document_types":[],"specialty_document_required":False,"guidance":"Atividade não apresentada como profissão regulamentada. Não usar título de psicólogo ou atribuições privativas sem habilitação legal."}, ["https://site.cfp.org.br/fale-conosco/duvidas-frequentes/psicoterapia/" ]),
    ("psicoterapia", "Psicoterapia", "unregulated_activity", {"council_name":"Sem conselho profissional específico configurado","requires_registration":False,"required_document_types":[],"specialty_document_required":False,"guidance":"Serviço/atividade, não uma profissão regulamentada independente nesta configuração. O perfil deve informar a formação de base e não pode reivindicar título ou ato privativo sem habilitação."}, ["https://site.cfp.org.br/fale-conosco/duvidas-frequentes/psicoterapia/" ]),
]


def upgrade() -> None:
    op.add_column("profile_versions", sa.Column("requirements_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.create_table(
        "professional_requirements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("profession_code", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("classification", sa.String(length=24), nullable=False),
        sa.Column("requirements", sa.JSON(), nullable=False),
        sa.Column("source_urls", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(length=160), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_professional_requirement_version"),
        sa.CheckConstraint("classification IN ('regulated_profession','regulated_specialty','unregulated_activity')", name="ck_professional_requirement_classification"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("profession_code", "version", name="uq_professional_requirement_version"),
    )
    op.create_index("ix_professional_requirement_current", "professional_requirements", ["profession_code", "active", "version"])
    table = sa.table("professional_requirements", sa.column("id", sa.Uuid()), sa.column("profession_code", sa.String()), sa.column("version", sa.Integer()), sa.column("label", sa.String()), sa.column("classification", sa.String()), sa.column("requirements", sa.JSON()), sa.column("source_urls", sa.JSON()), sa.column("active", sa.Boolean()), sa.column("created_by", sa.String()))
    bind = op.get_bind()
    for code, label, classification, requirements, sources in SEED:
        bind.execute(table.insert().values(id=uuid.uuid4(), profession_code=code, version=1, label=label, classification=classification, requirements=requirements, source_urls=sources, active=True, created_by="migration:0022"))


def downgrade() -> None:
    op.drop_index("ix_professional_requirement_current", table_name="professional_requirements")
    op.drop_table("professional_requirements")
    op.drop_column("profile_versions", "requirements_snapshot")
