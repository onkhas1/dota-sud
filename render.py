"""Короткий разбор для Telegram. Без разметки, так ники ничего не сломают."""
from analyze import PlayerStat, TeamReport


def _who(p: PlayerStat) -> str:
    return f"{p.name} ({p.hero})" if p.is_named else p.hero


def _gold(value: int) -> str:
    return f"{abs(value) / 1000:.1f}к"


def _swing(report: TeamReport) -> str | None:
    t = report.timeline
    if not t or t.kind == "even":
        return None
    if t.kind == "comeback":
        return f"📈 Камбэк: на {t.turn_minute}-й минуте отставали на {_gold(t.extreme)}"
    return f"📉 Слили: на {t.turn_minute}-й минуте были впереди на {_gold(t.extreme)}"


def ruiner_line(report: TeamReport) -> str:
    if report.ruiner_clear:
        return f"⚓ Якорь катки: {_who(report.ruiner)}"
    return f"🤷 Якоря нет, хуже всех: {_who(report.ruiner)}"


def render(report: TeamReport, roasts: dict[int, str], verdict: str, ai_ok: bool, quote: str = "") -> str:
    result = "победа" if report.won else "поражение"
    lines = [
        f"⚔️ {report.mode}, {report.duration}, {result} {report.team_kills}:{report.enemy_kills}",
        f"🏆 Тащил: {_who(report.carry)}",
        ruiner_line(report),
    ]
    lines += [x for x in (_swing(report), report.first_blood) if x]
    if quote:
        lines.append(f"💬 {quote}")
    lines.append("")
    for p in report.players:
        role = ", саппорт" if p.is_support else ""
        lines.append(f"{_who(p)}{role}, {p.kills}/{p.deaths}/{p.assists}")
        lines.append(roasts.get(p.slot, ""))
        lines.append("")
    lines.append(f"🧾 {verdict}")
    if not ai_ok:
        lines.append("\nНейросеть сейчас молчит, поэтому подколы дежурные.")
    return "\n".join(lines)
