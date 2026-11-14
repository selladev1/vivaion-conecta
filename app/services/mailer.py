"""Small SMTP adapter for one-time Conecta account links."""
from email.message import EmailMessage
import os
import smtplib
import ssl
from urllib.parse import urlparse


class SmtpAccountMailer:
    def __init__(self, *, host: str, port: int, username: str, password: str,
                 sender: str, public_url: str, use_ssl: bool = False,
                 timeout: float = 10.0):
        parsed = urlparse(public_url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise RuntimeError("APP_PUBLIC_URL must be an HTTPS origin")
        if not host or not sender or not username or not password or not 1 <= port <= 65535:
            raise RuntimeError("SMTP account delivery is not configured")
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.sender = sender
        self.public_url = public_url.rstrip("/")
        self.use_ssl = use_ssl
        self.timeout = timeout

    @classmethod
    def from_environment(cls):
        return cls(
            host=os.getenv("SMTP_HOST", "").strip(),
            port=int(os.getenv("SMTP_PORT", "587")),
            username=os.getenv("SMTP_USER", ""),
            password=os.getenv("SMTP_PASSWORD", "") or os.getenv("SMTP_PASS", ""),
            sender=(os.getenv("MAIL_FROM", "") or os.getenv("FROM_EMAIL", "")).strip(),
            public_url=os.getenv("APP_PUBLIC_URL", "").strip(),
            use_ssl=(os.getenv("SMTP_USE_SSL", "") or os.getenv("SMTP_SECURE", "0")).strip().lower() in {"1", "true", "yes"},
            timeout=float(os.getenv("SMTP_TIMEOUT_SECONDS", "10")),
        )

    def send_verification(self, email: str, token: str) -> None:
        url = f"{self.public_url}/conta/verificar#token={token}"
        self._send(email, "Confirme seu e-mail — Vivaion Conecta",
                   "Confirme seu e-mail pelo link seguro abaixo.\n\n" + url + "\n\nO link expira em 24 horas.")

    def send_password_setup(self, email: str, token: str) -> None:
        url = f"{self.public_url}/conta/definir-senha#token={token}"
        self._send(email, "Defina sua senha — Vivaion Conecta",
                   "Você solicitou acesso ao Vivaion Conecta como aluno Vivaion.\n"
                   "Defina uma senha própria pelo link seguro abaixo.\n\n" + url +
                   "\n\nO link é de uso único e expira em 24 horas. Se não foi você, ignore esta mensagem.")

    def send_password_reset(self, email: str, token: str) -> None:
        url = f"{self.public_url}/conta/redefinir-senha#token={token}"
        self._send(email, "Redefina sua senha — Vivaion Conecta",
                   "Recebemos uma solicitação para redefinir a senha da sua conta Vivaion Conecta.\n\n" + url +
                   "\n\nO link é de uso único e expira em 30 minutos. Se não foi você, ignore esta mensagem; sua senha atual permanece válida.")

    def send_benefit_expiry(self, email: str, payload: dict) -> None:
        days = int(payload.get("days_remaining", 0))
        expires_on = str(payload.get("expires_on", ""))
        message = str(payload.get("message", ""))
        if days not in {1, 7, 30} or not expires_on or not message:
            raise ValueError("Invalid benefit expiry email payload")
        url = f"{self.public_url}/conta/avisos"
        self._send(email, "Seu benefício Vivaion Conecta está perto do vencimento",
                   message + "\n\nConsulte os avisos da sua conta: " + url +
                   "\nA mensalidade e as condições vigentes serão exibidas antes de contratar.")

    def _send(self, recipient: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(body)
        context = ssl.create_default_context()
        if self.use_ssl:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=context) as smtp:
                smtp.login(self.username, self.password)
                smtp.send_message(message)
            return
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(self.username, self.password)
            smtp.send_message(message)
