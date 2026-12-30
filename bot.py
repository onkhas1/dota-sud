"""Telegram-бот «Всратый аналитик»: авторазбор турбо-каток, память, споры и сбор стака."""
import asyncio
import contextlib
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dotenv import load_dotenv

import db
from analyze import TeamReport, build_report, team_heroes
from opendota import (
    ApiUnavailable,
    MatchNotFound,
    fetch_match,
    fetch_parsed_match,
    fetch_player_profile,
    fetch_popular_items,
    fetch_recent_matches,
    is_parsed,
    parse_account_id,
)
from render import render
from roast import make_debate_reply, make_ping_text, make_roasts, report_to_context

log = logging.getLogger(__name__)
dp = Dispatcher()

BARE_ID = re.compile(r"^\s*(\d{9,11})\s*$")
LINK_ID = re.compile(r"(?:dotabuff\.com|opendota\.com|stratz\.com)/(?:[a-z]{2}/)?matches/(\d{9,11})", re.I)
ANY_ID = re.compile(r"(?<!\d)(\d{9,11})(?!\d)")
CALL_TRIGGER_RE = re.compile(
    r"(?:\bго\s+в\s+(?:доту|турбо|dota)\b|\bпогнали\s+в\s+(?:доту|турбо)\b|\bкто\s+в\s+(?:доту|турбо)\b)",
    re.I,
)

COOLDOWN = 5.0
AUTO_TRACK_INTERVAL = 150
IDLE_CHECK_INTERVAL = 3600
MAX_MATCH_AGE_SEC = 3 * 3600
CALL_COOLDOWN_SEC = 15 * 60
BARNAUL_TZ = timezone(timedelta(hours=7))

_last_request: dict[int, float] = {}
_last_auto_call: dict[int, float] = {}
_results: dict[tuple[int, str], str] = {}
_in_progress: set[tuple[int, str]] = set()
_pass_roasted: set[tuple[int, int, int]] = set()
_bot_username: str = ""
_bot_id: int = 0

HELP = (
    "Я «Всратый аналитик». Автоматом ловлю ваши турбо-катки, помню прошлые провалы, срусь в реплаях и собираю стак.\n\n"
    "Команды:\n"
    "• /link <Steam ID или ссылка на OpenDota/Dotabuff> — привязать свой аккаунт\n"
    "• /dota — позвать пацанов в катку (кнопки: Залетаю / Позже / Пас)\n"
    "• /squad — состав чата и счётчик Тащеров/Якорей\n"
    "• /sud <id> — разобрать конкретную катку вручную (или просто кинь ID/ссылку)\n"
    "• /track on|off — вкл/выкл автоотслеживание в чате\n"
    "• /unlink — отвязать свой аккаунт\n\n"
    "Если не согласен с разбором — ответь реплаем на моё сообщение, поспорим по цифрам."
)


def extract_id(text: str | None) -> int | None:
    if not text:
        return None
    found = BARE_ID.match(text) or LINK_ID.search(text)
    return int(found.group(1)) if found else None


def throttled(user_id: int) -> bool:
    now = time.monotonic()
    if now - _last_request.get(user_id, 0.0) < COOLDOWN:
        return True
    _last_request[user_id] = now
    return False


def problem_text(error: Exception) -> str:
    if isinstance(error, MatchNotFound):
        return "Такой катки не нашёл. Проверь ID. Если игра только закончилась, подожди пару минут."
    return "OpenDota сейчас не отвечает. Попробуй через минуту."


def _user_display_name(message: Message | CallbackQuery) -> str:
    user = message.from_user
    if not user:
        return "Аноним"
    return user.first_name or user.username or "Игрок"


def _mention_player(p: dict) -> str:
    if p.get("tg_username"):
        return f"@{p['tg_username']}"
    return p.get("display_name") or "Игрок"


def _lobby_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🟢 Залетаю", callback_data="lobby:in"),
                InlineKeyboardButton(text="🟡 Позже", callback_data="lobby:later"),
                InlineKeyboardButton(text="🔴 Пас", callback_data="lobby:out"),
            ]
        ]
    )


def _render_lobby_text(chat_id: int, statuses: dict) -> str:
    players = db.get_chat_players(chat_id)
    in_list = [v["name"] for v in statuses.values() if v.get("status") == "in"]
    later_list = [v["name"] for v in statuses.values() if v.get("status") == "later"]
    out_list = [v["name"] for v in statuses.values() if v.get("status") == "out"]

    responded_ids = {int(uid) for uid in statuses}
    waiting = [_mention_player(p) for p in players if p["tg_user_id"] not in responded_ids]

    lines = ["⚔️ Сбор в Доту (Турбо)", ""]
    lines.append(f"🟢 Залетают ({len(in_list)}/5): " + (", ".join(in_list) if in_list else "пока никого"))
    if later_list:
        lines.append("🟡 Позже: " + ", ".join(later_list))
    if out_list:
        lines.append("🔴 Слились: " + ", ".join(out_list))
    if waiting:
        lines.append("⏳ Ждём ответа: " + ", ".join(waiting))
    elif not players:
        lines.append("Привяжите аккаунты через /link, чтобы я знал, кого тегать.")
    return "\n".join(lines)


async def start_lobby(message: Message) -> None:
    chat_id = message.chat.id
    user = message.from_user
    statuses: dict = {}
    if user:
        statuses[str(user.id)] = {"name": _user_display_name(message), "status": "in"}
    text = _render_lobby_text(chat_id, statuses)
    sent = await message.answer(text, reply_markup=_lobby_keyboard())
    db.save_lobby(chat_id, sent.message_id, user.id if user else 0, statuses)


async def _build_and_send_report(
    bot: Bot,
    chat_id: int,
    match_id: int,
    radiant: bool,
    reply_to_message: Message | None = None,
) -> None:
    match, heroes = await fetch_parsed_match(match_id)
    popular = await fetch_popular_items(match)
    report: TeamReport = build_report(match, heroes, radiant=radiant, popular=popular)
    ctx = report_to_context(report)
    history_notes = db.get_history_notes(chat_id, ctx["players"])
    roasts, verdict, quote, ai_ok = await asyncio.to_thread(make_roasts, report, history_notes)
    text = render(report, roasts, verdict, ai_ok, quote)

    first_msg_id: int | None = None
    for idx in range(0, len(text), 4000):
        chunk = text[idx : idx + 4000]
        if reply_to_message and idx == 0:
            sent = await reply_to_message.answer(chunk)
        else:
            sent = await bot.send_message(chat_id, chunk)
        if first_msg_id is None:
            first_msg_id = sent.message_id

    played_at = int((match.get("start_time") or time.time()) + (match.get("duration") or 0))
    db.save_match_report(chat_id, match_id, played_at, ctx, first_msg_id)
    if ai_ok and is_parsed(match):
        key = (match_id, "r" if radiant else "d")
        if len(_results) >= 50:
            _results.pop(next(iter(_results)))
        _results[key] = text


async def ask_side(message: Message, match_id: int) -> None:
    if throttled(message.from_user.id if message.from_user else message.chat.id):
        return
    try:
        match, heroes = await fetch_match(match_id)
    except (MatchNotFound, ApiUnavailable) as e:
        log.warning("Катка %s: %r", match_id, e)
        await message.reply(problem_text(e))
        return
    light = ", ".join(team_heroes(match, heroes, True))
    dark = ", ".join(team_heroes(match, heroes, False))
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Мы за Свет", callback_data=f"side:{match_id}:r")],
            [InlineKeyboardButton(text="Мы за Тьму", callback_data=f"side:{match_id}:d")],
        ]
    )
    await message.reply(f"За кого были?\n\nСвет: {light}\n\nТьма: {dark}", reply_markup=keyboard)


@dp.message(CommandStart())
@dp.message(Command("help"))
async def on_start(message: Message) -> None:
    await message.answer(HELP)


@dp.message(Command("link"))
async def on_link(message: Message, command: CommandObject) -> None:
    if not message.from_user:
        return
    account_id = parse_account_id(command.args)
    if not account_id:
        await message.reply(
            "Кинь свой Steam ID, OpenDota ID или ссылку на профиль, например:\n"
            "/link 123456789\n"
            "/link https://www.opendota.com/players/123456789"
        )
        return
    profile_name = None
    try:
        profile_name = await fetch_player_profile(account_id)
    except ApiUnavailable:
        pass
    display_name = _user_display_name(message)
    db.link_player(
        message.chat.id,
        message.from_user.id,
        message.from_user.username or "",
        display_name,
        account_id,
    )
    steam_hint = f" (в Steam: {profile_name})" if profile_name else ""
    await message.reply(
        f"Привязал {display_name}{steam_hint} → OpenDota ID `{account_id}`.\n"
        "Теперь твои свежие катки будут прилетать в чат сами."
    )


@dp.message(Command("unlink"))
async def on_unlink(message: Message) -> None:
    if not message.from_user:
        return
    removed = db.unlink_player(message.chat.id, message.from_user.id)
    if removed:
        await message.reply("Отвязал тебя от этого чата.")
    else:
        await message.reply("Тебя и так нет в списке этого чата.")


@dp.message(Command("squad"))
async def on_squad(message: Message) -> None:
    stats = db.get_squad_stats(message.chat.id)
    if not stats:
        await message.reply("Пока никого нет. Привяжитесь через /link <id или ссылка>.")
        return
    lines = ["👥 Состав чата (OpenDota):", ""]
    for s in stats:
        games = s["games"]
        wins = s["wins"]
        wr = f"{round(wins * 100 / games)}%" if games else "—"
        lines.append(
            f"• {s['display_name']} (ID {s['account_id']}) — "
            f"игр: {games}, побед: {wr}, 🏆 {s['carries']} / ⚓ {s['anchors']}"
        )
    await message.answer("\n".join(lines))


@dp.message(Command("track"))
async def on_track(message: Message, command: CommandObject) -> None:
    arg = (command.args or "").strip().lower()
    if arg in ("on", "1", "вкл"):
        db.set_auto_track(message.chat.id, True)
        await message.reply("Автоотслеживание каток включено.")
    elif arg in ("off", "0", "выкл"):
        db.set_auto_track(message.chat.id, False)
        await message.reply("Автоотслеживание каток выключено.")
    else:
        await message.reply("Напиши `/track on` или `/track off`.")


@dp.message(Command("dota", "go"))
async def on_dota(message: Message) -> None:
    await start_lobby(message)


@dp.message(Command("sud"))
async def on_sud(message: Message, command: CommandObject) -> None:
    found = ANY_ID.search(command.args or "")
    if not found:
        await message.reply("Напиши так: /sud 9076794875")
        return
    await ask_side(message, int(found.group(1)))


@dp.callback_query(F.data.startswith("lobby:"))
async def on_lobby_action(query: CallbackQuery) -> None:
    if not isinstance(query.message, Message) or not query.from_user:
        await query.answer()
        return
    action = query.data.split(":", 1)[1]
    if action not in ("in", "later", "out"):
        await query.answer()
        return
    chat_id = query.message.chat.id
    user_name = _user_display_name(query)
    lobby = db.update_lobby_status(chat_id, query.from_user.id, user_name, action)
    if not lobby:
        await query.answer("Этот сбор уже устарел, сделай новый через /dota")
        return
    text = _render_lobby_text(chat_id, lobby["statuses"])
    with contextlib.suppress(TelegramAPIError):
        await query.message.edit_text(text, reply_markup=_lobby_keyboard())
    await query.answer("Отметил")

    if action == "out":
        roast_key = (chat_id, lobby["message_id"], query.from_user.id)
        if roast_key not in _pass_roasted:
            _pass_roasted.add(roast_key)
            if len(_pass_roasted) > 200:
                _pass_roasted.clear()
            line = await asyncio.to_thread(make_ping_text, "pass", [user_name])
            await query.message.reply(line)


@dp.callback_query(F.data.startswith("side:"))
async def on_side(query: CallbackQuery) -> None:
    try:
        _, raw_id, side = query.data.split(":")
        match_id = int(raw_id)
        if side not in ("r", "d"):
            raise ValueError
    except ValueError:
        await query.answer()
        return
    if not isinstance(query.message, Message):
        await query.answer()
        return
    key = (match_id, side)
    if key in _in_progress:
        await query.answer("Уже разбираю, погоди")
        return
    await query.answer("Качаю запись катки, это до минуты")
    _in_progress.add(key)
    try:
        cached = _results.get(key)
        if cached:
            for start in range(0, len(cached), 4000):
                await query.message.answer(cached[start : start + 4000])
        else:
            try:
                await _build_and_send_report(
                    query.bot,
                    query.message.chat.id,
                    match_id,
                    radiant=(side == "r"),
                    reply_to_message=query.message,
                )
            except (MatchNotFound, ApiUnavailable) as e:
                await query.message.answer(problem_text(e))
    finally:
        _in_progress.discard(key)


@dp.message(F.text)
async def on_text(message: Message) -> None:
    text = message.text or ""
    match_id = extract_id(text)
    if match_id:
        await ask_side(message, match_id)
        return

    is_reply_to_bot = bool(
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.id == _bot_id
    )
    is_mention = bool(_bot_username and f"@{_bot_username.lower()}" in text.lower())

    if is_reply_to_bot or is_mention:
        if throttled(message.from_user.id if message.from_user else message.chat.id):
            return
        with contextlib.suppress(TelegramAPIError):
            await message.bot.send_chat_action(message.chat.id, "typing")
        reply_msg_id = message.reply_to_message.message_id if is_reply_to_bot and message.reply_to_message else None
        match_ctx = db.get_match_context(message.chat.id, reply_msg_id)
        players = match_ctx.get("players", []) if match_ctx else []
        history = db.get_history_notes(message.chat.id, players) if players else []
        reply_text = await asyncio.to_thread(
            make_debate_reply,
            _user_display_name(message),
            text,
            match_ctx,
            history,
        )
        await message.reply(reply_text)
        return

    if message.chat.type != "private" and CALL_TRIGGER_RE.search(text):
        now = time.monotonic()
        if now - _last_auto_call.get(message.chat.id, 0.0) >= CALL_COOLDOWN_SEC:
            _last_auto_call[message.chat.id] = now
            await start_lobby(message)
            return

    if message.chat.type == "private":
        await message.answer(HELP)


def _pick_our_side(match: dict, tracked_ids: set[int]) -> bool:
    radiant_hits = sum(1 for p in match["players"] if p.get("player_slot", 0) < 128 and p.get("account_id") in tracked_ids)
    dire_hits = sum(1 for p in match["players"] if p.get("player_slot", 0) >= 128 and p.get("account_id") in tracked_ids)
    return radiant_hits >= dire_hits


async def auto_track_loop(bot: Bot) -> None:
    """Раз в 2.5 минуты проверяет свежие катки привязанных игроков."""
    await asyncio.sleep(15)
    while True:
        try:
            chats = db.get_all_tracked_chats()
            now = int(time.time())
            for chat in chats:
                chat_id = chat["chat_id"]
                players = db.get_chat_players(chat_id)
                tracked_ids = {p["account_id"] for p in players}
                seen_in_cycle: set[int] = set()

                for p in players:
                    try:
                        recent = await fetch_recent_matches(p["account_id"], limit=3)
                    except (ApiUnavailable, MatchNotFound):
                        continue
                    for m in recent:
                        mid = m.get("match_id")
                        if not mid or mid in seen_in_cycle:
                            continue
                        seen_in_cycle.add(mid)
                        finished_at = int((m.get("start_time") or 0) + (m.get("duration") or 0))
                        if finished_at <= 0 or (now - finished_at) > MAX_MATCH_AGE_SEC:
                            continue
                        if db.is_match_processed(mid, chat_id):
                            continue
                        try:
                            match, _ = await fetch_match(mid)
                            radiant = _pick_our_side(match, tracked_ids)
                            await _build_and_send_report(bot, chat_id, mid, radiant=radiant)
                        except (MatchNotFound, ApiUnavailable, TelegramAPIError) as e:
                            log.warning("Авторазбор %s для %s не удался: %s", mid, chat_id, e)
                    await asyncio.sleep(1)
        except Exception:
            log.exception("Сбой в auto_track_loop")
        await asyncio.sleep(AUTO_TRACK_INTERVAL)


async def idle_ping_loop(bot: Bot) -> None:
    """Если давно не катали (4+ дней), вечером по Барнаулу зовёт пацанов в чат."""
    await asyncio.sleep(60)
    while True:
        try:
            now = int(time.time())
            local_hour = datetime.now(BARNAUL_TZ).hour
            if 19 <= local_hour <= 21:
                for chat in db.get_all_tracked_chats():
                    chat_id = chat["chat_id"]
                    players = db.get_chat_players(chat_id)
                    if len(players) < 2:
                        continue
                    last_match = chat["last_match_at"]
                    last_ping = chat["last_ping_at"]
                    if last_match > 0 and (now - last_match) >= 4 * 86400 and (now - last_ping) >= 3 * 86400:
                        mentions = [_mention_player(p) for p in players]
                        ping_text = await asyncio.to_thread(make_ping_text, "idle", mentions)
                        with contextlib.suppress(TelegramAPIError):
                            await bot.send_message(chat_id, ping_text)
                            db.mark_chat_pinged(chat_id)
        except Exception:
            log.exception("Сбой в idle_ping_loop")
        await asyncio.sleep(IDLE_CHECK_INTERVAL)


async def start_health_server() -> web.AppRunner | None:
    port_raw = os.getenv("PORT")
    if not port_raw:
        return None
    app = web.Application()
    app.router.add_get("/", lambda _: web.Response(text="ok"))
    app.router.add_get("/health", lambda _: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(port_raw))
    await site.start()
    log.info("Health server listening on :%s", port_raw)
    return runner


async def main() -> None:
    global _bot_username, _bot_id
    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    db.init_db()
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Нет BOT_TOKEN в .env")

    bot = Bot(token)
    me = await bot.get_me()
    _bot_username = me.username or ""
    _bot_id = me.id
    log.info("Запуск бота @%s (id=%s)", _bot_username, _bot_id)

    runner = await start_health_server()
    tasks = [
        asyncio.create_task(auto_track_loop(bot)),
        asyncio.create_task(idle_ping_loop(bot)),
    ]
    try:
        await dp.start_polling(bot)
    finally:
        for t in tasks:
            t.cancel()
        if runner:
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
