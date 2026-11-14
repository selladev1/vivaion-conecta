"""Queue due Student benefit reminders into the account and email outboxes."""
import json

from app.db.session import create_product_engine, create_session_factory
from app.services.benefit_notifications import process_benefit_expiry_notifications


def main():
    engine = create_product_engine()
    try:
        print(json.dumps(process_benefit_expiry_notifications(create_session_factory(engine)), sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
