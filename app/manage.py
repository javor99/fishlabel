"""Manage accounts from the command line (works even if nobody can log in):

    python -m app.manage create-user "Ivor" --role admin          # asks for the password
    python -m app.manage create-user "Anemo 1" --password-env PW  # password from an environment variable (not visible in `ps`)
    python -m app.manage list | set-password NAME | deactivate NAME | activate NAME | delete NAME
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from .config import Settings
from .container import build_container
from .domain.errors import DomainError
from .domain.models import Actor, Role


def _password(args) -> str:
    if getattr(args, "password_env", None):
        pw = os.environ.get(args.password_env, "")
        if not pw:
            sys.exit(f"environment variable {args.password_env} is empty")
        return pw
    a, b = getpass.getpass("Password: "), getpass.getpass("Again: ")
    if a != b:
        sys.exit("passwords do not match")
    return a


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="app.manage", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    cu = sub.add_parser("create-user"); cu.add_argument("name"); cu.add_argument("--role", choices=["admin", "member"], default="member"); cu.add_argument("--password-env")
    sub.add_parser("list")
    sp = sub.add_parser("set-password"); sp.add_argument("name"); sp.add_argument("--password-env")
    for c in ("deactivate", "activate", "delete"):
        sub.add_parser(c).add_argument("name")
    args = ap.parse_args(argv)
    auth = build_container(Settings.from_env()).auth_service
    cli = Actor("cli", "cli", Role.ADMIN, "cli")
    try:
        if args.cmd == "list":
            for u in auth.list_users():
                print(f"{u.name:<20} {u.role.value:<7} {'active' if u.active else 'DISABLED'}")
            return 0
        if args.cmd == "create-user":
            u = auth.create_user(args.name, _password(args), Role(args.role)); print(f"created {u.name} ({u.role.value})")
            return 0
        u = auth.users.get_by_name(args.name)
        if not u:
            sys.exit(f"no account called {args.name!r}")
        if args.cmd == "set-password":
            auth.set_password(u.id, _password(args))
        elif args.cmd in ("deactivate", "activate"):
            auth.update_user(cli, u.id, active=args.cmd == "activate")
        elif args.cmd == "delete":
            auth.delete_user(cli, u.id)
        print("done")
        return 0
    except DomainError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    raise SystemExit(main())
