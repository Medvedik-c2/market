import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from curl_cffi import requests as curl_requests

# С 21.12.2026 сайт msk.t2.ru отвечает не JSON, а HTML-страницей антибот-валидации
# NGENIX («T2 - validation», HTTP 503 + cookies ngx_s_id/challenge_attempt_id):
# браузер выполняет JS-проверку, а urllib/requests (TLS OpenSSL) и часть
# TLS-профилей браузеров получают 503. Cookies сами по себе не помогают —
# NGENIX смотрит именно на TLS/HTTP-отпечаток клиента.
#
# Поэтому запросы идут через curl_cffi (TLS-отпечаток браузера) уровнями,
# от самого дешёвого к самому надёжному:
#   1. api.t2.ru — тот же эндпоинт на хосте API (его использует приложение t2),
#      антибот его не проверяет: работает без браузера и без cookies;
#   2. региональный поддомен (REGIONAL_API_URL) — обмен там тот же (сверено:
#      статистика совпадает с api.t2.ru до последнего лота), а NGENIX на его
#      кластере настроен мягче и пропускает даже TLS-отпечаток OpenSSL;
#   3. msk.t2.ru с перебором TLS-профилей curl_cffi — NGENIX банит профили
#      выборочно (на 21.12.2026 firefox133/chrome131/chrome124 получают 503,
#      а chrome120/edge101/safari15_5 — 200);
#   4. headless-браузер Playwright — проходит JS-валидацию и отдаёт JSON;
#      нужен, только если забанены все профили из списка (необязательная
#      зависимость: pip install playwright && playwright install chromium).
API_URL = "https://api.t2.ru/api/exchange/lots/stats/volumes"
SITE_API_URL = "https://msk.t2.ru/api/exchange/lots/stats/volumes"
# Региональные поддомены (kazan, krasnodar, novosibirsk, ... — их полтора десятка)
# отдают тот же всероссийский обмен и все указывают на один кластер NGENIX
# (212.193.146.65 / 212.193.147.46), где политика антибота мягче, чем на
# msk.t2.ru (212.193.144.228). Это запасной хост: перебирать города смысла нет —
# это одна и та же ферма, и лишние хосты только привлекают внимание WAF.
REGIONAL_API_URL = "https://kazan.t2.ru/api/exchange/lots/stats/volumes"
API_URLS = (API_URL, REGIONAL_API_URL, SITE_API_URL)

# Порядок перебора TLS-профилей curl_cffi. Профили периодически попадают
# в бан-лист NGENIX — тогда рабочим станет следующий из списка.
IMPERSONATE_PROFILES = ("chrome120", "edge101", "safari15_5", "chrome104", "chrome110")
REQUEST_HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}
# Нормальный ответ API приходит быстрее секунды, а «зависшие» соединения
# отваливаются только по таймауту — поэтому таймаут короткий и есть ретраи.
REQUEST_TIMEOUT = 10
REQUEST_ATTEMPTS = 4
VALIDATION_TITLE = "T2 - validation"
BROWSER_TIMEOUT_MS = 45_000
# В headless-Chromium User-Agent по умолчанию содержит «HeadlessChrome» —
# антиботы такое подсвечивают, поэтому подставляем обычный браузерный UA.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Последний профиль, который реально прошёл, — с него начинается следующий запрос.
_active_profile = IMPERSONATE_PROFILES[0]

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


class AntibotBlockedError(RuntimeError):
    """Антибот t2 (NGENIX) вернул HTML-страницу валидации вместо JSON."""


def _is_validation_response(response) -> bool:
    """Похож ли ответ на страницу антибот-валидации NGENIX."""
    if response.status_code not in (403, 503):
        return False
    if "text/html" in response.headers.get("content-type", "").lower():
        return True
    return VALIDATION_TITLE in response.text[:2048]


def _profile_order() -> list[str]:
    """Порядок перебора TLS-профилей: последний рабочий — первым."""
    return [_active_profile] + [p for p in IMPERSONATE_PROFILES if p != _active_profile]


def _get_json(url: str, impersonate: str) -> dict:
    """GET JSON с API биржи; на странице валидации поднимает AntibotBlockedError."""
    response = curl_requests.get(
        url,
        impersonate=impersonate,
        headers=REQUEST_HEADERS,
        timeout=REQUEST_TIMEOUT,
    )
    if _is_validation_response(response):
        raise AntibotBlockedError(
            f"антибот NGENIX (HTTP {response.status_code}) вместо JSON, отпечаток {impersonate}"
        )
    if response.status_code != 200:
        raise RuntimeError(f"API вернул HTTP {response.status_code}")
    return json.loads(response.text)


def _fetch_json_via_browser(traffic_type: str) -> dict:
    """Последний рубеж: headless-браузер проходит JS-валидацию NGENIX.

    Страница валидации сама выполняет JS и выставляет cookies (ngx_s_id,
    challenge_attempt_id, hv_token), после чего документ перезагружается и в нём
    оказывается JSON ответа API. Playwright — необязательная зависимость:
    без него поднимается понятная ошибка с подсказкой по установке.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise AntibotBlockedError(
            "антибот NGENIX заблокировал все TLS-профили, а headless-браузер недоступен: "
            "pip install playwright && playwright install chromium"
        ) from error

    url = f"{SITE_API_URL}?trafficType={traffic_type}"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            context = browser.new_context(locale="ru-RU", user_agent=BROWSER_USER_AGENT)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=BROWSER_TIMEOUT_MS)
            # JS-валидация несколько раз перезагружает документ (в т.ч. через
            # about:blank), поэтому ждём JSON ручным опросом, а не wait_for_function.
            deadline = time.monotonic() + BROWSER_TIMEOUT_MS / 1000
            while time.monotonic() < deadline:
                try:
                    text = page.inner_text("body").strip()
                except Exception:
                    text = ""       # документ в этот момент перезагружается
                if text.startswith("{"):
                    return json.loads(text)
                page.wait_for_timeout(500)
            raise AntibotBlockedError("headless-браузер не дождался JSON после валидации NGENIX")
        except AntibotBlockedError:
            raise
        except Exception as error:
            raise AntibotBlockedError(
                f"headless-браузер не прошёл валидацию NGENIX: {error}"
            ) from error
        finally:
            browser.close()


def _fetch_json(traffic_type: str) -> dict:
    """JSON ответа API: перебор хостов (api.t2.ru, затем msk.t2.ru) и TLS-профилей."""
    global _active_profile
    last_error: Exception | None = None

    for base_url in API_URLS:
        url = f"{base_url}?trafficType={traffic_type}"
        for profile in _profile_order():
            try:
                payload = _get_json(url, profile)
            except AntibotBlockedError as error:
                last_error = error      # отпечаток в бане — пробуем следующий
                continue
            except (curl_requests.RequestsError, RuntimeError, ValueError) as error:
                last_error = error      # сеть / не-200 — переходим к следующему хосту
                break
            _active_profile = profile   # запоминаем рабочий отпечаток
            return payload

    if isinstance(last_error, AntibotBlockedError):
        return _fetch_json_via_browser(traffic_type)

    raise last_error or RuntimeError("нет доступных хостов API")


def fetch_volumes(traffic_type: str) -> list[dict]:
    """Загружает объёмы лотов и их количество из API биржи T2."""
    payload: dict | None = None
    last_error: Exception | None = None

    for attempt in range(1, REQUEST_ATTEMPTS + 1):
        try:
            payload = _fetch_json(traffic_type)
            break
        except AntibotBlockedError as error:
            last_error = error
            break                       # антибот не лечится ретраями
        except (curl_requests.RequestsError, RuntimeError, ValueError) as error:
            last_error = error
            if attempt < REQUEST_ATTEMPTS:
                time.sleep(1.5 * attempt)

    if payload is None:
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
