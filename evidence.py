"""Улики, хроника и чат из разобранной записи катки. Только факты, шутит потом нейросеть."""
import re

from opendota import ABILITIES, HERO_KEYS, ITEMS

BIG_ITEM_COST = 2000
SKIP_RECENT_SECONDS = 120
MANY_PINGS = 30
WEIRD_ITEM_COST = 1500
NEVER_WEIRD = {"travel_boots", "travel_boots_2", "aghanims_shard", "ultimate_scepter", "ultimate_scepter_2", "moon_shard", "black_king_bar", "blink", "arcane_blink", "overwhelming_blink", "swift_blink"}
NEVER_UNUSED = {"radiance"}  # у них не бывает обычного нажатия, улика врала бы
TOP_FIGHTS = 2
MAX_CHAT = 5


def times(count: int) -> str:
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f"{count} раза"
    return f"{count} раз"


def _minute(seconds) -> int:
    return max(0, int(seconds or 0) // 60)


def _is_radiant(player: dict) -> bool:
    if player.get("isRadiant") is not None:
        return bool(player["isRadiant"])
    return player.get("player_slot", 0) < 128


def _item_name(key: str) -> str:
    return (ITEMS.get(key) or {}).get("dname") or key.replace("_", " ").title()


def _is_clickable(key: str) -> bool:
    behavior = (ITEMS.get(key) or {}).get("behavior")
    if not behavior:
        return False
    values = behavior if isinstance(behavior, list) else [behavior]
    return "Passive" not in values


def _final_items(player: dict) -> set[str]:
    by_id = {v.get("id"): key for key, v in ITEMS.items()}
    return {by_id.get(player.get(f"item_{i}")) for i in range(6)} - {None}


def player_names(match: dict, heroes: dict[int, str], clean) -> dict[str, str]:
    """{npc_dota_hero_x: "ник (Герой)"} для всей катки."""
    names = {}
    for p in match["players"]:
        hero = heroes.get(p.get("hero_id"), "Герой")
        nick = clean(p.get("personaname"))
        names[HERO_KEYS.get(p.get("hero_id"), "")] = f"{nick} ({hero})" if nick else hero
    return names


def weird_items(player: dict, popular: set[str] | None) -> list[str]:
    """Дорогие предметы из инвентаря, которых нет среди обычных покупок на этом герое."""
    if not popular:
        return []
    items = [
        key for key in _final_items(player)
        if key not in popular and key not in NEVER_WEIRD and ((ITEMS.get(key) or {}).get("cost") or 0) >= WEIRD_ITEM_COST
    ]
    items.sort(key=lambda k: (ITEMS.get(k) or {}).get("cost") or 0, reverse=True)
    return [_item_name(k) for k in items[:2]]


def first_blood(match: dict, radiant: bool, names: dict[str, str]) -> str | None:
    """Строка про первую кровь, только если её слила выбранная команда."""
    by_slot = {p.get("player_slot"): p for p in match["players"]}
    for item in match.get("objectives") or []:
        if item.get("type") != "CHAT_MESSAGE_FIRSTBLOOD":
            continue
        victim = by_slot.get(item.get("victim_player_slot"))
        killer = by_slot.get(item.get("player_slot"))
        if not victim or _is_radiant(victim) != radiant:
            return None
        victim_name = names.get(HERO_KEYS.get(victim.get("hero_id")), "кто-то")
        killer_name = names.get(HERO_KEYS.get((killer or {}).get("hero_id")), "враг")
        return f"🩸 Первую кровь на {_minute(item.get('time'))}-й минуте слил {victim_name}, убил {killer_name}"
    return None


def collect(player: dict, team: list[dict], names: dict[str, str], duration: int) -> list[tuple[int, str]]:
    """Список (приоритет, факт). Чем меньше число, тем сочнее улика."""
    found: list[tuple[int, str]] = []
    uses = player.get("item_uses") or {}
    bought = player.get("first_purchase_time") or {}

    unused = [
        key for key in _final_items(player)
        if _is_clickable(key) and key not in NEVER_UNUSED and key in bought and not uses.get(key)
        and duration - bought[key] > SKIP_RECENT_SECONDS
    ]
    if unused:
        found.append((1, "Купил и ни разу не нажал: " + ", ".join(_item_name(k) for k in unused)))

    killers = {k: v for k, v in (player.get("killed_by") or {}).items() if k in names and v >= 2}
    if killers:
        key = max(killers, key=killers.get)
        found.append((2, f"Хейтер: {names[key]}, убил его {times(killers[key])}"))

    dead = {p.get("player_slot"): p.get("life_state_dead") or 0 for p in team}
    own_dead = player.get("life_state_dead") or 0
    if own_dead and own_dead == max(dead.values()):
        found.append((3, f"Дольше всех в команде лежал мёртвым: {own_dead // 60} мин {own_dead % 60} с"))

    pings = player.get("pings") or 0
    if pings >= MANY_PINGS:
        found.append((4, f"Напинговал {times(pings)}"))

    big = sorted(
        (key for key in bought if ((ITEMS.get(key) or {}).get("cost") or 0) >= BIG_ITEM_COST and bought[key] > 0),
        key=lambda k: bought[k],
    )
    for key in big[:3]:
        found.append((5, f"{_item_name(key)} куплен на {_minute(bought[key])}-й минуте"))

    casts = {
        (ABILITIES.get(k) or {}).get("dname") or k: v
        for k, v in (player.get("ability_uses") or {}).items()
        if (ABILITIES.get(k) or {}).get("dname")
    }
    if casts:
        name = max(casts, key=casts.get)
        found.append((6, f"Способность {name} нажал {times(casts[name])}"))

    hit = player.get("max_hero_hit") or {}
    if hit.get("value") and hit.get("key") in names:
        found.append((7, f"Самый сильный удар: {hit['value']} урона по {names[hit['key']]}"))
    return found


def _building(key: str, radiant: bool) -> tuple[str, bool] | None:
    own = ("goodguys" in key) == radiant
    if "fort" in key:
        return "трон", own
    if "rax" in key:
        return "бараки", own
    if "tower" in key:
        return "башня", own
    return None


def chronicle(match: dict, radiant: bool, names: dict[str, str]) -> list[str]:
    """Ход катки глазами выбранной команды, по минутам."""
    players = match["players"]
    by_slot = {p.get("player_slot"): HERO_KEYS.get(p.get("hero_id"), "") for p in players}
    events: list[tuple[int, str]] = []
    first_tower = {True: False, False: False}
    first_rax = {True: False, False: False}
    for item in match.get("objectives") or []:
        kind = item.get("type")
        sec = item.get("time") or 0
        if kind == "CHAT_MESSAGE_FIRSTBLOOD":
            killer = names.get(by_slot.get(item.get("player_slot")), "кто-то")
            victim = names.get(by_slot.get(item.get("victim_player_slot")), "кого-то")
            events.append((sec, f"первая кровь: {killer} убил {victim}"))
        elif kind == "CHAT_MESSAGE_ROSHAN_KILL":
            ours = (item.get("team") == 2) == radiant
            events.append((sec, "Рошана забрали вы" if ours else "Рошана забрали враги"))
        elif kind == "building_kill":
            building = _building(item.get("key") or "", radiant)
            if not building:
                continue
            what, own = building
            if what == "башня":
                if not first_tower[own]:
                    first_tower[own] = True
                    events.append((sec, "упала ваша первая башня" if own else "вы снесли первую башню врага"))
            elif what == "бараки":
                if not first_rax[own]:
                    first_rax[own] = True
                    events.append((sec, "снесли ваши первые бараки" if own else "вы снесли первые бараки врага"))
    fights = sorted(match.get("teamfights") or [], key=lambda f: f.get("deaths") or 0, reverse=True)[:TOP_FIGHTS]
    for fight in fights:
        rows = fight.get("players") or []
        ours = sum((r.get("gold_delta") or 0) for r, p in zip(rows, players) if _is_radiant(p) == radiant)
        theirs = sum((r.get("gold_delta") or 0) for r, p in zip(rows, players) if _is_radiant(p) != radiant)
        winner = "в вашу пользу" if ours > theirs else "не в вашу пользу"
        events.append((fight.get("start") or 0, f"большая драка на {fight.get('deaths')} трупов, {winner}"))
    events.sort(key=lambda e: e[0])
    return [f"{_minute(sec)}' {text}" for sec, text in events]


def chat_quotes(match: dict, names: dict[str, str]) -> list[str]:
    """Только то, что написано руками. Текст чужой, поэтому режем и чистим."""
    by_slot = {p.get("player_slot"): HERO_KEYS.get(p.get("hero_id"), "") for p in match["players"]}
    quotes = []
    for row in match.get("chat") or []:
        if row.get("type") != "chat":
            continue
        text = re.sub(r"[\x00-\x1f\x7f​-‏ -‮⁦-⁩]", "", str(row.get("key") or "")).strip()[:120]
        if text:
            who = names.get(by_slot.get(row.get("player_slot")), "кто-то")
            quotes.append(f"{_minute(row.get('time'))}' {who}: {text}")
    return quotes[:MAX_CHAT]
