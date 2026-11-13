"""ASGI entrypoint for the isolated Conecta product API (staging only)."""
import os

from app.product_app import create_product_app
from app.services.mailer import SmtpAccountMailer


def build_app():
    environment = os.getenv("APP_ENV", "development")
    mailer = SmtpAccountMailer.from_environment() if environment == "staging" else None
    return create_product_app(mailer=mailer, environment=environment)


app = build_app()
