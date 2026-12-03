
from __future__ import annotations
from discord.ext import commands, tasks
import os
import discord
import aiohttp
import json
import jishaku
import asyncio
import typing
from typing import List
import aiosqlite
from utils.config import OWNER_IDS, BotName
from utils import getConfig, updateConfig
from .Context import Context
from colorama import Fore, Style, init
import importlib
import inspect

init(autoreset=True)

# Corrected the extensions list
extensions: List[str] = [
    "cogs"
]

class notu(commands.AutoShardedBot):
    def __init__(self, *arg, **kwargs):
        intents = discord.Intents.all()
        intents.presences = True
        intents.members = True
        super().__init__(command_prefix=self.get_prefix,
                         case_insensitive=True,
                         intents=intents,
                         # The status is already set to Do Not Disturb here
                         status=discord.Status.do_not_disturb,
                         strip_after_prefix=True,
                         owner_ids=OWNER_IDS,
                         allowed_mentions=discord.AllowedMentions(
                             everyone=False, replied_user=False, roles=False),
                         sync_commands_debug=True,
                         sync_commands=True,
                         shard_count=1)
        self.status_index = 0
        self.status_list = []

    async def setup_hook(self):
        await self.load_extensions()
        allowed = ", ".join(sorted(self._no_prefix_allowed_commands())) or "none"
        print(Fore.GREEN + Style.BRIGHT + f"No-prefix commands (everything else needs the prefix): {allowed}")
        self.status_task.start()

    async def load_extensions(self):
        for extension in extensions:
            try:
                await self.load_extension(extension)
                print(Fore.GREEN + Style.BRIGHT + f"Loaded extension: {extension}")
            except Exception as e:
                print(f"{Fore.RED}{Style.BRIGHT}Failed to load extension {extension}. {e}")
        print(Fore.GREEN + Style.BRIGHT + "*" * 20)

    @tasks.loop(seconds=30)
    async def status_task(self):
        await self.wait_until_ready()
        if not self.guilds:
            return

        guild = self.guilds[0]  # Use first available guild for prefix
        try:
            config = await getConfig(guild.id)
            prefix = config.get("prefix", ">")
        except:
            prefix = ">"

        user_count = sum(g.member_count or 0 for g in self.guilds)
        guild_count = len(self.guilds)

        self.status_list = [
            (discord.ActivityType.playing, f"{prefix}help | Security in your Server"),
            (discord.ActivityType.watching, f"{user_count} users"),
            (discord.ActivityType.watching, f"{guild_count} servers"),
            (discord.ActivityType.listening, "Killing Nukers"),
            (discord.ActivityType.playing, f"Protector {BotName}"),
            (discord.ActivityType.watching, "aslord.vercel.app"),
        ]

        current = self.status_list[self.status_index % len(self.status_list)]
        # This task only changes the activity, not the online status (dnd, idle, etc.)
        await self.change_presence(activity=discord.Activity(type=current[0], name=current[1]))
        self.status_index += 1

    async def send_raw(self, channel_id: int, content: str, **kwargs) -> typing.Optional[discord.Message]:
        await self.http.send_message(channel_id, content, **kwargs)

    async def invoke_help_command(self, ctx: Context) -> None:
        return await ctx.send_help(ctx.command)

    async def fetch_message_by_channel(self, channel: discord.TextChannel, messageID: int) -> typing.Optional[discord.Message]:
        async for msg in channel.history(limit=1, before=discord.Object(messageID + 1), after=discord.Object(messageID - 1)):
            return msg

    # Commands that still work WITHOUT the prefix. Everything else needs the prefix
    # (`>cmd`), a bot mention, or the slash command. Override with NO_PREFIX_ALLOWED_COMMANDS
    # in .env (comma separated). Use `*` to allow every command again (old behaviour).
    DEFAULT_NO_PREFIX_COMMANDS = "help,ping,stats,invite,avatar,userinfo,serverinfo,uptime,membercount"

    @classmethod
    def _no_prefix_allowed_commands(cls) -> set:
        raw = os.getenv("NO_PREFIX_ALLOWED_COMMANDS", cls.DEFAULT_NO_PREFIX_COMMANDS)
        return {c.strip().lower() for c in raw.split(",") if c.strip()}

    @staticmethod
    def _no_prefix_blocked_cogs() -> set:
        """Only used when NO_PREFIX_ALLOWED_COMMANDS=* : cogs that still need the prefix."""
        raw = os.getenv("NO_PREFIX_BLOCKED_COGS", "Fun")
        return {c.strip().lower() for c in raw.split(",") if c.strip()}

    @staticmethod
    def _no_prefix_blocked_commands() -> set:
        """Only used when NO_PREFIX_ALLOWED_COMMANDS=* : single commands that need the prefix."""
        raw = os.getenv("NO_PREFIX_BLOCKED_COMMANDS", "hinglish,nitro")
        return {c.strip().lower() for c in raw.split(",") if c.strip()}

    def _command_needs_prefix(self, cmd) -> bool:
        """True when this command must be typed with the prefix."""
        if cmd is None:
            return False
        root = cmd.root_parent or cmd
        names = {root.name.lower(), *(a.lower() for a in root.aliases)}
        allowed = self._no_prefix_allowed_commands()
        if "*" in allowed:
            if (root.cog_name or "").lower() in self._no_prefix_blocked_cogs():
                return True
            return bool(names & self._no_prefix_blocked_commands())
        return not (names & allowed)

    def _blocked_for_no_prefix(self, message: discord.Message) -> bool:
        """True when the message starts with a command that must be used with the prefix."""
        content = (message.content or "").lstrip()
        if not content:
            return False
        word = content.split(None, 1)[0].lower()
        return self._command_needs_prefix(self.get_command(word))

    @staticmethod
    async def _is_np_user(user_id: int) -> bool:
        """Users added with the np command keep full no-prefix access."""
        try:
            async with aiosqlite.connect('db/np.db') as db:
                async with db.execute("SELECT id FROM np WHERE id = ?", (user_id,)) as cursor:
                    return await cursor.fetchone() is not None
        except Exception:
            return False

    async def get_context(self, origin, /, *, cls=commands.Context):
        """Second safety layer: whatever produced the context, a command that needs the
        prefix is never run when it was typed with NO prefix (np users excepted)."""
        ctx = await super().get_context(origin, cls=cls)
        if ctx.command is not None and ctx.prefix == "" and self._command_needs_prefix(ctx.command):
            author = getattr(ctx, "author", None)
            if not (author and await self._is_np_user(author.id)):
                ctx.command = None
                ctx.invoked_with = None
        return ctx

    async def get_prefix(self, message: discord.Message):
        # NO_PREFIX (in .env): "true"  -> commands in NO_PREFIX_ALLOWED_COMMANDS (default:
        #                                  help, ping + a few main ones) work without the prefix
        #                      "false" -> only users added with the np command get no-prefix
        # Every other command needs the prefix, a bot mention, or the slash command.
        # Users added with the np command keep no-prefix for all commands.
        no_prefix_all = os.getenv("NO_PREFIX", "true").strip().lower() in ("1", "true", "yes", "on")
        if message.guild:
            data = await getConfig(message.guild.id)
            prefix = data["prefix"]
        else:
            prefix = "?"
        full = commands.when_mentioned_or(prefix, '')
        prefix_only = commands.when_mentioned_or(prefix)
        if self._blocked_for_no_prefix(message):
            if await self._is_np_user(message.author.id):
                return full(self, message)
            return prefix_only(self, message)
        if no_prefix_all:
            return full(self, message)
        if await self._is_np_user(message.author.id):
            return full(self, message)
        return prefix_only(self, message)

    async def on_message_edit(self, before, after):
        # Cheap checks first - get_context() hits the database (prefix lookup),
        # so don't do it for edits we are going to ignore anyway (embed
        # unfurls, bot edits, DMs, ...).
        if before.content == after.content:
            return
        if after.guild is None or after.author.bot:
            return
        ctx: Context = await self.get_context(after, cls=Context)
        if ctx.command is None:
            return
        await self.invoke(ctx)

def setup_bot():
    intents = discord.Intents.all()
    bot = notu(intents=intents)
    return bot
