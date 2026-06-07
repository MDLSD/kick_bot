# Kick Stream Notifier Bot

Телеграм-бот, который присылает уведомление, когда стример на **Kick.com** выходит в эфир.

## Как работает
Бот раз в `POLL_INTERVAL_SECONDS` секунд опрашивает публичный API Kick
(`https://kick.com/api/v2/channels/<ник>`). Если канал перешёл из оффлайна
в онлайн — рассылает сообщение всем чатам, подписанным на этого стримера.
Подписки хранятся в `subscriptions.json`.

## Установка

```bash
cd kick-stream-bot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Настройка
1. Создайте бота у [@BotFather](https://t.me/BotFather) и получите токен.
2. Скопируйте `.env.example` в `.env` и вставьте токен:
   ```bash
   cp .env.example .env
   ```

## Запуск
```bash
python bot.py
```

## Команды бота
| Команда           | Действие                              |
|-------------------|---------------------------------------|
| `/add <ник>`      | подписаться на стримера               |
| `/remove <ник>`   | отписаться                            |
| `/list`           | список подписок текущего чата         |
| `/check`          | проверить статус подписок прямо сейчас|

Ник — это часть после `kick.com/`, например для `kick.com/xqc` это `xqc`.

## Заметки
- Kick стоит за Cloudflare и блокирует обычные HTTP-клиенты по TLS-фингерпринту
  (даже с браузерным User-Agent отдаёт 403). Поэтому используется `curl_cffi`
  с `impersonate="chrome"` — он имитирует TLS-рукопожатие реального браузера.
  Если со временем начнёте ловить 403, обновите `curl_cffi` и/или поменяйте
  значение `IMPERSONATE` в `bot.py` на актуальную версию (`chrome124` и т.п.).
- Чтобы бот работал постоянно, запускайте его как сервис (systemd, screen,
  Docker, или любой VPS).
```ini
# пример systemd-юнита: /etc/systemd/system/kick-bot.service
[Unit]
Description=Kick Stream Notifier Bot
After=network.target

[Service]
WorkingDirectory=/path/to/kick-stream-bot
ExecStart=/path/to/kick-stream-bot/.venv/bin/python bot.py
Restart=always

[Install]
WantedBy=multi-user.target
```
