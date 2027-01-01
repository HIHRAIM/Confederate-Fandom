"""Who may set the bot to work, and what the bot may do once it is set.

Three questions, asked in this order, because each is cheaper than the next
and a refusal should cost as little as possible:

1. **Is the caller allowed at all?** A bot administrator (config.ADMINS) or a
   wiki administrator the bot's owner appointed (db/admins.py). Nobody else
   gets an answer beyond "эта команда только для администраторов".
2. **Has the bot any standing on this wiki?** It must be in one of three
   groups — bot, content moderator, administrator. Without one it is an
   ordinary account and has no business running a hundred edits over
   somebody's wiki, and the refusal says exactly that.
3. **Has it the rights this task needs, and has the caller standing here?**
   A missing right is reported as the *group* that would grant it, because
   «нужен статус модератора контента» is something a person can act on and
   «нужно право editprotected» is not. And anybody but a bot administrator is
   checked on the wiki itself: the appointment is the bot owner's, the
   standing has to be the wiki's own, and so does every right the run will
   use — the bot does not delete, protect or move for a person who could not
   do it there themselves.

The order matters for a second reason: only the first question can be answered
without logging in anywhere, so a stranger's command costs the bot nothing.

Not this module's zone: the group and right tables (wiki/rights.py), and the
wording of the answers (i18n/, the commands).
"""
import logging

from utils import Explained

logger = logging.getLogger("fd.tasks.access")

BOT_ADMIN = "bot_admin"
WIKI_ADMIN = "wiki_admin"
SPONSOR = "sponsor"

def caller(platform, user_id, display_name=None):
    """Who is asking. -> a mapping, or None when they may not ask at all.

    The mapping is what a task row stores and what the service log prints:
    the platform, the numeric id that identifies them, the name they are shown
    under, their Fandom account where there is one, and their role.
    """
    import db
    from utils import is_admin

    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None

    if is_admin(platform, uid):
        row = db.get_wiki_admin(platform, uid)
        return {"platform": str(platform), "id": uid,
                "name": display_name or (row["display_name"] if row else None) or str(uid),
                "wiki_user": row["wiki_user"] if row else None,
                "role": BOT_ADMIN}

    row = db.get_wiki_admin(platform, uid)
    if row is None:
        import sponsors
        sponsor_id = sponsors.canonical_id(platform, uid)
        if sponsor_id and db.sponsor_tier(sponsor_id) != 0:
            return {"platform": str(platform), "id": uid,
                    "name": display_name or str(uid), "wiki_user": None,
                    "role": SPONSOR}
        return None
    if display_name and display_name != row["display_name"]:
        db.touch_display_name(platform, uid, display_name)
    return {"platform": str(platform), "id": uid,
            "name": display_name or row["display_name"] or str(uid),
            "wiki_user": row["wiki_user"], "role": WIKI_ADMIN}

def describe(requester, lang):
    """How the service log names the person who asked: «Name (id)».

    Never a mention. A report that pings somebody every quarter of an hour is
    a report people mute, and the log is meant to be read.
    """
    from utils import localized

    if not requester:
        return "—"
    name = requester.get("name") or str(requester.get("id"))
    wiki_user = requester.get("wiki_user")
    if wiki_user and wiki_user != name:
        return localized("requester_with_wiki_user", lang, name=name,
                         id=requester.get("id"), wiki_user=wiki_user)
    return "{} ({})".format(name, requester.get("id"))

class Refusal(Explained):
    """A check said no, with a reason a person can act on.

    An exception rather than a return value because every caller does the same
    thing with it — send it and stop — and because a check that is forgotten
    should break loudly rather than quietly allow. An `Explained`, so that the
    person reads the reason in their language and the service chats in
    theirs: `refusal.text(lang)`.
    """

def _groups(names):
    """A list of groups as a value of a refusal, worded per reader."""
    from wiki import rights

    return lambda lang: ", ".join(rights.group_label(group, lang)
                                  for group in names)

def _current(names):
    """« (now: …)» after a refusal, or nothing when no group is held."""
    from utils import localized

    if not names:
        return ""
    groups = _groups(names)
    return lambda lang: localized("refusal_current_groups", lang,
                                  groups=groups(lang))

def check_bot_standing(site, wiki_key):
    """The bot's own right to work on one wiki. -> the statuses it holds.

    Raises Refusal naming what is missing. This is the check the operator
    asked for in as many words: without the status of a bot, a content
    moderator or an administrator, the bot refuses and explains why.
    """
    from wiki import rights

    ok, held = rights.may_work(site, fresh=True)
    if not ok:
        raise Refusal("refusal_bot_no_status", wiki=wiki_key,
                      current=_current(rights.groups(site)))
    return held

def check_rights(site, wiki_key, mechanics):
    """The rights this task needs. -> None, or raises Refusal naming a group."""
    from tasks import registry
    from wiki import rights

    needed = registry.rights_for(mechanics)
    missing = rights.missing_rights(site, needed)
    if not missing:
        return
    reason = rights.explain_missing(site, missing, wiki_key)
    raise Refusal(reason.key, **reason.values)

def check_caller_standing(site, wiki_key, requester, mechanics=(), params=None):
    """The standing and the rights of the person who asked, on the wiki they
    chose. -> None, or raises Refusal.

    A bot administrator is not checked: they own the bot. Anybody else — a
    wiki administrator the owner appointed, a sponsor — must hold something
    on that wiki: rollback, content moderator, discussions moderator,
    administrator, bureaucrat or bot (rights.STAFF_GROUPS). The appointment
    is global and deliberately cheap to give; this is what keeps it from
    being a way to borrow rights where one has none.

    Standing alone is not enough either. The bot's account may be an
    administrator where the person is a rollbacker, and the run would then
    delete, protect or move pages with rights the person does not have. So
    the person must also hold every right the run uses
    (registry.caller_rights: what the mechanics declare, and what the module
    adds for the chosen options — no redirect left after a move, overwriting
    a file, and rollback for undoing an account's edits, with the rollback
    flag or without it), read from the wiki the way the bot's own rights are
    (rights.user_standing). A right is what is checked, never a group: a
    person who holds rollback through any group has it.

    Which rights decide in practice: the ones RIGHT_GRANTED_BY gives a group
    for — move, move-subpages, suppressredirect, reupload, rollback,
    delete, protect and the rest. The ordinary ones a mechanic declares
    (edit, upload) are checked too rather than kept on a separate list of
    exceptions: every account with standing holds them, so asking costs
    nothing, a right a mechanic starts to declare later is covered without
    anybody remembering this check, and a wiki that withholds an ordinary
    right from somebody has decided they may not do that there.

    The refusal names the group that would grant what is missing. The person
    has no BotPassword in this, so there is no grant to name:
    rights.explain_missing, which tells a missing grant from a missing group,
    is for the bot's session only.
    """
    from tasks import registry
    from wiki import rights

    if not requester or requester.get("role") == BOT_ADMIN:
        return
    wiki_user = requester.get("wiki_user")
    if not wiki_user:
        raise Refusal("refusal_no_fandom_account")
    try:
        held, granted = rights.user_standing(site, wiki_user)
    except Exception as e:
        raise Refusal("refusal_rights_unreadable", wiki=wiki_key, error=str(e))
    if not set(held) & set(rights.STAFF_GROUPS):
        raise Refusal("refusal_caller_no_standing", user=wiki_user,
                      wiki=wiki_key, current=_current(held),
                      groups=_groups(rights.STAFF_GROUPS))
    missing = rights.missing_from(granted,
                                  registry.caller_rights(mechanics, params))
    if not missing:
        return
    groups = rights.needed_groups(missing)
    if groups:
        raise Refusal("refusal_caller_missing_rights", user=wiki_user,
                      wiki=wiki_key, current=_current(held),
                      groups=_groups(groups))
    raise Refusal("refusal_caller_missing_basic_rights", user=wiki_user,
                  wiki=wiki_key)

def check_all(site, wiki_key, mechanics, requester, params=None):
    """Every check, in the order that costs the least. -> the bot's statuses.

    `params` are the task's answers to the dialog: a chosen option may use a
    right of its own, and the caller must hold it too. Called when a task is
    planned (tasks/runner.py: _plan), which is also what every scheduled
    occurrence goes through before it starts — so standing and rights are
    read from the wiki at the moment of the run, not when it was set up. The
    caller's half is asked once more before the first page
    (`recheck_caller`), because a planned task may wait for /task go a long
    time.
    """
    if requester and requester.get("role") == SPONSOR:
        import db
        import sponsors
        if any(mechanic.standalone for mechanic in mechanics):
            raise Refusal("sponsor_standalone_disabled")
        owner = sponsors.canonical_id(requester["platform"], requester["id"])
        if not sponsors.can_use_wiki(owner, wiki_key):
            raise Refusal("sponsor_wiki_required", wiki=wiki_key)
        requester["wiki_user"] = db.wiki_claim(wiki_key)["wiki_user"]
    held = check_bot_standing(site, wiki_key)
    check_caller_standing(site, wiki_key, requester, mechanics, params)
    check_rights(site, wiki_key, mechanics)
    return held

def recheck_caller(site, wiki_key, row, mechanics, params=None):
    """The caller's standing and rights once more, as the run begins.
    -> None, or raises Refusal.

    The plan read them, but a planned task waits for /task go as long as the
    person likes, and they may have lost a status or a right on the wiki in
    between. So the worker asks the wiki again before the first page of the
    run (tasks/runner.py: _run_chunk), with the same check the plan used
    (`check_caller_standing`).

    The requester is rebuilt from the task row and resolved again
    (`caller`): a context cached by the plan carries the role it had then.
    A bot administrator is not checked. A sponsor is checked under the
    Fandom account of their claim on that wiki as it stands now, and a claim
    that is gone is a refusal of its own.

    Then the person who typed /task go, when that is somebody else
    (`recheck_starter`): starting a task runs it, so they too must hold what
    it uses there.
    """
    import db

    requester = {"platform": row["requested_by_platform"],
                 "id": row["requested_by_id"],
                 "name": row["requested_by_name"],
                 "wiki_user": row["requested_by_wiki_user"],
                 "role": None}
    if requester["id"] is None:
        return
    resolved = caller(requester["platform"], requester["id"], requester["name"])
    if resolved:
        requester.update(resolved)
    if requester["role"] == BOT_ADMIN:
        return
    if requester["role"] == SPONSOR:
        claim = db.wiki_claim(wiki_key)
        if claim is None:
            raise Refusal("sponsor_wiki_required", wiki=wiki_key)
        requester["wiki_user"] = claim["wiki_user"]
    check_caller_standing(site, wiki_key, requester, mechanics, params)
    recheck_starter(site, wiki_key, row, mechanics, params)

def same_person(one, other):
    """Whether two person mappings name the same account on the same
    messenger."""
    return bool(one and other and str(one.get("platform")) == str(other.get("platform"))
                and str(one.get("id")) == str(other.get("id")))

def recheck_starter(site, wiki_key, row, mechanics, params=None):
    """The standing and rights of whoever typed /task go for somebody else's
    task.
    -> None, or raises Refusal.

    Only an appointed wiki administrator may start another person's task
    (the commands let a sponsor start only their own), and the task runs on
    that start, so the starter is held to what the author is: resolved again
    now (`caller`), checked under the Fandom account of their appointment as
    it stands now (`check_caller_standing`). Nobody is checked for a task
    nobody started by hand, for the author's own /task go, or for a bot
    administrator. A starter who is no longer an appointed administrator is
    refused outright. The refusal names the starter, so the author can tell
    it is not about them.
    """
    import db

    starter = db.task_starter(row)
    if starter is None:
        return
    author = {"platform": row["requested_by_platform"], "id": row["requested_by_id"]}
    if same_person(starter, author):
        return
    resolved = caller(starter["platform"], starter["id"], starter.get("name"))
    if resolved is not None and resolved["role"] == BOT_ADMIN:
        return
    shown = dict(starter, **(resolved or {}))

    def who(lang):
        """The starter as the service log names them, in one language."""
        return describe(shown, lang)

    if resolved is None or resolved["role"] != WIKI_ADMIN:
        raise Refusal("refusal_starter_not_appointed", who=who)
    try:
        check_caller_standing(site, wiki_key, resolved, mechanics, params)
    except Refusal as refusal:
        raise Refusal("refusal_starter", who=who, reason=refusal.text)
