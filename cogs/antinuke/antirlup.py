import discord
from discord.ext import commands
import aiosqlite
import asyncio
import datetime
import pytz

# Permanent bot-owner override - always trusted, never punished by any anti-nuke module.
PERMANENT_OWNER_ID = 1408486947826958498

# Permissions that let someone nuke a server if granted to a role.
# The instant a role gains any of these, we revert first and ask questions later.
DANGEROUS_PERMS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "manage_webhooks",
    "ban_members",
    "kick_members",
)


class AntiRoleUpdate(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.event_limits = {}
        self.cooldowns = {}

    async def is_blacklisted_guild(self, guild_id):
        async with aiosqlite.connect('db/block.db') as block_db:
            cursor = await block_db.execute("SELECT 1 FROM guild_blacklist WHERE guild_id = ?", (str(guild_id),))
            return await cursor.fetchone() is not None

    async def is_antinuke_enabled(self, guild_id):
        async with aiosqlite.connect('db/anti.db') as db:
            async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (guild_id,)) as cursor:
                row = await cursor.fetchone()
            return bool(row and row[0])

    async def is_whitelisted(self, guild_id, user_id):
        async with aiosqlite.connect('db/anti.db') as db:
            async with db.execute(
                "SELECT rlup FROM whitelisted_users WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id)
            ) as cursor:
                row = await cursor.fetchone()
            if row and row[0]:
                return True
            async with db.execute(
                "SELECT owner_id FROM extraowners WHERE guild_id = ? AND owner_id = ?",
                (guild_id, user_id)
            ) as cursor:
                row = await cursor.fetchone()
            return bool(row)

    async def fetch_audit_logs(self, guild, action, target_id):
        if not guild.me.guild_permissions.ban_members:
            return None
        try:
            async for entry in guild.audit_logs(action=action, limit=5):
                now = datetime.datetime.now(pytz.utc)
                if (now - entry.created_at).total_seconds() * 1000 >= 3600000:
                    continue
                if entry.target.id == target_id:
                    return entry
        except Exception:
            pass
        return None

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

    @commands.Cog.listener()
    async def on_guild_role_update(self, before, after):
        guild = before.guild

        # Discord itself updates a bot's managed role automatically (e.g. its
        # permissions shift when the bot's own permission integration
        # changes) - these aren't user-driven edits and shouldn't be reverted
        # or attributed to anyone.
        if after.managed:
            return

        if await self.is_blacklisted_guild(guild.id):
            return
        if not await self.is_antinuke_enabled(guild.id):
            return
        if not guild.me.guild_permissions.manage_roles:
            return
        if after.position >= guild.me.top_role.position:
            # Role sits above (or ties) our own top role - we physically can't edit it anyway.
            return

        newly_dangerous = [
            perm for perm in DANGEROUS_PERMS
            if getattr(after.permissions, perm) and not getattr(before.permissions, perm)
        ]

        if newly_dangerous:
            # FAST PATH: revert immediately using the before/after state Discord already
            # handed us in the event. No audit-log fetch, no rate-limit gate, no waiting -
            # this is the only part of the whole pipeline that can beat a sub-second nuke.
            try:
                await after.edit(
                    permissions=before.permissions,
                    reason="Anti-Nuke: reverted unauthorized dangerous permission grant"
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

            # Finding out *who* did it and banning them can happen after, in the background -
            # it doesn't need to block the revert above.
            asyncio.create_task(
                self._investigate_and_punish(guild, before, newly_dangerous=newly_dangerous)
            )
            return

        # SLOW PATH: cosmetic-only changes (name/color/hoist/mentionable) aren't an
        # immediate privilege-escalation risk, so there's no harm in identifying the
        # executor via audit logs first, same as before.
        if (
            before.name != after.name
            or before.color != after.color
            or before.hoist != after.hoist
            or before.mentionable != after.mentionable
        ):
            asyncio.create_task(self._investigate_and_punish(guild, before, after=after))

    async def _investigate_and_punish(self, guild, before, after=None, newly_dangerous=None):
        if not self.can_fetch_audit(guild.id, 'role_update'):
            return

        log_entry = await self.fetch_audit_logs(guild, discord.AuditLogAction.role_update, before.id)
        if log_entry is None:
            return

        executor = log_entry.user
        if executor.id in {guild.owner_id, self.bot.user.id, PERMANENT_OWNER_ID}:
            return
        if await self.is_whitelisted(guild.id, executor.id):
            return

        if after is not None:
            # Only relevant on the slow (cosmetic-change) path - the fast path already
            # reverted permissions the instant they were detected.
            try:
                await after.edit(
                    name=before.name,
                    permissions=before.permissions,
                    color=before.color,
                    hoist=before.hoist,
                    mentionable=before.mentionable,
                    reason="Anti-Nuke: reverted role update by unwhitelisted user"
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

        reason = "Role Update | Unwhitelisted User"
        if newly_dangerous:
            reason = f"Granted dangerous permission(s): {', '.join(newly_dangerous)} | Unwhitelisted User"

        await self.ban_executor(guild, executor, reason)

    async def ban_executor(self, guild, executor, reason="Role Update | Unwhitelisted User"):
        retries = 3
        while retries > 0:
            try:
                await guild.ban(executor, reason=reason)
                return
            except discord.Forbidden:
                print(f"Failed to ban {executor.id} due to missing permissions.")
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    if retry_after:
                        await asyncio.sleep(float(retry_after))
                        retries -= 1
                    else:
                        return
                else:
                    return
            except discord.errors.RateLimited as e:
                await asyncio.sleep(e.retry_after)
                retries -= 1
            except Exception:
                return