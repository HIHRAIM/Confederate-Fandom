"""The command groups of the Discord half: `/task go`, `/schedule list`,
`/account lang`.

A group is one top-level command however many actions it holds (Discord
allows an application 100), and it is what makes Discord's picker useful:
typing `/task` lists every action on tasks with its description. Only `/help`
stays on its own.

Each command module decorates its callbacks with `@<group>_group.command(...)`,
so this module is imported right after the client and before anything that
registers a command; `register()` puts the groups on the tree once, as the
last line of discord_bot/__init__.py. A group's description is the i18n key
`slash_group_<name>`, handed over through `slash` like every other
description, so it follows the language of the person's Discord.

Where a command may run is a property of the whole group in Discord, never of
one subcommand. `account` and `bot` work in private chats and under a user
install because `/account lang` and `/bot backup` need that; `/account link`,
`/account unlink` and `/bot status` therefore show there too. None of them
needs a server, and each checks the caller itself.

On Telegram the same action is `/task_go`: the names are written out in each
`Command(...)` filter, beside the earlier ones, which keep working. How a
text spells a command for its reader is `utils.platform_key`, not this
module.

Not this module's zone: the commands themselves (discord_bot/commands/).
"""
from discord import app_commands
from discord.app_commands import AppCommandContext, AppInstallationType

from discord_bot.client import slash, tree

_ANYWHERE = {"allowed_contexts": AppCommandContext(guild=True, dm_channel=True,
                                                   private_channel=True),
             "allowed_installs": AppInstallationType(guild=True, user=True)}

def _group(name, **extra):
    """A top-level command group named `name`, described by
    `slash_group_<name>`."""
    return app_commands.Group(name=name, description=slash("slash_group_" + name),
                              **extra)

account_group = _group("account", **_ANYWHERE)
bot_group = _group("bot", **_ANYWHERE)
schedule_group = _group("schedule")
sponsor_group = _group("sponsor")
task_group = _group("task")
wikiadmin_group = _group("wikiadmin")

GROUPS = (account_group, bot_group, schedule_group, sponsor_group, task_group,
          wikiadmin_group)

def register():
    """Put every group on the command tree. Called once, from
    discord_bot/__init__.py, after every command module has added its
    subcommands."""
    for group in GROUPS:
        tree.add_command(group, override=True)
