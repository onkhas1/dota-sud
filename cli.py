"""Проверка без Telegram: python cli.py <id катки> [r|d]"""
import asyncio
import sys

from dotenv import load_dotenv

from analyze import build_report
from opendota import fetch_parsed_match, fetch_popular_items
from render import render
from roast import make_roasts


async def main(match_id: int, side: str) -> None:
    load_dotenv()
    match, heroes = await fetch_parsed_match(match_id)
    report = build_report(match, heroes, radiant=side == "r", popular=await fetch_popular_items(match))
    roasts, verdict, quote, ok = await asyncio.to_thread(make_roasts, report)
    print(render(report, roasts, verdict, ok, quote))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "r"))
