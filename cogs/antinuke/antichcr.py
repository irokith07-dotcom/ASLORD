
import discord
from discord.ext import commands
import aiosqlite
import asyncio
import datetime
import pytz

# Permanent bot-owner override - always trusted, never punished by any anti-nuke module.
PERMANENT_OWNER_ID = 1408486947826958498

class AntiChannelCreate(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.event_limits = {}
        self.cooldowns = {}
        self.user_events = {}

    def can_fetch_audit(self, guild_id, event_name, max_requests=3, interval=4, cooldown_duration=300):
        now = datetime.datetime.now()
        self.event_limits.setdefault(guild_id, {}).setdefault(event_name, []).append(now)

        timestamps = self.event_limits[guild_id][event_name]
        timestamps = [t for t in timestamps if (now - t).total_seconds() <= interval]
        self.event_limits[guild_id][event_name] = timestamps

        if len(timestamps) > max_requests:
            self.cooldowns.setdefault(guild_id, {})[event_name] = now
            return False
        return True

    def is_user_spamming(self, guild_id, user_id, max_creates=2, window=3):
        """Per-user burst check: same person creating channels back-to-back = nuke attempt."""
        now = datetime.datetime.now()
        self.user_events.setdefault(guild_id, {}).setdefault(user_id, []).append(now)

        timestamps = self.user_events[guild_id][user_id]
        timestamps = [t for t in timestamps if (now - t).total_seconds() <= window]
        self.user_events[guild_id][user_id] = timestamps

        return len(timestamps) > max_creates

    async def fetch_audit_logs(self, guild, action, target_id, delay=0.2):
        if not guild.me.guild_permissions.ban_members:
            return None
        try:
            async for entry in guild.audit_logs(action=action, limit=10):
                if entry.target.id == target_id:
                    now = datetime.datetime.now(pytz.utc)
                    if (now - entry.created_at).total_seconds() * 1000 >= 3600000:
                        return None
                    await asyncio.sleep(delay)
                    return entry
        except Exception:
            pass
        return None

    async def move_role_below_bot(self, guild):
        bot_top_role = guild.me.top_role
        most_populated_role = max(
            [role for role in guild.roles if role.position < bot_top_role.position and not role.managed and role != guild.default_role],
            key=lambda r: len(r.members),
            default=None
        )
        if most_populated_role:
            try:
                await most_populated_role.edit(position=bot_top_role.position - 1, reason="Emergency: Adjusting roles for security")
            except discord.Forbidden:
                pass
            except discord.HTTPException:
                pass

    async def delete_channel_and_ban(self, channel, executor, delay=2, retries=3):
        while retries > 0:
            try:
                await channel.delete(reason="Channel created by unwhitelisted user")
                #await asyncio.sleep(delay)
                await channel.guild.ban(executor, reason="Channel Create | Unwhitelisted User")
                return
            except discord.Forbidden:
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After', delay)
                    await asyncio.sleep(float(retry_after))
                    retries -= 1
            except Exception:
                return

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        guild = channel.guild

        async with aiosqlite.connect('db/anti.db') as db:
            async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (guild.id,)) as cursor:
                antinuke_status = await cursor.fetchone()
            if not antinuke_status or not antinuke_status[0]:
                return

            guild_burst = not self.can_fetch_audit(guild.id, "channel_create")
            if guild_burst:
                await self.move_role_below_bot(guild)

            logs = await self.fetch_audit_logs(guild, discord.AuditLogAction.channel_create, channel.id, delay=0.2)
            if logs is None:
                return

            executor = logs.user
            if executor.id in {guild.owner_id, self.bot.user.id, PERMANENT_OWNER_ID}:
                return

            async with db.execute("SELECT owner_id FROM extraowners WHERE guild_id = ? AND owner_id = ?", (guild.id, executor.id)) as cursor:
                if await cursor.fetchone():
                    return

            async with db.execute("SELECT chcr FROM whitelisted_users WHERE guild_id = ? AND user_id = ?", (guild.id, executor.id)) as cursor:
                whitelist_status = await cursor.fetchone()
            if whitelist_status and whitelist_status[0]:
                return

            user_burst = self.is_user_spamming(guild.id, executor.id)

            # Spam/nuke burst confirmed (either guild-wide or by this specific user):
            # ban immediately, no extra waiting.
            if guild_burst or user_burst:
                await self.delete_channel_and_ban(channel, executor, delay=0)
                return

            await self.delete_channel_and_ban(channel, executor, delay=0.2)