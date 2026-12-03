# Help panel redesign
- Round 3: help panel is now a classic embed (banner embed on top, bot avatar as footer icon) so the home page can show Main Features (left) | divider line | Extra Features (right) as real inline columns. Buttons + dropdowns unchanged.
- Round 2: Raid Protection / J2C / Leveling / Bump pages now use the Birthday chip style (underlined heading + `chip` list, no descriptions). Home page shows Main Features and Extra Features side by side (one row = one Main item + one Extra item).
- `utils/help.py` rewritten: banner image on top, underlined group headings, `➜ \`>command\`` + description
  entries for real cogs (J2C, Raid Protection, Leveling, Bump...), chip lists kept for the Security-style pages,
  nav buttons + dropdowns under the panel, bot avatar in the footer.
- "No description available" is gone: descriptions now fall back to the command's `description=` / docstring.
- Pages auto-split so they never exceed Discord's 4000-character / 40-component limit; subcommands are sorted.
- `utils/paginators.py`: footer icon was a hard-coded foreign server icon -> now the bot's own avatar
  (used by `>help <group>` / `>help <cog>`), and the footer shows on single-page results too.
- Set `HELP_BANNER_URL` in `.env` to choose the banner image; if empty the bot's own profile banner is used.

# Changes in this version

## Speed
- **Help panel is instant**: removed the "Loading help Menu..." message, the 2 s sleep, and a
  `filter_commands()` call over every command (it ran each command's database-backed checks
  and its result was never used). The 3 lookups that remain run in parallel.
- **utils/fastdb.py (new)** - SQLite connection pooling. Every cog opened a new connection +
  OS thread for every query (prefix, blacklist, ignore, automod listeners...). Now connections
  are reused. No cog code changed; enabled in `CodeX.py`. Switch off with `SQLITE_POOL=false`.
  Also sets `busy_timeout`, `synchronous=NORMAL` and WAL (`SQLITE_WAL=false` to disable).
- Prefix lookups are cached in memory (60 s TTL, refreshed instantly when the prefix changes).
- `cogs/commands/messages.py`: used blocking `sqlite3` on EVERY message (froze the whole bot
  while it ran). Counts are now batched in memory and saved every 10 s with the async driver.
- `cogs/commands/fastgreet.py`: blocking `sqlite3` -> async; greets channels in parallel.
- `core/notu.py`: message-edit handler does cheap checks before the database lookup.
- `CodeX.py`: `on_ready` startup work (emoji sync, slash sync, stats loop) runs once instead of
  on every gateway reconnect; command-log webhook reuses one HTTP session.
- `steal` emoji/sticker download no longer blocks the event loop.

## Bug fixes
- `>forcepurgebots` / `>forcepurgeuser` crashed (`do_removal` / `aiohttp` not defined).
- `>nitro` crashed (`serverLink` not defined).
- `>github` used a broken URL (`https://api./...`) and blocked the loop.
- `>delete_hook` crashed (`await` on a non-awaitable).
- Broken URLs with the domain missing: Cloudflare tunnel download, discord-ext-menus fallback
  install, and the Website button in `events/auto.py`.
- Removed dead antinuke code referencing undefined names and a non-existent table.
- Removed `cogs/commands/leveling_original.py` (corrupted file full of NUL bytes, never imported).
