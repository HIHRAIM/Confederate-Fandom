"""One pass over a Medals page: read it, write what dem_bot keeps, report.

Runs at the top of every hour in the worker thread (Pywikibot blocks). The
order inside one pass:

1. Read the page, freshly (`get(force=True)`), and refuse a page the bot
   could not write back unchanged (page.py: PageFormatError).
2. Name every account dem_bot listed: the current name of a Fandom user id
   (`list=users`), or the name the link remembers, matched to the key the
   page spells it with (`wiki_name`).
3. For each kept entry (`managed`, and `released` for one last write), find
   a hand edit — the entry differs from what the bot last wrote (`base_*`;
   `pending_*` when the previous pass saved but did not record it) — and
   write the value dem_bot wants plus every edit it has not applied yet, so
   a hand edit is kept, never undone. A new entry is added at the end of
   dataUser only when it has something to show.
4. Save — summary from config, marked as a bot edit, with the revision just
   read as the base, so an edit made meanwhile makes the save fail instead
   of being overwritten; then the pass starts over from step 1, three times
   at most.
5. Record: the page as it now is (`page_users`), the new bases, the hand
   edits for dem_bot (`deltas`), the released accounts forgotten, and the
   edits dem_bot applied more than thirty days ago.

Writing the intended values into `pending_*` before saving is what keeps a
crash between the save and the record from looking like a hand edit next
hour.
"""
import logging
import time

from modules.fdmedals import exchange, page

logger = logging.getLogger("fd.modules.fdmedals")

ATTEMPTS = 3

KEEP_DELTAS = 30 * 86400
"""How long a hand edit dem_bot has applied stays in the shared file."""

def _names_by_id(site, ids):
    """{user id: current name} for the ids Fandom still knows."""
    found = {}
    ids = sorted(set(i for i in ids if i))
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        reply = site.simple_request(action="query", list="users",
                                    ususerids="|".join(map(str, chunk))).submit()
        for user in reply.get("query", {}).get("users", []):
            if "missing" not in user and "userid" in user:
                found[int(user["userid"])] = user["name"]
    return found

def _wiki_name(row, users, by_id):
    """The dataUser key of a kept account, a new key when it has no entry
    yet, or '' when the account cannot be named."""
    name = by_id.get(row["user_id"]) if row["user_id"] else None
    name = name or row["hint_name"]
    if not name:
        return ""
    return page.find_key(users, name) or page.canonical(name)

def _diff(a, b):
    """{name: a - b} of two {name: count}, zeros left out."""
    names = set(a) | set(b)
    return {n: a.get(n, 0) - b.get(n, 0) for n in names if a.get(n, 0) != b.get(n, 0)}

def _plus(a, b):
    """{name: a + b}, never below zero, zeros left out."""
    names = set(a) | set(b)
    return {n: max(0, a.get(n, 0) + b.get(n, 0)) for n in names
            if max(0, a.get(n, 0) + b.get(n, 0))}

def _plan(ex, data, cfg, by_id):
    """What this pass will write: (names, writes, deltas, released).

    names    — {fandom_key: wiki_name} for every account;
    writes   — {fandom_key: (wiki_name, beans, {cosmetic: n})} of kept entries;
    deltas   — {fandom_key: (beans, {cosmetic: n})} of hand edits found;
    released — the keys to forget once written."""
    medal, cosmetics = cfg["medal"], set(cfg["cosmetics"])
    users = data["dataUser"]
    names, writes, deltas, released = {}, {}, {}, []
    for row in ex.execute("SELECT * FROM accounts").fetchall():
        key = row["fandom_key"]
        name = row["wiki_name"] if row["state"] == "released" and row["wiki_name"] is not None \
            else _wiki_name(row, users, by_id)
        names[key] = name
        if row["state"] not in ("managed", "released") or not name:
            if row["state"] == "released":
                released.append(key)
            continue
        now_beans, now_worn = page.values(users.get(name), medal, cosmetics)
        want_beans = int(row["beans"] or 0)
        want_worn = exchange.load_items(row["cosmetics"])
        if row["state"] == "released":
            released.append(key)
            writes[key] = (name, want_beans, want_worn)
            continue
        if row["base_beans"] is None:
            base_beans, base_worn = now_beans, now_worn
        else:
            base_beans, base_worn = int(row["base_beans"]), exchange.load_items(row["base_cosmetics"])
        if row["pending_beans"] is not None and (now_beans, now_worn) == (
                int(row["pending_beans"]), exchange.load_items(row["pending_cosmetics"])):
            base_beans, base_worn = now_beans, now_worn
        edit_beans = now_beans - base_beans
        edit_worn = _diff(now_worn, base_worn)
        if edit_beans or edit_worn:
            deltas[key] = (edit_beans, edit_worn)
        open_beans, open_worn = edit_beans, dict(edit_worn)
        for d in ex.execute("SELECT beans, cosmetics FROM deltas WHERE fandom_key=?"
                            " AND applied_at IS NULL", (key,)).fetchall():
            open_beans += int(d["beans"])
            open_worn = _sum(open_worn, exchange.load_items(d["cosmetics"]))
        writes[key] = (name, max(0, want_beans + open_beans), _plus(want_worn, open_worn))
    return names, writes, deltas, released

def _sum(a, b):
    """{name: a + b} of two signed {name: count}, zeros left out."""
    names = set(a) | set(b)
    return {n: a.get(n, 0) + b.get(n, 0) for n in names if a.get(n, 0) + b.get(n, 0)}

def run_pass(site, cfg, path):
    """One pass. -> {'revid', 'saved', 'written', 'edits', 'attempts'}.

    Blocking from top to bottom; called in the worker thread with a
    logged-in site. Raises on anything it cannot do (an unreadable page, a
    page in another format, three edit conflicts in a row)."""
    import pywikibot
    from pywikibot.exceptions import EditConflictError

    medal, cosmetics = cfg["medal"], set(cfg["cosmetics"])
    ex = exchange.connect(path)
    try:
        ids = [r["user_id"] for r in ex.execute("SELECT user_id FROM accounts").fetchall()]
        by_id = _names_by_id(site, ids)
        for attempt in range(1, ATTEMPTS + 1):
            wiki_page = pywikibot.Page(site, cfg["page"])
            text = wiki_page.get(force=True)
            revid = wiki_page.latest_revision_id
            data = page.parse(text)
            users = data["dataUser"]
            names, writes, deltas, released = _plan(ex, data, cfg, by_id)
            for key, (name, beans, worn) in writes.items():
                if name in users:
                    users[name] = page.apply(users[name], medal, cosmetics, beans, worn)
                elif beans or worn:
                    users[name] = page.apply([], medal, cosmetics, beans, worn)
            new_text = page.dump(data)
            saved = None
            if new_text != text:
                for key, (name, beans, worn) in writes.items():
                    ex.execute("UPDATE accounts SET pending_beans=?, pending_cosmetics=?"
                               " WHERE fandom_key=?", (beans, exchange.dump_items(worn), key))
                ex.commit()
                wiki_page.text = new_text
                try:
                    wiki_page.save(summary=cfg.get("summary") or "Synchronization",
                                   minor=False, bot=True, apply_cosmetic_changes=False)
                except EditConflictError:
                    logger.warning("fdmedals: edit conflict on %s, attempt %d",
                                   cfg["page"], attempt)
                    if attempt == ATTEMPTS:
                        raise
                    continue
                saved = wiki_page.latest_revision_id
            _record(ex, data, cfg, names, writes, deltas, released, revid, saved)
            return {"revid": revid, "saved": saved, "written": len(writes),
                    "edits": len(deltas), "attempts": attempt}
    finally:
        ex.close()

def _record(ex, data, cfg, names, writes, deltas, released, revid, saved):
    """Step 5, in one transaction."""
    medal, cosmetics = cfg["medal"], set(cfg["cosmetics"])
    now = int(time.time())
    ex.execute("DELETE FROM page_users")
    for name, items in data["dataUser"].items():
        beans, worn = page.values(items, medal, cosmetics)
        ex.execute("INSERT INTO page_users (name, beans, cosmetics, read_at) VALUES (?,?,?,?)",
                   (name, beans, exchange.dump_items(worn), now))
    for key, name in names.items():
        ex.execute("UPDATE accounts SET wiki_name=?, resolved_at=? WHERE fandom_key=?",
                   (name, now, key))
    for key, (name, beans, worn) in writes.items():
        ex.execute("UPDATE accounts SET base_beans=?, base_cosmetics=?, pending_beans=NULL,"
                   " pending_cosmetics=NULL WHERE fandom_key=?",
                   (beans, exchange.dump_items(worn), key))
    for key, (beans, worn) in deltas.items():
        ex.execute("INSERT INTO deltas (fandom_key, beans, cosmetics, seen_at) VALUES (?,?,?,?)",
                   (key, beans, exchange.dump_items(worn), now))
    for key in released:
        ex.execute("DELETE FROM accounts WHERE fandom_key=? AND state='released'", (key,))
    ex.execute("DELETE FROM deltas WHERE applied_at IS NOT NULL AND applied_at<?",
               (now - KEEP_DELTAS,))
    ex.execute("INSERT OR REPLACE INTO page_reads (id, revid, saved_revid, read_at, error)"
               " VALUES (1,?,?,?,NULL)", (revid, saved, now))
    ex.commit()
