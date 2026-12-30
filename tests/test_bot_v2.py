"""Базовые автотесты v2: SQLite-память, парсинг Steam/OpenDota ID, фоллбеки и рендер."""
import os
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import db
import bot
from analyze import PlayerStat, TeamReport
from opendota import parse_account_id
from render import render
from roast import make_debate_reply, make_ping_text, make_roasts, report_to_context


class TestDotaSudV2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        os.environ["DB_PATH"] = str(Path(self._tmp.name) / "test.db")
        os.environ.pop("GROQ_API_KEY", None)
        os.environ.pop("GEMINI_API_KEY", None)
        db.init_db()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parse_account_id(self) -> None:
        self.assertEqual(parse_account_id("123456789"), 123456789)
        self.assertEqual(parse_account_id("76561198083722517"), 123456789)
        self.assertEqual(parse_account_id("https://www.opendota.com/players/123456789"), 123456789)
        self.assertEqual(parse_account_id("https://www.dotabuff.com/players/987654321"), 987654321)
        self.assertIsNone(parse_account_id("not-an-id"))

    def test_db_players_matches_and_lobby(self) -> None:
        chat_id = -100123
        db.link_player(chat_id, 1, "sasha", "Саша", 111)
        db.link_player(chat_id, 2, "vlad", "Влад", 222)
        players = db.get_chat_players(chat_id)
        self.assertEqual(len(players), 2)
        self.assertEqual(len(db.get_all_tracked_chats()), 1)

        p1 = PlayerStat(0, "Саша", "Pudge", 2, 10, 5, 8000, 100, 0, 9000, 350, False, 20, 40, 25, True, account_id=111)
        p2 = PlayerStat(1, "Влад", "Sniper", 15, 2, 8, 28000, 5000, 0, 19000, 750, False, 90, 80, 85, True, account_id=222)
        report = TeamReport(
            match_id=9000000001,
            mode="Турбо",
            duration="22:10",
            won=True,
            side="Свет",
            team_kills=30,
            enemy_kills=20,
            players=[p1, p2],
        )
        ctx = report_to_context(report)
        db.save_match_report(chat_id, 9000000001, 1735550000, ctx, bot_message_id=555)
        self.assertTrue(db.is_match_processed(9000000001, chat_id))

        loaded = db.get_match_context(chat_id, 555)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["carry_name"], "Влад")

        notes = db.get_history_notes(chat_id, ctx["players"])
        self.assertTrue(any("Влад" in n for n in notes))

        stats = db.get_squad_stats(chat_id)
        self.assertEqual(stats[0]["anchors"], 1)
        self.assertEqual(stats[1]["carries"], 1)

        db.save_lobby(chat_id, 777, 1, {"1": {"name": "Саша", "status": "in"}})
        lobby = db.update_lobby_status(chat_id, 2, "Влад", "out")
        self.assertEqual(lobby["statuses"]["2"]["status"], "out")
        self.assertTrue(db.unlink_player(chat_id, 1))

    def test_fallbacks_and_render(self) -> None:
        p1 = PlayerStat(0, "Саша", "Pudge", 1, 11, 4, 5000, 0, 0, 7000, 300, False, 15, 30, 20, True)
        p2 = PlayerStat(1, "Влад", "Sniper", 12, 3, 9, 25000, 4000, 0, 17000, 700, False, 85, 75, 80, True)
        report = TeamReport(9000000002, "Турбо", "20:00", False, "Свет", 18, 35, [p1, p2])
        roasts, verdict, quote, ai_ok = make_roasts(report)
        self.assertFalse(ai_ok)
        self.assertEqual(len(roasts), 2)
        text = render(report, roasts, verdict, ai_ok, quote)
        self.assertIn("⚓ Якорь катки: Саша (Pudge)", text)

        debate = make_debate_reply("Саша", "я не фидил", report_to_context(report))
        self.assertTrue(len(debate) > 5)
        ping = make_ping_text("pass", ["Влад"])
        self.assertTrue(len(ping) > 5)


if __name__ == "__main__":
    unittest.main()
