"""Seed the three confirmed Conecta point rules as immutable version one."""
from alembic import op

revision = "0009_initial_gamification_rules"
down_revision = "0008_gamification_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.get_bind().exec_driver_sql("""
        INSERT INTO gamification_configs
            (id, config_type, config_key, version_number, status, title, payload, created_by, published_at, effective_at)
        VALUES
            ('b2ec46f5-bbf7-4c13-84a6-25e70f1f3041', 'rule', 'referral.verified', 1, 'published',
             'Indicação verificada', '{"event_key":"referral.verified","recipient":"actor","points":1}'::jsonb,
             'system:initial-policy', now(), now()),
            ('2c72210f-2541-4631-a5ee-676fa2bd605a', 'rule', 'review.submitted', 1, 'published',
             'Avaliação válida enviada', '{"event_key":"review.submitted","recipient":"actor","points":2}'::jsonb,
             'system:initial-policy', now(), now()),
            ('d3a1e6c0-e948-4928-b030-7dd17868c41b', 'rule', 'review.received', 1, 'published',
             'Avaliação válida recebida', '{"event_key":"review.received","recipient":"target","points_per_star":1}'::jsonb,
             'system:initial-policy', now(), now())
        ON CONFLICT (config_type, config_key, version_number) DO NOTHING
    """)


def downgrade():
    # Published point rules are immutable historical configuration; keep their rows.
    pass
