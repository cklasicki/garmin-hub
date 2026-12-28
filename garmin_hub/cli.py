"""Command line entry point for the initial diagnostic milestone."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from . import __version__
from .api import ApiError, Client
from .config import ConfigError, configure, load_key
from .probe import run_probe
from .private_files import PrivateFileError
from .safe_logging import operational_logger
from .token_cache import TokenCache


def positive_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("podaj liczbę całkowitą") from None
    if not 1 <= days <= 30:
        raise argparse.ArgumentTypeError("zakres PoC: 1–30 dni")
    return days


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".probe-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def print_result(item: dict) -> None:
    status = item["status"]
    msg = f"HTTP {item['http']}" if item.get("http") is not None else item.get("reason", "")
    print(f"{item['name']:24} {status:18} {msg}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="garmin-hub", description="Garmin Personal API – PoC diagnostyczny")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("configure", help="Bezpiecznie zapisz klucz w lokalnym katalogu użytkownika")
    config.add_argument("--replace", action="store_true", help="Zastąp poprzednio zapisany klucz")
    auth = commands.add_parser("auth", help="Autoryzacja")
    auth_commands = auth.add_subparsers(dest="auth_command", required=True)
    auth_test = auth_commands.add_parser("test", help="Sprawdź token i dostęp do API")
    auth_test.add_argument("--force-refresh", action="store_true", help="Wymuś pobranie nowego tokena")
    auth_commands.add_parser("clear-cache", help="Usuń lokalny token bez usuwania klucza API")
    probe = commands.add_parser("probe", help="Sprawdź dostępne endpointy i schematy odpowiedzi")
    probe.add_argument("--days", type=positive_days, default=30)
    probe.add_argument("--include-fit", action="store_true", help="Sprawdź pobranie jednego oryginalnego pliku")
    probe.add_argument("--output", type=Path, default=Path("reports/probe-report.json"))
    args = parser.parse_args(argv)
    logger = None
    try:
        if args.command == "configure":
            configure(replace=args.replace)
            print("OK: klucz zapisany lokalnie (600). Nie został wyświetlony.")
            if "GARMIN_API_KEY" in os.environ:
                print("Uwaga: zmienna GARMIN_API_KEY ma pierwszeństwo przed zapisanym kluczem.")
            return 0
        cache = TokenCache()
        if args.command == "auth" and args.auth_command == "clear-cache":
            with cache.locked():
                cache.clear()
            print("OK: lokalny token usunięty. Klucz API pozostaje bez zmian.")
            return 0
        key = load_key()
        logger = operational_logger()
        client = Client(cache=cache, logger=logger)
        source = client.authenticate(key, force_refresh=getattr(args, "force_refresh", False))
        print("OK: aktywny access token (" + ("cache lokalny" if source == "cache" else "nowa autoryzacja") + ").")
        if args.command == "auth":
            status, value = client.get_json("/activity-service/activity/activityTypes/simple")
            if not isinstance(value, (list, dict)):
                raise ApiError("unexpected_activity_types_format", status)
            print(f"OK: Bearer token działa – activity_types HTTP {status}.")
            return 0
        print("Diagnostyka: maksymalnie 5 aktywności, do 7 dni danych zdrowotnych, bez zapisu wartości.")
        report = run_probe(client, days=args.days, include_fit=args.include_fit, on_result=print_result)
        write_report(args.output, report)
        print(f"Raport zapisany: {args.output}")
        print("Raport zawiera metadane pól i statusy, a nie wartości. Przejrzyj go przed udostępnieniem.")
        statuses = [item["status"] for item in report["endpoints"]]
        return 2 if any(s in ("error", "unexpected_format") for s in statuses) else 0
    except (ConfigError, PrivateFileError) as exc:
        print(f"BŁĄD KONFIGURACJI: {exc}", file=sys.stderr)
        return 1
    except ApiError as exc:
        print(f"BŁĄD API: {exc}", file=sys.stderr)
        if exc.status == 401:
            print("Sprawdź ważność i poprawność klucza.", file=sys.stderr)
        elif exc.status == 429:
            print("Limit zapytań – odczekaj przed ponowną próbą.", file=sys.stderr)
        return 1
    except (OSError, EOFError):
        print("BŁĄD: nie można bezpiecznie odczytać lub zapisać lokalnego pliku.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nPrzerwano.", file=sys.stderr)
        return 130
    finally:
        if logger is not None:
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)
