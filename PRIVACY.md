# Confederate Fandom Privacy Policy

_Last updated: 2026-12-25_

Confederate Fandom is a self-hosted, open-source bot for automating work on the wikis of the Fandom farm from Discord and Telegram. It runs maintenance work on any Fandom wiki when an administrator asks it to, and up to four standing modules beside that, each only where the operator set it up: it copies the three latest posts of one Telegram channel onto the main pages of one or several wikis, standardises the names of Pokémon species on another wiki once a night, commits chosen wiki pages to a GitHub repository every midnight, and every hour writes the beans and cosmetics kept by the operator's dem_bot to a wiki's Medals page. Commands are named the way Discord takes them, `/wikiadmin remove`; on Telegram the space is an underscore, `/wikiadmin_remove`. This document describes what data the software processes, why, for how long, and what choices people have.

> **Who is responsible for your data.** Confederate Fandom is software, not a service: anyone can run their own instance. The person or team operating a given instance (the **operator**) controls that instance's database, configuration and wiki account, and is the data controller for it. This document describes what the software itself does; a specific operator may add their own infrastructure (hosting, logging, backups) around it.

## What the bot processes

With the news module on, the bot administrates one Telegram channel and receives its posts. The text and the picture of a post in that channel are copied onto a wiki page that anyone can read, together with a link back to the post. A channel post carries no author — it is published under the channel's name — so what the bot copies is the channel's own output, not any individual's messages.

The bot also receives the commands that administrators and sponsors type, and their answers to its questions — the dialog that sets up a run is ordinary messages in whatever chat or channel it was started in. Those answers are what the run is made of (which wiki, which pages, what to replace with what) and they are stored with the task. A task command from anyone else is answered that it is not for them, and nothing about it is kept.

For each **wiki administrator** the operator appoints, the bot stores their numeric id on Discord or Telegram, the name they are shown under there, and their account name on Fandom. All three are needed to find out whether this person holds rights on the wiki they are asking it to work on. `/wikiadmin remove` deletes the row.

On Telegram an administrator names the person by their `@name`, and Telegram does not tell a bot whose an `@name` is. So an appointment made by `@name` is kept as an **invitation** — the `@name`, the Fandom account, who made it and when — until the account holding that `@name` first writes to the bot, when it becomes the ordinary appointment keyed by the numeric id. To find that moment the bot compares the `@name` of each message it receives with the waiting invitations; a message that matches none leaves nothing behind.

Anybody who uses `/account lang` chooses the language the bot answers them in, and that choice is kept: their messenger, their numeric id there and the language. Nothing else about them — and nothing at all when the language is English, which is the default and deletes an earlier choice.

## What the bot stores

All data lives in a local SQLite database (`src/fd.db`) on the operator's machine.

| Data | Contents | Retention |
|---|---|---|
| Channel posts | The text or caption of the post and its formatting (which words are bold, italic or a link), its Telegram timestamp, its message id, its album id, the two identifiers of its largest photo size, the channel or person it was reposted from where it is a repost, and whether the row came from Telegram or from the channel's public web preview | The newest **60** posts of the channel; older rows are deleted as new posts arrive |
| Slot state | For each wiki and each of the three news slots: the message it was built from and the identifier of the picture uploaded into it | Overwritten at each pass; three rows per wiki |
| Bookkeeping | The numeric id and `@name` the followed channel resolved to, the time of the last pass, the error text of the last failed pass | Overwritten; kept until the file is deleted |
| Wiki administrators | For each person the operator appoints: the messenger, their numeric id there, their display name, their account name on Fandom, and who appointed them and when | Until `/wikiadmin remove`, or until the file is deleted |
| Language choices | For each person who chose a language other than English with `/account lang`: the messenger, their numeric id there, the language, and when it was chosen | Until the person chooses English, or until the file is deleted |
| Telegram invitations | For an appointment made by `@name` that no account has claimed yet: the `@name`, the Fandom account, and who made it and when | Until claimed or withdrawn with `/wikiadmin_remove`, and never longer than **7 days** |
| Tasks and schedules | What was asked for, on which wiki, with which parameters, by whom and who confirmed it with `/task go`, and in which chat (messenger, id, display name, Fandom account), when it ran and what it changed, its estimated worker duration and measured page time | The page list of a finished run is deleted after **30 days**; the row is kept as the record of who asked for what |
| Sponsorship | Discord ID, last known Patreon role tier and check time, working grace timestamps, timestamp of the most recent released slot, claimed wiki, claimed Discord server or Telegram group, Fandom account, UTC-day nested estimated-duration counters, and per admitted task the counters and day it reserved and whether they were returned | Unsupported claims and their scoped tasks are erased **30 days after working grace ends**; the bot then leaves unsupported communities. A released slot's timestamp enforces a 30-day pause before replacement; usage is retained as quota bookkeeping |
| Recent task activity | Canonical linked account identity, most recent task-dialog/start timestamp and last admitted start; no dialog answers | Pruned to 15 minutes when new dialog activity arrives; used for admission cooldown; open-dialog load markers live only in memory |
| Sponsor account link | Paired Discord and Telegram IDs; one-use pairing code and its expiry | Link until either account unlinks; code expires after **10 minutes** |

Beside the database, a finished run leaves up to three files in `src/reports/`: the diffs it made, whatever a reading mechanic collected, and the pages it could not write. They hold **wiki content and nothing else** — no traceback, no path on the host machine, no configuration — because they are sent to whoever asked for the run. A failure is written as its type and its message with anything path-shaped removed; the full traceback stays in the operator's own log. The files are a copy of what was already delivered and are deleted after **14 days**.

The Telegram token and the wiki password are read from `src/.env`, which is never committed. The bot writes one copy of the wiki password into `src/botconfig/user-password.cfg`, because Pywikibot reads its credentials from a file of its own and must be able to log in again unattended; that file is kept out of git and is readable only by the account running the bot where the platform supports it. Pywikibot's login cookies sit beside it, one file per wiki in `src/botconfig/cookies/`.

**Not stored:** no readers of the channel, no editors of the wikis, no members of any chat, no message other than the channel's posts and the answers that set up a task, no analytics, no IP addresses. The public Fandom Discord handle is read to verify a sponsor's wiki claim but is not stored.

## Where data goes

- **To every wiki in `config.WIKIS`**: the shortened text of a post, its date, its picture and a link to the post are written to the three templates and the three files named there, under the bot's wiki account. Those pages are as public as each wiki is, and a wiki keeps their history — an edit that is later replaced remains visible in that history.
- **To the wiki of `config.SPECIES_WIKI`**, where the species module corrects the names of Pokémon species in the articles. It reads and writes article text only and collects nothing about anybody.
- **To any Fandom wiki an administrator names in a task**, and only what that task was asked to do there. The bot refuses to work on a wiki where its account holds no status (bot, content moderator or administrator), and refuses a request from a wiki administrator who holds no rights on that particular wiki — both checks are made against the wiki itself, before anything is written.
- **For a file-import task**, to the public HTTPS MediaWiki source chosen by the requester to read file names, page image lists, category members, current binary files and optional file-page text, then to the chosen Fandom destination to upload them. A pasted list or `.txt` attachment is read into memory; only its decoded text, the source address and the overwrite choice are retained with the task parameters. The attachment bytes are not saved. Current file versions are copied; source revision histories are not.
- **For the table mode of the interwiki mechanic**, to the wiki it runs on: the table, written to pages under the bot's own user page (`User:<bot>/Interwiki/<n>`) — the titles of articles in the language versions compared, and the bot's questions about them. Those pages are public like any user page and stay there until somebody deletes them. The bot reads the declared language versions of that wiki anonymously, and when the table is checked at `/task go` it tells the person who asked which accounts edited the table after the bot, as the page history already shows. The bot also reads its dictionary pages (`User:<bot>/Dictionary`) on those wikis, and creates an empty one where there is none.
- **To every wiki a task edits, in the public log** (`User:<bot>/Archive <n>`, when `PUBLIC_LOG` is set): the time the task started, its mechanics, and the Fandom account of whoever started it — never their messenger name or id. A preview and a task that only reads leave no line. The log is public like any user page, and a wiki keeps its history.
- **To the person who asked for a run**, in the chat they asked from: the counters, and the files described above.
- **To the service chats and channels**, if the operator configured any — in Telegram and in Discord alike: what a news pass changed and what it could not do, when the bot started and stopped, and a line per task saying that it started, how far it has got and how it ended, naming who asked for it by their username and numeric id in brackets. Never as a mention, and no post text.
- **To the Discord log channels, when a repeating run waits for approval**: the wiki, the mechanics, when it would run, the edit summary, and who asked for it — name, numeric id and Fandom account — with a ping of the first bot administrator. The person who asked is told the decision in a private message.
- **To a GitHub repository, if the operator set up the archive module** (`config.MYARCHIVE`): the current text of the wiki pages listed there, and in each commit message the Fandom account names of the people who edited the page since it was last archived, with the GitHub accounts the operator linked to some of them added as co-authors. All of it is already public on the wiki; the repository is where the operator keeps a copy.
- **To the Medals page of Among Us Вики, if the operator set up the beans module** (`config.FDMEDALS`): for each Fandom account linked to a Discord or Telegram account in the operator's dem_bot, the number of beans and the cosmetics of that person's wallet, written into their entry every hour. The bot learns them from dem_bot through a file on the same machine, which also holds the Fandom user ids and names of those accounts, the values last written, the hand edits found in their entries (kept 30 days after dem_bot applied them) and a copy of the public page as last read; nothing in it names a messenger account.
- **Nowhere else.** The software talks to Telegram's Bot API, to Discord's API, to the wikis it is configured for or told to work on and the language versions those wikis declare, and — with the archive module — to GitHub's API.

## What other people can see

Everything published on the wikis: the text, the picture and the date of the three latest posts of the channel, the link back to each of them, and — where a post is a repost — the name of the channel or person it was taken from, which the channel itself displays above that post. Anyone reading a wiki sees them, and so does anyone reading the page history afterwards.

## Choices

- **The channel's operators** decide what the bot publishes by deciding what the channel posts. A post edited in the channel is corrected on every wiki at the next pass — while the bot is running it hears the edit from Telegram, and afterwards it notices it by re-reading the channel's public preview.
- **A deleted post is a special case.** Telegram does not tell bots when a channel post is deleted, so the bot keeps publishing its copy until three newer posts have pushed it out. To take a published post off the main page at once, publish new posts, or have an administrator edit the post's text and run `/news_update`.
- **A wiki administrator** can ask the operator to remove their appointment; `/wikiadmin remove` deletes the row that names them, and withdraws an invitation that has not been claimed yet. The tasks they ran keep their name and id, as the record of who asked for the edits.
- **Anyone whose page a run would change** sees it in that wiki's history and its recent changes like any other edit, made under the bot's account with a summary saying what was done. Every mechanic's edits can be undone on the wiki in the ordinary way; a deletion or a move cannot, which is why those need a confirmation and are marked as such in the bot's own catalogue.
- **The operator** can stop the bot, delete `src/fd.db` — which erases every stored post, appointment and task — delete `src/reports/`, and revoke the BotPassword on the wikis and the token with @BotFather.

## Security

Secrets live in `src/.env` and, for Pywikibot's own use, in `src/botconfig/user-password.cfg`; both are excluded from git and neither is ever written to a log, a reply, a report file or a wiki page. The account should be a dedicated bot account whose BotPassword carries only the grants the bot needs. One account and one BotPassword serve every wiki.

Two rules keep the machine out of what leaves it. Errors that reach a person or a file are written as the exception's type and message with anything path-shaped removed (`tasks/report.py: safe_error`), and the full traceback stays in the operator's own log. And the bot's own administrators are named in `config.py` rather than stored, so no corruption or edit of the database can hand out control of the bot; a wiki administrator's appointment, which *is* stored, grants nothing on a wiki where that person has no rights of their own.

## Age requirements

The bot is used by administrators and sponsors and is not directed at children. From members of the public it keeps only what they set themselves: a language, or a link between their Discord and Telegram accounts.

## Changes

This document changes with the software. The date at the top is the last change.
