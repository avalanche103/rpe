import argparse
import sys
from pathlib import Path

from app.services.backup import create_backup, list_backups, restore_database, safe_backup_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Бэкап базы PFC Arsenal Dzerzhinsk")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create", help="Сделать копию базы")
    sub.add_parser("list", help="Показать копии")
    restore = sub.add_parser("restore", help="Восстановить базу из копии")
    restore.add_argument("name", help="Имя файла в каталоге бэкапов или путь к .db")
    args = parser.parse_args(argv)

    if args.command == "create":
        path = create_backup()
        print(path)
        return 0
    if args.command == "list":
        for item in list_backups():
            print(f"{item.created_at:%Y-%m-%d %H:%M:%S}\t{item.size}\t{item.name}")
        return 0

    source = Path(args.name)
    if not source.exists():
        source = safe_backup_path(args.name)
    safety = restore_database(source)
    print(f"restored from {source}")
    print(f"safety backup {safety}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
