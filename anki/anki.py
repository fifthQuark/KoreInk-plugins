#!/usr/bin/env python3
# SPDX-License-Identifier: MIT OR Apache-2.0
"""Anki cards for Kore Ink's reader plugin protocol."""

import copy
import csv
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_DECKS = ["Reading", "Language"]
DEFAULT_ANKI_CONNECT_URL = "http://127.0.0.1:8765/"
DEFAULT_GOOGLE_TRANSLATE_URL = "https://translation.googleapis.com/language/translate/v2"
CARDS_FILE = "cards.json"
PENDING_FILE = "pending.json"
BOOK_FILE = "book.json"
SETTINGS_FILE = "settings.json"
EXPORT_FILE = "anki-cards.csv"
ANKI_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

DEFAULT_PROFILE = {
    "anki_connect_url": DEFAULT_ANKI_CONNECT_URL,
    "api_key": "",
    "deck_name": "Reading",
    "model_name": "Basic",
    "word_field": "Front",
    "context_field": "",
    "translated_context_field": "",
    "definition_field": "Back",
    "metadata_field": "",
    "custom_tags": [],
    "allow_duplicates": False,
    "duplicate_scope": "deck",
    "translate_enabled": False,
    "translate_target_language": "en",
    "translate_source_language": "",
    "google_api_key": "",
    "google_translate_url": DEFAULT_GOOGLE_TRANSLATE_URL,
    "dictionary_enabled": False,
    "dictionary_command": "sdcv",
}
TEXT_SETTINGS = {
    "anki_connect_url": 2048,
    "api_key": 1024,
    "deck_name": 200,
    "model_name": 200,
    "word_field": 200,
    "context_field": 200,
    "translated_context_field": 200,
    "definition_field": 200,
    "metadata_field": 200,
    "translate_target_language": 100,
    "translate_source_language": 100,
    "google_api_key": 1024,
    "google_translate_url": 2048,
    "dictionary_command": 2048,
}
BOOL_SETTINGS = {
    "allow_duplicates",
    "translate_enabled",
    "dictionary_enabled",
}


class Failure(Exception):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind
        self.message = message


def text(value, limit=4096):
    if not isinstance(value, str):
        return ""
    return value[:limit]


def send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def load_json(path, default):
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as error:
        raise Failure("other", "Could not read saved Anki data.") from error


def atomic_write(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            writer(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_json(path, value):
    def write(stream):
        json.dump(value, stream, ensure_ascii=False)
        stream.write("\n")

    atomic_write(path, write)


def remove_file(path):
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def load_cards(data_dir):
    value = load_json(data_dir / CARDS_FILE, [])
    if not isinstance(value, list) or not all(isinstance(card, dict) for card in value):
        raise Failure("other", "Could not read saved Anki cards.")
    return value


def load_object(path):
    value = load_json(path, {})
    if not isinstance(value, dict):
        raise Failure("other", "Could not read saved Anki data.")
    return value


def default_profile():
    return copy.deepcopy(DEFAULT_PROFILE)


def load_settings():
    raw = load_object(folders.data / SETTINGS_FILE)
    if not isinstance(raw.get("profiles"), dict):
        profile = default_profile()
        for key in DEFAULT_PROFILE:
            if key in raw:
                profile[key] = raw[key]
        metadata = raw.get("metadata")
        raw = {
            "active_profile": "default",
            "profiles": {"default": profile},
            "metadata": metadata if isinstance(metadata, dict) else {},
        }
    profiles = raw["profiles"]
    if not profiles or not all(isinstance(profile, dict) for profile in profiles.values()):
        raise Failure("other", "Could not read Anki profiles.")
    active = raw.get("active_profile")
    if active not in profiles:
        active = next(iter(profiles))
        raw["active_profile"] = active
    if not isinstance(raw.get("metadata"), dict):
        raw["metadata"] = {}
    return raw


def save_settings(settings):
    write_json(folders.data / SETTINGS_FILE, settings)


def active_profile(settings=None):
    settings = settings or load_settings()
    return settings["profiles"][settings["active_profile"]]


def as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return text(value).strip().lower() in ("1", "true", "yes", "on")


def parse_tags(value):
    if isinstance(value, list):
        values = value
    else:
        values = text(value, 4096).split(",")
    return list(dict.fromkeys(text(item, 200).strip() for item in values if text(item, 200).strip()))


def normalize_profile(profile):
    result = dict(profile)
    for key, limit in TEXT_SETTINGS.items():
        result[key] = text(result.get(key), limit).strip()
    for key in BOOL_SETTINGS:
        result[key] = as_bool(result.get(key, DEFAULT_PROFILE[key]))
    result["custom_tags"] = parse_tags(result.get("custom_tags", []))
    result["anki_connect_url"] = normalize_anki_connect_url(result["anki_connect_url"])
    result["google_translate_url"] = normalize_google_url(result["google_translate_url"])
    if not result["deck_name"] or not result["model_name"] or not result["word_field"]:
        raise Failure("other", "Deck, note type, and word field are required.")
    if result["duplicate_scope"] not in ("deck", "collection"):
        result["duplicate_scope"] = "deck"
    mapped = [
        result[key]
        for key in ("word_field", "context_field", "translated_context_field", "definition_field", "metadata_field")
        if result[key]
    ]
    if len(mapped) != len(set(mapped)):
        raise Failure("other", "Map each Anki field to only one value.")
    return result


def update_active_profile(values):
    settings = load_settings()
    name = settings["active_profile"]
    merged = dict(settings["profiles"][name])
    for key, value in values.items():
        if key in DEFAULT_PROFILE:
            merged[key] = value
    settings["profiles"][name] = normalize_profile(merged)
    save_settings(settings)
    return settings["profiles"][name]


class Folders:
    def __init__(self, message):
        dirs = message.get("dirs")
        if not isinstance(dirs, dict):
            dirs = {}
        download = text(dirs.get("download"), 4096) or text(message.get("dir"), 4096)
        download = download or os.getcwd()
        data = text(dirs.get("data"), 4096) or os.environ.get("KOREINK_PLUGIN_DATA", "")
        self.data = Path(data or download)
        self.download = Path(download)


folders = None


def normalize_anki_connect_url(value):
    value = text(value, 2048).strip() or DEFAULT_ANKI_CONNECT_URL
    if any(not character.isprintable() for character in value):
        raise Failure("other", "Enter a valid AnkiConnect server address.")
    try:
        parsed = urllib.parse.urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise Failure("other", "Enter a valid AnkiConnect server address.") from error
    if (
        parsed.scheme not in ("http", "https")
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or (port is not None and port == 0)
    ):
        raise Failure("other", "Enter a valid HTTP or HTTPS AnkiConnect server address.")
    return value.rstrip("/") + "/"


def normalize_google_url(value):
    value = text(value, 2048).strip() or DEFAULT_GOOGLE_TRANSLATE_URL
    if any(not character.isprintable() for character in value):
        raise Failure("other", "Enter a valid Google Translate server address.")
    try:
        parsed = urllib.parse.urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError as error:
        raise Failure("other", "Enter a valid Google Translate server address.") from error
    if (
        parsed.scheme not in ("http", "https")
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise Failure("other", "Enter a valid HTTP or HTTPS Google Translate address.")
    return value


def anki_request(action, params, profile=None):
    profile = profile or active_profile()
    payload = {"action": action, "version": 6, "params": params}
    if profile.get("api_key"):
        payload["key"] = profile["api_key"]
    request = urllib.request.Request(
        normalize_anki_connect_url(profile.get("anki_connect_url")),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with ANKI_OPENER.open(request, timeout=5) as response:
            body = json.load(response)
    except Exception as error:
        raise Failure(
            "offline",
            "Could not reach AnkiConnect. Check that Anki and the AnkiConnect add-on are running.",
        ) from error
    if not isinstance(body, dict):
        raise Failure("other", "AnkiConnect returned an invalid response.")
    error = body.get("error")
    if error:
        reason = text(error, 300) or "Unknown error"
        raise Failure("other", "AnkiConnect could not complete the request: %s" % reason)
    return body.get("result")


def translate_text(value, profile):
    value = text(value, 5000)
    if not value:
        return ""
    api_key = text(profile.get("google_api_key"), 1024).strip()
    if not api_key:
        raise Failure("sign_in", "Add a Google Translate API key in Anki settings.")
    target = text(profile.get("translate_target_language"), 100).strip() or "en"
    source = text(profile.get("translate_source_language"), 100).strip()
    if source and source == target:
        return value
    endpoint = normalize_google_url(profile.get("google_translate_url"))
    separator = "&" if "?" in endpoint else "?"
    url = endpoint + separator + urllib.parse.urlencode({"key": api_key})
    payload = {"q": value, "target": target, "format": "text"}
    if source:
        payload["source"] = source
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with ANKI_OPENER.open(request, timeout=10) as response:
            body = json.load(response)
        translated = body["data"]["translations"][0]["translatedText"]
    except Exception as error:
        raise Failure("offline", "Google Translate could not complete the request.") from error
    if not isinstance(translated, str):
        raise Failure("other", "Google Translate returned an invalid response.")
    return html.unescape(translated)


def lookup_dictionary(word, profile):
    command = text(profile.get("dictionary_command"), 2048).strip() or "sdcv"
    if any(not character.isprintable() for character in command):
        raise Failure("other", "Invalid dictionary executable.")
    try:
        result = subprocess.run(
            [command, word],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise Failure("offline", "Could not run the StarDict dictionary lookup.") from error
    if result.returncode != 0 or not result.stdout.strip():
        raise Failure("not_found", "No dictionary entry was found for this word.")
    return result.stdout.strip()[: 262144]


def book_details(message):
    result = {}
    sources = [message]
    nested = message.get("book")
    if isinstance(nested, dict):
        sources.append(nested)
    for source in sources:
        for key in ("title", "author", "language", "identifier", "fingerprint"):
            value = text(source.get(key), 2048)
            if value:
                result[key] = value
        if "language" not in result:
            language = text(source.get("lang"), 100)
            if language:
                result["language"] = language
    return result


def current_book(data_dir):
    return load_object(data_dir / BOOK_FILE)


def tag(value, limit=200):
    return re.sub(r"\s+", "_", text(value, limit)).strip() or "unknown"


def automatic_tags(deck, book, chapter):
    tags = ["deck_" + tag(deck or DEFAULT_DECKS[0])]
    if isinstance(book, dict) and text(book.get("title"), 2048):
        tags.append("book_" + tag(book.get("title"), 200))
    if text(chapter, 2048):
        tags.append("chapter_" + tag(chapter, 200))
    return tags


def card_tag_list(card):
    stored = card.get("tags")
    if isinstance(stored, list):
        return parse_tags(stored)
    return automatic_tags(
        card.get("deck_name") or card.get("deck"),
        card.get("book"),
        card.get("chapter"),
    )


def card_tags(card):
    return " ".join(card_tag_list(card))


def book_metadata(book, chapter):
    if not isinstance(book, dict):
        book = {}
    parts = [text(book.get(key), 2048) for key in ("title", "author")]
    if text(chapter, 2048):
        parts.append(text(chapter, 2048))
    return " — ".join(part for part in parts if part)


def progress(message, label, part):
    send({"id": message.get("id"), "progress": {"text": label, "part": part}})


def string_list(value, label):
    if not isinstance(value, list):
        raise Failure("other", "AnkiConnect returned an invalid %s list." % label)
    return [text(item, 200) for item in value if text(item, 200)]


def pull_metadata(message):
    profile = active_profile()
    decks = string_list(anki_request("deckNames", {}, profile), "deck")
    models = string_list(anki_request("modelNames", {}, profile), "note type")
    root = load_settings()
    metadata = root["metadata"]
    metadata["decks"] = decks
    metadata["models"] = models
    fields = {}
    for index, model in enumerate(models):
        progress(message, "Pulling note fields", index / max(1, len(models)))
        fields[model] = string_list(
            anki_request("modelFieldNames", {"modelName": model}, profile),
            "field",
        )
    metadata["fields"] = fields
    save_settings(root)
    return metadata


def choice_field(key, label, value, options):
    value = text(value, 2048)
    options = [text(option, 200) for option in options if text(option, 200)]
    if value and value not in options:
        options.insert(0, value)
    field = {"id": key, "label": label, "value": value}
    if options:
        field["type"] = "choice"
        field["options"] = options
    else:
        field["type"] = "text"
    return field


def settings_fields(profile, settings):
    metadata = settings.get("metadata", {})
    models = metadata.get("models", [])
    decks = metadata.get("decks", [])
    fields_by_model = metadata.get("fields", {})
    model_fields = fields_by_model.get(profile["model_name"], [])
    return [
        {"id": "anki_connect_url", "label": "AnkiConnect URL", "type": "text", "value": profile["anki_connect_url"]},
        {"id": "api_key", "label": "AnkiConnect API key (optional)", "type": "password", "value": profile["api_key"]},
        choice_field("deck_name", "Deck", profile["deck_name"], decks),
        choice_field("model_name", "Note type", profile["model_name"], models),
        choice_field("word_field", "Word field", profile["word_field"], model_fields),
        choice_field("context_field", "Sentence field (optional)", profile["context_field"], model_fields),
        choice_field("translated_context_field", "Translated sentence field (optional)", profile["translated_context_field"], model_fields),
        choice_field("definition_field", "Dictionary definition field (optional)", profile["definition_field"], model_fields),
        choice_field("metadata_field", "Book metadata field (optional)", profile["metadata_field"], model_fields),
        {"id": "custom_tags", "label": "Custom tags (comma separated)", "type": "text", "value": ", ".join(profile["custom_tags"])},
        {"id": "allow_duplicates", "label": "Allow duplicate notes", "type": "switch", "value": profile["allow_duplicates"]},
        choice_field("duplicate_scope", "Duplicate scope", profile["duplicate_scope"], ["deck", "collection"]),
        {"id": "translate_enabled", "label": "Translate sentence with Google Translate", "type": "switch", "value": profile["translate_enabled"]},
        {"id": "translate_target_language", "label": "Translation target language", "type": "text", "value": profile["translate_target_language"]},
        {"id": "translate_source_language", "label": "Translation source language (optional)", "type": "text", "value": profile["translate_source_language"]},
        {"id": "google_api_key", "label": "Google Translate API key", "type": "password", "value": profile["google_api_key"]},
        {"id": "google_translate_url", "label": "Google Translate API endpoint", "type": "text", "value": profile["google_translate_url"]},
        {"id": "dictionary_enabled", "label": "Look up definitions with StarDict", "type": "switch", "value": profile["dictionary_enabled"]},
        {"id": "dictionary_command", "label": "StarDict executable", "type": "text", "value": profile["dictionary_command"]},
    ]


def settings_form(message, pull=False):
    if pull:
        pull_metadata(message)
    settings = load_settings()
    write_json(folders.data / PENDING_FILE, {"form_type": "settings"})
    return {
        "panel": {
            "kind": "form",
            "title": "Anki settings",
            "fields": settings_fields(active_profile(settings), settings),
            "button": "Save",
        }
    }


def save_settings_form(message):
    values = message.get("values")
    if not isinstance(values, dict):
        values = {}
    update_active_profile(values)
    remove_file(folders.data / PENDING_FILE)
    return message_panel("Anki settings saved.")


def setup(message):
    settings = load_settings()
    if "answers" not in message:
        return {"fields": settings_fields(active_profile(settings), settings)}
    answers = message.get("answers")
    if not isinstance(answers, dict):
        raise Failure("other", "Invalid Anki settings answers.")
    update_active_profile(answers)
    return {}


def card_form(pending, settings):
    profile = active_profile(settings)
    metadata = settings.get("metadata", {})
    fields = [
        {"id": "front", "label": "Word", "type": "text", "value": pending["word"]},
        {"id": "back", "label": "Sentence / context", "type": "text", "value": pending["context"]},
        {"id": "definition", "label": "Dictionary definition", "type": "text", "value": pending["definition"]},
    ]
    if profile["translated_context_field"]:
        fields.append(
            {
                "id": "translated_context",
                "label": "Translated sentence (leave blank to translate)",
                "type": "text",
                "value": pending.get("translated_context", ""),
            }
        )
    fields.extend(
        [
            choice_field("deck", "Deck", pending["deck_name"], metadata.get("decks", [])),
            choice_field("model", "Note type", pending["model_name"], metadata.get("models", [])),
            {"id": "tags", "label": "Custom tags (comma separated)", "type": "text", "value": ", ".join(pending["tags"])},
        ]
    )
    return {"panel": {"kind": "form", "title": "New Anki card", "fields": fields, "button": "Save"}}


def begin_card(message):
    settings = load_settings()
    profile = active_profile(settings)
    place = text(message.get("place"), 20) or "selection"
    word = (text(message.get("word"), 1000) if place == "lookup" else "") or text(message.get("text"), 65536) or text(message.get("word"), 1000)
    if not word.strip():
        raise Failure("other", "Select text or look up a word first.")
    lookup_word = text(message.get("word"), 1000) or (word if place == "lookup" else "")
    context = text(message.get("sentence") if place == "lookup" else message.get("sentence"), 262144)
    context_from_definition = False
    if not context:
        context = text(message.get("definition"), 262144) or text(message.get("sentence"), 262144)
        context_from_definition = bool(context)
    if not context:
        before = text(message.get("before"), 65536)
        after = text(message.get("after"), 65536)
        if before or after:
            context = " ".join(part for part in (before, word, after) if part)
    definition = text(message.get("definition"), 262144)
    if profile["dictionary_enabled"]:
        definition = lookup_dictionary(word, profile)
        if context_from_definition:
            context = definition
    if not context:
        context = definition
    book = current_book(folders.data)
    book.update(book_details(message))
    pending = {
        "form_type": "card",
        "word": word,
        "lookup_word": lookup_word,
        "context": context,
        "definition": definition,
        "translated_context": "",
        "deck_name": profile["deck_name"],
        "model_name": profile["model_name"],
        "tags": profile["custom_tags"],
        "start": text(message.get("start"), 4096),
        "end": text(message.get("end"), 4096),
        "chapter": text(message.get("chapter"), 2048),
        "book": book,
    }
    write_json(folders.data / PENDING_FILE, pending)
    return card_form(pending, settings)


def card_id(pending, word):
    book = pending.get("book")
    if not isinstance(book, dict):
        book = {}
    identity = {
        "book": book,
        "chapter": text(pending.get("chapter"), 2048),
        "start": text(pending.get("start"), 4096),
        "end": text(pending.get("end"), 4096),
        "word": word,
    }
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def form_value(values, names, default, limit):
    for name in names:
        if name in values:
            return text(values.get(name), limit)
    return default


def build_fields(pending, values, profile, settings):
    word = form_value(values, ("front", "word"), pending["word"], 65536).strip()
    if not word:
        raise Failure("other", "Word is required.")
    context = form_value(values, ("back", "context"), pending["context"], 262144)
    definition = form_value(values, ("definition",), pending["definition"], 262144)
    translated = form_value(values, ("translated_context",), pending.get("translated_context", ""), 262144)
    deck = form_value(values, ("deck", "deck_name"), pending["deck_name"], 200).strip() or profile["deck_name"]
    model = form_value(values, ("model", "model_name"), pending["model_name"], 200).strip() or profile["model_name"]
    if profile["translate_enabled"] and profile["translated_context_field"] and not translated.strip():
        translated = translate_text(context or definition or word, profile)
    metadata = settings.get("metadata", {})
    known_fields = metadata.get("fields", {}).get(model, [])
    fields = {name: "" for name in known_fields if isinstance(name, str) and name}
    logical = [
        (profile["word_field"], word),
        (profile["definition_field"], definition),
        (profile["translated_context_field"], translated),
        (profile["context_field"], context),
        (profile["metadata_field"], book_metadata(pending.get("book"), pending.get("chapter"))),
    ]
    for field_name, value in logical:
        if field_name and value:
            fields[field_name] = value
    custom_tags = parse_tags(form_value(values, ("tags",), ", ".join(pending["tags"]), 4096))
    tags = list(dict.fromkeys(custom_tags + automatic_tags(deck, pending.get("book"), pending.get("chapter"))))
    return word, context, definition, deck, model, fields, tags


def save_card(message):
    pending = load_object(folders.data / PENDING_FILE)
    if pending.get("form_type") == "settings":
        return save_settings_form(message)
    if not pending:
        raise Failure("other", "Select text or look up a word first.")
    values = message.get("values")
    if not isinstance(values, dict):
        values = {}
    settings = load_settings()
    profile = active_profile(settings)
    word, context, definition, deck, model, fields, tags = build_fields(pending, values, profile, settings)
    card = {
        "id": card_id(pending, word),
        "front": word,
        "back": definition or context,
        "deck": deck,
        "deck_name": deck,
        "model_name": model,
        "fields": fields,
        "tags": tags,
        "book": pending.get("book") if isinstance(pending.get("book"), dict) else {},
        "chapter": text(pending.get("chapter"), 2048),
        "start": text(pending.get("start"), 4096),
        "end": text(pending.get("end"), 4096),
    }
    cards = load_cards(folders.data)
    for index, existing in enumerate(cards):
        if existing.get("id") == card["id"]:
            for key in ("ankiconnect_id", "sync_signature"):
                if key in existing:
                    card[key] = existing[key]
            cards[index] = card
            break
    else:
        cards.append(card)
    write_json(folders.data / CARDS_FILE, cards)
    remove_file(folders.data / PENDING_FILE)
    marks = []
    if card["start"] and card["end"]:
        marks.append({"start": card["start"], "end": card["end"], "style": "underline"})
    elif pending.get("lookup_word"):
        marks.append({"word": text(pending.get("lookup_word"), 1000), "style": "underline"})
    return {
        "marks": marks,
        "panel": {"kind": "message", "text": "Saved to Anki cards. Sync or export them from the book menu."},
    }


def message_panel(message):
    return {"panel": {"kind": "message", "text": message}}


def make_menu():
    cards = load_cards(folders.data)
    return {
        "panel": {
            "kind": "choice",
            "title": "Anki cards (%d saved)" % len(cards),
            "options": [
                {"id": "sync", "label": "Sync with AnkiConnect"},
                {"id": "pull_settings", "label": "Pull settings from Anki"},
                {"id": "settings", "label": "Anki settings"},
                {"id": "export", "label": "Export cards to CSV"},
                {"id": "list", "label": "Show saved cards"},
                {"id": "profiles", "label": "Change profile"},
                {"id": "new_profile", "label": "New profile from current"},
                {"id": "undo", "label": "Undo latest card"},
            ],
        }
    }


def export_cards(cards):
    if not cards:
        return message_panel("No saved cards yet. Select text or look up a word first.")
    target = folders.download / EXPORT_FILE

    def write(stream):
        writer = csv.writer(stream)
        writer.writerow(["Front", "Back", "Tags"])
        for card in cards:
            writer.writerow(
                [
                    text(card.get("front"), 65536),
                    text(card.get("back"), 262144),
                    card_tags(card),
                ]
            )

    atomic_write(target, write)
    return message_panel("Exported cards to %s." % EXPORT_FILE)


def show_cards(cards):
    if not cards:
        return message_panel("No saved cards yet.")
    return {
        "panel": {
            "kind": "list",
            "title": "Saved Anki cards",
            "items": [
                {
                    "id": text(card.get("id"), 512),
                    "label": text(card.get("front"), 1000),
                    "note": text(card.get("deck"), 200),
                }
                for card in cards[:200]
                if text(card.get("id"), 512)
            ],
        }
    }


def show_card(card):
    book = card.get("book")
    parts = [text(card.get("front"), 65536), text(card.get("back"), 262144)]
    if isinstance(book, dict) and text(book.get("title"), 2048):
        parts.append("Book: " + text(book.get("title"), 2048))
    return {
        "panel": {
            "kind": "text",
            "title": text(card.get("deck"), 200) or "Anki card",
            "text": "\n\n".join(part for part in parts if part)[: 256 * 1024],
        }
    }


def list_profiles():
    settings = load_settings()
    active = settings["active_profile"]
    return {
        "panel": {
            "kind": "list",
            "title": "Anki profiles",
            "items": [
                {"id": "profile:" + name, "label": name, "note": "active" if name == active else ""}
                for name in settings["profiles"]
            ],
        }
    }


def new_profile():
    settings = load_settings()
    number = 2
    while "Profile %d" % number in settings["profiles"]:
        number += 1
    name = "Profile %d" % number
    settings["profiles"][name] = copy.deepcopy(active_profile(settings))
    settings["active_profile"] = name
    save_settings(settings)
    return settings_form({"id": 0})


def undo_latest():
    cards = load_cards(folders.data)
    if not cards:
        return message_panel("There is no latest card to undo.")
    card = cards[-1]
    note_id = text(card.get("ankiconnect_id"), 100)
    if note_id:
        try:
            numeric_id = int(note_id)
        except ValueError as error:
            raise Failure("other", "Saved AnkiConnect note ID is invalid.") from error
        if numeric_id <= 0:
            raise Failure("other", "Saved AnkiConnect note ID is invalid.")
        anki_request("deleteNotes", {"notes": [numeric_id]})
    cards.pop()
    write_json(folders.data / CARDS_FILE, cards)
    return message_panel("Removed the latest card.")


def anki_note(card):
    fields = card.get("fields")
    if not isinstance(fields, dict):
        fields = {"Front": text(card.get("front"), 65536), "Back": text(card.get("back"), 262144)}
    return {
        "deckName": text(card.get("deck_name") or card.get("deck"), 200) or DEFAULT_DECKS[0],
        "modelName": text(card.get("model_name"), 200) or "Basic",
        "fields": fields,
        "tags": card_tag_list(card),
    }


def sync_signature(note):
    encoded = json.dumps(note, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sync_cards(message):
    cards = load_cards(folders.data)
    if not cards:
        return message_panel("No saved cards yet. Select text or look up a word first.")
    synced = 0
    for index, card in enumerate(cards):
        note = anki_note(card)
        signature = sync_signature(note)
        note_id = text(card.get("ankiconnect_id"), 100)
        if note_id and card.get("sync_signature") == signature:
            continue
        progress(message, "Syncing cards with AnkiConnect", index / len(cards))
        if note_id:
            try:
                note["id"] = int(note_id)
            except ValueError as error:
                raise Failure("other", "Saved AnkiConnect note ID is invalid.") from error
            if note["id"] <= 0:
                raise Failure("other", "Saved AnkiConnect note ID is invalid.")
            action = "updateNote"
            params = {"note": note}
        else:
            action = "addNote"
            profile = active_profile()
            params = {
                "note": note,
                "options": {
                    "allowDuplicate": bool(profile["allow_duplicates"]),
                    "duplicateScope": profile["duplicate_scope"],
                },
            }
        result = anki_request(action, params)
        if not note_id:
            if not isinstance(result, int) or isinstance(result, bool) or result <= 0:
                raise Failure("other", "AnkiConnect returned an invalid note ID.")
            card["ankiconnect_id"] = str(result)
        card["sync_signature"] = signature
        write_json(folders.data / CARDS_FILE, cards)
        synced += 1
    if not synced:
        return message_panel("All cards are already synced with AnkiConnect.")
    return message_panel("Synced %d cards to AnkiConnect." % synced)


def choose_card(message):
    choice = text(message.get("choice"), 512)
    if choice == "sync":
        return sync_cards(message)
    if choice == "pull_settings":
        return settings_form(message, pull=True)
    if choice == "settings":
        return settings_form(message)
    if choice == "profiles":
        return list_profiles()
    if choice == "new_profile":
        return new_profile()
    if choice == "undo":
        return undo_latest()
    if choice.startswith("profile:"):
        name = choice[len("profile:") :]
        settings = load_settings()
        if name not in settings["profiles"]:
            raise Failure("not_found", "That Anki profile no longer exists.")
        settings["active_profile"] = name
        save_settings(settings)
        return message_panel("Active Anki profile: %s" % name)
    cards = load_cards(folders.data)
    if choice == "export":
        return export_cards(cards)
    if choice == "list":
        return show_cards(cards)
    for card in cards:
        if choice and choice == text(card.get("id"), 512):
            return show_card(card)
    raise Failure("not_found", "That card is no longer saved.")


def reader_event(message):
    event = text(message.get("event"), 50)
    if event == "book_opened":
        details = book_details(message)
        if details:
            write_json(folders.data / BOOK_FILE, details)
    elif event == "book_closed":
        remove_file(folders.data / BOOK_FILE)
    return {}


def answer(message):
    global folders
    method = text(message.get("method"), 50)
    if method == "hello":
        folders = Folders(message)
        return {"name": "Anki", "version": "1.2"}
    if folders is None:
        folders = Folders(message)
    if method == "setup":
        return setup(message)
    if method == "button":
        button = text(message.get("button"), 100)
        if button == "add":
            return begin_card(message)
        if button == "make":
            return make_menu()
        if button == "settings":
            return settings_form(message)
        raise Failure("unsupported", "Not offered here.")
    if method == "form":
        return save_card(message)
    if method == "choose":
        return choose_card(message)
    if method == "reader_event":
        return reader_event(message)
    if method == "cancel":
        return None
    raise Failure("unsupported", "Not offered here.")


for line in sys.stdin:
    try:
        message = json.loads(line)
    except (TypeError, ValueError):
        continue
    if not isinstance(message, dict):
        continue
    try:
        result = answer(message)
    except Failure as error:
        send({"id": message.get("id"), "error": {"kind": error.kind, "message": error.message}})
    except Exception:
        send({"id": message.get("id"), "error": {"kind": "other", "message": "The Anki request could not be completed."}})
    else:
        if result is not None:
            send({"id": message.get("id"), "ok": result})
