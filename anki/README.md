# Anki cards

This is a native Kore Ink reader plugin, not a KOReader plugin. It uses protocol 1's `reader`
ability and only Python's standard library. Its configuration model follows the core of
`Ajatt-Tools/anki.koplugin`: profiles, deck and note-type selection, field mapping, dictionary and
context fields, optional translated context, custom tags, and offline cards.

## Use

1. Package this folder with `anki/` at the top of a `.tar` or `.tar.xz` archive, then install that
   archive through **Settings > Plugins > Install a Plugin**. For development, put the folder in
   `KOREINK_PLUGIN_DIR` instead.
2. Open **Anki settings** in the reader's **More** menu, or open the plugin's settings page. Set the
   AnkiConnect address, deck, note type, and the Anki fields for the word, sentence, definition,
   translated sentence, and book metadata. Empty optional mappings are skipped.
3. Open a book. Select text or look up a word, then choose **Add to Anki**. Edit the card fields,
   deck, note type, and custom tags in the form and save. The plugin underlines the looked-up word or
   selected range.
4. Open **Make Anki cards** in the book's **More** menu to sync, pull settings, export CSV, review
   cards, change profiles, create a profile from the current one, or undo the latest card.

Cards, profiles, settings, and in-progress forms are stored in the plugin's private data directory.
The CSV export is written as `anki-cards.csv` in the plugin's download directory. Its `Front`, `Back`,
and `Tags` columns remain compatible with Anki's basic note type; deck, book, and chapter names are
included as tags.

## Pull settings from Anki

Choose **Pull settings from Anki** in the card menu. The plugin requests deck names, note-type names,
and the fields of each note type through AnkiConnect and caches them for the settings form. Deck and
note-type fields become choices, and field mappings can be chosen from the pulled field list. Manual
entry remains available when Anki is offline.

AnkiConnect's optional API key can be set alongside its URL. The default server is
`http://127.0.0.1:8765/`; another HTTP or HTTPS server can be configured for use on a local network.

## Google Translate

Enable **Translate sentence with Google Translate** in settings and configure:

- the target language and, optionally, the source language;
- a Google Cloud Translation API key;
- the API endpoint, which defaults to Google Cloud Translation v2.

When a translated-sentence field is mapped, leaving that field blank during card creation requests a
translation of the sentence, definition, or word. You can also enter a translation manually. Translation
is opt-in: book text and the API key are sent to Google only when translation is enabled and a card is
saved. An API key is required; the plugin does not use an unofficial keyless endpoint.

## StarDict dictionary

Enable **Look up definitions with StarDict** to fetch the definition instead of relying only on the
reader's lookup result. The default executable is `sdcv` on `PATH`; an absolute executable path can
also be configured. The executable is called directly with the looked-up word, without a shell. If
lookup fails, the plugin reports the error so you can check the executable and retry.

## AnkiConnect sync and bonuses

Install the [AnkiConnect add-on](https://ankiweb.net/shared/info/2055492159) in desktop Anki. Choose
**Sync with AnkiConnect** to add new cards and update previously synced cards when their fields, deck,
note type, or tags change. Unchanged cards are skipped. Cards use the configured note type and field
mapping; the default is **Basic** with `Front` and `Back`.

Sync is one-way: it does not download Anki edits or delete notes. **Undo latest card** is the explicit
exception: it removes the latest local card and, if it was synced, deletes that Anki note after a
successful request. Other bonuses include named profiles, profile duplication, custom tags, duplicate
scope controls, book metadata tags, CSV export, and persistent offline cards.

The reference plugin's Forvo audio and comic-image extensions are not implemented because the current
KoreInk reader protocol does not expose the required media data. Full bidirectional Anki synchronization
is also outside this plugin's one-way sync model.

## Check

From the repository root:

```sh
python3 -m unittest discover -s anki/tests -p 'test_*.py'
```

The tests use temporary plugin folders and a loopback-only mock server. They cover lookup and selection
cards, marks, persistence across restarts, saved-card listing, CSV export, AnkiConnect add/update sync,
metadata pulling and custom field mapping, Google Translate, and StarDict lookup.
