#!/usr/bin/env python3
"""Pack every plugin in this repository and write the plugins.json that Kore Ink reads.

    python3 make-list.py

Every folder here with a plugin.toml is a plugin. The archives and the list go into dist/.
A plugin's version is the `version` in its plugin.toml (Kore Ink ignores that key), or 1.0.
Needs Python 3.11 or newer, and nothing else.
"""
import hashlib, io, json, lzma, shutil, sys, tarfile, tomllib
from pathlib import Path

NAME = "Kore Ink Plugins"
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "dist"
SKIP = {"tests", "__pycache__"}


def words(toml, key):
    """A text, or a table by language, from `name` and `name_translations`."""
    text = toml.get(key)
    if isinstance(text, str) and toml.get(key + "_translations"):
        return {"en": text, **toml[key + "_translations"]}
    return text


def pack(folder, program):
    """The same files always give the same archive, so nothing changes without a reason."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(folder.rglob("*")):
            inner = path.relative_to(folder)
            if SKIP & set(inner.parts) or any(p.startswith(".") for p in inner.parts):
                continue
            if path.is_symlink():
                sys.exit(f"{path}: Kore Ink refuses links in plugins")
            if not path.is_file():
                continue
            info = tarfile.TarInfo(f"{folder.name}/{inner.as_posix()}")
            info.size = path.stat().st_size
            info.mode = 0o755 if path.resolve() == program else 0o644
            with path.open("rb") as f:
                tar.addfile(info, f)
    return lzma.compress(raw.getvalue())


def main():
    plugins, ids = [], set()
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    for manifest in sorted(ROOT.glob("*/plugin.toml")):
        folder = manifest.parent
        toml = tomllib.loads(manifest.read_text(encoding="utf-8"))
        for key in ("id", "name", "protocol", "exec"):
            if key not in toml:
                sys.exit(f"{manifest}: no {key}")
        if toml["id"] in ids:
            sys.exit(f"{manifest}: another plugin has the id {toml['id']}")
        ids.add(toml["id"])
        program = (folder / toml["exec"]).resolve()
        if "/" in toml["exec"] and not program.is_file():
            sys.exit(f"{manifest}: {toml['exec']} is not there")
        data = pack(folder, program)
        digest = hashlib.sha256(data).hexdigest()
        if "version" not in toml:
            print(f"{manifest}: no version, so 1.0 is used", file=sys.stderr)
        version = str(toml.get("version", "1.0"))
        # Part of the hash is in the name, so a web cache can never pair an old file with a new list.
        file = f"{folder.name}-{version}-{digest[:8]}.tar.xz"
        (OUT / file).write_bytes(data)
        entry = {"id": toml["id"], "name": words(toml, "name"), "version": version,
                 "file": file, "size": len(data), "sha256": digest}
        if toml.get("description"):
            entry["description"] = words(toml, "description")
        plugins.append(entry)
        print(f"{toml['id']} {version}: {file}")
    index = {"koreink-plugins": 1, "name": NAME, "plugins": plugins}
    (OUT / "plugins.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"dist/plugins.json lists {len(plugins)} plugin(s)")


if __name__ == "__main__":
    main()
