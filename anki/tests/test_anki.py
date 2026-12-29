# SPDX-License-Identifier: MIT OR Apache-2.0

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

PLUGIN = Path(__file__).resolve().parents[1] / "anki.py"


class AnkiConnectHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        if self.path.startswith("/translate"):
            self.server.translations.append(payload)
            body = json.dumps(
                {"data": {"translations": [{"translatedText": "Translated: " + payload["q"]}]}}
            ).encode("utf-8")
        else:
            self.server.requests.append(payload)
            action = payload["action"]
            if action == "addNote":
                result = 101
            elif action == "deckNames":
                result = ["Reading", "Languages"]
            elif action == "modelNames":
                result = ["Basic", "Cloze"]
            elif action == "modelFieldNames":
                result = ["Front", "Back", "Extra"] if payload["params"]["modelName"] == "Basic" else ["Text", "Back"]
            else:
                result = None
            body = json.dumps({"result": result, "error": None}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format_string, *args):
        pass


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

    def start_anki_connect(self):
        server = HTTPServer(("127.0.0.1", 0), AnkiConnectHandler)
        server.requests = []
        server.translations = []
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join()

        self.addCleanup(stop)
        return server, "http://127.0.0.1:%d/" % server.server_port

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

    def test_anki_connect_adds_and_updates_cards(self):
        server, url = self.start_anki_connect()
        self.run_plugin([
            {
                "id": 2,
                "method": "setup",
                "answers": {"anki_connect_url": url},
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
        self.run_plugin([
            {
                "id": 4,
                "method": "form",
                "values": {
                    "front": "quay",
                    "back": "A hard edge beside the water.",
                    "deck": "Reading",
                },
            }
        ])

        replies = self.run_plugin([{"id": 5, "method": "choose", "choice": "sync"}])
        self.assertIn("ok", replies[5])
        self.assertEqual(len(server.requests), 1)
        request = server.requests[0]
        self.assertEqual(request["action"], "addNote")
        self.assertEqual(request["version"], 6)
        self.assertEqual(request["params"]["note"]["deckName"], "Reading")
        self.assertEqual(request["params"]["note"]["fields"]["Front"], "quay")
        self.assertEqual(request["params"]["note"]["tags"], ["deck_Reading"])
        cards = json.loads((self.data / "cards.json").read_text())
        self.assertEqual(cards[0]["ankiconnect_id"], "101")

        cards[0]["fields"]["Back"] = "Updated definition."
        cards[0]["back"] = "Updated definition."
        (self.data / "cards.json").write_text(json.dumps(cards))
        replies = self.run_plugin([{"id": 6, "method": "choose", "choice": "sync"}])
        self.assertIn("ok", replies[6])
        self.assertEqual(len(server.requests), 2)
        update = server.requests[1]
        self.assertEqual(update["action"], "updateNote")
        self.assertEqual(update["params"]["note"]["id"], 101)
        self.assertEqual(update["params"]["note"]["fields"]["Back"], "Updated definition.")

        replies = self.run_plugin([{"id": 7, "method": "choose", "choice": "sync"}])
        self.assertIn("already synced", replies[7]["ok"]["panel"]["text"])
        self.assertEqual(len(server.requests), 2)

    def test_pull_settings_and_use_custom_note_type(self):
        server, url = self.start_anki_connect()
        replies = self.run_plugin([
            {"id": 2, "method": "setup", "answers": {"anki_connect_url": url}},
            {"id": 3, "method": "choose", "choice": "pull_settings"},
        ])
        self.assertEqual(replies[3]["ok"]["panel"]["kind"], "form")
        settings = json.loads((self.data / "settings.json").read_text())
        self.assertEqual(settings["metadata"]["decks"], ["Reading", "Languages"])
        self.assertEqual(settings["metadata"]["models"], ["Basic", "Cloze"])
        self.assertEqual(settings["metadata"]["fields"]["Cloze"], ["Text", "Back"])

        replies = self.run_plugin([
            {
                "id": 3,
                "method": "form",
                "values": {
                    "anki_connect_url": url,
                    "deck_name": "Languages",
                    "model_name": "Cloze",
                    "word_field": "Text",
                    "definition_field": "Back",
                },
            }
        ])
        self.assertIn("ok", replies[3])
        self.run_plugin([
            {
                "id": 4,
                "method": "button",
                "button": "add",
                "place": "lookup",
                "word": "quay",
                "definition": "A hard edge beside the water.",
            }
        ])
        self.run_plugin([
            {
                "id": 5,
                "method": "form",
                "values": {
                    "front": "quay",
                    "back": "A hard edge beside the water.",
                    "definition": "A hard edge beside the water.",
                    "deck": "Languages",
                    "model": "Cloze",
                },
            }
        ])
        cards = json.loads((self.data / "cards.json").read_text())
        self.assertEqual(cards[0]["model_name"], "Cloze")
        self.assertEqual(cards[0]["deck_name"], "Languages")
        self.assertEqual(cards[0]["fields"], {"Text": "quay", "Back": "A hard edge beside the water."})
        self.assertEqual(len(server.requests), 4)

    def test_google_translate_fills_configured_field(self):
        server, url = self.start_anki_connect()
        self.run_plugin([
            {
                "id": 2,
                "method": "setup",
                "answers": {
                    "anki_connect_url": url,
                    "translate_enabled": True,
                    "translate_target_language": "en",
                    "translate_source_language": "fr",
                    "google_api_key": "test-key",
                    "google_translate_url": url + "translate",
                    "translated_context_field": "Translated",
                },
            },
            {
                "id": 3,
                "method": "button",
                "button": "add",
                "place": "lookup",
                "word": "quay",
                "sentence": "Le quay est calme.",
                "definition": "A hard edge beside the water.",
            },
        ])
        self.run_plugin([
            {
                "id": 4,
                "method": "form",
                "values": {
                    "front": "quay",
                    "back": "Le quay est calme.",
                    "definition": "A hard edge beside the water.",
                    "deck": "Reading",
                    "model": "Basic",
                },
            }
        ])
        self.assertEqual(len(server.translations), 1)
        self.assertEqual(server.translations[0]["q"], "Le quay est calme.")
        self.assertEqual(server.translations[0]["source"], "fr")
        self.assertEqual(server.translations[0]["target"], "en")
        cards = json.loads((self.data / "cards.json").read_text())
        self.assertEqual(cards[0]["fields"]["Translated"], "Translated: Le quay est calme.")

    def test_stardict_definition_is_used_when_enabled(self):
        executable = Path(self.temporary.name) / "fake-sdcv"
        executable.write_text("#!/bin/sh\nprintf 'fake definition for %s' \"$1\"\n")
        executable.chmod(0o755)
        self.run_plugin([
            {
                "id": 2,
                "method": "setup",
                "answers": {"dictionary_enabled": True, "dictionary_command": str(executable)},
            }
        ])
        replies = self.run_plugin([
            {
                "id": 3,
                "method": "button",
                "button": "add",
                "place": "lookup",
                "word": "quay",
                "definition": "reader definition",
            }
        ])
        fields = replies[3]["ok"]["panel"]["fields"]
        definition = next(field for field in fields if field["id"] == "definition")
        self.assertEqual(definition["value"], "fake definition for quay")

    def test_settings_migration_profiles_and_undo(self):
        (self.data / "settings.json").write_text(
            json.dumps({"anki_connect_url": "http://127.0.0.1:8765/"})
        )
        replies = self.run_plugin([{"id": 2, "method": "setup"}])
        fields = replies[2]["ok"]["fields"]
        url_field = next(field for field in fields if field["id"] == "anki_connect_url")
        self.assertEqual(url_field["value"], "http://127.0.0.1:8765/")

        self.run_plugin([
            {
                "id": 3,
                "method": "button",
                "button": "add",
                "place": "lookup",
                "word": "quay",
                "definition": "A hard edge.",
            }
        ])
        self.run_plugin([
            {
                "id": 4,
                "method": "form",
                "values": {"front": "quay", "back": "A hard edge.", "deck": "Reading"},
            }
        ])
        replies = self.run_plugin([{"id": 5, "method": "choose", "choice": "new_profile"}])
        self.assertEqual(replies[5]["ok"]["panel"]["kind"], "form")
        settings = json.loads((self.data / "settings.json").read_text())
        self.assertEqual(settings["active_profile"], "Profile 2")

        self.run_plugin([{"id": 6, "method": "choose", "choice": "profile:default"}])
        settings = json.loads((self.data / "settings.json").read_text())
        self.assertEqual(settings["active_profile"], "default")
        replies = self.run_plugin([{"id": 7, "method": "choose", "choice": "undo"}])
        self.assertIn("ok", replies[7])
        self.assertEqual(json.loads((self.data / "cards.json").read_text()), [])


if __name__ == "__main__":
    unittest.main()
