"""Считает вклад игроков. Кто тащил и кто руинил, решает код, а не нейросеть."""
import re
from dataclasses import dataclass, field

import evidence
from opendota import HERO_KEYS, HERO_ROLES

MODES = {23: "Турбо", 22: "All Pick", 1: "All Pick", 2: "Captains Mode", 18: "Ability Draft"}
# OpenDota: 0 ок, 1 дисконнект с возвратом, 2+ бросил игру
LEFT_GAME = 2
RUINER_TIE_GAP = 5
SWING_GOLD = 5000  # с какого разрыва по золоту считаем игру камбэком или сливом
SKIP_ITEMS = {"tango", "clarity", "flask", "enchanted_mango", "faerie_fire", "ward_observer", "ward_sentry",
              "smoke_of_deceit", "dust", "tpscroll", "branches", "tome_of_knowledge", "ward_dispenser"}
# Вес показателей относительно обычной игры на этом герое (pct: 0 плохо, 1 отлично)
BENCH_WEIGHTS = {
    "hero_damage_per_min": 0.30,
    "deaths_per_min": 0.20,
    "gold_per_min": 0.15,
    "assists_per_min": 0.15,
    "xp_per_min": 0.10,
    "kills_per_min": 0.10,
}


# Для саппорта важны ассисты и выживание, а урон и золото почти не считаются
SUPPORT_BENCH_WEIGHTS = {
    "assists_per_min": 0.40,
    "deaths_per_min": 0.25,
    "hero_damage_per_min": 0.15,
    "xp_per_min": 0.10,
    "kills_per_min": 0.10,
}
SUPPORT_DEATH_FACTOR = 0.7
SUPPORT_WARDS = 3
CARRY_HERO_WARDS = 10
RUINER_MEDIAN_GAP = 15
RUINER_LOW_SCORE = 30


@dataclass
class PlayerStat:
    slot: int
    name: str
    hero: str
    kills: int
    deaths: int
    assists: int
    hero_damage: int
    tower_damage: int
    healing: int
    net_worth: int
    gpm: int
    left_game: bool
    hero_percentile: int
    participation: int
    score: int
    is_named: bool
    is_support: bool = False
    evidence: list[str] = field(default_factory=list)
    weird: list[str] = field(default_factory=list)
    account_id: int | None = None
    kills_before: int = 0
    deaths_before: int = 0
    kills_after: int = 0
    deaths_after: int = 0
    fight_damage_after: int = 0
    seconds_dead: int | None = None
    buybacks: int | None = None
    wards: int | None = None
    stuns: int | None = None
    fight_share: int | None = None
    pings: int | None = None
    items: list[str] = field(default_factory=list)


    @property
    def effective_deaths(self) -> float:
        return self.deaths * (SUPPORT_DEATH_FACTOR if self.is_support else 1)


@dataclass
class Timeline:
    kind: str  # comeback, throw, even
    turn_minute: int | None
    extreme: int  # разрыв на переломе, с точки зрения команды
    flip_minute: int | None
    final: int
    hero_slot: int | None = None
    early_goat_slot: int | None = None


@dataclass
class TeamReport:
    match_id: int
    mode: str
    duration: str
    won: bool
    side: str
    team_kills: int
    enemy_kills: int
    players: list[PlayerStat] = field(default_factory=list)
    timeline: Timeline | None = None
    chronicle: list[str] = field(default_factory=list)
    chat: list[str] = field(default_factory=list)
    first_blood: str | None = None

    def by_slot(self, slot: int | None) -> PlayerStat | None:
        return next((p for p in self.players if p.slot == slot), None)

    @property
    def ruiner_clear(self) -> bool:
        """Руинер настоящий: бросил игру, совсем мало вклада или сильно ниже команды."""
        worst = self.ruiner
        if worst.left_game or worst.score < RUINER_LOW_SCORE:
            return True
        scores = sorted(p.score for p in self.players)
        return scores[len(scores) // 2] - worst.score >= RUINER_MEDIAN_GAP

    @property
    def carry(self) -> PlayerStat:
        return max(self.players, key=lambda p: p.score)

    @property
    def ruiner(self) -> PlayerStat:
        leavers = [p for p in self.players if p.left_game]
        pool = leavers or self.players
        lowest = min(p.score for p in pool)
        # Разрыв в пару очков ничего не значит: тогда руинер тот, кто чаще умирал
        close = [p for p in pool if p.score - lowest <= RUINER_TIE_GAP]
        return max(close, key=lambda p: (p.effective_deaths, -p.score))


def clean_name(raw) -> str:
    """Ник приходит от чужого игрока: убираем служебные символы и лишнюю длину."""
    text = re.sub(r"[\x00-\x1f\x7f​-‏ -‮⁦-⁩]", "", str(raw or "")).strip()
    return text[:24]


def _share(value: float, total: float) -> float:
    return value / total if total else 0.0


def _bench_value(player: dict, weights: dict[str, float] = BENCH_WEIGHTS) -> float:
    bench = player.get("benchmarks") or {}
    total = weight = 0.0
    for key, w in weights.items():
        pct = (bench.get(key) or {}).get("pct")
        if pct is not None:
            total += pct * w
            weight += w
    return total / weight if weight else 0.5


def _is_radiant(player: dict) -> bool:
    if player.get("isRadiant") is not None:
        return bool(player["isRadiant"])
    return player.get("player_slot", 0) < 128


def _supports(team: list[dict]) -> set[int]:
    """Саппорт: один из двух самых бедных в команде, на саппортском герое или с вардами."""
    poorest = sorted(team, key=lambda p: p.get("net_worth") or 0)[:2]
    found = set()
    for p in poorest:
        wards = (p.get("obs_placed") or 0) + (p.get("sen_placed") or 0)
        roles = HERO_ROLES.get(p.get("hero_id"), [])
        # У гибридов вроде Wraith King первая роль Carry, таких по герою не считаем
        support_hero = "Support" in roles and roles[0] != "Carry"
        carry_hero = bool(roles) and roles[0] == "Carry"
        if support_hero or wards >= (CARRY_HERO_WARDS if carry_hero else SUPPORT_WARDS):
            found.add(id(p))
    return found


def team_heroes(match: dict, heroes: dict[int, str], radiant: bool) -> list[str]:
    return [
        heroes.get(p.get("hero_id"), "Неизвестный герой")
        for p in match["players"]
        if _is_radiant(p) == radiant
    ]


def _extract_timeline(match: dict, team: list[dict], players: list[PlayerStat], radiant: bool, won: bool) -> Timeline | None:
    raw = match.get("radiant_gold_adv")
    if not raw:
        return None
    adv = [v if radiant else -v for v in raw]
    low = min(range(len(adv)), key=adv.__getitem__)
    high = max(range(len(adv)), key=adv.__getitem__)
    if won and adv[low] <= -SWING_GOLD:
        kind, turn = "comeback", low
    elif not won and adv[high] >= SWING_GOLD:
        kind, turn = "throw", high
    else:
        kind, turn = "even", None
    flip = None
    if turn is not None:
        rule = (lambda v: v > 0) if kind == "comeback" else (lambda v: v < 0)
        flip = next((i for i in range(turn + 1, len(adv)) if rule(adv[i])), None)
    timeline = Timeline(kind, turn, adv[turn] if turn is not None else 0, flip, adv[-1])
    if turn is None:
        return timeline

    cutoff = turn * 60
    all_players = match["players"]
    for raw_p, stat in zip(team, [next(s for s in players if s.slot == i) for i in range(len(team))]):
        for kill in raw_p.get("kills_log") or []:
            if kill.get("time", 0) < cutoff:
                stat.kills_before += 1
            else:
                stat.kills_after += 1
        key = HERO_KEYS.get(raw_p.get("hero_id"))
        for other in all_players:
            for kill in other.get("kills_log") or []:
                if kill.get("key") == key:
                    if kill.get("time", 0) < cutoff:
                        stat.deaths_before += 1
                    else:
                        stat.deaths_after += 1
        index = all_players.index(raw_p)
        for fight in match.get("teamfights") or []:
            if fight.get("start", 0) >= cutoff:
                rows = fight.get("players") or []
                if index < len(rows):
                    stat.fight_damage_after += rows[index].get("damage") or 0

    total_damage = sum(p.fight_damage_after for p in players) or 1
    total_kills = sum(p.kills_after for p in players) or 1
    impact = lambda p: p.fight_damage_after / total_damage + p.kills_after / total_kills - 0.1 * p.deaths_after
    timeline.hero_slot = max(players, key=impact).slot
    timeline.early_goat_slot = max(players, key=lambda p: (p.deaths_before - p.kills_before, p.deaths_before)).slot
    return timeline


def _details(stat: PlayerStat, p: dict) -> None:
    stat.seconds_dead = p.get("life_state_dead")
    stat.buybacks = p.get("buyback_count")
    stat.pings = p.get("pings")
    if p.get("obs_placed") is not None:
        stat.wards = (p.get("obs_placed") or 0) + (p.get("sen_placed") or 0)
    if p.get("stuns") is not None:
        stat.stuns = round(p["stuns"])
    if p.get("teamfight_participation") is not None:
        stat.fight_share = round(p["teamfight_participation"] * 100)
    bought = [x.get("key") for x in p.get("purchase_log") or [] if x.get("key") not in SKIP_ITEMS]
    stat.items = bought[-6:]


def build_report(match: dict, heroes: dict[int, str], radiant: bool, popular: dict[int, set[str]] | None = None) -> TeamReport:
    team = [p for p in match["players"] if _is_radiant(p) == radiant]
    n = lambda p, k: p.get(k) or 0
    totals = {k: sum(n(p, k) for p in team) for k in ("kills", "deaths", "hero_damage", "tower_damage", "hero_healing")}
    totals["stuns"] = sum(n(p, "stuns") for p in team)
    totals["wards"] = sum(n(p, "obs_placed") + n(p, "sen_placed") for p in team)
    supports = _supports(team)
    parsed = bool(match.get("radiant_gold_adv"))
    names = evidence.player_names(match, heroes, clean_name) if parsed else {}
    players = []
    for i, p in enumerate(team):
        support = id(p) in supports
        participation = min(1.0, _share(n(p, "kills") + n(p, "assists"), totals["kills"]))
        if support:
            bench = _bench_value(p, SUPPORT_BENCH_WEIGHTS)
            score = (
                45 * bench
                + 30 * participation
                + 8 * _share(n(p, "stuns"), totals["stuns"])
                + 8 * _share(n(p, "hero_healing"), totals["hero_healing"])
                + 9 * _share(n(p, "obs_placed") + n(p, "sen_placed"), totals["wards"])
                - 8 * _share(n(p, "deaths"), totals["deaths"])
            )
        else:
            bench = _bench_value(p)
            score = (
                50 * bench
                + 20 * participation
                + 15 * min(1.0, _share(n(p, "hero_damage"), totals["hero_damage"]) * 2.5)
                + 10 * _share(n(p, "tower_damage"), totals["tower_damage"])
                + 5 * _share(n(p, "hero_healing"), totals["hero_healing"])
                - 15 * _share(n(p, "deaths"), totals["deaths"])
            )
        left = n(p, "leaver_status") >= LEFT_GAME
        if left:
            score -= 25
        name = clean_name(p.get("personaname"))
        hero = heroes.get(p.get("hero_id"), "Неизвестный герой")
        players.append(PlayerStat(
            slot=i, name=name or hero, hero=hero,
            kills=n(p, "kills"), deaths=n(p, "deaths"), assists=n(p, "assists"),
            hero_damage=n(p, "hero_damage"), tower_damage=n(p, "tower_damage"),
            healing=n(p, "hero_healing"), net_worth=n(p, "net_worth"), gpm=n(p, "gold_per_min"),
            left_game=left, hero_percentile=round(bench * 100), participation=round(participation * 100),
            score=max(0, round(score)), is_named=bool(name), is_support=support,
            account_id=p.get("account_id"),
        ))
        _details(players[-1], p)
        if parsed:
            facts = evidence.collect(p, team, names, int(match.get("duration") or 0))
            facts.sort(key=lambda x: x[0])
            players[-1].evidence = [text for _, text in facts]
        players[-1].weird = evidence.weird_items(p, (popular or {}).get(p.get("hero_id")))
    players.sort(key=lambda p: p.score, reverse=True)
    dur = int(match.get("duration") or 0)
    scores = (match.get("radiant_score") or 0, match.get("dire_score") or 0)
    won = bool(match.get("radiant_win")) == radiant
    timeline = _extract_timeline(match, team, players, radiant, won)
    return TeamReport(
        timeline=timeline,
        chronicle=evidence.chronicle(match, radiant, names) if parsed else [],
        chat=evidence.chat_quotes(match, names) if parsed else [],
        first_blood=evidence.first_blood(match, radiant, names) if parsed else None,
        match_id=match["match_id"],
        mode=MODES.get(match.get("game_mode"), "Другой режим"),
        duration=f"{dur // 60}:{dur % 60:02d}",
        won=won,
        side="Свет" if radiant else "Тьма",
        team_kills=scores[0] if radiant else scores[1],
        enemy_kills=scores[1] if radiant else scores[0],
        players=players,
    )
