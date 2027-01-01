"""Sponsor wiki ownership and atomic daily task/page budgets."""
from datetime import datetime, timezone
import secrets
import json
import time

from db import _db_lock, conn, cur

GRACE_SECONDS = 30 * 86400
COMMUNITY_WAIT_SECONDS = 7 * 86400
COMMUNITY_GRACE_SECONDS = 86400

def _rank(tier):
    """A community role ranks below a paid role and above no role."""
    return 0 if tier == -1 else -1 if tier == 0 else tier

def _community_ready(row, now):
    return bool(row["community_role_since"] is not None and
                now - int(row["community_role_since"]) >= COMMUNITY_WAIT_SECONDS)

def observe_community_role(discord_id, present):
    """Start the seven-day clock on first observation, resetting on removal."""
    owner = str(discord_id)
    now = int(time.time())
    row = cur.execute("SELECT community_role_present FROM sponsor_tiers WHERE discord_id=?",
                      (owner,)).fetchone()
    if row is None and not present:
        return
    if row is None:
        cur.execute("INSERT INTO sponsor_tiers"
                    " (discord_id,tier,checked_at,community_role_since,community_role_present)"
                    " VALUES (?,0,?,?,1)", (owner, now, now))
    elif present and not row["community_role_present"]:
        cur.execute("UPDATE sponsor_tiers SET community_role_since=?,community_role_present=1"
                    " WHERE discord_id=?", (now, owner))
    elif not present and row["community_role_present"]:
        cur.execute("UPDATE sponsor_tiers SET community_role_present=0 WHERE discord_id=?",
                    (owner,))
    conn.commit()

def paid_sponsor_tier(discord_id):
    """Tier on the most recent successful Patreon role check."""
    row = cur.execute("SELECT tier FROM sponsor_tiers WHERE discord_id=?",
                      (str(discord_id),)).fetchone()
    return int(row[0]) if row else 0

def _grace_window(tier):
    """How long the rights of a lost tier last: a day for the community role,
    thirty days for a paid tier."""
    return COMMUNITY_GRACE_SECONDS if int(tier) == -1 else GRACE_SECONDS

def _grace_entries(row):
    """Every grace step of a sponsor_tiers row as ``(tier, since)`` pairs.

    A step is a tier held until `since` whose rights last its own window from
    that moment. `grace_tier` / `grace_since` is the step that ends LAST --
    what the retention deadline counts from; other steps still running wait
    in `grace_rest`. Each tier lasts exactly its window from the loss of its
    own role, so a later drop never gives a higher tier a fresh month."""
    entries = []
    if row is None:
        return entries
    if row["grace_since"] is not None and row["grace_tier"]:
        entries.append((int(row["grace_tier"]), int(row["grace_since"])))
    rest = row["grace_rest"] if "grace_rest" in row.keys() else None
    if rest:
        try:
            entries.extend((int(t), int(s)) for t, s in json.loads(rest))
        except (TypeError, ValueError):
            pass
    return entries

def _role_rights(row, now):
    """The stored role tier on its own: the community role after seven days."""
    tier = int(row["tier"])
    if tier == -1:
        return -1 if _community_ready(row, now) else 0
    return tier

def sponsor_tier(discord_id):
    """Effective tier after role maturity and the applicable grace steps."""
    row = cur.execute("SELECT * FROM sponsor_tiers WHERE discord_id=?",
                      (str(discord_id),)).fetchone()
    if row is None:
        return 0
    now = time.time()
    tier = int(row["tier"])
    best = _role_rights(row, now)
    for former, since in _grace_entries(row):
        if (_rank(former) > _rank(tier) and _rank(former) > _rank(best)
                and now - since < _grace_window(former)):
            best = former
    return best

def sponsor_grace_days(discord_id):
    """Whole days of continued operation after the paid role vanished."""
    row = cur.execute("SELECT tier,grace_since,grace_tier FROM sponsor_tiers WHERE discord_id=?",
                      (str(discord_id),)).fetchone()
    if not row or row["grace_since"] is None or not row["grace_tier"]:
        return 0
    window = COMMUNITY_GRACE_SECONDS if row["grace_tier"] == -1 else GRACE_SECONDS
    left = window - (time.time() - int(row["grace_since"]))
    return max(0, int((left + 86399) // 86400))

def save_sponsor_tier(discord_id, tier):
    """Update a tier after a successful Discord role read.

    A grace step starts only when the stored role tier itself drops, for the
    tier held until then. A repeated read of the same tier keeps every clock
    already running, so periodic refreshes never extend one, and a higher
    tier still in grace from an earlier drop keeps its original clock: a
    cycle of drops and rises can never stretch a tier beyond its window after
    it was last held (_grace_entries)."""
    now = int(time.time())
    tier = int(tier)
    old = cur.execute("SELECT * FROM sponsor_tiers WHERE discord_id=?",
                      (str(discord_id),)).fetchone()
    entries = _grace_entries(old)
    if old is not None and _rank(tier) < _rank(int(old["tier"])):
        held = _role_rights(old, now)
        if _rank(held) > _rank(tier):
            entries = [(t, s) for t, s in entries
                       if _rank(t) > _rank(held) and now - s < _grace_window(t)]
            entries.append((held, now))
    entries = [(t, s) for t, s in entries if _rank(t) > _rank(tier)]
    grace_since = grace_tier = grace_rest = None
    if entries:
        last = max(entries, key=lambda e: e[1] + _grace_window(e[0]))
        grace_tier, grace_since = last
        rest = [[t, s] for t, s in entries
                if (t, s) != last and now - s < _grace_window(t)]
        grace_rest = json.dumps(rest) if rest else None
    cur.execute(
        "INSERT INTO sponsor_tiers"
        " (discord_id,tier,checked_at,grace_since,grace_tier,grace_rest)"
        " VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(discord_id) DO UPDATE SET tier=excluded.tier,"
        " checked_at=excluded.checked_at,grace_since=excluded.grace_since,"
        " grace_tier=excluded.grace_tier,grace_rest=excluded.grace_rest",
        (str(discord_id), tier, now, grace_since, grace_tier, grace_rest)
    )
    conn.commit()

def known_sponsor_ids():
    """Accounts with a role or a preserved wiki claim."""
    return {row[0] for row in cur.execute(
        "SELECT discord_id FROM sponsor_tiers UNION SELECT discord_id FROM sponsor_wikis"
        " UNION SELECT discord_id FROM sponsor_communities"
        " WHERE discord_id NOT LIKE 'admin:%'"
    ).fetchall()}

def community_claim(platform, community_id):
    """Exact owner of a Discord guild or Telegram group, if assigned."""
    return cur.execute(
        "SELECT * FROM sponsor_communities WHERE platform=? AND community_id=?",
        (str(platform), str(community_id)),
    ).fetchone()

def claimed_communities(discord_id):
    """Active and retained community slots held by one subscription."""
    return cur.execute(
        "SELECT * FROM sponsor_communities WHERE discord_id=?"
        " ORDER BY claimed_at,platform,community_id", (str(discord_id),),
    ).fetchall()

def claim_community(platform, community_id, discord_id, takeover_from=None):
    """Assign one community only when empty or owned by the expected account."""
    owner = str(discord_id)
    with _db_lock:
        current = community_claim(platform, community_id)
        if (not owner.startswith("admin:") and
                (current is None or str(current["discord_id"]) != owner) and
                sponsor_slot_wait_days(owner)):
            return False
        if takeover_from is None:
            changed = cur.execute(
                "INSERT INTO sponsor_communities"
                " (platform,community_id,discord_id,claimed_at) VALUES (?,?,?,?)"
                " ON CONFLICT(platform,community_id) DO NOTHING",
                (str(platform), str(community_id), owner, int(time.time())),
            )
        else:
            changed = cur.execute(
                "UPDATE sponsor_communities SET discord_id=?,claimed_at=?"
                " WHERE platform=? AND community_id=? AND discord_id=?",
                (owner, int(time.time()), str(platform), str(community_id),
                 str(takeover_from)),
            )
        conn.commit()
        return bool(changed.rowcount)

def release_community(platform, community_id, discord_id):
    """Release only the exact owner's assignment."""
    changed = cur.execute(
        "DELETE FROM sponsor_communities WHERE platform=? AND community_id=?"
        " AND discord_id=?", (str(platform), str(community_id), str(discord_id)),
    )
    if changed.rowcount and not str(discord_id).startswith("admin:"):
        cur.execute("UPDATE sponsor_tiers SET slot_changed_at=? WHERE discord_id=?",
                    (int(time.time()), str(discord_id)))
    conn.commit()
    return bool(changed.rowcount)

def due_sponsor_communities(now=None):
    """Assignments beyond the role grace and thirty more days."""
    instant = int(now if now is not None else time.time())
    return cur.execute(
        "SELECT sc.* FROM sponsor_communities sc JOIN sponsor_tiers st"
        " ON st.discord_id=sc.discord_id WHERE st.tier=0"
        " AND st.grace_since IS NOT NULL AND st.grace_tier IS NOT NULL"
        " AND st.grace_since + CASE WHEN st.grace_tier=-1 THEN 86400"
        " ELSE 2592000 END + 2592000<=?", (instant,),
    ).fetchall()

def purge_sponsor_community(platform, community_id, discord_id, channel_ids=()):
    """Erase only jobs addressed to this departed community, then its claim.

    Discord task destinations are channels rather than guilds, so the caller
    supplies channel IDs captured before leaving. Unknown destinations are
    retained; guessing their guild from a numeric ID could delete other work.
    """
    if not any(row["platform"] == str(platform)
               and row["community_id"] == str(community_id)
               and row["discord_id"] == str(discord_id)
               for row in due_sponsor_communities()):
        return False
    destinations = ([str(community_id)] if platform == "telegram"
                    else [str(value) for value in channel_ids])
    with _db_lock:
        cur.execute(
            "DELETE FROM task_pages WHERE task_id IN"
            " (SELECT id FROM tasks WHERE community_platform=? AND community_id=?)",
            (str(platform), str(community_id)),
        )
        for table in ("schedules", "tasks"):
            cur.execute(
                f"DELETE FROM {table} WHERE community_platform=? AND community_id=?",
                (str(platform), str(community_id)),
            )
        for destination in destinations:
            prefix = f"{platform}:{destination}"
            for table in ("schedules", "tasks"):
                if table == "tasks":
                    cur.execute(
                        "DELETE FROM task_pages WHERE task_id IN"
                        " (SELECT id FROM tasks WHERE reply_chat=? OR reply_chat LIKE ?)",
                        (prefix, prefix + ":%"),
                    )
                cur.execute(
                    f"DELETE FROM {table} WHERE reply_chat=? OR reply_chat LIKE ?",
                    (prefix, prefix + ":%"),
                )
        cur.execute(
            "DELETE FROM sponsor_communities WHERE platform=? AND community_id=?"
            " AND discord_id=?", (str(platform), str(community_id), str(discord_id)),
        )
        conn.commit()
    return True

def claimed_wikis(discord_id):
    """Wiki slots held by one Discord account."""
    return cur.execute("SELECT * FROM sponsor_wikis WHERE discord_id=? ORDER BY claimed_at,wiki",
                       (str(discord_id),)).fetchall()

def wiki_claim(wiki):
    """Owner and Fandom account for a wiki, if claimed."""
    return cur.execute("SELECT * FROM sponsor_wikis WHERE wiki=?", (str(wiki),)).fetchone()

def claim_wiki(wiki, discord_id, wiki_user, takeover_from=None,
               bypass_cooldown=False):
    """Never displace another sponsor's wiki claim."""
    current = wiki_claim(wiki)
    if (not bypass_cooldown and
            (current is None or str(current["discord_id"]) != str(discord_id)) and
            sponsor_slot_wait_days(discord_id)):
        return False
    if takeover_from is None:
        cur.execute(
            "INSERT INTO sponsor_wikis (wiki,discord_id,wiki_user,claimed_at)"
            " VALUES (?,?,?,?) ON CONFLICT(wiki) DO UPDATE SET"
            " wiki_user=excluded.wiki_user WHERE discord_id=excluded.discord_id",
            (str(wiki), str(discord_id), str(wiki_user), int(time.time()))
        )
    else:
        cur.execute(
            "UPDATE sponsor_wikis SET discord_id=?,wiki_user=?,claimed_at=?"
            " WHERE wiki=? AND discord_id=?",
            (str(discord_id), str(wiki_user), int(time.time()),
             str(wiki), str(takeover_from)),
        )
    conn.commit()
    row = wiki_claim(wiki)
    return bool(row and row["discord_id"] == str(discord_id))

def due_sponsor_wikis(now=None):
    """Claims whose paid or community-role grace plus retention has ended."""
    instant = int(now if now is not None else time.time())
    return cur.execute(
        "SELECT sw.* FROM sponsor_wikis sw JOIN sponsor_tiers st"
        " ON st.discord_id=sw.discord_id WHERE st.tier=0"
        " AND st.grace_since IS NOT NULL AND st.grace_tier IS NOT NULL"
        " AND st.grace_since + CASE WHEN st.grace_tier=-1 THEN 86400"
        " ELSE 2592000 END + 2592000 <=?",
        (instant,),
    ).fetchall()

def purge_sponsor_wiki(wiki, discord_id):
    """Remove a lapsed wiki's claim, scheduled jobs and task history.

    Rechecks ownership and deadline in one scheduler job before deleting.
    Published wiki edits and shared channel posts are outside this database
    and are not touched. The wiki itself is never a chat to leave.
    """
    owner = str(discord_id)
    key = str(wiki)
    if not any(row["wiki"] == key and row["discord_id"] == owner
               for row in due_sponsor_wikis()):
        return False
    ids = "SELECT id FROM tasks WHERE wiki=?"
    cur.execute(f"DELETE FROM task_pages WHERE task_id IN ({ids})", (key,))
    cur.execute("DELETE FROM tasks WHERE wiki=?", (key,))
    cur.execute("DELETE FROM schedules WHERE wiki=?", (key,))
    cur.execute("DELETE FROM wiki_slots WHERE wiki=?", (key,))
    cur.execute("DELETE FROM sponsor_wikis WHERE wiki=? AND discord_id=?",
                (key, owner))
    conn.commit()
    return True

def release_wiki(wiki, discord_id):
    """Release only the caller's claim; existing tasks remain recorded."""
    changed = cur.execute("DELETE FROM sponsor_wikis WHERE wiki=? AND discord_id=?",
                          (str(wiki), str(discord_id)))
    if changed.rowcount:
        cur.execute("UPDATE sponsor_tiers SET slot_changed_at=? WHERE discord_id=?",
                    (int(time.time()), str(discord_id)))
    conn.commit()
    return bool(changed.rowcount)

def sponsor_slot_wait_days(discord_id, cooldown_days=30):
    """Days until a released wiki or community slot may be used again."""
    row = cur.execute("SELECT slot_changed_at FROM sponsor_tiers WHERE discord_id=?",
                      (str(discord_id),)).fetchone()
    if not row or row[0] is None:
        return 0
    remaining = int(row[0]) + cooldown_days * 86400 - time.time()
    return max(0, int((remaining + 86399) // 86400))

def sponsor_usage(discord_id):
    """Legacy task/page counters; current admission uses duration counters."""
    day = datetime.now(timezone.utc).date().isoformat()
    row = cur.execute("SELECT tasks,pages FROM sponsor_usage WHERE discord_id=? AND day=?",
                      (str(discord_id), day)).fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)

def sponsor_duration_usage(discord_id, day=None):
    """Nested duration counters for the current UTC day."""
    day = day or datetime.now(timezone.utc).date().isoformat()
    row = cur.execute(
        "SELECT over5,over10,over30 FROM sponsor_duration_usage WHERE discord_id=? AND day=?",
        (str(discord_id), day),
    ).fetchone()
    return tuple(map(int, row)) if row else (0, 0, 0)

def task_request_identity(platform, user_id):
    """Count a linked Discord/Telegram pair as one active person."""
    owner = str(user_id) if platform == "discord" else linked_discord_id(user_id)
    return "discord:" + owner if owner else str(platform) + ":" + str(user_id)

def touch_task_request(platform, user_id):
    """Remember recent dialog activity without recording answers."""
    now = int(time.time())
    with _db_lock:
        cur.execute("DELETE FROM task_request_activity WHERE seen_at<? AND COALESCE(last_go,0)<?",
                    (now - 900, now - 900))
        cur.execute(
            "INSERT INTO task_request_activity (identity,seen_at) VALUES (?,?)"
            " ON CONFLICT(identity) DO UPDATE SET seen_at=excluded.seen_at",
            (task_request_identity(platform, user_id), now),
        )
        conn.commit()

def task_load_status(platform, user_id, *, include_requester=False):
    """Throttle only with six people drafting or holding execution-queue work.

    Under load, each person may admit one task per minute and hold up to two
    unfinished admitted tasks. A sole user's task volume never enables it.
    """
    now = int(time.time())
    identity = task_request_identity(platform, user_id)
    from tasks.dialog import active_task_dialog_identities
    drafting = active_task_dialog_identities()
    running = cur.execute(
        "SELECT requested_by_platform,requested_by_id FROM tasks WHERE state='running'"
    ).fetchall()
    queued = [task_request_identity(row[0], row[1]) for row in running if row[1] is not None]
    candidate = {identity} if include_requester else set()
    people = drafting | set(queued) | candidate
    active = len(people) > 5
    own = queued.count(identity)
    row = cur.execute("SELECT last_go FROM task_request_activity WHERE identity=?", (identity,)).fetchone()
    wait = max(0, int(row[0] or 0) + 60 - now) if row else 0
    return {"active": active, "people": len(people),
            "queued": own, "wait": wait, "allowed": not active or (own < 2 and wait == 0)}

def admit_sponsor_task(task_id, discord_id, caps, seconds, starter=None):
    """Reserve nested daily budgets and change state under one shared lock.

    Refused or repeated /task go requests spend nothing. Scheduled runs use the
    same admission rules. What was taken, and from which UTC day, is kept
    per task (sponsor_task_reservations) in the same transaction, so that a
    task which ends before its first page can be given exactly that back
    (refund_unstarted_task); a task that has begun keeps its reservation,
    however it ends. `starter` is who typed /task go (db/tasks.py:
    starter_values), recorded with the state change.
    """
    from db.tasks import STARTER_COLUMNS, starter_values

    costs = tuple(int(seconds > threshold) for threshold in (300, 600, 1800))
    with _db_lock:
        day = datetime.now(timezone.utc).date().isoformat()
        row = cur.execute("SELECT * FROM tasks WHERE id=?", (int(task_id),)).fetchone()
        if row is None or row["state"] != "confirm":
            return False
        load = task_load_status(row["requested_by_platform"], row["requested_by_id"], include_requester=True)
        if not load["allowed"]:
            return "load"
        used = sponsor_duration_usage(discord_id, day)
        if any(used[i] + costs[i] > caps[key] for i, key in enumerate(("over5", "over10", "over30"))):
            return "quota"
        now = int(time.time())
        conn.execute("SAVEPOINT sponsor_admission")
        try:
            cur.execute(
                "INSERT INTO sponsor_duration_usage (discord_id,day,over5,over10,over30)"
                " VALUES (?,?,?,?,?) ON CONFLICT(discord_id,day) DO UPDATE SET"
                " over5=over5+excluded.over5,over10=over10+excluded.over10,over30=over30+excluded.over30",
                (str(discord_id), day, *costs),
            )
            identity = task_request_identity(row["requested_by_platform"], row["requested_by_id"])
            cur.execute(
                "INSERT INTO task_request_activity (identity,seen_at,last_go) VALUES (?,?,?)"
                " ON CONFLICT(identity) DO UPDATE SET seen_at=excluded.seen_at,last_go=excluded.last_go",
                (identity, now, now),
            )
            cur.execute(
                "INSERT INTO sponsor_task_reservations"
                " (task_id,discord_id,day,over5,over10,over30,reserved_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (int(task_id), str(discord_id), day, *costs, now),
            )
            cur.execute("UPDATE tasks SET state='running',started_at=COALESCE(started_at,?),estimated_seconds=?,"
                        + ",".join(column + "=?" for column in STARTER_COLUMNS)
                        + " WHERE id=? AND state='confirm'",
                        (now, seconds, *starter_values(starter), int(task_id)))
            conn.execute("RELEASE sponsor_admission")
            conn.commit()
        except Exception:
            conn.execute("ROLLBACK TO sponsor_admission")
            conn.execute("RELEASE sponsor_admission")
            raise
        return True

def task_reservation(task_id):
    """What one admitted sponsor task took from the daily budget, or None."""
    return cur.execute("SELECT * FROM sponsor_task_reservations WHERE task_id=?",
                       (int(task_id),)).fetchone()

def refund_unstarted_task(task_id):
    """Give an unstarted task's reservation back. -> whether anything was.

    A task that failed or was stopped before the worker took its first page
    (tasks.first_page_at, db/tasks.py: mark_task_begun) did no work, so for
    the budget it never happened: the counters it reserved at /task go are
    taken off the UTC day they were reserved on — not today, when the refusal
    may come after midnight — and never below zero. Once: the reservation
    is marked refunded in the same transaction, under the shared lock, so a
    second call, a repeated /task go or a stop racing a refusal changes
    nothing. A task that is still running, finished, or has begun keeps its
    cost.
    """
    with _db_lock:
        task = cur.execute("SELECT state,first_page_at,checked FROM tasks WHERE id=?",
                           (int(task_id),)).fetchone()
        if (task is None or task["state"] not in ("failed", "stopped")
                or task["first_page_at"] is not None or int(task["checked"] or 0) > 0):
            return False
        if cur.execute("SELECT 1 FROM task_pages WHERE task_id=? AND state!='todo' LIMIT 1",
                       (int(task_id),)).fetchone():
            return False
        held = cur.execute("SELECT * FROM sponsor_task_reservations"
                           " WHERE task_id=? AND refunded_at IS NULL",
                           (int(task_id),)).fetchone()
        if held is None:
            return False
        conn.execute("SAVEPOINT sponsor_refund")
        try:
            changed = cur.execute(
                "UPDATE sponsor_task_reservations SET refunded_at=?"
                " WHERE task_id=? AND refunded_at IS NULL",
                (int(time.time()), int(task_id))).rowcount
            if changed:
                cur.execute(
                    "UPDATE sponsor_duration_usage SET over5=MAX(0,over5-?),"
                    "over10=MAX(0,over10-?),over30=MAX(0,over30-?)"
                    " WHERE discord_id=? AND day=?",
                    (int(held["over5"]), int(held["over10"]), int(held["over30"]),
                     str(held["discord_id"]), str(held["day"])))
            conn.execute("RELEASE sponsor_refund")
            conn.commit()
        except Exception:
            conn.execute("ROLLBACK TO sponsor_refund")
            conn.execute("RELEASE sponsor_refund")
            raise
        return bool(changed)

def spend_sponsor_unit(discord_id, column, limit, amount=1):
    """Legacy task/page reservation, retained for older callers only.

    Current task admission never calls this; it uses admit_sponsor_task.
    """
    if column not in {"tasks", "pages"}:
        raise ValueError(column)
    if amount < 0 or amount > int(limit):
        return False
    day = datetime.now(timezone.utc).date().isoformat()
    with _db_lock:
        changed = cur.execute(
            f"INSERT INTO sponsor_usage (discord_id,day,{column}) VALUES (?,?,?)"
            f" ON CONFLICT(discord_id,day) DO UPDATE SET {column}={column}+excluded.{column}"
            f" WHERE {column}+excluded.{column} <= ?",
            (str(discord_id), day, int(amount), int(limit))
        )
        conn.commit()
        return bool(changed.rowcount)

def linked_discord_id(telegram_id):
    """Discord subscription shared by this explicitly linked Telegram user."""
    row = cur.execute("SELECT discord_id FROM sponsor_account_links WHERE telegram_id=?",
                      (str(telegram_id),)).fetchone()
    return str(row[0]) if row else None

def linked_telegram_id(discord_id):
    """Telegram account paired with this Discord identity, if any."""
    row = cur.execute("SELECT telegram_id FROM sponsor_account_links WHERE discord_id=?",
                      (str(discord_id),)).fetchone()
    return str(row[0]) if row else None

def create_sponsor_link_code(discord_id):
    """One short-lived code, issued only to the authenticated Discord user."""
    code = secrets.token_urlsafe(16)
    with _db_lock:
        cur.execute("DELETE FROM sponsor_link_codes WHERE expires_at<=?", (int(time.time()),))
        cur.execute("DELETE FROM sponsor_link_codes WHERE discord_id=?", (str(discord_id),))
        cur.execute("INSERT INTO sponsor_link_codes (discord_id,code,expires_at)"
                    " VALUES (?,?,?)", (str(discord_id), code, int(time.time()) + 600))
        conn.commit()
    return code

def consume_sponsor_link_code(telegram_id, code):
    """Pair accounts exactly once; return the Discord ID on success."""
    with _db_lock:
        row = cur.execute("SELECT discord_id FROM sponsor_link_codes"
                          " WHERE code=? AND expires_at>?", (str(code), int(time.time()))).fetchone()
        if row is None:
            return None
        discord_id = str(row[0])
        cur.execute("DELETE FROM sponsor_account_links"
                    " WHERE discord_id=? OR telegram_id=?", (discord_id, str(telegram_id)))
        cur.execute("INSERT INTO sponsor_account_links"
                    " (discord_id,telegram_id,linked_at) VALUES (?,?,?)",
                    (discord_id, str(telegram_id), int(time.time())))
        cur.execute("DELETE FROM sponsor_link_codes WHERE discord_id=?", (discord_id,))
        conn.commit()
    return discord_id

def unlink_sponsor_account(platform, user_id):
    """Either linked account may revoke the pairing immediately."""
    column = "discord_id" if platform == "discord" else "telegram_id"
    with _db_lock:
        changed = cur.execute(f"DELETE FROM sponsor_account_links WHERE {column}=?",
                              (str(user_id),))
        conn.commit()
        return bool(changed.rowcount)
