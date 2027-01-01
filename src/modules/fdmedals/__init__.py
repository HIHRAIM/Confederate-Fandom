"""The beans module: a Medals page kept in step with dem_bot's bank of beans.

Among Us Вики keeps its awards in one dev:Medals page; one medal, «Бобы
фасоли», is a count of beans, and cosmetics are bought with them. dem_bot
holds the beans of everybody whose Fandom account is linked to a Discord or
Telegram account as a currency of its own; this module is the wiki half: at
the top of every hour it reads the page, writes the beans and cosmetics
dem_bot keeps, and hands back what it found.

| Module | Responsibility |
|---|---|
| `exchange.py` | the file shared with dem_bot (the same schema as dem_bot's) |
| `page.py` | the page's JSON: reading an entry, changing one in place |
| `sync.py` | one pass: read, plan, save with conflict retries, record |

**The two bots meet in a file, never in a call.** dem_bot keeps it in its own
module folder (dem_bot/src/economy/modules/fdmedals/exchange.db), and this
module finds it there on its own: the two repositories sit side by side in
one folder, on the operator's machine and on the server alike
(`DEFAULT_EXCHANGE`, built from this file's path). config.FDMEDALS["exchange"]
names another file, for a deployment laid out differently. A
deployment without the setting has no beans module: `jobs()` returns
nothing.

**Nobody's edit is undone.** The page is read again at the start of every
attempt and saved with that revision as its base, so an edit made in between
makes the save fail and the pass start over (sync.py). An entry somebody
changed by hand since the bot last wrote it keeps the change, and dem_bot is
told of it. Only the medal's count and the configured cosmetics of the
entries dem_bot keeps change; the rest of the page stays byte for byte, and
a page the bot could not write back that way is not written at all.

**The edits are the bot's.** The summary is config.FDMEDALS["summary"]
("Synchronization" by default) and every save asks for the bot flag; the
page is protected, so the account needs the right to edit protected pages
there.
"""
import asyncio
import logging
import os

logger = logging.getLogger("fd.modules.fdmedals")

CODE = "fdmedals"

JOB = "medals"

DEFAULT_SUMMARY = "Synchronization"

DEFAULT_EXCHANGE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, os.pardir,
    "dem_bot", "src", "economy", "modules", "fdmedals", "exchange.db")

def settings():
    """config.FDMEDALS as a dict, {} when it is missing. Never raises."""
    import config

    cfg = getattr(config, "FDMEDALS", None)
    return cfg if isinstance(cfg, dict) else {}

def exchange_path():
    """The file shared with dem_bot: config's, or dem_bot's module folder
    beside this repository."""
    return settings().get("exchange") or os.path.normpath(DEFAULT_EXCHANGE)

def enabled():
    """Whether this deployment keeps a Medals page: a wiki, a page, the
    medal and the cosmetics."""
    cfg = settings()
    return bool(cfg.get("wiki") and cfg.get("page") and cfg.get("medal")
                and isinstance(cfg.get("cosmetics"), (list, tuple)))

async def job():
    """One pass in the worker thread, silent unless it fails: an hourly job
    that reports every hour is a job nobody reads."""
    import wiki
    from modules.fdmedals import sync
    from utils import send_service_event

    cfg = settings()
    try:
        family, lang = await asyncio.to_thread(wiki.ensure_family, cfg["wiki"])
        site = await asyncio.to_thread(wiki.get_site, family, lang)
        result = await asyncio.to_thread(sync.run_pass, site, cfg, exchange_path())
        if result.get("saved") or result.get("edits"):
            logger.info("fdmedals: %s", result)
    except Exception as e:
        logger.exception("the medals pass failed")
        try:
            await send_service_event("service_medals_failed", page=cfg.get("page"), error=e)
        except Exception:
            pass

def jobs():
    """The jobs of this module, for main.py to register. -> a list of dicts.
    One, at minute 0 of every hour."""
    if not enabled():
        return []
    return [{"name": JOB, "run": job, "minutes": [0], "at_start": False}]
