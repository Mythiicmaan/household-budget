"""Command line entry point.

python -m budget                  run the app under the watcher, which restarts it when a new
                                  commit lands on main (what the scheduled task runs); same as
                                  "python -m budget watch"
python -m budget serve            run the server once on 127.0.0.1:8765, without the watcher
python -m budget set-pin          set or change the shared PIN
python -m budget migrate          apply database migrations
python -m budget backup           back up the database now
python -m budget restore FILE     replace the database with a backup (stop the app first)
"""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
import threading
from pathlib import Path

HOST = "127.0.0.1"  # never listen on the LAN; phones come in through Tailscale
PORT = 8765


def log_config(logs_dir: Path) -> dict:
    """Uvicorn + app logging to the console and to logs/app.log (rotated, 5 x 2 MB)."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    handler = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": str(logs_dir / "app.log"),
        "maxBytes": 2_000_000,
        "backupCount": 5,
        "encoding": "utf-8",
        "formatter": "plain",
    }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
        "handlers": {
            "file": handler,
            "console": {"class": "logging.StreamHandler", "formatter": "plain"},
        },
        "loggers": {
            "uvicorn": {"handlers": ["file", "console"], "level": "INFO", "propagate": False},
            "uvicorn.error": {"level": "INFO"},
            "uvicorn.access": {"handlers": ["file"], "level": "WARNING", "propagate": False},
            "budget": {"handlers": ["file", "console"], "level": "INFO", "propagate": False},
        },
    }


def serve(cfg, port: int, *, watched: bool = False) -> int:
    """Run the server until it is stopped (Ctrl+C, or the watcher closing stdin)."""
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            "budget.app:app",
            host=HOST,
            port=port,
            proxy_headers=False,
            log_config=log_config(cfg.paths.logs),
            timeout_graceful_shutdown=10,
        )
    )
    if watched:
        threading.Thread(target=exit_when_stdin_closes, args=(server,), daemon=True).start()
    try:
        server.run()
    except Exception:
        logging.getLogger("budget").exception("The server stopped with an error")
        raise
    return 0 if server.started else 3  # 3: it never got going (port taken, startup failed)


def exit_when_stdin_closes(server) -> None:
    """Under the watcher, stdin is a pipe that it closes to ask for a clean stop."""
    try:
        while sys.stdin.buffer.read(1024):
            pass
    except (OSError, ValueError, AttributeError):
        pass
    server.should_exit = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m budget")
    parser.add_argument(
        "command",
        nargs="?",
        default="watch",
        choices=["watch", "serve", "set-pin", "migrate", "backup", "restore"],
    )
    parser.add_argument("file", nargs="?", help="backup file (restore only)")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--yes", action="store_true", help="restore without asking")
    parser.add_argument("--watched", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    from budget.config import load_config

    cfg = load_config()

    if args.command == "watch":
        from budget import watch  # standard library only, so a broken commit can't stop it

        return watch.run(cfg.paths.logs, args.port)  # its own watch.log; the server owns app.log

    if args.command == "serve":
        return serve(cfg, args.port, watched=args.watched)

    from budget.db import make_engine, make_sessionmaker, migrate, session_scope

    if args.command == "restore":
        from budget import backup

        if not args.file:
            print("Usage: python -m budget restore <backup file>")
            return 2
        src = Path(args.file)
        if not args.yes:
            answer = input(f"Replace {cfg.paths.db} with {src}? Type RESTORE to continue: ")
            if answer.strip() != "RESTORE":
                print("Cancelled. Nothing changed.")
                return 1
        try:
            aside = backup.restore(src, cfg.paths.db)
        except backup.BackupError as exc:
            print(f"Restore stopped: {exc}")
            return 1
        print(f"Restored from {src}. The previous database was kept as {aside}.")
        return 0

    engine = make_engine(cfg.paths.db)
    migrate(engine)
    if args.command == "migrate":
        print(f"Database is up to date: {cfg.paths.db}")
        return 0

    if args.command == "backup":
        import logging.config

        from budget import backup

        logging.config.dictConfig(log_config(cfg.paths.logs))
        result, failure = None, None
        with session_scope(make_sessionmaker(engine)) as s:
            try:  # caught inside the session so the failure is saved, not rolled back
                result = backup.backup_and_record(s, cfg.paths.db, cfg.backup_dir)
            except backup.BackupError as exc:
                failure = exc
        engine.dispose()
        if failure:
            print(f"Backup FAILED: {failure}")
            return 1
        print(f"Backup written: {result.file}")
        return 0

    from budget import auth

    pin = getpass.getpass("New PIN (4-12 digits): ")
    if pin != getpass.getpass("Repeat PIN: "):
        print("PINs don't match.")
        return 1
    try:
        with session_scope(make_sessionmaker(engine)) as s:
            auth.set_pin(s, pin)
    except ValueError as exc:
        print(exc)
        return 1
    print("PIN saved. Restart the app so phones are asked to sign in again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
