"""Telegram bot that notifies when a Kick.com streamer goes live.

Commands:
    /start            — приветствие и справка
    /add <username>   — подписаться на стримера
    /remove <username>— отписаться
    /list             — список подписок этого чата
    /check            — проверить статус прямо сейчас

Бот периодически опрашивает Kick и шлёт сообщение, когда стрим
переходит из оффлайна в онлайн.
"""

import asyncio
import json
import logging
import os
from pathlib import Path

from curl_cffi.requests import AsyncSession
from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("kick-bot")

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL_SECONDS", "60"))
DATA_FILE = Path(os.environ.get("DATA_FILE", "subscriptions.json"))

KICK_API = "https://kick.com/api/v2/channels/{slug}"
# Kick стоит за Cloudflare и блокирует обычные клиенты по TLS-фингерпринту.
# curl_cffi с impersonate="chrome" имитирует рукопожатие реального браузера.
IMPERSONATE = "chrome"


# --------------------------------------------------------------------------- #
# Хранилище подписок
# --------------------------------------------------------------------------- #
# Формат:
# {
#   "subscriptions": { "<chat_id>": ["streamer_a", "streamer_b"] },
#   "live_state":    { "streamer_a": true }   # последнее известное состояние
# }
def load_data() -> dict:
    if DATA_FILE.exists():
        try:
            return json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Не удалось прочитать %s: %s", DATA_FILE, exc)
    return {"subscriptions": {}, "live_state": {}}


def save_data(data: dict) -> None:
    tmp = DATA_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def normalize(username: str) -> str:
    """Kick-слаг: нижний регистр, без @ и пробелов."""
    return username.strip().lstrip("@").lower()


# --------------------------------------------------------------------------- #
# Работа с Kick
# --------------------------------------------------------------------------- #
async def fetch_channel(session: AsyncSession, slug: str) -> dict | None:
    """Возвращает JSON канала или None, если канал не найден/ошибка."""
    try:
        resp = await session.get(
            KICK_API.format(slug=slug), impersonate=IMPERSONATE, timeout=15
        )
    except Exception as exc:  # noqa: BLE001 — curl_cffi кидает разные типы ошибок
        log.warning("Сетевая ошибка при запросе %s: %s", slug, exc)
        return None
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        log.warning("Kick вернул %s для %s", resp.status_code, slug)
        return None
    try:
        return resp.json()
    except ValueError:
        log.warning("Не JSON в ответе для %s (возможно, Cloudflare-челлендж)", slug)
        return None


def stream_info(channel: dict) -> dict | None:
    """Если стрим идёт — словарь с деталями, иначе None."""
    live = channel.get("livestream")
    if not live:
        return None
    return {
        "title": live.get("session_title") or "Без названия",
        "viewers": live.get("viewer_count", 0),
        "category": (live.get("categories") or [{}])[0].get("name", "—"),
        "url": f"https://kick.com/{channel.get('slug', '')}",
    }


# --------------------------------------------------------------------------- #
# Команды
# --------------------------------------------------------------------------- #
HELP = (
    "👋 Я уведомляю о начале стримов на *Kick.com*.\n\n"
    "*Команды:*\n"
    "`/add <ник>` — подписаться на стримера\n"
    "`/remove <ник>` — отписаться\n"
    "`/list` — мои подписки\n"
    "`/check` — проверить статус сейчас\n"
)


async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP, parse_mode=ParseMode.MARKDOWN)


async def cmd_add(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not ctx.args:
        await update.message.reply_text("Использование: `/add ник`", parse_mode=ParseMode.MARKDOWN)
        return
    slug = normalize(ctx.args[0])
    chat_id = str(update.effective_chat.id)

    session: AsyncSession = ctx.application.bot_data["http"]
    channel = await fetch_channel(session, slug)
    if channel is None:
        await update.message.reply_text(f"❌ Канал «{slug}» не найден на Kick.")
        return

    data = ctx.application.bot_data["data"]
    subs = data["subscriptions"].setdefault(chat_id, [])
    if slug in subs:
        await update.message.reply_text(f"Вы уже подписаны на *{slug}*.", parse_mode=ParseMode.MARKDOWN)
        return
    subs.append(slug)
    # Зафиксируем текущее состояние, чтобы не слать уведомление о уже идущем стриме.
    data["live_state"][slug] = stream_info(channel) is not None
    save_data(data)

    status = "🔴 сейчас в эфире" if data["live_state"][slug] else "⚪ сейчас оффлайн"
    await update.message.reply_text(
        f"✅ Подписка на *{slug}* оформлена ({status}).", parse_mode=ParseMode.MARKDOWN
    )


async def cmd_remove(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not ctx.args:
        await update.message.reply_text("Использование: `/remove ник`", parse_mode=ParseMode.MARKDOWN)
        return
    slug = normalize(ctx.args[0])
    chat_id = str(update.effective_chat.id)
    data = ctx.application.bot_data["data"]
    subs = data["subscriptions"].get(chat_id, [])
    if slug not in subs:
        await update.message.reply_text(f"Вы не подписаны на *{slug}*.", parse_mode=ParseMode.MARKDOWN)
        return
    subs.remove(slug)
    if not subs:
        data["subscriptions"].pop(chat_id, None)
    save_data(data)
    await update.message.reply_text(f"🗑 Отписка от *{slug}*.", parse_mode=ParseMode.MARKDOWN)


async def cmd_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = str(update.effective_chat.id)
    data = ctx.application.bot_data["data"]
    subs = data["subscriptions"].get(chat_id, [])
    if not subs:
        await update.message.reply_text("Подписок пока нет. Добавьте: `/add ник`", parse_mode=ParseMode.MARKDOWN)
        return
    lines = "\n".join(f"• {s}" for s in subs)
    await update.message.reply_text(f"*Ваши подписки:*\n{lines}", parse_mode=ParseMode.MARKDOWN)


async def cmd_check(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = str(update.effective_chat.id)
    data = ctx.application.bot_data["data"]
    subs = data["subscriptions"].get(chat_id, [])
    if not subs:
        await update.message.reply_text("Подписок нет.")
        return
    session: AsyncSession = ctx.application.bot_data["http"]
    lines = []
    for slug in subs:
        channel = await fetch_channel(session, slug)
        if channel is None:
            lines.append(f"⚠️ {slug}: ошибка запроса")
            continue
        info = stream_info(channel)
        if info:
            lines.append(f"🔴 *{slug}* — {info['title']} ({info['viewers']} зрителей)")
        else:
            lines.append(f"⚪ {slug} — оффлайн")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# --------------------------------------------------------------------------- #
# Фоновый опрос
# --------------------------------------------------------------------------- #
async def poll_job(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    data = ctx.application.bot_data["data"]
    session: AsyncSession = ctx.application.bot_data["http"]

    # Уникальные слаги по всем чатам.
    watched: set[str] = {s for subs in data["subscriptions"].values() for s in subs}
    if not watched:
        return

    for slug in watched:
        channel = await fetch_channel(session, slug)
        if channel is None:
            continue
        info = stream_info(channel)
        is_live = info is not None
        was_live = data["live_state"].get(slug, False)

        if is_live and not was_live:
            await notify_live(ctx, data, slug, info)
        data["live_state"][slug] = is_live

    save_data(data)


async def notify_live(ctx: ContextTypes.DEFAULT_TYPE, data: dict, slug: str, info: dict) -> None:
    text = (
        f"🔴 *{slug}* начал стрим!\n\n"
        f"*{info['title']}*\n"
        f"🎮 {info['category']}  •  👀 {info['viewers']}\n"
        f"{info['url']}"
    )
    for chat_id, subs in data["subscriptions"].items():
        if slug not in subs:
            continue
        try:
            await ctx.bot.send_message(chat_id, text, parse_mode=ParseMode.MARKDOWN)
        except Exception as exc:  # noqa: BLE001 — не валим джоб из-за одного чата
            log.warning("Не смог отправить в %s: %s", chat_id, exc)


# --------------------------------------------------------------------------- #
# Запуск
# --------------------------------------------------------------------------- #
async def on_startup(app: Application) -> None:
    app.bot_data["http"] = AsyncSession()
    app.bot_data["data"] = load_data()


async def on_shutdown(app: Application) -> None:
    await app.bot_data["http"].aclose()


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("Не задан TELEGRAM_BOT_TOKEN (см. .env.example).")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(on_startup)
        .post_shutdown(on_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("add", cmd_add))
    app.add_handler(CommandHandler("remove", cmd_remove))
    app.add_handler(CommandHandler("list", cmd_list))
    app.add_handler(CommandHandler("check", cmd_check))

    app.job_queue.run_repeating(poll_job, interval=POLL_INTERVAL, first=10)

    log.info("Бот запущен. Опрос каждые %s c.", POLL_INTERVAL)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
