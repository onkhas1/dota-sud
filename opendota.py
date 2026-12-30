"""Загрузка катки и названий героев из открытого API OpenDota."""
import asyncio
import re

import aiohttp

BASE = "https://api.opendota.com/api"
TIMEOUT = aiohttp.ClientTimeout(total=25)
PARSE_POLL_SECONDS = 4
PARSE_MAX_POLLS = 15
STEAM64_OFFSET = 76561197960265728
PLAYER_LINK_RE = re.compile(r"(?:opendota\.com|dotabuff\.com|stratz\.com)/players/(\d{5,17})", re.I)
RAW_DIGITS_RE = re.compile(r"^\s*(\d{5,17})\s*$")
_heroes: dict[int, str] = {}
HERO_KEYS: dict[int, str] = {}
HERO_ROLES: dict[int, list[str]] = {}
ITEMS: dict[str, dict] = {}
ABILITIES: dict[str, dict] = {}
_cache: dict[int, dict] = {}
_popular: dict[int, set[str]] = {}


class MatchNotFound(Exception):
    pass


class ApiUnavailable(Exception):
    pass


async def _get(session: aiohttp.ClientSession, path: str):
    try:
        async with session.get(BASE + path) as r:
            if r.status == 404:
                raise MatchNotFound
            if r.status != 200:
                raise ApiUnavailable(f"HTTP {r.status}")
            return await r.json()
    except aiohttp.ClientError as e:
        raise ApiUnavailable(str(e)) from e
    except TimeoutError as e:
        raise ApiUnavailable("timeout") from e


async def _load_heroes(session: aiohttp.ClientSession) -> None:
    if _heroes:
        return
    data = await _get(session, "/constants/heroes")
    _heroes.update({int(v["id"]): v["localized_name"] for v in data.values()})
    HERO_KEYS.update({int(v["id"]): v["name"] for v in data.values()})
    HERO_ROLES.update({int(v["id"]): v.get("roles") or [] for v in data.values()})
    ITEMS.update(await _get(session, "/constants/items"))
    ABILITIES.update(await _get(session, "/constants/abilities"))


def _remember(match_id: int, match: dict) -> None:
    if match_id not in _cache and len(_cache) >= 200:
        _cache.pop(next(iter(_cache)))
    _cache[match_id] = match


async def fetch_popular_items(match: dict) -> dict[int, set[str]]:
    """Что обычно покупают на героях этой катки. Не получилось, просто без странных покупок."""
    by_id = {v.get("id"): key for key, v in ITEMS.items()}
    result: dict[int, set[str]] = {}

    async def load(session: aiohttp.ClientSession, hero_id: int) -> None:
        if hero_id not in _popular:
            data = await _get(session, f"/heroes/{hero_id}/itemPopularity")
            _popular[hero_id] = {by_id.get(int(i)) for phase in data.values() for i in phase} - {None}
        result[hero_id] = _popular[hero_id]

    hero_ids = {p.get("hero_id") for p in match["players"] if p.get("hero_id")}
    async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
        await asyncio.gather(*(load(s, h) for h in hero_ids), return_exceptions=True)
    return result


def is_parsed(match: dict) -> bool:
    return match.get("version") is not None and bool(match.get("radiant_gold_adv"))


async def fetch_match(match_id: int) -> tuple[dict, dict[int, str]]:
    """Возвращает (катка, {hero_id: имя}). Успешные ответы держим в памяти."""
    async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
        await _load_heroes(s)
        if match_id not in _cache:
            match = await _get(s, f"/matches/{match_id}")
            if not match.get("players"):
                raise MatchNotFound
            _remember(match_id, match)
    return _cache[match_id], _heroes


async def fetch_parsed_match(match_id: int) -> tuple[dict, dict[int, str]]:
    """Просит разобрать запись катки и ждёт до минуты. Записи нет, вернём что есть."""
    match, heroes = await fetch_match(match_id)
    if is_parsed(match):
        return match, heroes
    async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
        try:
            async with s.post(f"{BASE}/request/{match_id}") as r:
                if r.status != 200:
                    return match, heroes
            for _ in range(PARSE_MAX_POLLS):
                await asyncio.sleep(PARSE_POLL_SECONDS)
                fresh = await _get(s, f"/matches/{match_id}")
                if is_parsed(fresh):
                    _remember(match_id, fresh)
                    return fresh, heroes
        except (aiohttp.ClientError, TimeoutError, ApiUnavailable):
            pass
    return match, heroes


def parse_account_id(raw: str | None) -> int | None:
    """Извлекает 32-битный OpenDota account_id из ссылки, SteamID64 или числа."""
    if not raw:
        return None
    found = PLAYER_LINK_RE.search(raw) or RAW_DIGITS_RE.match(raw)
    if not found:
        return None
    num = int(found.group(1))
    if num > STEAM64_OFFSET:
        num -= STEAM64_OFFSET
    return num if num > 0 else None


async def fetch_recent_matches(account_id: int, limit: int = 5) -> list[dict]:
    """Последние матчи игрока из OpenDota."""
    async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
        data = await _get(s, f"/players/{account_id}/recentMatches")
    if not isinstance(data, list):
        return []
    return data[:limit]


async def fetch_player_profile(account_id: int) -> str | None:
    """Возвращает ник игрока в Steam/OpenDota или None, если профиль не найден."""
    async with aiohttp.ClientSession(timeout=TIMEOUT) as s:
        try:
            data = await _get(s, f"/players/{account_id}")
        except MatchNotFound:
            return None
    profile = data.get("profile") if isinstance(data, dict) else None
    if not isinstance(profile, dict):
        return None
    return profile.get("personaname") or None
