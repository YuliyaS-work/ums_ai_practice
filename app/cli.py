"""One-off operator commands."""

import argparse
import asyncio
import getpass
import os
import sys

from pydantic import EmailStr, TypeAdapter, ValidationError

from app.bootstrap import build_container
from app.core.config import get_settings
from app.core.errors import AppError


async def create_super_admin(email: str, first_name: str, last_name: str, password: str) -> int:
    container = build_container(get_settings())
    try:
        user_id = await container.users.create_super_admin(
            email=email, password=password, first_name=first_name, last_name=last_name
        )
    except AppError as err:
        print(f"{err.code}: {err.message}", file=sys.stderr)
        return 1
    finally:
        await container.aclose()
    print(user_id)
    return 0


def details_are_usable(email: str, first_name: str, last_name: str) -> bool:
    """An address without "@" would be looked up as a username, so nobody could sign in."""
    try:
        TypeAdapter(EmailStr).validate_python(email)
    except ValidationError:
        return False
    return bool(first_name and last_name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-super-admin")
    admin.add_argument("--email", required=True)
    admin.add_argument("--first-name", required=True)
    admin.add_argument("--last-name", required=True)
    args = parser.parse_args(argv)
    email, first_name, last_name = (
        value.strip() for value in (args.email, args.first_name, args.last_name)
    )
    if not details_are_usable(email, first_name, last_name):
        print("VALIDATION_ERROR: Give a valid email, first name, and last name", file=sys.stderr)
        return 1
    # Never a command-line argument: it would stay in shell history and the process list.
    password = os.environ.get("UMS_SUPER_ADMIN_PASSWORD") or getpass.getpass("Password: ")
    return asyncio.run(create_super_admin(email, first_name, last_name, password))


if __name__ == "__main__":
    raise SystemExit(main())
