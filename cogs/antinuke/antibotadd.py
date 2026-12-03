import discord
from discord.ext import commands
import aiosqlite
import asyncio
import datetime
import pytz
import logging

logger = logging.getLogger("antinuke.antibotadd")

# Permanent bot-owner override - always trusted, never punished by any anti-nuke module.
PERMANENT_OWNER_ID = 1408486947826958498

class AntiBotAdd(commands.Cog):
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
        if not guild.me.guild_permissions.kick_members:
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
    async def on_member_join(self, member):
        if not member.bot:
            return

        guild = member.guild
        logger.info(f"[AntiBotAdd] on_member_join fired: guild={guild.id} bot_added={member.id} ({member})")
        async with aiosqlite.connect('db/anti.db') as db:
            async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (guild.id,)) as cursor:
                antinuke_status = await cursor.fetchone()

            if not antinuke_status or not antinuke_status[0]:
                logger.info(f"[AntiBotAdd] STOP: antinuke disabled or not configured for guild {guild.id} (row={antinuke_status})")
                return

            if not self.can_fetch_audit(guild.id, "bot_add"):
                logger.info(f"[AntiBotAdd] STOP: rate-limited on guild {guild.id} (too many bot_add checks recently)")
                return

            if not guild.me.guild_permissions.kick_members:
                logger.info(f"[AntiBotAdd] STOP: bot is missing 'Kick Members' permission in guild {guild.id}")
                return

            logs = await self.fetch_audit_logs(guild, discord.AuditLogAction.bot_add, member.id)
            if logs is None:
                logger.info(f"[AntiBotAdd] STOP: no matching audit log entry found for bot {member.id} in guild {guild.id} (missing 'View Audit Log' permission, or entry not found/too old)")
                return

            executor = logs.user
            logger.info(f"[AntiBotAdd] audit log resolved executor={executor.id} ({executor})")
            if executor.id in {guild.owner_id, self.bot.user.id, PERMANENT_OWNER_ID}:
                logger.info(f"[AntiBotAdd] STOP: executor {executor.id} is owner/self-bot/permanent-owner, exempt")
                return

            async with db.execute("SELECT botadd FROM whitelisted_users WHERE guild_id = ? AND user_id = ?", (guild.id, executor.id)) as cursor:
                whitelist_status = await cursor.fetchone()

            if whitelist_status and whitelist_status[0]:
                logger.info(f"[AntiBotAdd] STOP: executor {executor.id} is whitelisted for bot_add in guild {guild.id}")
                return

            async with db.execute("SELECT owner_id FROM extraowners WHERE guild_id = ? AND owner_id = ?", (guild.id, executor.id)) as cursor:
                extra_owner_status = await cursor.fetchone()

            if extra_owner_status and extra_owner_status[0]:
                logger.info(f"[AntiBotAdd] STOP: executor {executor.id} is an extra-owner in guild {guild.id}, exempt")
                return

            logger.info(f"[AntiBotAdd] ACTING: kicking bot {member.id} and banning executor {executor.id}")
            await self.take_action_and_kick_bot(guild, executor, member, "Unwhitelisted user added a bot")

    async def take_action_and_kick_bot(self, guild, executor, bot_member, reason, retries=3):
        while retries > 0:
            try:
                await guild.kick(bot_member, reason=reason)
                await guild.ban(executor, reason=reason)
                logger.info(f"[AntiBotAdd] SUCCESS: kicked bot {bot_member.id}, banned executor {executor.id} in guild {guild.id}")
                return
            except discord.Forbidden:
                logger.info(f"[AntiBotAdd] FAILED (Forbidden): could not kick/ban in guild {guild.id} - check role hierarchy/permissions")
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    if retry_after:
                        await asyncio.sleep(float(retry_after))
                        retries -= 1
                    else:
                        break
            except Exception as e:
                logger.info(f"[AntiBotAdd] FAILED (unexpected on kick+ban): {e}")
                return

        retries = 3  
        while retries > 0:
            try:
                await guild.ban(executor, reason=reason)
                logger.info(f"[AntiBotAdd] SUCCESS (fallback): banned executor {executor.id} in guild {guild.id} (bot kick may have failed separately)")
                return
            except discord.Forbidden:
                logger.info(f"[AntiBotAdd] FAILED (Forbidden on fallback ban): could not ban {executor.id} in guild {guild.id}")
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    if retry_after:
                        await asyncio.sleep(float(retry_after))
                        retries -= 1
                    else:
                        break
            except Exception as e:
                logger.info(f"[AntiBotAdd] FAILED (unexpected on fallback ban): {e}")
                return

async def setup(bot):
    await bot.add_cog(AntiBotAdd(bot))