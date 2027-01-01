"""What a Medals page says, and how one entry of it is changed.

The page is the JSON of dev:Medals: `dataUser` maps a user name to a list of
items, each a medal name, or a name and a count after a colon
(`"Бобы фасоли:240"`); an item without a count counts as one. The page is
saved compact, the way the Medals editor saves it, and the bot must change
only the numbers it owns: `parse` refuses a page that would not come back
byte for byte (`PageFormatError`), and `dump` writes it the same way.

An entry is changed in place (`apply`): the medal's item keeps its position
and gets the new count — an existing `:0` stays, a missing one is added only
for a count above zero; a cosmetic keeps its position and its spelling (a
bare name for one stays bare), is added at the end when new and is taken
out at zero. Items the bot does not own — contest medals and anything else
— are never touched.

Pure functions: no wiki, no files.
"""
import json

class PageFormatError(ValueError):
    """The page is not the compact JSON the Medals editor saves."""

def parse(text):
    """The page as a dict, or PageFormatError."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise PageFormatError(f"not JSON: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("dataUser"), dict):
        raise PageFormatError("no dataUser object")
    if dump(data) != text:
        raise PageFormatError("the page is not saved in the compact form")
    return data

def dump(data):
    """The page as the Medals editor writes it."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

def split_item(item):
    """(name, count) of one item."""
    name, sep, count = str(item).rpartition(":")
    if sep and count.isdigit():
        return name, int(count)
    return str(item), 1

def values(items, medal, cosmetics):
    """(medal count, {cosmetic: count}) of one entry."""
    beans, worn = 0, {}
    for item in items or ():
        name, count = split_item(item)
        if name == medal:
            beans += count
        elif name in cosmetics:
            worn[name] = worn.get(name, 0) + count
    return beans, {k: v for k, v in worn.items() if v}

def apply(items, medal, cosmetics, beans, worn):
    """The entry's items with the medal at `beans` and the cosmetics at
    `worn` ({name: count}); every other item as it was."""
    out, seen = [], set()
    for item in items or ():
        name, count = split_item(item)
        if name == medal:
            if name in seen:
                continue
            seen.add(name)
            out.append(f"{medal}:{int(beans)}")
        elif name in cosmetics:
            if name in seen:
                continue
            seen.add(name)
            want = int(worn.get(name, 0))
            if want <= 0:
                continue
            bare = ":" not in str(item) or not str(item).rpartition(":")[2].isdigit()
            out.append(name if want == 1 and bare else f"{name}:{want}")
        else:
            out.append(item)
    if medal not in seen and int(beans) > 0:
        out.append(f"{medal}:{int(beans)}")
    for name, want in worn.items():
        if name not in seen and name in cosmetics and int(want) > 0:
            out.append(name if int(want) == 1 else f"{name}:{int(want)}")
    return out

def _norm(name):
    """A user name as MediaWiki compares it: spaces for underscores, the
    first letter in capitals, no surrounding blanks."""
    name = str(name or "").replace("_", " ").strip()
    return name[:1].upper() + name[1:]

def find_key(users, name):
    """The key of `users` that is the account `name`, as it is spelled on
    the page (" Джевил33" keeps its space), or None."""
    want = _norm(name)
    if not want:
        return None
    for key in users:
        if _norm(key) == want:
            return key
    return None

def canonical(name):
    """The spelling of a new entry's key."""
    return _norm(name)
