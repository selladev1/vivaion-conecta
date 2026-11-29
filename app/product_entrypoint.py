"""ASGI entrypoint for the isolated Conecta product API."""
import os

from app.product_app import create_product_app
from app.services.eduzz_webhook import EduzzRawBodyCapture, router as eduzz_webhook_router
from app.services.mailer import SmtpAccountMailer


def build_app():
    environment = os.getenv("APP_ENV", "development")
    mailer = SmtpAccountMailer.from_environment() if environment in {"staging", "production"} else None
    application = create_product_app(mailer=mailer, environment=environment)
    application.include_router(eduzz_webhook_router)
    application.add_middleware(EduzzRawBodyCapture)
    return application


app = build_app()
