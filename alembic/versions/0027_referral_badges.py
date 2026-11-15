"""Seed the confirmed referral milestones as versioned badges."""
import json

from alembic import op
import sqlalchemy as sa

revision = "0027_referral_badges"
down_revision = "0026_profession_evidence"
branch_labels = None
depends_on = None

MILESTONES = (5, 10, 20, 50, 100)


def upgrade() -> None:
    bind = op.get_bind()
    statement = sa.text("""
        INSERT INTO gamification_configs
            (id, config_type, config_key, version_number, status, title, payload,
             created_by, published_at, effective_at)
        VALUES
            (gen_random_uuid(), 'badge', :config_key, 1, 'published', :title,
             CAST(:payload AS jsonb), 'migration:0027', now(), now())
        ON CONFLICT (config_type, config_key, version_number) DO NOTHING
    """)
    for threshold in MILESTONES:
        bind.execute(statement, {
            "config_key": f"referral.milestone.{threshold}",
            "title": f"Indicador — {threshold} convites verificados",
            "payload": json.dumps({
                "criteria": {"type": "referral_count", "threshold": threshold},
                "category": "referral",
                "description": (
                    f"Convidou {threshold} pessoas que criaram a conta e verificaram o e-mail. "
                    "O nome e os pontos extras deste selo podem ser atualizados pelo Dashboard."
                ),
                "icon": "share",
                "search_visible": False,
                "priority": 0,
                "points_awarded": 0,
                "search_topics": [],
            }, ensure_ascii=False),
        })


def downgrade() -> None:
    # Published badge configurations are append-only operational history.
    pass
