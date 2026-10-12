"""Create, list, reset or deactivate HQ users (founder = admin + up to 3 staff).

    python scripts/create_user.py add --name "Founder" --email you@letsautomation.in --role admin
    python scripts/create_user.py list
    python scripts/create_user.py reset --email hr@letsautomation.in
    python scripts/create_user.py deactivate --email old@letsautomation.in

In Docker:  docker compose exec api python /app/scripts/create_user.py add ...
Passwords are prompted when --password is omitted (keeps them out of shell history).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402

from app.db.session import sessionmaker  # noqa: E402
from app.models import Role, User  # noqa: E402
from app.services.auth import MIN_PASSWORD_LEN, add_user, hash_password  # noqa: E402


def _password(given: str | None) -> str:
    if given:
        return given
    pw = getpass.getpass("Password: ")
    if pw != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    if len(pw) < MIN_PASSWORD_LEN:
        sys.exit(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
    return pw


async def run(args: argparse.Namespace) -> None:
    async with sessionmaker()() as db:
        if args.cmd == "add":
            try:
                u = await add_user(db, args.name, args.email, _password(args.password), Role(args.role))
            except ValueError as e:
                sys.exit(str(e))
            print(f"Created {u.role.value} user #{u.id}: {u.email}")
            return
        if args.cmd == "list":
            for u in (await db.execute(select(User).order_by(User.id))).scalars():
                print(f"#{u.id:<3} {u.email:<35} {u.role.value:<6} {'active' if u.active else 'disabled'}  {u.name}")
            return
        u = (await db.execute(select(User).where(User.email == args.email.strip().lower()))).scalar_one_or_none()
        if u is None:
            sys.exit(f"No user {args.email}.")
        if args.cmd == "reset":
            u.password_hash, u.active = hash_password(_password(args.password)), True
        else:
            u.active = False
        await db.commit()
        print(f"{args.cmd}: {u.email} done.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--name", required=True)
    a.add_argument("--email", required=True)
    a.add_argument("--role", choices=[r.value for r in Role], default="staff")
    a.add_argument("--password")
    sub.add_parser("list")
    r = sub.add_parser("reset")
    r.add_argument("--email", required=True)
    r.add_argument("--password")
    d = sub.add_parser("deactivate")
    d.add_argument("--email", required=True)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
