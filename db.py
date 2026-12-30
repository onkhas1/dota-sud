"""SQLite-память о пацанах, катках и сборах в Доту."""
import json
import os
import sqlite3
import time
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent / "data" / "dota_sud.db"


def _db_path() -> Path:
    raw = os.getenv("DB_PATH")
    path = Path(raw) if raw else DEFAULT_DB
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                auto_track INTEGER NOT NULL DEFAULT 1,
                last_match_at INTEGER NOT NULL DEFAULT 0,
                last_ping_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS players (
                chat_id INTEGER NOT NULL,
                tg_user_id INTEGER NOT NULL,
                tg_username TEXT NOT NULL DEFAULT '',
                display_name TEXT NOT NULL,
                account_id INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (chat_id, tg_user_id)
            );

            CREATE TABLE IF NOT EXISTS matches (
                match_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                played_at INTEGER NOT NULL,
                won INTEGER NOT NULL,
                carry_name TEXT NOT NULL DEFAULT '',
                ruiner_name TEXT NOT NULL DEFAULT '',
                ruiner_clear INTEGER NOT NULL DEFAULT 0,
                report_json TEXT NOT NULL,
                bot_message_id INTEGER,
                PRIMARY KEY (match_id, chat_id)
            );

            CREATE TABLE IF NOT EXISTS player_matches (
                match_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                account_id INTEGER,
                slot INTEGER NOT NULL,
                player_name TEXT NOT NULL,
                hero TEXT NOT NULL,
                kills INTEGER NOT NULL,
                deaths INTEGER NOT NULL,
                assists INTEGER NOT NULL,
                score INTEGER NOT NULL,
                won INTEGER NOT NULL,
                is_carry INTEGER NOT NULL DEFAULT 0,
                is_ruiner INTEGER NOT NULL DEFAULT 0,
                played_at INTEGER NOT NULL,
                PRIMARY KEY (match_id, chat_id, slot)
            );

            CREATE TABLE IF NOT EXISTS lobbies (
                chat_id INTEGER PRIMARY KEY,
                message_id INTEGER NOT NULL,
                creator_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                status_json TEXT NOT NULL
            );
            """
        )


def ensure_chat(chat_id: int) -> None:
    with _connect() as conn:
        conn.execute("INSERT OR IGNORE INTO chats (chat_id) VALUES (?)", (chat_id,))


def set_auto_track(chat_id: int, enabled: bool) -> None:
    ensure_chat(chat_id)
    with _connect() as conn:
        conn.execute(
            "UPDATE chats SET auto_track = ? WHERE chat_id = ?",
            (1 if enabled else 0, chat_id),
        )


def link_player(
    chat_id: int,
    tg_user_id: int,
    tg_username: str,
    display_name: str,
    account_id: int,
) -> None:
    ensure_chat(chat_id)
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO players (chat_id, tg_user_id, tg_username, display_name, account_id, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, tg_user_id) DO UPDATE SET
                tg_username = excluded.tg_username,
                display_name = excluded.display_name,
                account_id = excluded.account_id,
                updated_at = excluded.updated_at
            """,
            (chat_id, tg_user_id, tg_username or "", display_name, account_id, now),
        )


def unlink_player(chat_id: int, tg_user_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM players WHERE chat_id = ? AND tg_user_id = ?",
            (chat_id, tg_user_id),
        )
        return cur.rowcount > 0


def get_chat_players(chat_id: int) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM players WHERE chat_id = ? ORDER BY updated_at ASC",
            (chat_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_all_tracked_chats() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT c.chat_id, c.auto_track, c.last_match_at, c.last_ping_at
            FROM chats c
            WHERE c.auto_track = 1
              AND EXISTS (SELECT 1 FROM players p WHERE p.chat_id = c.chat_id)
            """
        ).fetchall()
        return [dict(r) for r in rows]


def is_match_processed(match_id: int, chat_id: int) -> bool:
    with _connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM matches WHERE match_id = ? AND chat_id = ?",
            (match_id, chat_id),
        ).fetchone()
        return row is not None


def save_match_report(
    chat_id: int,
    match_id: int,
    played_at: int,
    report_dict: dict,
    bot_message_id: int | None = None,
) -> None:
    ensure_chat(chat_id)
    won = 1 if report_dict.get("won") else 0
    carry_name = report_dict.get("carry_name", "")
    ruiner_name = report_dict.get("ruiner_name", "")
    ruiner_clear = 1 if report_dict.get("ruiner_clear") else 0
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO matches (
                match_id, chat_id, played_at, won, carry_name, ruiner_name,
                ruiner_clear, report_json, bot_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_id, chat_id) DO UPDATE SET
                bot_message_id = COALESCE(excluded.bot_message_id, matches.bot_message_id),
                report_json = excluded.report_json
            """,
            (
                match_id,
                chat_id,
                played_at,
                won,
                carry_name,
                ruiner_name,
                ruiner_clear,
                json.dumps(report_dict, ensure_ascii=False),
                bot_message_id,
            ),
        )
        conn.execute(
            "UPDATE chats SET last_match_at = MAX(last_match_at, ?) WHERE chat_id = ?",
            (played_at, chat_id),
        )
        for p in report_dict.get("players", []):
            conn.execute(
                """
                INSERT OR REPLACE INTO player_matches (
                    match_id, chat_id, account_id, slot, player_name, hero,
                    kills, deaths, assists, score, won, is_carry, is_ruiner, played_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    match_id,
                    chat_id,
                    p.get("account_id"),
                    p["slot"],
                    p["name"],
                    p["hero"],
                    p["kills"],
                    p["deaths"],
                    p["assists"],
                    p["score"],
                    won,
                    1 if p.get("is_carry") else 0,
                    1 if p.get("is_ruiner") else 0,
                    played_at,
                ),
            )


def update_match_message_id(chat_id: int, match_id: int, bot_message_id: int) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE matches SET bot_message_id = ? WHERE chat_id = ? AND match_id = ?",
            (bot_message_id, chat_id, match_id),
        )


def get_match_context(chat_id: int, bot_message_id: int | None = None) -> dict | None:
    with _connect() as conn:
        row = None
        if bot_message_id is not None:
            row = conn.execute(
                "SELECT report_json FROM matches WHERE chat_id = ? AND bot_message_id = ?",
                (chat_id, bot_message_id),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT report_json FROM matches WHERE chat_id = ? ORDER BY played_at DESC LIMIT 1",
                (chat_id,),
            ).fetchone()
        return json.loads(row["report_json"]) if row else None


def get_squad_stats(chat_id: int) -> list[dict]:
    players = get_chat_players(chat_id)
    if not players:
        return []
    with _connect() as conn:
        result = []
        for p in players:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS games,
                    COALESCE(SUM(won), 0) AS wins,
                    COALESCE(SUM(is_carry), 0) AS carries,
                    COALESCE(SUM(is_ruiner), 0) AS anchors
                FROM player_matches
                WHERE chat_id = ? AND account_id = ?
                """,
                (chat_id, p["account_id"]),
            ).fetchone()
            result.append({**p, **dict(row)})
        return result


def get_history_notes(chat_id: int, players: list[dict]) -> list[str]:
    """Короткие факты из прошлых каток чата для подъёбок в новом разборе."""
    notes: list[str] = []
    with _connect() as conn:
        last_match = conn.execute(
            "SELECT carry_name, ruiner_name, ruiner_clear, won FROM matches WHERE chat_id = ? ORDER BY played_at DESC LIMIT 1",
            (chat_id,),
        ).fetchone()
        if last_match:
            if last_match["ruiner_clear"] and last_match["ruiner_name"]:
                notes.append(f"В прошлой катке чата якорем был {last_match['ruiner_name']}, тащил {last_match['carry_name']}.")
            elif last_match["carry_name"]:
                notes.append(f"В прошлой катке чата тащил {last_match['carry_name']}.")

        for p in players:
            acc_id = p.get("account_id")
            if not acc_id:
                continue
            rows = conn.execute(
                """
                SELECT hero, kills, deaths, assists, won, is_ruiner, is_carry
                FROM player_matches
                WHERE chat_id = ? AND account_id = ?
                ORDER BY played_at DESC
                LIMIT 5
                """,
                (chat_id, acc_id),
            ).fetchall()
            if not rows:
                continue
            name = p["name"]
            streak_win = 0
            streak_loss = 0
            for r in rows:
                if r["won"]:
                    if streak_loss:
                        break
                    streak_win += 1
                else:
                    if streak_win:
                        break
                    streak_loss += 1
            if streak_loss >= 3:
                notes.append(f"{name}: уже {streak_loss} луза подряд до этой игры.")
            elif streak_win >= 3:
                notes.append(f"{name}: шёл на серии из {streak_win} побед подряд.")

            anchor_count = sum(1 for r in rows[:3] if r["is_ruiner"])
            if anchor_count >= 2:
                notes.append(f"{name}: был якорем в {anchor_count} из последних {min(len(rows), 3)} каток.")

            same_hero = next((r for r in rows if r["hero"] == p["hero"]), None)
            if same_hero:
                notes.append(
                    f"{name} в прошлый раз на {p['hero']} сыграл {same_hero['kills']}/{same_hero['deaths']}/{same_hero['assists']}."
                )
    return notes[:8]


def mark_chat_pinged(chat_id: int) -> None:
    ensure_chat(chat_id)
    now = int(time.time())
    with _connect() as conn:
        conn.execute("UPDATE chats SET last_ping_at = ? WHERE chat_id = ?", (now, chat_id))


def save_lobby(chat_id: int, message_id: int, creator_id: int, statuses: dict) -> None:
    ensure_chat(chat_id)
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO lobbies (chat_id, message_id, creator_id, created_at, status_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                message_id = excluded.message_id,
                creator_id = excluded.creator_id,
                created_at = excluded.created_at,
                status_json = excluded.status_json
            """,
            (chat_id, message_id, creator_id, now, json.dumps(statuses, ensure_ascii=False)),
        )


def get_lobby(chat_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM lobbies WHERE chat_id = ?", (chat_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["statuses"] = json.loads(data["status_json"])
        return data


def update_lobby_status(chat_id: int, tg_user_id: int, name: str, status: str) -> dict | None:
    lobby = get_lobby(chat_id)
    if not lobby:
        return None
    statuses = lobby["statuses"]
    statuses[str(tg_user_id)] = {"name": name, "status": status}
    with _connect() as conn:
        conn.execute(
            "UPDATE lobbies SET status_json = ? WHERE chat_id = ?",
            (json.dumps(statuses, ensure_ascii=False), chat_id),
        )
    lobby["statuses"] = statuses
    return lobby
