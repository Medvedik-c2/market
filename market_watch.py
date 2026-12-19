import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

API_URL = "https://msk.t2.ru/api/exchange/lots/stats/volumes"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
# Нормальный ответ API приходит быстрее секунды, а «зависшие» соединения
# отваливаются только по таймауту — поэтому таймаут короткий и есть ретраи.
REQUEST_TIMEOUT = 10
REQUEST_ATTEMPTS = 4

SOURCES = [
    {
        "category": "internet",
        "traffic_type": "data",
        "targets": {6, 7, 10},
        "unit": "ГБ",
    },
    {
        "category": "calls",
        "traffic_type": "voice",
        "targets": {100},
        "unit": "мин",
    },
    {
        "category": "sms",
        "traffic_type": "sms",
        "targets": {50, 100},
        "unit": "SMS",
    },
]

OUT_FILE = Path(__file__).resolve().parent / "t2_market_log.csv"
FIELDNAMES = ["timestamp", "category", "volume", "unit", "total_lots"]


def fetch_volumes(traffic_type: str) -> list[dict]:
    """Загружает объёмы лотов и их количество из API биржи T2."""
    url = f"{API_URL}?trafficType={traffic_type}"
    last_error: Exception | None = None
    payload: dict = {}

    for attempt in range(1, REQUEST_ATTEMPTS + 1):
        try:
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except (OSError, ValueError) as error:
            last_error = error
            if attempt < REQUEST_ATTEMPTS:
                time.sleep(1.5 * attempt)
    else:
        raise RuntimeError(f"Не удалось получить данные для trafficType={traffic_type}: {last_error}")

    meta = payload.get("meta") or {}
    if meta.get("status") != "OK":
        raise RuntimeError(f"API вернул ошибку для trafficType={traffic_type}: {meta.get('message')}")

    return payload.get("data") or []


def collect_section(config: dict, timestamp: str) -> list[dict]:
    lots_by_volume: dict[int, int] = {}

    for item in fetch_volumes(config["traffic_type"]):
        volume = int(item["volume"])
        if volume not in config["targets"]:
            continue
        lots_by_volume[volume] = lots_by_volume.get(volume, 0) + int(item["count"])

    return [
        {
            "timestamp": timestamp,
            "category": config["category"],
            "volume": volume,
            "unit": config["unit"],
            "total_lots": total_lots,
        }
        for volume, total_lots in sorted(lots_by_volume.items())
        if total_lots > 0
    ]


def fetch_snapshot() -> list[dict]:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    all_rows = []

    for source in SOURCES:
        all_rows.extend(collect_section(source, now))

    return all_rows


def append_csv(records: list[dict]) -> None:
    file_exists = OUT_FILE.exists() and OUT_FILE.stat().st_size > 0
    with OUT_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerows(records)


def run_once() -> list[dict]:
    data = fetch_snapshot()
    if not data:
        raise RuntimeError("Не удалось найти целевые лоты ни в одном разделе")
    append_csv(data)
    for row in data:
        print(row, flush=True)
    return data


def run_loop(interval: int) -> None:
    print(f"Сбор каждые {interval} с (Ctrl+C — остановить)", flush=True)

    while True:
        started = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            run_once()
        except Exception as error:  # сетевая ошибка не должна ронять цикл
            print(f"[{started}] Ошибка сбора: {error}", file=sys.stderr, flush=True)

        next_tick = (int(time.time()) // interval + 1) * interval
        time.sleep(max(1, next_tick - time.time()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Снимки лотов биржи t2 в CSV-лог.")
    parser.add_argument(
        "--loop",
        action="store_true",
        help="собирать данные бесконечно с заданным интервалом",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="интервал в секундах для --loop (по умолчанию %(default)s)",
    )
    args = parser.parse_args(argv)

    if args.loop:
        if args.interval < 1:
            parser.error("--interval должен быть >= 1 секунды")
        try:
            run_loop(args.interval)
        except KeyboardInterrupt:
            print("Остановлено пользователем", flush=True)
        return 0

    run_once()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
