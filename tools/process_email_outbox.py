"""One bounded pass over the durable Conecta email outbox."""
import argparse
import json

from app.db.session import create_product_engine, create_session_factory
from app.services.email_outbox import password_setup_secret, process_email_outbox
from app.services.mailer import SmtpAccountMailer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    engine = create_product_engine()
    try:
        summary = process_email_outbox(
            create_session_factory(engine), SmtpAccountMailer.from_environment(),
            secret=password_setup_secret(), limit=args.limit,
        )
        print(json.dumps(summary, sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
