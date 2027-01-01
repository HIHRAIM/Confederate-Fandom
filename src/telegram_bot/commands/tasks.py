"""The task commands on Telegram: the catalogue, the runs and the schedules.

The shape of these commands is the same on both messengers because everything
they do lives in tasks/ — this module only takes the words apart
and hands them over.

| Command | What it does |
|---|---|
| `/task_list` | the numbered catalogue of mechanics |
| `/task_run [numbers or codes]` | build a task, in a dialog |
| `/task_go <id> [dry]` | confirm a planned task and set it going |
| `/task_queue` | what is running, what is waiting, what has just finished |
| `/task_stop <id>` | stop a task where it stands |
| `/schedule_list` | the repeating runs |
| `/schedule_on`, `_off`, `_remove <id>` | switch one on or off, or delete it |

Who may use them: a bot administrator (config.ADMINS) or a wiki administrator
the owner appointed (db/admins.py). The check is `access.caller`, and it is
the only one made here — whether the *bot* may work on the wiki somebody
chose, and whether that person has standing there, is decided when the task is
planned, because both need the wiki open and neither belongs in a command.
"""
import logging

from aiogram.filters import Command
from aiogram.types import Message

import db
from tasks import access, dialog, queue as task_queue
from telegram_bot import pages
from telegram_bot.client import router
from telegram_bot.dialogs import TelegramConversation
from utils import localized, platform_key, user_lang

logger = logging.getLogger("fd.telegram.tasks")

def _caller(message):
    """Who is asking, or None when they may not ask. -> the requester mapping."""
    user = message.from_user
    if user is None:
        return None
    name = ("@" + user.username) if user.username else user.full_name
    requester = access.caller("telegram", user.id, name)
    if requester and requester["role"] == access.SPONSOR \
            and message.chat.type in ("group", "supergroup"):
        import sponsors
        owner = sponsors.canonical_id("telegram", user.id)
        if not sponsors.can_use_community(owner, "telegram", message.chat.id):
            return None
    return requester

async def _deny(message, lang):
    """The answer everyone who may not use these commands gets."""
    await message.answer(localized("not_admin", lang))

def _positive_id(text):
    """Read a task or schedule id that SQLite can represent, or None.

    A Telegram argument is untrusted text. isdigit also accepts superscript
    digits that int rejects, and a very large integer cannot be bound by
    SQLite even when Python can parse it. Reject both as command usage errors
    before any database lookup.
    """
    if not text or len(text) > 19 or not text.isascii() or not text.isdecimal():
        return None
    value = int(text)
    return value if 0 < value <= 9223372036854775807 else None

@router.message(Command("task_list", "task-list", "tasks"))
async def tasks_cmd(message: Message):
    """The catalogue: what the bot can be told to do, numbered.

    A paged HTML message rather than a wall of text: one line per mechanic,
    the name in bold, the code in monospace after it
    (telegram_bot/pages.py)."""
    lang = user_lang(message.from_user)
    requester = _caller(message)
    if requester is None:
        await _deny(message, lang)
        return
    await pages.send(message, "tasks", lang)

@router.message(Command("task_run", "task-run", "run"))
async def run_cmd(message: Message):
    """Build a task, in a dialog. `/task_run 1 4` skips the first question."""
    lang = user_lang(message.from_user)
    if _caller(message) is None:
        await _deny(message, lang)
        return
    tokens = (message.text or "").split()[1:]
    conversation = TelegramConversation(message)
    try:
        await dialog.build(conversation, tokens)
    except Exception as e:
        logger.exception("the /task_run dialog failed")
        await message.answer(localized("dialog_failed", lang, error=e))

@router.message(Command("task_go", "task-go", "go"))
async def go_cmd(message: Message):
    """Confirm a planned task and set it going. `dry` runs it without writing.

    Reject unknown flags before looking up the task. A misspelled preview
    flag must never silently become a live run just because it is not exactly
    the token `dry`.

    Whoever types it is recorded as the task's starter, with this chat: when
    that is not the author, the worker checks them on the wiki too before the
    first page (tasks/access.py: recheck_starter).
    """
    lang = user_lang(message.from_user)
    requester = _caller(message)
    if requester is None:
        await _deny(message, lang)
        return

    parts = (message.text or "").split()[1:]
    task_id = _positive_id(parts[0]) if parts else None
    flags = [part.lower() for part in parts[1:]]
    if task_id is None or flags not in ([], ["dry"]):
        await message.answer(localized("go_usage", lang))
        return
    row = db.get_task(task_id)
    if row is None:
        await message.answer(localized("task_unknown", lang, id=task_id))
        return
    if row["state"] != "confirm":
        await message.answer(localized("task_not_waiting", lang, id=task_id,
                                       state=row["state"]))
        return

    if requester.get("role") == access.SPONSOR and (
            row["requested_by_platform"] != "telegram" or
            str(row["requested_by_id"]) != str(message.from_user.id)):
        await _deny(message, lang)
        return
    if flags == ["dry"]:
        db.set_dry_run(task_id)
    from tasks.notify import chat_key

    here = chat_key("telegram", message.chat.id, message.message_thread_id)
    outcome = await task_queue.start(task_id, starter=dict(requester, chat=here))
    if outcome is True:
        return
    if outcome == "review":
        if here != row["reply_chat"]:
            await message.answer(localized("task_review_elsewhere", lang, id=task_id))
        return
    key = ("sponsor_duration_limit" if outcome == "quota" else
           "sponsor_load_limit" if outcome == "load" else
           "sponsor_wiki_required" if outcome == "forbidden" else "task_not_waiting")
    await message.answer(localized(platform_key(key, "telegram"), lang, id=task_id,
                                   limit=0, wiki=row["wiki"], state=row["state"]))

@router.message(Command("task_queue", "task-queue", "jobs"))
async def jobs_cmd(message: Message):
    """What the bot is doing, what is queued, and how the last runs ended."""
    lang = user_lang(message.from_user)
    requester = _caller(message)
    if requester is None:
        await _deny(message, lang)
        return

    owner = (("telegram", message.from_user.id) if
             requester.get("role") == access.SPONSOR else None)
    await pages.send(message, "jobs", lang, owner=owner)

@router.message(Command("task_stop", "task-stop", "stop"))
async def stop_cmd(message: Message):
    """Stop a task. What it has already written stays written."""
    lang = user_lang(message.from_user)
    requester = _caller(message)
    if requester is None:
        await _deny(message, lang)
        return
    parts = (message.text or "").split()[1:]
    task_id = _positive_id(parts[0]) if parts else None
    if task_id is None:
        await message.answer(localized("stop_usage", lang))
        return
    row = db.get_task(task_id)
    if requester.get("role") == access.SPONSOR and (row is None or
            row["requested_by_platform"] != "telegram" or
            str(row["requested_by_id"]) != str(message.from_user.id)):
        await _deny(message, lang)
        return
    if await task_queue.stop(task_id):
        await message.answer(localized("stop_done", lang, id=task_id))
    else:
        await message.answer(localized("task_unknown", lang, id=task_id))

_SCHEDULE_ACTIONS = {"schedule_on": "on", "schedule_off": "off",
                     "schedule_remove": "remove"}
"""What each `/schedule_…` command does; every other name lists the runs."""

_SCHEDULE_WORDS = {"on": "on", "off": "off", "remove": "remove",
                   "del": "remove", "delete": "remove"}
"""The first word after the earlier `/schedule`, as the same actions."""

def _schedule_request(text):
    """Which action a schedule command asks for, and on which run.
    -> (action or None for the list, id or None).

    `/schedule_on 5` and the earlier `/schedule on 5` mean the same; `del`
    and `delete` are the earlier words for `remove`."""
    words = (text or "").split()
    name = words[0].lstrip("/").split("@")[0].replace("-", "_") if words else ""
    rest = words[1:]
    action = _SCHEDULE_ACTIONS.get(name)
    if name == "schedule" and rest:
        action = _SCHEDULE_WORDS.get(rest[0].lower())
        rest = rest[1:]
    return action, _positive_id(rest[0]) if rest else None

@router.message(Command("schedule_list", "schedule-list", "schedule_on", "schedule-on",
                        "schedule_off", "schedule-off", "schedule_remove",
                        "schedule-remove", "schedule"))
async def schedule_cmd(message: Message):
    """The repeating runs: the list, or one switched on, off or removed."""
    lang = user_lang(message.from_user)
    requester = _caller(message)
    if requester is None:
        await _deny(message, lang)
        return

    action, schedule_id = _schedule_request(message.text)
    if action is not None:
        if schedule_id is None:
            await message.answer(localized("schedule_usage_telegram", lang))
            return
        row = db.get_schedule(schedule_id)
        if requester.get("role") == access.SPONSOR and (row is None or
                row["created_by_platform"] != "telegram" or
                str(row["created_by_id"]) != str(message.from_user.id)):
            await _deny(message, lang)
            return
        if action == "remove":
            ok = db.delete_schedule(schedule_id)
            key = "schedule_deleted" if ok else "schedule_unknown"
        elif row is not None and db.is_pending(row):
            key = "schedule_awaiting"
        else:
            ok = db.set_enabled(schedule_id, action == "on")
            key = ("schedule_on" if action == "on" else "schedule_off") \
                if ok else "schedule_unknown"
        await message.answer(localized(key, lang, id=schedule_id))
        return

    owner = (("telegram", message.from_user.id) if
             requester.get("role") == access.SPONSOR else None)
    from tasks import lists
    if not lists.schedules(lang, pages.MARKUP, owner=owner)[1]:
        await message.answer(localized("schedule_empty", lang))
        return
    await pages.send(message, "sched", lang, owner=owner)
