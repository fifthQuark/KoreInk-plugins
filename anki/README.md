# Anki cards

This is a native Kore Ink reader plugin, not a KOReader plugin. It uses protocol 1's `reader`
ability and only Python's standard library.

## Use

1. Package this folder with `anki/` at the top of a `.tar` or `.tar.xz` archive, then install that
   archive through **Settings > Plugins > Install a Plugin**. For development, put the folder in
   `KOREINK_PLUGIN_DIR` instead.
2. Open a book in Kore Ink Reader. Select text or look up a word, then choose **Add to Anki**.
3. Edit the front, back, and deck in the form and save. The plugin underlines the looked-up word or
   selected range.
4. Open the book's **More** menu and choose **Make Anki cards**. Choose **Sync with AnkiConnect**
   to add or update cards, **Export cards to CSV** for a manual import, or **Show saved cards** to
   review them.

Cards and the in-progress form are stored in the plugin's private data directory. The export is
written as `anki-cards.csv` in the plugin's download directory. The CSV has `Front`, `Back`, and
`Tags` columns, so it can be imported into Anki's basic note type. Deck, book, and chapter names are
included as tags; choose the destination deck during Anki's import step.

## AnkiConnect sync

Install the [AnkiConnect add-on](https://ankiweb.net/shared/info/2055492159) in desktop Anki. The
plugin uses `http://127.0.0.1:8765/` by default. To use another AnkiConnect server, open the plugin's
settings and set **AnkiConnect URL** to its HTTP or HTTPS address. No credentials are stored in the
address.

Choose **Sync with AnkiConnect** from the book menu. The plugin adds new cards to Anki's **Basic**
note type and updates cards it has already synced when their front, back, deck, or tags change.
Unchanged cards are skipped. Sync is one-way: it does not download Anki edits or delete Anki notes.
Network access is used only when you choose sync.

## Check

From the repository root:

```sh
python3 -m unittest discover -s anki/tests -p 'test_*.py'
```

The tests use temporary plugin folders and cover lookup and selection cards, marks, persistence
across restarts, saved-card listing, CSV export, and AnkiConnect add/update synchronization through
a loopback-only test server.
