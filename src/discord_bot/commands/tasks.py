"""The task commands on Discord: the catalogue, the runs and the schedules.

The same commands the Telegram half has, as actions of the `/task` and
`/schedule` groups. Everything
they do lives in tasks/; this module takes the arguments apart and hands them
over, so the two messengers cannot drift apart on what a command means.

| Command | What it does |
|---|---|
| `/task list` | the numbered catalogue of mechanics |
| `/task run [what]` | build a task, in a dialog in this channel |
| `/task go <id> [dry]` | confirm a planned task and set it going |
| `/task queue` | what is running, what is waiting, what has just finished |
| `/task stop <id>` | stop a task where it stands |
| `/schedule list` | the repeating runs |
| `/schedule on`, `off`, `remove <id>` | switch one on or off, or delete it |

A slash command has three seconds to answer, and a dialog takes minutes, so
`/task run` answers the interaction at once and then talks in the channel
(discord_bot/dialogs.py).
"""
import logging

import discord
from discord import app_commands

import db
from discord_bot import pages
from discord_bot.client import slash
from discord_bot.dialogs import DiscordConversation
from discord_bot.groups import schedule_group, task_group
from tasks import access, dialog, lists, queue as task_queue
from utils import lang_of, localized

logger = logging.getLogger("fd.discord.tasks")

MESSAGE_LIMIT = 1900

def _lang(interaction):
    """The language this person chose with /account lang, or English."""
    return lang_of("discord", interaction.user.id)

def _caller(interaction):
    """Who is asking, or None when they may not ask."""
    user = interaction.user
    requester = access.caller("discord", user.id,
                              getattr(user, "name", None) or str(user))
    if requester and requester["role"] == access.SPONSOR and interaction.guild_id:
        import sponsors
        if not sponsors.can_use_community(user.id, "discord", interaction.guild_id):
            return None
    return requester

async def _deny(interaction, lang):
    """The answer everyone who may not use these commands gets."""
    await interaction.response.send_message(localized("not_admin", lang),
                                            ephemeral=True)

async def _reply(interaction, text, ephemeral=False):
    """Answer an interaction with something that may be long."""
    body = str(text)
    await interaction.response.send_message(body[:MESSAGE_LIMIT],
                                            ephemeral=ephemeral)
    body = body[MESSAGE_LIMIT:]
    while body:
        await interaction.followup.send(body[:MESSAGE_LIMIT], ephemeral=ephemeral)
        body = body[MESSAGE_LIMIT:]

@task_group.command(name="list", description=slash("slash_tasks"))
async def tasks_cmd(interaction: discord.Interaction):
    """The catalogue: what the bot can be told to do, numbered.

    A paginated embed rather than a wall of text: one line per mechanic, the
    name in bold, the code in monospace after it (discord_bot/pages.py)."""
    lang = _lang(interaction)
    if _caller(interaction) is None:
        await _deny(interaction, lang)
        return
    title, lines = lists.catalogue(lang, pages.MARKUP)
    await pages.send(interaction, title, lines, lang)

@task_group.command(name="run", description=slash("slash_run"))
@app_commands.describe(what=slash("slash_run_what"))
async def run_cmd(interaction: discord.Interaction, what: str = ""):
    """Build a task, in a dialog. `/task run 1 4` skips the first question."""
    lang = _lang(interaction)
    if _caller(interaction) is None:
        await _deny(interaction, lang)
        return
    await interaction.response.send_message(localized("dialog_opened", lang))
    conversation = DiscordConversation(interaction, lang)
    try:
        await dialog.build(conversation, (what or "").replace(",", " ").split())
    except Exception as e:
        logger.exception("the /task run dialog failed")
        await conversation.say(localized("dialog_failed", lang, error=e))

@task_group.command(name="go", description=slash("slash_go"))
@app_commands.describe(task_id=slash("slash_task_id"), dry=slash("slash_go_dry"))
async def go_cmd(interaction: discord.Interaction, task_id: int, dry: bool = False):
    """Confirm a planned task and set it going.

    Whoever types it is recorded as the task's starter, with this channel:
    when that is not the author, the worker checks them on the wiki too
    before the first page (tasks/access.py: recheck_starter)."""
    lang = _lang(interaction)
    requester = _caller(interaction)
    if requester is None:
        await _deny(interaction, lang)
        return

    row = db.get_task(task_id)
    if row is None:
        await _reply(interaction, localized("task_unknown", lang, id=task_id))
        return
    if row["state"] != "confirm":
        await _reply(interaction, localized("task_not_waiting", lang, id=task_id,
                                            state=row["state"]))
        return
    if requester.get("role") == access.SPONSOR and (row["requested_by_platform"] != "discord"
            or str(row["requested_by_id"]) != str(interaction.user.id)):
        await _deny(interaction, lang)
        return
    await interaction.response.defer(ephemeral=True)
    if dry:
        db.set_dry_run(task_id)
    from tasks.notify import chat_key

    starter = dict(requester, chat=chat_key("discord", interaction.channel_id))
    outcome = await task_queue.start(task_id, starter=starter)
    key = ("task_confirmed" if outcome is True else
           "task_review_elsewhere" if outcome == "review" else
           "sponsor_duration_limit" if outcome == "quota" else
           "sponsor_load_limit" if outcome == "load" else
           "sponsor_wiki_required" if outcome == "forbidden" else "task_not_waiting")
    await interaction.followup.send(localized(
        key, lang, id=task_id, limit=0, wiki=row["wiki"], state=row["state"]), ephemeral=True)

@task_group.command(name="queue", description=slash("slash_jobs"))
async def jobs_cmd(interaction: discord.Interaction):
    """What the bot is doing, what is queued, and how the last runs ended."""
    lang = _lang(interaction)
    requester = _caller(interaction)
    if requester is None:
        await _deny(interaction, lang)
        return

    title, lines = lists.jobs(lang, pages.MARKUP,
                              owner=interaction.user.id if requester.get("role") == access.SPONSOR else None)
    await pages.send(interaction, title, lines, lang)

@task_group.command(name="stop", description=slash("slash_stop"))
@app_commands.describe(task_id=slash("slash_task_id"))
async def stop_cmd(interaction: discord.Interaction, task_id: int):
    """Stop a task. What it has already written stays written."""
    lang = _lang(interaction)
    requester = _caller(interaction)
    if requester is None:
        await _deny(interaction, lang)
        return
    row = db.get_task(task_id)
    if requester.get("role") == access.SPONSOR and (row is None or
            row["requested_by_platform"] != "discord" or
            str(row["requested_by_id"]) != str(interaction.user.id)):
        await _deny(interaction, lang)
        return
    if await task_queue.stop(task_id):
        await _reply(interaction, localized("stop_done", lang, id=task_id))
    else:
        await _reply(interaction, localized("task_unknown", lang, id=task_id))

@schedule_group.command(name="list", description=slash("slash_schedule"))
async def schedule_list_cmd(interaction: discord.Interaction):
    """The repeating runs, the ones waiting for approval included."""
    lang = _lang(interaction)
    requester = _caller(interaction)
    if requester is None:
        await _deny(interaction, lang)
        return

    title, lines = lists.schedules(lang, pages.MARKUP,
                                   owner=interaction.user.id if requester.get("role") == access.SPONSOR else None)
    if not lines:
        await _reply(interaction, localized("schedule_empty", lang))
        return
    await pages.send(interaction, title, lines, lang)

async def _change_schedule(interaction, action, schedule_id):
    """Switch one repeating run "on" or "off", or "remove" it.

    A sponsor may change only the runs they made from Discord. A run that
    still waits for a bot administrator's approval can be removed but not
    switched on or off (discord_bot/approvals.py)."""
    lang = _lang(interaction)
    requester = _caller(interaction)
    if requester is None:
        await _deny(interaction, lang)
        return
    if schedule_id < 1:
        await _reply(interaction, localized("schedule_usage_discord", lang))
        return
    row = db.get_schedule(schedule_id)
    if requester.get("role") == access.SPONSOR and (row is None or
            row["created_by_platform"] != "discord" or
            str(row["created_by_id"]) != str(interaction.user.id)):
        await _deny(interaction, lang)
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
    await _reply(interaction, localized(key, lang, id=schedule_id))

@schedule_group.command(name="on", description=slash("slash_schedule_on"))
@app_commands.describe(schedule_id=slash("slash_schedule_id"))
async def schedule_on_cmd(interaction: discord.Interaction, schedule_id: int):
    """Switch a repeating run on."""
    await _change_schedule(interaction, "on", schedule_id)

@schedule_group.command(name="off", description=slash("slash_schedule_off"))
@app_commands.describe(schedule_id=slash("slash_schedule_id"))
async def schedule_off_cmd(interaction: discord.Interaction, schedule_id: int):
    """Switch a repeating run off; it stays in the list."""
    await _change_schedule(interaction, "off", schedule_id)

@schedule_group.command(name="remove", description=slash("slash_schedule_remove"))
@app_commands.describe(schedule_id=slash("slash_schedule_id"))
async def schedule_remove_cmd(interaction: discord.Interaction, schedule_id: int):
    """Delete a repeating run."""
    await _change_schedule(interaction, "remove", schedule_id)
