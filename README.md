# t2 market watch

Снимает раз в N минут количество лотов по выбранным объёмам на бирже **t2**
(`https://msk.t2.ru/stock-exchange`) и дописывает их в `t2_market_log.csv`.

Данные берутся из JSON API самой биржи:

```
GET https://msk.t2.ru/api/exchange/lots/stats/volumes?trafficType={data|voice|sms}
```

| category | trafficType | объёмы (targets) | unit |
|----------|-------------|------------------|------|
| internet | `data`      | 6, 7, 10 ГБ      | ГБ   |
| calls    | `voice`     | 100 минут        | мин  |
| sms      | `sms`       | 50, 100 SMS      | SMS  |

Поля ответа: `volume` → `volume`, `count` → `total_lots`.

## Требования

- Python **3.10+** (используется синтаксис `dict[int, int]`, `Exception | None`).
- Внешних зависимостей нет — только стандартная библиотека (`urllib`, `csv`, `json`, `argparse`).
- Доступ в интернет к `msk.t2.ru` (браузер и Playwright больше не нужны).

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

## Диагностика

- `python market_watch.py` вручную — должен напечатать 6 строк снимка
  (или упасть с понятной ошибкой `API вернул ошибку…` / `Не удалось получить данные…`).
- Кириллица в консоли Windows: задайте `PYTHONUTF8=1` (в файл CSV всегда пишется UTF-8).
- API биржи иногда «роняет» соединение: запрос висит до таймаута, хотя обычно отвечает
  быстрее секунды. Это лечится ретраями (4 попытки по 10 с) — снимок в таком случае
  занимает на ~10 с дольше, но данные собираются.
- Запись в CSV — только дозапись в конец; заголовок создаётся автоматически для нового файла.
