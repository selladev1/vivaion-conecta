"""Commercial access policy shared by public catalog and profile publication."""
from datetime import datetime, timedelta

from sqlalchemy import and_, or_

from app.db.models import CommercialEntitlement


def commercial_entitlement_accessible(now: datetime):
    """An active subscription remains visible through the approved 60-day grace."""
    return or_(
        and_(
            CommercialEntitlement.status.in_(("subscription_active", "exemption_active")),
            CommercialEntitlement.starts_at <= now,
            or_(CommercialEntitlement.expires_at.is_(None), CommercialEntitlement.expires_at > now),
        ),
        and_(
            CommercialEntitlement.status == "payment_pending",
            CommercialEntitlement.source == "subscription",
            CommercialEntitlement.starts_at <= now,
            CommercialEntitlement.expires_at.is_not(None),
            CommercialEntitlement.expires_at > now - timedelta(days=60),
        ),
    )
