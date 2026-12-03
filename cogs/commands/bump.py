import time
from typing import Optional

import aiosqlite
import discord
from discord.ext import commands, tasks

from utils.emoji import ZROCKET, TICK, CROSS

DISBOARD_ID = 302050872383242240
BUMP_COOLDOWN = 2 * 60 * 60  # Disboard allows a bump every 2 hours


class BumpReminder(commands.Cog):
    """Reminds the server to /bump on Disboard every 2 hours."""

    def __init__(self, bot):
        self.bot = bot
        self.db_path = "db/bump.db"

    def help_custom(self):
        return ZROCKET, "Bump", "Show you Commands of Bump Reminder"

    # ------------------------------------------------------------------ DB
    async def cog_load(self):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS bump_settings (
                    guild_id INTEGER PRIMARY KEY,
                    enabled INTEGER DEFAULT 1,
                    channel_id INTEGER,
                    role_id INTEGER,
                    next_bump INTEGER DEFAULT 0,
                    reminded INTEGER DEFAULT 1,
                    last_bumper INTEGER
                )
            """)
            await db.commit()
        self.check_reminders.start()

    async def cog_unload(self):
        self.check_reminders.cancel()

    async def _get(self, guild_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT enabled, channel_id, role_id, next_bump, reminded, last_bumper "
                "FROM bump_settings WHERE guild_id = ?", (guild_id,)
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return None
        return dict(zip(
            ("enabled", "channel_id", "role_id", "next_bump", "reminded", "last_bumper"), row
        ))

    async def _set(self, guild_id: int, **fields):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("INSERT OR IGNORE INTO bump_settings (guild_id) VALUES (?)", (guild_id,))
            for key, value in fields.items():
                # keys come from this file only, never from user input
                await db.execute(f"UPDATE bump_settings SET {key} = ? WHERE guild_id = ?", (value, guild_id))
            await db.commit()

    # ------------------------------------------------------- bump detection
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.id != DISBOARD_ID:
            return

        text = (message.content or "").lower()
        for embed in message.embeds:
            text += " " + (embed.description or "").lower()
        if "bump done" not in text:
            return

        settings = await self._get(message.guild.id)
        if settings is not None and not settings["enabled"]:
            return

        # who ran /bump (discord.py 2.4+ uses interaction_metadata)
        bumper_id = None
        meta = getattr(message, "interaction_metadata", None)
        if meta is not None and getattr(meta, "user", None):
            bumper_id = meta.user.id
        elif getattr(message, "interaction", None) is not None:
            bumper_id = message.interaction.user.id

        next_bump = int(time.time()) + BUMP_COOLDOWN
        await self._set(message.guild.id, next_bump=next_bump, reminded=0, last_bumper=bumper_id)

        who = f"<@{bumper_id}>" if bumper_id else "everyone"
        try:
            await message.channel.send(
                f"{TICK} Thanks for bumping, {who}! I'll remind you <t:{next_bump}:R> to bump again.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            pass

    # --------------------------------------------------------- reminder loop
    @tasks.loop(seconds=30)
    async def check_reminders(self):
        now = int(time.time())
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT guild_id, channel_id, role_id FROM bump_settings "
                "WHERE enabled = 1 AND reminded = 0 AND next_bump > 0 AND next_bump <= ?", (now,)
            ) as cur:
                due = await cur.fetchall()

        for guild_id, channel_id, role_id in due:
            # mark first so a failed send can never spam repeats
            await self._set(guild_id, reminded=1)
            guild = self.bot.get_guild(guild_id)
            if not guild:
                continue
            channel = guild.get_channel(channel_id) if channel_id else None
            if channel is None:
                continue
            role = guild.get_role(role_id) if role_id else None
            ping = role.mention if role else ""
            try:
                await channel.send(
                    f"{ping} ⏰ **Time to bump!** Use `/bump` to bump the server on Disboard.".strip(),
                    allowed_mentions=discord.AllowedMentions(roles=True, users=False, everyone=False),
                )
            except discord.HTTPException:
                pass

    @check_reminders.before_loop
    async def before_check(self):
        await self.bot.wait_until_ready()

    # -------------------------------------------------------------- commands
    @commands.group(name="bump", invoke_without_command=True)
    @commands.guild_only()
    async def bump(self, ctx):
        """Show the bump reminder commands."""
        await ctx.send(
            "**Bump Reminder Commands**\n"
            "`bump channel #channel` — channel where reminders are sent\n"
            "`bump role @role` — role to ping (use `bump role none` to remove)\n"
            "`bump enable` / `bump disable` — turn reminders on or off\n"
            "`bump status` — view settings and time until next bump"
        )

    @bump.command(name="channel")
    @commands.has_permissions(manage_guild=True)
    async def bump_channel(self, ctx, channel: discord.TextChannel):
        """Set the channel where bump reminders are sent."""
        await self._set(ctx.guild.id, channel_id=channel.id, enabled=1)
        await ctx.send(f"{TICK} Bump reminders will be sent in {channel.mention}.")

    @bump.command(name="role")
    @commands.has_permissions(manage_guild=True)
    async def bump_role(self, ctx, role: Optional[discord.Role] = None):
        """Set a role to ping on reminders (leave empty to remove)."""
        if role is None:
            await self._set(ctx.guild.id, role_id=None)
            await ctx.send(f"{TICK} Bump reminder role removed.")
            return
        await self._set(ctx.guild.id, role_id=role.id)
        await ctx.send(f"{TICK} I'll ping **{role.name}** when it's time to bump.",
                       allowed_mentions=discord.AllowedMentions.none())

    @bump.command(name="enable")
    @commands.has_permissions(manage_guild=True)
    async def bump_enable(self, ctx):
        """Enable Disboard bump reminders."""
        await self._set(ctx.guild.id, enabled=1)
        await ctx.send(f"{TICK} Bump reminders enabled. Set a channel with `bump channel #channel` if you haven't.")

    @bump.command(name="disable")
    @commands.has_permissions(manage_guild=True)
    async def bump_disable(self, ctx):
        """Disable Disboard bump reminders."""
        await self._set(ctx.guild.id, enabled=0)
        await ctx.send(f"{CROSS} Bump reminders disabled.")

    @bump.command(name="status")
    async def bump_status(self, ctx):
        """View bump reminder settings and time until next bump."""
        s = await self._get(ctx.guild.id)
        if not s:
            await ctx.send(f"{CROSS} Not set up yet. Use `bump channel #channel`.")
            return
        channel = ctx.guild.get_channel(s["channel_id"]) if s["channel_id"] else None
        role = ctx.guild.get_role(s["role_id"]) if s["role_id"] else None
        if s["next_bump"] and not s["reminded"]:
            nxt = f"<t:{s['next_bump']}:R>"
        elif s["next_bump"]:
            nxt = "Ready to bump now!"
        else:
            nxt = "No bump recorded yet"
        await ctx.send(
            f"**Bump Reminder**\n"
            f"**Status:** {'Enabled' if s['enabled'] else 'Disabled'}\n"
            f"**Channel:** {channel.mention if channel else 'Not set'}\n"
            f"**Ping role:** {role.name if role else 'None'}\n"
            f"**Next bump:** {nxt}",
            allowed_mentions=discord.AllowedMentions.none(),
        )