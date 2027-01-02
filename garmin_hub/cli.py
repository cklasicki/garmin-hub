"""Command line entry point for the initial diagnostic milestone."""

from __future__ import annotations

import argparse
import json
import os
import sys
import sqlite3
import tempfile
from pathlib import Path
from datetime import date, timedelta

from . import __version__
from .api import ApiError, Client
from .activities import PAGE_SIZE, type_key
from .classification import CATEGORIES, add_rule, load_rules, reclassify, set_override, read_local_record, remove_rule
from .activity_store import ActivityStore, default_data_dir
from .database_backup import backup_database, restore_database
from .config import ConfigError, configure, load_key
from .probe import run_probe
from .private_files import PrivateFileError
from .prompts import PromptError, TEMPLATE_TYPES
from .safe_logging import operational_logger
from .token_cache import TokenCache
from .services import HubServices
from .training_analytics import today_local
from .sync import MAX_ACTIVITY_SYNC_DAYS


def sync_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("podaj liczbę całkowitą") from None
    if not 1 <= days <= MAX_ACTIVITY_SYNC_DAYS:
        raise argparse.ArgumentTypeError(f"zakres historii aktywności: 1–{MAX_ACTIVITY_SYNC_DAYS} dni")
    return days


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
    parser = argparse.ArgumentParser(prog="garmin-hub", description="Garmin Training Data Hub")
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
    sync = commands.add_parser("sync", help="Pobierz pełne okno aktywności, szczegóły i FIT")
    sync.add_argument("--days", type=sync_days, default=30, help="1–90 dni (historia aktywności)")
    sync.add_argument("--data-dir", type=Path, default=default_data_dir())
    sync.add_argument("--output", type=Path, default=Path("reports/sync-report.json"),
                      help="Raport zbiorczy bez wartości pomiarów")
    options = sync.add_mutually_exclusive_group()
    options.add_argument("--skip-fit", action="store_true", help="Nie pobieraj plików FIT")
    options.add_argument("--refresh-fit", action="store_true", help="Pobierz ponownie nawet poprawny lokalny FIT")
    activities = commands.add_parser("activities", help="Wyświetl lokalny indeks ostatniej synchronizacji (offline)")
    activities.add_argument("--data-dir", type=Path, default=default_data_dir())
    activities.add_argument("--limit", type=int, default=10)
    activities.add_argument("--show-types", action="store_true", help="Lokalnie pokaż ID, nazwę i typ Garmina")
    rec = commands.add_parser("reclassify", help="Przelicz kategorie offline na zapisanych aktywnościach")
    rec.add_argument("--data-dir", type=Path, default=default_data_dir())
    rec.add_argument("--output", type=Path, default=Path("reports/reclassify-report.json"))
    rules = commands.add_parser("classify", help="Zarządzaj lokalnymi regułami i ręcznymi korektami")
    rules.add_argument("--data-dir", type=Path, default=default_data_dir())
    rule_cmd = rules.add_subparsers(dest="rule_command", required=True)
    rule_add = rule_cmd.add_parser("rule-add", help="Dodaj lub zaktualizuj regułę typu i opcjonalnej nazwy")
    rule_add.add_argument("--type", required=True, dest="type_key")
    rule_add.add_argument("--name-contains", default="")
    rule_add.add_argument("--category", required=True, choices=CATEGORIES)
    rule_remove = rule_cmd.add_parser("rule-remove", help="Usuń regułę typu i nazwy")
    rule_remove.add_argument("--type", required=True, dest="type_key")
    rule_remove.add_argument("--name-contains", default="")
    override = rule_cmd.add_parser("set", help="Ręcznie ustaw kategorię lokalnej aktywności")
    override.add_argument("--id", required=True)
    override.add_argument("--category", required=True, choices=CATEGORIES)
    clear = rule_cmd.add_parser("clear", help="Usuń ręczne nadpisanie")
    clear.add_argument("--id", required=True)
    rule_cmd.add_parser("show", help="Wyświetl lokalne reguły (mogą zawierać prywatne ID)")
    database = commands.add_parser("db", help="Lokalny magazyn SQLite (offline)")
    database.add_argument("--data-dir", type=Path, default=default_data_dir())
    db_commands = database.add_subparsers(dest="db_command", required=True)
    db_commands.add_parser("import", help="Importuj wszystkie lokalne aktywności bez Garmin API")
    db_commands.add_parser("status", help="Wyświetl zbiorczy stan bazy")
    db_commands.add_parser("backup", help="Utwórz prywatną, zweryfikowaną kopię SQLite")
    db_restore = db_commands.add_parser("restore", help="Odtwórz bazę ze zweryfikowanej prywatnej kopii")
    db_restore.add_argument("--source", required=True, type=Path, help="Plik kopii SQLite z uprawnieniami 600")
    serve = commands.add_parser("serve", aliases=("web",), help="Uruchom lokalny panel i API (tylko loopback)")
    serve.add_argument("--data-dir", type=Path, default=default_data_dir())
    serve.add_argument("--host", choices=("127.0.0.1", "localhost"), default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--dev-api-docs", action="store_true",
                       help="Włącz Swagger/OpenAPI tylko w trybie deweloperskim (ładuje zasoby z CDN)")
    fit = commands.add_parser("fit", help="Dekodowanie FIT i metryki offline")
    fit.add_argument("--data-dir", type=Path, default=default_data_dir())
    fit_commands = fit.add_subparsers(dest="fit_command", required=True)
    fit_import = fit_commands.add_parser("import", help="Dekoduj lokalne FIT do SQLite")
    fit_import.add_argument("--force", action="store_true")
    fit_commands.add_parser("status", help="Zbiorczy stan dekodowania")
    fit_s = fit_commands.add_parser("summary", help="Metryki sesji (prywatne dane)")
    fit_s.add_argument("--limit", type=int, default=10)
    fit_l = fit_commands.add_parser("laps", help="Okrążenia wybranej aktywności (prywatne dane)")
    fit_l.add_argument("--id", required=True)
    zones = commands.add_parser("zones", help="Strefy tętna Garmin i porównania FIT")
    zones.add_argument("--data-dir", type=Path, default=default_data_dir())
    zcmd = zones.add_subparsers(dest="zone_command", required=True)
    zcmd.add_parser("sync", help="Pobierz aktualne granice Garmin (jedno zapytanie API)")
    zlist = zcmd.add_parser("list", help="Pokaż ostatnią zapisaną konfigurację")
    zlist.add_argument("--sport", help="Filtr sportu, np. RUNNING")
    zhist = zcmd.add_parser("history", help="Historyczne czasy Garmin wg aktywności")
    zhist.add_argument("--limit", type=int, default=10)
    zhist.add_argument("--sport", help="Filtr sportu strefowego, np. RUNNING")
    zhist.add_argument("--json", action="store_true", help="Pełny wynik JSON zamiast krótkiego zestawienia")
    zquality = zcmd.add_parser("quality", help="Raport jakości stref (tylko odczyt, bez zapisu do bazy)")
    zquality.add_argument("--start", type=date.fromisoformat, help="Data początkowa YYYY-MM-DD")
    zquality.add_argument("--end", type=date.fromisoformat, help="Data końcowa YYYY-MM-DD")
    zcompare = zcmd.add_parser("compare", help="Jawne porównanie FIT wg aktualnego snapshotu, nie historia")
    zcompare.add_argument("--id", required=True)
    zcompare.add_argument("--sport", required=True, help="Sport z zones list")
    analytics = commands.add_parser("report", help="Raporty treningowe offline")
    analytics.add_argument("--data-dir", type=Path, default=default_data_dir())
    report_commands = analytics.add_subparsers(dest="report_command", required=True)
    weekly = report_commands.add_parser("weekly", help="Tygodnie poniedziałek–niedziela")
    weekly.add_argument("--weeks", type=int, default=4)
    weekly.add_argument("--end-date", type=date.fromisoformat)
    trends = report_commands.add_parser("trends", help="Trendy 7/30 dni, bez modelu gotowości")
    trends.add_argument("--end-date", type=date.fromisoformat)
    load = report_commands.add_parser("load", help="Obciążenie rolling 7/28 dni, tygodnie i iloraz 7:28 (opisowy)")
    load.add_argument("--weeks", type=int, default=12)
    load.add_argument("--end-date", type=date.fromisoformat)
    efficiency = report_commands.add_parser("efficiency", help="Efektywność biegu: prędkość przy tętnie, sesje porównywalne")
    efficiency.add_argument("--weeks", type=int, default=12)
    efficiency.add_argument("--end-date", type=date.fromisoformat)
    decoupling = report_commands.add_parser("decoupling", help="Dekuplaż tlenowy: spadek efektywności w drugiej połowie sesji")
    decoupling.add_argument("--weeks", type=int, default=12)
    decoupling.add_argument("--end-date", type=date.fromisoformat)
    prompt = commands.add_parser("prompt", help="Szablony promptów: tylko render lokalny, bez wysyłki do modelu")
    prompt_commands = prompt.add_subparsers(dest="prompt_command", required=True)
    prompt_list = prompt_commands.add_parser("list", help="Wyświetl typy, wersje i hash szablonów")
    prompt_list.add_argument("--data-dir", type=Path, default=default_data_dir())
    prompt_render = prompt_commands.add_parser("render", help="Zrenderuj prompt z zapisanego eksportu v2 do prywatnego pliku")
    prompt_render.add_argument("--type", required=True, choices=TEMPLATE_TYPES)
    prompt_render.add_argument("--out", default=None, help="Plik wyjściowy (domyślnie w katalogu danych, 600 w 700)")
    prompt_render.add_argument("--data-dir", type=Path, default=default_data_dir())
    recovery = commands.add_parser("recovery", help="Dane regeneracyjne Garmin")
    recovery.add_argument("--data-dir", type=Path, default=default_data_dir())
    rcmd = recovery.add_subparsers(dest="recovery_command", required=True)
    for name in ("sync", "status", "daily", "dashboard"):
        r = rcmd.add_parser(name)
        r.add_argument("--days", type=positive_days, default=7 if name in ("daily", "dashboard") else 30)
        r.add_argument("--end-date", type=date.fromisoformat)
    export = commands.add_parser("export", help="Prywatny eksport danych do ręcznego udostępnienia")
    export.add_argument("--data-dir", type=Path, default=default_data_dir())
    ex = export.add_subparsers(dest="export_command", required=True)
    chatgpt = ex.add_parser("chatgpt", help="Utwórz lokalny training-context-v2.json (bez sieci)")
    chatgpt.add_argument("--days", type=positive_days, default=30)
    chatgpt.add_argument("--end-date", type=date.fromisoformat)
    chatgpt.add_argument("--context-version", type=int, choices=(1, 2), default=2,
                         help="2 (domyślnie) lub 1 (poprzedni kontrakt training-context.json)")
    chatgpt.add_argument("--max-chars", type=int, default=None,
                         help="Budżet rozmiaru pliku v2 w znakach (domyślnie 60000, tylko v2)")
    validate_cmd = ex.add_parser("validate", help="Sprawdź zapisany plik względem schematu")
    validate_cmd.add_argument("--context-version", type=int, choices=(1, 2), default=2)
    args = parser.parse_args(argv)
    logger = None
    try:
        if args.command in ("serve", "web"):
            if not 1 <= args.port <= 65535:
                parser.error("--port musi należeć do zakresu 1–65535")
            try:
                import uvicorn
                from .web_api import create_app
            except ImportError:
                raise ConfigError("Zainstaluj interfejs WWW: python -m pip install -e '.[web]'") from None
            app = create_app(args.data_dir, dev_api_docs=args.dev_api_docs)
            if not (app.state.services.store.root / "training.sqlite3").exists():
                print("Uwaga: brak lokalnej bazy. Uruchom `./garmin-hub db import` w drugim terminalu.", file=sys.stderr)
            uvicorn.run(app, host=args.host, port=args.port, log_level="info", access_log=False)
            return 0
        if args.command == "prompt":
            services = HubServices(ActivityStore(args.data_dir))
            if args.prompt_command == "list":
                result = services.prompt_templates()
            else:
                result = services.render_prompt(args.type, args.out)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "export":
            services = HubServices(ActivityStore(args.data_dir))
            if args.export_command == "chatgpt":
                if args.context_version == 1:
                    if args.max_chars is not None:
                        parser.error("--max-chars dotyczy tylko --context-version 2")
                    result = services.training_context(args.days, args.end_date)
                elif args.max_chars is None:
                    result = services.training_context_v2(args.days, args.end_date)
                else:
                    result = services.training_context_v2(args.days, args.end_date, max_chars=args.max_chars)
            elif args.context_version == 1:
                result = services.validate_training_context()
            else:
                result = services.validate_training_context_v2()
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 0
        if args.command == "recovery" and args.recovery_command != "sync":
            services = HubServices(ActivityStore(args.data_dir))
            if args.recovery_command == "dashboard":
                result = services.recovery_dashboard(args.days, args.end_date)
            else:
                result = services.recovery_status(args.days, args.end_date) if args.recovery_command == "status" else services.recovery_daily(args.days, args.end_date)
            print(json.dumps(result,
                             ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if args.command == "report":
            if args.report_command == "decoupling":
                print(json.dumps(HubServices(ActivityStore(args.data_dir)).aerobic_decoupling(args.weeks, args.end_date),
                                 ensure_ascii=False, indent=2))
                return 0
            if args.report_command == "efficiency":
                print(json.dumps(HubServices(ActivityStore(args.data_dir)).running_efficiency(args.weeks, args.end_date),
                                 ensure_ascii=False, indent=2))
                return 0
            if args.report_command == "load":
                print(json.dumps(HubServices(ActivityStore(args.data_dir)).training_load(args.weeks, args.end_date),
                                 ensure_ascii=False, indent=2))
                return 0
            if args.report_command == "trends":
                print(json.dumps(HubServices(ActivityStore(args.data_dir)).recovery_trends(args.end_date),
                                 ensure_ascii=False, indent=2, allow_nan=False))
                return 0
            if not 1 <= args.weeks <= 52:
                parser.error("--weeks musi należeć do zakresu 1–52")
            print(json.dumps(HubServices(ActivityStore(args.data_dir)).weekly_report(args.weeks, args.end_date),
                             ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if args.command == "zones" and args.zone_command != "sync":
            store = ActivityStore(args.data_dir)
            services = HubServices(store)
            if args.zone_command == "list":
                result = services.zone_profiles(args.sport)
            elif args.zone_command == "history":
                if not 1 <= args.limit <= 1000:
                    parser.error("--limit musi należeć do zakresu 1–1000")
                result = services.zone_history(args.limit, args.sport)
                if not args.json:
                    for item in result:
                        fit = item["fit_estimate"]
                        print(f"{item['local_date'] or '—'}  {item['category']}  sport={item['zone_sport']}  "
                              f"konfiguracja={item['zone_reference']['status']}  "
                              f"pokrycie={'—' if fit['coverage_pct'] is None else str(fit['coverage_pct']) + '%'}  "
                              f"flagi={','.join(item['quality_flags']) or 'brak'}")
                    return 0
            elif args.zone_command == "quality":
                today = today_local()
                end = args.end or today
                start = args.start or end - timedelta(days=29)
                if start > end:
                    parser.error("--start musi być wcześniejsza niż --end")
                result = services.zone_quality(start, end)
            else:
                result = services.compare_activity_zones(args.id, args.sport)
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        if args.command == "fit":
            store = ActivityStore(args.data_dir)
            services = HubServices(store)
            if args.fit_command == "import":
                result = services.fit_import(force=args.force)
            elif args.fit_command == "status":
                result = services.fit_status()
            elif args.fit_command == "summary":
                if not 1 <= args.limit <= 1000:
                    parser.error("--limit musi należeć do zakresu 1–1000")
                result = services.fit_summary(args.limit)
            else:
                result = services.fit_laps(args.id)
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
            return 2 if isinstance(result, dict) and result.get("status") == "partial" else 0
        if args.command == "db":
            store = ActivityStore(args.data_dir)
            services = HubServices(store)
            if args.db_command == "import":
                result = services.import_cached_activities()
            elif args.db_command == "backup":
                result = backup_database(store)
            elif args.db_command == "restore":
                result = restore_database(store, args.source)
            else:
                result = services.database_status()
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2 if result.get("status") == "partial" else 0
        if args.command == "configure":
            configure(replace=args.replace)
            print("OK: klucz zapisany lokalnie (600). Nie został wyświetlony.")
            if "GARMIN_API_KEY" in os.environ:
                print("Uwaga: zmienna GARMIN_API_KEY ma pierwszeństwo przed zapisanym kluczem.")
            return 0
        if args.command == "reclassify":
            report = reclassify(ActivityStore(args.data_dir))
            write_report(args.output, report)
            print("Zmienione kategorie:", report["reclassified_count"])
            print("SQLite:", json.dumps(report["database"], ensure_ascii=False))
            print("Klasyfikacja:", json.dumps(report["classification"], ensure_ascii=False))
            print("Raport zbiorczy:", args.output)
            return 0 if report["database"]["status"] == "complete" else 2
        if args.command == "classify":
            store = ActivityStore(args.data_dir)
            if args.rule_command == "rule-add":
                add_rule(store, type_key_value=args.type_key, name_contains=args.name_contains, category=args.category)
            elif args.rule_command == "rule-remove":
                remove_rule(store, type_key_value=args.type_key, name_contains=args.name_contains)
            elif args.rule_command == "set":
                set_override(store, args.id, args.category)
            elif args.rule_command == "clear":
                set_override(store, args.id, None)
            else:
                store.prepare()
                print(json.dumps(load_rules(store), ensure_ascii=False, indent=2))
                return 0
            print("OK: reguła zapisana lokalnie. Uruchom reclassify, aby przeliczyć indeks offline.")
            return 0
        if args.command == "activities":
            if not 1 <= args.limit <= 1000:
                parser.error("--limit musi należeć do zakresu 1–1000")
            store = ActivityStore(args.data_dir)
            snapshot = store.load_index()
            print("Status ostatniej synchronizacji:", snapshot["report"]["status"])
            print("DATA        KATEGORIA             DETAIL       FIT")
            for item in sorted(snapshot["activities"], key=lambda x: x.get("date") or "", reverse=True)[:args.limit]:
                print(f"{item.get('date') or '-':12} {item['category']:21} {item['detail_status']:12} {item['fit_status']}")
                if args.show_types:
                    aid = item["activity_id"]
                    summary = read_local_record(store, aid, "summary.json")
                    detail = read_local_record(store, aid, "detail.json") if item.get("detail_status") == "ok" else None
                    print("  ID:", aid, "| Name:", json.dumps(summary.get("activityName"), ensure_ascii=False),
                          "| Type:", type_key(summary, "activityType"),
                          "| Detail type:", type_key(detail, "activityTypeDTO"))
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
        if args.command == "recovery":
            result = HubServices(ActivityStore(args.data_dir)).sync_recovery(client, days=args.days, end=args.end_date)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2 if result["status"] == "partial" else 0
        if args.command == "zones":
            print(json.dumps(HubServices(ActivityStore(args.data_dir)).sync_heart_rate_zones(client), ensure_ascii=False, indent=2))
            return 0
        if args.command == "auth":
            status, value = client.get_json("/activity-service/activity/activityTypes/simple")
            if not isinstance(value, (list, dict)):
                raise ApiError("unexpected_activity_types_format", status)
            print(f"OK: Bearer token działa – activity_types HTTP {status}.")
            return 0
        if args.command == "sync":
            store = ActivityStore(args.data_dir)
            print(f"Synchronizacja: {args.days} dni, pliki lokalne (prywatny magazyn).")
            report = HubServices(store).sync_activities(
                client,
                days=args.days,
                skip_fit=args.skip_fit,
                refresh_fit=args.refresh_fit,
                progress=lambda n, total: print(f"Aktywność {n}/{total}") if n == total or n % 5 == 0 else None,
            )
            write_report(args.output, report)
            print("Status:", report["status"])
            print("Aktywności:", report["counts"]["summaries_saved"],
                  "| szczegóły:", report["counts"]["details_saved"],
                  "| FIT pobrane:", report["counts"]["fit_downloaded"],
                  "| FIT z cache:", report["counts"]["fit_cached"])
            print("Klasyfikacja:", json.dumps(report["classification"], ensure_ascii=False))
            print("SQLite:", json.dumps(report["database"], ensure_ascii=False))
            print("Raport zbiorczy:", args.output)
            return 0 if report["status"] == "complete" and report["database"]["status"] == "complete" else 2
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
    except PromptError as exc:
        print(f"BŁĄD PROMPTU: {exc}", file=sys.stderr)
        return 1
    except ApiError as exc:
        print(f"BŁĄD API: {exc}", file=sys.stderr)
        if exc.status == 401:
            print("Sprawdź ważność i poprawność klucza.", file=sys.stderr)
        elif exc.status == 429:
            print("Limit zapytań – odczekaj przed ponowną próbą.", file=sys.stderr)
        return 1
    except (OSError, EOFError, ValueError, KeyError, TypeError, sqlite3.Error):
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
