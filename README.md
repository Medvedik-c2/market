# t2 market watch

Снимает раз в N минут количество лотов по выбранным объёмам на бирже **t2**
(`https://msk.t2.ru/stock-exchange`) и дописывает их в `t2_market_log.csv`.

Данные берутся из JSON API самой биржи:

```
GET https://msk.t2.ru/api/exchange/lots/stats/volumes?trafficType={data|voice|sms}
```

Тот же эндпоинт есть на хосте API — `https://api.t2.ru/api/exchange/lots/stats/volumes`
(его использует приложение t2); скрипт обращается к нему первым, поскольку сайт
`msk.t2.ru` закрыт антиботом NGENIX (см. [«Антибот NGENIX»](#антибот-ngenix-http-503-t2---validation)).

| category | trafficType | объёмы (targets) | unit |
|----------|-------------|------------------|------|
| internet | `data`      | 6, 7, 10 ГБ      | ГБ   |
| calls    | `voice`     | 100 минут        | мин  |
| sms      | `sms`       | 50, 100 SMS      | SMS  |

Поля ответа: `volume` → `volume`, `count` → `total_lots`.

## Требования

- Python **3.10+** (используется синтаксис `dict[int, int]`, `Exception | None`).
- `curl_cffi` — обязательная зависимость (TLS-отпечаток браузера для обхода
  антибота NGENIX, та же библиотека используется в `tele2api/`):

  ```bash
  pip install curl_cffi
  ```

- Доступ в интернет к `api.t2.ru` и `msk.t2.ru`.
- *Опционально*: `playwright` + браузер Chromium — резервный путь через
  headless-браузер, нужен только если NGENIX забанят все TLS-профили
  (см. [«Антибот NGENIX»](#антибот-ngenix-http-503-t2---validation)).

## Формат CSV

`t2_market_log.csv` лежит рядом со скриптом, кодировка UTF-8, разделитель — запятая:

```
timestamp,category,volume,unit,total_lots
2026-12-20T07:58:58+10:00,internet,6,ГБ,27981
2026-12-20T07:58:58+10:00,internet,7,ГБ,22741
2026-12-20T07:58:58+10:00,internet,10,ГБ,64435
2026-12-20T07:58:58+10:00,calls,100,мин,29377
2026-12-20T07:58:58+10:00,sms,50,SMS,15201
2026-12-20T07:58:58+10:00,sms,100,SMS,5128
```

`timestamp` — локальное время машины, где запущен скрипт (со смещением пояса).

## Запуск

```bash
python market_watch.py                    # один снимок и выход
python market_watch.py --loop             # сбор каждые 5 минут (300 с), бесконечно
python market_watch.py --loop --interval 60   # свой интервал в секундах
```

В режиме `--loop`:

- первый снимок делается сразу при старте, дальнейшие — по границам интервала
  (для 300 с это `:00`, `:05`, `:10`, …);
- ошибка сети/API не роняет процесс: в stderr пишется `[время] Ошибка сбора: …`,
  сбор продолжается на следующем тике (у запросов к API 4 попытки с таймаутом 10 с
  и паузами 1.5–4.5 с);
- остановка — `Ctrl+C` (или сигналом службы).

Одноразовый запуск (без `--loop`) удобен для cron/Планировщика: если снимок
не удался, скрипт завершается с ненулевым кодом и ошибкой в stderr.

## Автозапуск на домашнем сервере

Скопируйте на сервер `market_watch.py` (и при желании существующий
`t2_market_log.csv`), например в `/opt/t2-market` (Linux) или `C:\t2-market` (Windows).

### Вариант 1. Просто `--loop` (одинаково на любой ОС)

```bash
cd /opt/t2-market
python3 market_watch.py --loop
```

Для постоянной работы оберните это в службу (ниже) либо на Linux запустите
в `tmux`/`screen`, на Windows — задачей Планировщика «при старте».

### Вариант 2. Linux: systemd (рекомендуется)

Один разовый сервис, который сам крутит цикл и перезапускается при падении —
файл `/etc/systemd/system/t2-market.service`:

```ini
[Unit]
Description=t2 market watch (lots snapshot every 5 min)
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/t2-market
ExecStart=/usr/bin/python3 /opt/t2-market/market_watch.py --loop
Restart=always
RestartSec=30
Environment=PYTHONUTF8=1

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now t2-market
journalctl -u t2-market -f        # смотреть лог
```

Альтернатива — systemd-таймер вызывает одноразовый запуск (стиль cron):
`/etc/systemd/system/t2-market.service` с `Type=oneshot` и
`ExecStart=/usr/bin/python3 /opt/t2-market/market_watch.py`, плюс
`/etc/systemd/system/t2-market.timer`:

```ini
[Unit]
Description=t2 market watch every 5 minutes

[Timer]
OnCalendar=*:0/5
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now t2-market.timer
systemctl list-timers t2-market.timer
```

### Вариант 3. Linux: cron

```cron
*/5 * * * * cd /opt/t2-market && /usr/bin/python3 market_watch.py >> /opt/t2-market/market_watch.log 2>&1
```

Если cron-задач может быть несколько одновременно (например, зависла предыдущая),
добавьте блокировку:

```cron
*/5 * * * * cd /opt/t2-market && flock -n .lock /usr/bin/python3 market_watch.py >> /opt/t2-market/market_watch.log 2>&1
```

### Вариант 4. Windows: Планировщик заданий

Одноразовый запуск каждые 5 минут (окно консоли мелькать не будет):

```powershell
schtasks /Create /TN "T2 Market Watch" /SC MINUTE /MO 5 `
  /TR "\"C:\Python314\python.exe\" \"C:\t2-market\market_watch.py\"" /F
schtasks /Run /TN "T2 Market Watch"      # проверить сейчас
```

Либо один раз создать задачу «при запуске компьютера» с аргументом `--loop`:

```powershell
schtasks /Create /TN "T2 Market Watch" /SC ONSTART `
  /TR "\"C:\Python314\python.exe\" \"C:\t2-market\market_watch.py\" --loop" /F
```

(В GUI Планировщика: «Создать задачу» → триггер «При запуске» → действие
«Запуск программы» → `python.exe`, аргументы `market_watch.py --loop`, рабочая
папка `C:\t2-market`.)

### Часовой пояс

`timestamp` пишется в локальном времени сервера. Если нужно, чтобы смещение
в CSV было таким же, как на рабочей машине (например, `+10:00`), выставьте
серверу тот же пояс (`sudo timedatectl set-timezone …` на Linux).

## Антибот NGENIX (HTTP 503 «T2 - validation»)

С 21.12.2026 сайт `msk.t2.ru` отдаёт вместо JSON HTML-страницу антибот-валидации
NGENIX: `HTTP 503`, `server: nginx`, `<title>T2 - validation</title>`, cookies
`ngx_s_id` и `challenge_attempt_id`. Проверено:

- обычный `urllib`/`requests` (TLS OpenSSL) получает 503 всегда — смена
  `User-Agent` на Chrome не помогает;
- cookies, полученные из настоящего браузера, **не помогают**: с ними
  забаненный TLS-профиль всё равно получает 503 — NGENIX смотрит на
  TLS/HTTP-отпечаток клиента, а не на cookies;
- `curl_cffi` с частью браузерных профилей проходит: на 21.12.2026 `chrome120`,
  `edge101`, `safari15_5`, `chrome104` — 200, а `firefox133`, `chrome131`,
  `chrome124` — 503 (профили банятся выборочно и со временем).

Поэтому запросы идут уровнями, от самого дешёвого к самому надёжному
(константы — в начале `market_watch.py`):

| Уровень | Что делает | Когда срабатывает |
|---------|------------|-------------------|
| 1 | `GET https://api.t2.ru/api/exchange/lots/stats/volumes` — тот же эндпоинт на хосте API, антибот его не проверяет | всегда первым, обычно этого достаточно |
| 2 | `GET https://kazan.t2.ru/...` — региональный поддомен, тот же обмен и тот же NGENIX, но с мягкой политикой | если хост API недоступен |
| 3 | `GET https://msk.t2.ru/...` через `curl_cffi` с перебором `IMPERSONATE_PROFILES` | если недоступны оба хоста API |
| 4 | headless-браузер Playwright: проходит JS-валидацию и отдаёт JSON | если NGENIX забанил все TLS-профили (уровень 3 вернул только страницы валидации) |

### Региональные поддомены (`kazan.t2.ru` и др.)

Проверено 22.12.2026: `kazan`, `krasnodar`, `novosibirsk`, `samara`, `perm`,
`rostov`, `volgograd`, `voronezh`, `krasnoyarsk`, `omsk`, `tyumen`, `irkutsk`,
`vladivostok`, `saratov`, `tula` — все резолвятся в один кластер
`212.193.146.65 / 212.193.147.46`. На нём та же страница валидации NGENIX
(забаненные профили вроде `firefox133` получают 503), но OpenSSL-отпечаток
(urllib/requests) кластер пока пропускает — 200. `msk.t2.ru` и `spb.t2.ru`
живут на `212.193.144.228` со строгой политикой.

Статистика биржи на региональных хостах **идентична** `api.t2.ru` и
`msk.t2.ru` (сверено по всем 120 объёмам, 0 расхождений): маркет всероссийский,
город меняет только оформление и локальные тарифы на страницах сайта.

Как к этому относиться:

- это **не отдельный обход, а щель в конфигурации** того же WAF — её могут
  закрыть в любой момент, как закрыли `msk.t2.ru` 21.12.2026, поэтому регион
  стоит только запасным хостом (уровень 2), а не основным каналом;
- **не надо ротировать города**: все они — одна и та же пара машин, так что
  лимиты это не обходит, зато выглядит как перебор поддоменов;
- легального/ToS-риска нет — это публичные страницы того же оператора;
  риск чисто эксплуатационный: в другой день мягкий кластер могут
  перенастроить, и тогда сработают уровни 3–4.

Как это выглядит в коде:

- страница валидации распознаётся функцией `_is_validation_response()`
  (`403/503` + `text/html` или заголовок `T2 - validation`) и поднимает
  `AntibotBlockedError`; такие ошибки не ретраятся — сразу берётся следующий
  TLS-профиль, а рабочий профиль запоминается в `_active_profile` до конца
  жизни процесса;
- сетевые ошибки/таймауты по-прежнему лечатся 4 попытками с паузами 1.5–4.5 с.

### Если 503 всё же появился

1. Смотрим, какие профили curl_cffi ещё проходят (запускать вручную):

   ```bash
   python -c "from curl_cffi import requests; print(requests.get('https://msk.t2.ru/api/exchange/lots/stats/volumes?trafficType=data', impersonate='chrome120', timeout=10).status_code)"
   ```

2. Живые профили перечисляем в `IMPERSONATE_PROFILES` (первым — тот, что прошёл).
   Список доступных профилей: `python -c "from curl_cffi.requests import BrowserType; print(list(BrowserType.__members__))"`.
3. Если с `api.t2.ru` тоже приходит 503/403 — включаем третий уровень:

   ```bash
   pip install playwright
   playwright install chromium    # ~150 МБ, на сервере без GUI ставить с --with-deps
   ```

   Playwright подключается автоматически при первом же `AntibotBlockedError`
   со всех профилей. Браузер стартует в headless-режиме, ждёт, пока JS-валидация
   перезагрузит документ в JSON, и отдаёт его как обычный ответ (~4–15 с на запрос).
   Если пакет не установлен, в лог попадёт ошибка с подсказкой по установке.

## Диагностика

- `python market_watch.py` вручную — должен напечатать 6 строк снимка
  (или упасть с понятной ошибкой `API вернул ошибку…` / `Не удалось получить данные…`).
- Кириллица в консоли Windows: задайте `PYTHONUTF8=1` (в файл CSV всегда пишется UTF-8).
- API биржи иногда «роняет» соединение: запрос висит до таймаута, хотя обычно отвечает
  быстрее секунды. Это лечится ретраями (4 попытки по 10 с) — снимок в таком случае
  занимает на ~10 с дольше, но данные собираются.
- `Не удалось получить данные … антибот NGENIX (HTTP 503) вместо JSON` — забанены
  все TLS-профили и не сработал headless-браузер; см.
  [«Антибот NGENIX»](#антибот-ngenix-http-503-t2---validation).
- Запись в CSV — только дозапись в конец; заголовок создаётся автоматически для нового файла.
- Тесты логики обхода (без сети): `python -m pytest tests -q`.
