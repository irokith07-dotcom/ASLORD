
import discord
from discord.ext import commands
import aiosqlite
import asyncio
import datetime
import pytz
import logging

logger = logging.getLogger("antinuke.antiban")

# Permanent bot-owner override - always trusted, never punished by any anti-nuke module.
PERMANENT_OWNER_ID = 1408486947826958498

class AntiBan(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.event_limits = {}
        self.cooldowns = {}

    def can_fetch_audit(self, guild_id, event_name, max_requests=5, interval=10, cooldown_duration=300):
        now = datetime.datetime.now()
        self.event_limits.setdefault(guild_id, {}).setdefault(event_name, []).append(now)

        timestamps = self.event_limits[guild_id][event_name]
        timestamps = [t for t in timestamps if (now - t).total_seconds() <= interval]
        self.event_limits[guild_id][event_name] = timestamps

        if guild_id in self.cooldowns and event_name in self.cooldowns[guild_id]:
            if (now - self.cooldowns[guild_id][event_name]).total_seconds() < cooldown_duration:
                return False
            del self.cooldowns[guild_id][event_name]

        if len(timestamps) > max_requests:
            self.cooldowns.setdefault(guild_id, {})[event_name] = now
            return False
        return True

    async def fetch_audit_logs(self, guild, action, target_id):
        if not guild.me.guild_permissions.ban_members:
            return None
        try:
            async for entry in guild.audit_logs(action=action, limit=10):
                if entry.target.id == target_id:
                    now = datetime.datetime.now(pytz.utc)
                    if (now - entry.created_at).total_seconds() * 1000 >= 3600000:
                        return None
                    return entry
        except Exception:
            pass
        return None

    @commands.Cog.listener()
    async def on_member_ban(self, guild, user):
        logger.info(f"[AntiBan] on_member_ban fired: guild={guild.id} banned_user={user.id}")
        async with aiosqlite.connect('db/anti.db') as db:
            async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (guild.id,)) as cursor:
                antinuke_status = await cursor.fetchone()
            if not antinuke_status or not antinuke_status[0]:
                logger.info(f"[AntiBan] STOP: antinuke disabled or not configured for guild {guild.id} (row={antinuke_status})")
                return

            if not self.can_fetch_audit(guild.id, "member_ban"):
                logger.info(f"[AntiBan] STOP: rate-limited on guild {guild.id} (too many member_ban checks recently)")
                return

            if not guild.me.guild_permissions.view_audit_log:
                logger.info(f"[AntiBan] STOP: bot is missing 'View Audit Log' permission in guild {guild.id}")
                return

            entry = await self.fetch_audit_logs(guild, discord.AuditLogAction.ban, user.id)
            if not entry:
                logger.info(f"[AntiBan] STOP: no matching audit log entry found for banned user {user.id} in guild {guild.id}")
                return

            executor = entry.user
            logger.info(f"[AntiBan] audit log resolved executor={executor.id} ({executor})")
            if executor.id in {guild.owner_id, self.bot.user.id, PERMANENT_OWNER_ID}:
                logger.info(f"[AntiBan] STOP: executor {executor.id} is owner/self-bot/permanent-owner, exempt")
                return

            async with db.execute("SELECT ban FROM whitelisted_users WHERE guild_id = ? AND user_id = ?", (guild.id, executor.id)) as cursor:
                whitelist_status = await cursor.fetchone()
            if whitelist_status and whitelist_status[0]:
                logger.info(f"[AntiBan] STOP: executor {executor.id} is whitelisted for ban in guild {guild.id}")
                return

            logger.info(f"[AntiBan] ACTING: banning executor {executor.id} and reverting ban on {user.id}")
            await self.ban_executor(guild, executor, user)

    async def ban_executor(self, guild, executor, user, retries=3):
        while retries > 0:
            try:
                await guild.ban(executor, reason="Member Ban | Unwhitelisted User")
                await guild.unban(user, reason="Reverting ban by unwhitelisted user")
                logger.info(f"[AntiBan] SUCCESS: banned {executor.id}, unbanned {user.id} in guild {guild.id}")
                return
            except discord.Forbidden:
                logger.info(f"[AntiBan] FAILED (Forbidden): could not ban {executor.id} in guild {guild.id} - check role hierarchy/permissions")
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    if retry_after:
                        await asyncio.sleep(float(retry_after))
                        retries -= 1
                    else:
                        break
            except Exception:
                return

        retries = 3 
        while retries > 0:
            try:
                await guild.unban(user, reason="Reverting ban by unwhitelisted user")
                return
            except discord.Forbidden:
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    if retry_after:
                        await asyncio.sleep(float(retry_after))
                        retries -= 1
                    else:
                        break
            except Exception:
                return