"""Create the first Conecta HML admin without accepting credentials as arguments."""
from __future__ import annotations

import getpass
import re
import sys
import uuid

from sqlalchemy import select, text

from app.db.models import Account, AccountCredential, AuditEvent, StaffMembership
from app.db.session import create_product_engine, create_session_factory
from app.services.auth import hash_password

EXPECTED_DATABASE = "vivaion_conecta_hml"


def main() -> int:
    email = input("E-mail exclusivo do avaliador inicial: ").strip().casefold()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+", email):
        print("E-mail inválido.", file=sys.stderr)
        return 2
    password = getpass.getpass("Senha (mínimo 12 caracteres): ")
    confirmation = getpass.getpass("Confirme a senha: ")
    if password != confirmation or len(password) < 12 or len(password) > 128:
        print("Senha inválida ou confirmação diferente.", file=sys.stderr)
        return 2

    engine = create_product_engine()
    Session = create_session_factory(engine)
    try:
        with Session.begin() as db:
            database_name = db.execute(text("SELECT current_database()")).scalar_one()
            if database_name != EXPECTED_DATABASE:
                print("Recusado: o bootstrap só pode atuar no banco Conecta HML.", file=sys.stderr)
                return 3
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('conecta-hml:first-admin', 0))"))
            existing_admin = db.scalar(select(StaffMembership.account_id).where(
                StaffMembership.role == "admin", StaffMembership.active.is_(True)
            ).limit(1))
            if existing_admin is not None:
                print("Já existe um administrador ativo; nenhum dado foi alterado.", file=sys.stderr)
                return 4
            if db.scalar(select(Account.id).where(Account.email_normalized == email)) is not None:
                print("A conta já existe; use o procedimento autenticado de equipe.", file=sys.stderr)
                return 5
            account = Account(id=uuid.uuid4(), email_normalized=email, status="active")
            db.add(account)
            db.flush()
            db.add(AccountCredential(account_id=account.id, password_hash=hash_password(password)))
            db.add(StaffMembership(account_id=account.id, role="admin", active=True))
            db.add(AuditEvent(
                actor_account_id=account.id,
                action="staff.initial_admin_created",
                target_type="staff_membership",
                target_id=str(account.id),
                details={"method": "hml_console_bootstrap"},
            ))
        print("Administrador inicial criado no banco Vivaion Conecta HML.")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
