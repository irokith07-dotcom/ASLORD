# ╔══════════════════════════════════════════════════════════════════╗
# ║  Owner Permission Bypass                                          ║
# ║                                                                    ║
# ║  Patches discord.py's user-facing permission checks so that any   ║
# ║  ID listed in utils.config.OWNER_IDS automatically passes them —  ║
# ║  giving the owner(s) access to every command regardless of the    ║
# ║  guild permissions/roles normally required.                       ║
# ║                                                                    ║
# ║  This must be imported and applied BEFORE `import cogs`, since    ║
# ║  the checks are built at decoration time when each cog module     ║
# ║  is first imported.                                                ║
# ║                                                                    ║
# ║  NOTE: This intentionally does NOT touch commands.bot_has_*        ║
# ║  checks — those verify the bot's own Discord permissions, not     ║
# ║  the invoking user's, and bypassing them would just cause the     ║
# ║  command to fail with a Discord API error instead of a clean      ║
# ║  "missing permissions" message.                                   ║
# ╚══════════════════════════════════════════════════════════════════╝

import discord
from discord.ext import commands
from discord import app_commands

from utils.config import OWNER_IDS


def _is_owner(ctx_or_interaction) -> bool:
    author = getattr(ctx_or_interaction, "author", None) or getattr(ctx_or_interaction, "user", None)
    return bool(author) and author.id in OWNER_IDS


def _wrap_prefix_check(original_factory):
    """Wrap a discord.ext.commands permission-check factory (has_permissions,
    has_any_role, has_role, has_guild_permissions, ...) so owners bypass it."""

    def factory(*args, **kwargs):
        decorator = original_factory(*args, **kwargs)
        original_predicate = decorator.predicate

        async def predicate(ctx):
            if _is_owner(ctx):
                return True
            # original_predicate may be sync or async depending on the
            # specific check (has_permissions vs. has_guild_permissions,
            # etc.) — maybe_coroutine is the same helper discord.py itself
            # uses internally to invoke checks, so it handles both safely.
            return await discord.utils.maybe_coroutine(original_predicate, ctx)

        return commands.check(predicate)

    return factory


def apply():
    """Call once, early in the entrypoint, before `import cogs`."""
    commands.has_permissions = _wrap_prefix_check(commands.has_permissions)
    commands.has_any_role = _wrap_prefix_check(commands.has_any_role)
    commands.has_role = _wrap_prefix_check(commands.has_role)
    commands.has_guild_permissions = _wrap_prefix_check(commands.has_guild_permissions)

    # Slash-command (app_commands) permission checks, e.g.
    # @app_commands.checks.has_permissions(manage_guild=True)
    _original_app_has_permissions = app_commands.checks.has_permissions

    def app_has_permissions(*args, **kwargs):
        original_decorator = _original_app_has_permissions(*args, **kwargs)

        def decorator(func):
            decorated = original_decorator(func)
            original_check = None
            checks_list = getattr(decorated, "__discord_app_commands_checks__", None)
            if checks_list:
                original_check = checks_list[-1]

                async def owner_aware_check(interaction):
                    if _is_owner(interaction):
                        return True
                    result = original_check(interaction)
                    if hasattr(result, "__await__"):
                        result = await result
                    return result

                checks_list[-1] = owner_aware_check
            return decorated

        return decorator

    app_commands.checks.has_permissions = app_has_permissions
