# SPDX-License-Identifier: MIT OR Apache-2.0

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "anki.py"


class AnkiPluginTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.data = root / "data"
        self.download = root / "download"
        self.data.mkdir()
        self.download.mkdir()

    def run_plugin(self, requests):
        hello = {
            "id": 1,
            "method": "hello",
            "protocol": 1,
            "lang": "en",
            "dirs": {"data": str(self.data), "download": str(self.download)},
            "dir": str(self.download),
        }
        messages = [hello, *requests]
        result = subprocess.run(
            [sys.executable, str(PLUGIN)],
            input="".join(json.dumps(message) + "\n" for message in messages),
            text=True,
            capture_output=True,
            check=True,
        )
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        return {reply["id"]: reply for reply in replies}

    def test_lookup_card_survives_restart_and_exports(self):
        replies = self.run_plugin([
            {
                "id": 2,
                "method": "reader_event",
                "event": "book_opened",
                "title": "The Night Watch",
            },
            {
                "id": 3,
                "method": "button",
                "button": "add",
                "place": "lookup",
                "word": "quay",
                "definition": "A hard edge beside the water.",
            },
        ])
        self.assertEqual(replies[3]["ok"]["panel"]["kind"], "form")

        replies = self.run_plugin([
            {
                "id": 4,
                "method": "form",
                "values": {
                    "front": "quay",
                    "back": "A hard edge beside the water.",
                    "deck": "Reading",
                },
            },
            {"id": 5, "method": "choose", "choice": "export"},
        ])
        self.assertEqual(
            replies[4]["ok"]["marks"],
            [{"word": "quay", "style": "underline"}],
        )
        self.assertIn("panel", replies[5]["ok"])

        cards = json.loads((self.data / "cards.json").read_text())
        self.assertEqual(len(cards), 1)
        with (self.download / "anki-cards.csv").open(newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[0], ["Front", "Back", "Tags"])
        self.assertEqual(rows[1][0], "quay")
        self.assertIn("deck_Reading", rows[1][2])
        self.assertIn("book_The_Night_Watch", rows[1][2])

    def test_selection_marks_range_and_lists_card(self):
        self.run_plugin([
            {
                "id": 2,
                "method": "button",
                "button": "add",
                "place": "selection",
                "text": "a hard edge",
                "sentence": "The quay was a hard edge.",
                "start": "/body/3",
                "end": "/body/4",
            }
        ])
        replies = self.run_plugin([
            {
                "id": 3,
                "method": "form",
                "values": {
                    "front": "a hard edge",
                    "back": "The quay was a hard edge.",
                    "deck": "Language",
                },
            },
            {"id": 4, "method": "choose", "choice": "list"},
        ])
        self.assertEqual(
            replies[3]["ok"]["marks"],
            [{"start": "/body/3", "end": "/body/4", "style": "underline"}],
        )
        items = replies[4]["ok"]["panel"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["label"], "a hard edge")
        self.assertEqual(items[0]["note"], "Language")


if __name__ == "__main__":
    unittest.main()
