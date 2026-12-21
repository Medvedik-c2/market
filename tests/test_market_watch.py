"""Тесты market_watch: обход антибот-валидации NGENIX.

Все запросы замоканы — сеть не используется.
"""
import json
import sys

import pytest
from curl_cffi import requests as curl_requests

import market_watch as mw

VALIDATION_HTML = (
    '<!DOCTYPE html><html lang="ru"><head><title>T2 - validation</title>'
    '</head><body>проверяем браузер…</body></html>'
)
PAYLOAD = {"meta": {"status": "OK", "message": None}, "data": [{"volume": 6.0, "count": 10}]}


class _FakeResponse:
    def __init__(self, status_code=200, text="", content_type="application/json"):
        self.status_code = status_code
        self.text = text
        self.headers = {"content-type": content_type}


# --- распознавание страницы антибот-валидации ---------------------------------

def test_validation_page_detected_by_html_content_type():
    response = _FakeResponse(503, VALIDATION_HTML, "text/html; charset=utf-8")
    assert mw._is_validation_response(response)


def test_validation_page_detected_by_title_without_html_header():
    response = _FakeResponse(503, VALIDATION_HTML, "")
    assert mw._is_validation_response(response)


def test_regular_responses_are_not_validation_page():
    assert not mw._is_validation_response(_FakeResponse(200, json.dumps(PAYLOAD)))
    assert not mw._is_validation_response(_FakeResponse(503, "upstream timeout", "text/plain"))
    assert not mw._is_validation_response(_FakeResponse(404, VALIDATION_HTML, "text/html"))


# --- один запрос через curl_cffi ----------------------------------------------

def test_get_json_parses_200(monkeypatch):
    monkeypatch.setattr(mw.curl_requests, "get",
                        lambda url, **kw: _FakeResponse(200, json.dumps(PAYLOAD)))
    assert mw._get_json(f"{mw.API_URL}?trafficType=data", "chrome120") == PAYLOAD


def test_get_json_raises_antibot_error_on_validation_page(monkeypatch):
    monkeypatch.setattr(mw.curl_requests, "get",
                        lambda url, **kw: _FakeResponse(503, VALIDATION_HTML, "text/html"))
    with pytest.raises(mw.AntibotBlockedError):
        mw._get_json(f"{mw.SITE_API_URL}?trafficType=data", "firefox133")


# --- перебор TLS-профилей и хостов --------------------------------------------

def test_profile_order_starts_with_active(monkeypatch):
    monkeypatch.setattr(mw, "_active_profile", "edge101")
    assert mw._profile_order() == ["edge101", "chrome120", "safari15_5", "chrome104", "chrome110"]


def test_fetch_json_switches_profile_when_blocked(monkeypatch):
    monkeypatch.setattr(mw, "_active_profile", "firefox133")
    monkeypatch.setattr(mw, "API_URLS", (mw.SITE_API_URL,))
    seen = []

    def fake_get_json(url, profile):
        seen.append(profile)
        if profile == "firefox133":
            raise mw.AntibotBlockedError("отпечаток в бане")
        return PAYLOAD

    monkeypatch.setattr(mw, "_get_json", fake_get_json)

    assert mw._fetch_json("data") == PAYLOAD
    assert seen == ["firefox133", "chrome120"]    # профиль из списка — следом за активным
    assert mw._active_profile == "chrome120"      # рабочий отпечаток запомнен


def test_fetch_json_falls_back_to_site_host(monkeypatch):
    monkeypatch.setattr(mw, "_active_profile", "chrome120")

    def fake_get_json(url, profile):
        if url.startswith(mw.API_URL):
            raise curl_requests.RequestsError("connection reset by peer")
        return PAYLOAD

    monkeypatch.setattr(mw, "_get_json", fake_get_json)

    assert mw._fetch_json("data") == PAYLOAD


def test_api_hosts_order_keeps_regional_mirror_as_backup():
    hosts = [url.split("/")[2] for url in mw.API_URLS]
    assert hosts == ["api.t2.ru", "kazan.t2.ru", "msk.t2.ru"]


def test_fetch_json_tries_regional_mirror_after_api_host(monkeypatch):
    monkeypatch.setattr(mw, "_active_profile", "chrome120")
    seen = []

    def fake_get_json(url, profile):
        seen.append(url.split("/")[2])
        if not url.startswith(mw.REGIONAL_API_URL):
            raise curl_requests.RequestsError("connection reset by peer")
        return PAYLOAD

    monkeypatch.setattr(mw, "_get_json", fake_get_json)

    assert mw._fetch_json("data") == PAYLOAD
    assert seen == ["api.t2.ru", "kazan.t2.ru"]   # msk не дёргаем — зеркало ответило


def test_fetch_json_uses_browser_when_all_profiles_blocked(monkeypatch):
    monkeypatch.setattr(mw, "API_URLS", (mw.SITE_API_URL,))

    def fake_get_json(url, profile):
        raise mw.AntibotBlockedError("отпечаток в бане")

    monkeypatch.setattr(mw, "_get_json", fake_get_json)
    called = {}

    def fake_browser(traffic_type):
        called["traffic_type"] = traffic_type
        return PAYLOAD

    monkeypatch.setattr(mw, "_fetch_json_via_browser", fake_browser)

    assert mw._fetch_json("sms") == PAYLOAD
    assert called == {"traffic_type": "sms"}


# --- headless-браузер как последний рубеж ------------------------------------

def test_browser_fallback_without_playwright_gives_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright", None)   # имитируем «не установлен»
    with pytest.raises(mw.AntibotBlockedError) as exc:
        mw._fetch_json_via_browser("data")
    assert "pip install playwright" in str(exc.value)


# --- fetch_volumes: ретраи, антибот, разбор ответа ----------------------------

def test_fetch_volumes_retries_network_error(monkeypatch):
    monkeypatch.setattr(mw.time, "sleep", lambda seconds: None)
    calls = []

    def fake_fetch(traffic_type):
        calls.append(traffic_type)
        if len(calls) < 3:
            raise curl_requests.RequestsError("operation timed out")
        return PAYLOAD

    monkeypatch.setattr(mw, "_fetch_json", fake_fetch)

    assert mw.fetch_volumes("data") == PAYLOAD["data"]
    assert len(calls) == 3


def test_fetch_volumes_does_not_retry_antibot_block(monkeypatch):
    calls = []

    def fake_fetch(traffic_type):
        calls.append(traffic_type)
        raise mw.AntibotBlockedError("отпечаток в бане")

    monkeypatch.setattr(mw, "_fetch_json", fake_fetch)

    with pytest.raises(RuntimeError, match="Не удалось получить данные для trafficType=data"):
        mw.fetch_volumes("data")
    assert len(calls) == 1


def test_collect_section_sums_only_target_volumes(monkeypatch):
    payload = [
        {"volume": 6.0, "count": 5},
        {"volume": 6, "count": 7},
        {"volume": 1.0, "count": 100},
        {"volume": 10.0, "count": 3},
    ]
    monkeypatch.setattr(mw, "fetch_volumes", lambda traffic_type: payload)

    rows = mw.collect_section(mw.SOURCES[0], "2026-12-22T00:00:00+10:00")

    assert [(row["volume"], row["total_lots"]) for row in rows] == [(6, 12), (10, 3)]
