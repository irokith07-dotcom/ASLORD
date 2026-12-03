import discord
from discord.ext import commands, tasks
from utils.emoji import CROSS, TICK, ZSAFE, ZWARNING, LOCK
from utils.Tools import blacklist_check, ignore_check
import aiosqlite
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from collections import deque, defaultdict
from typing import Optional

logger = logging.getLogger('discord')

DATABASE_PATH = 'db/antiraid.db'

DISCORD_COLORS = {
    'success': 0x2ECC71,
    'warning': 0xF1C40F,
    'error': 0xE74C3C,
    'info': 0x9333EA,
}


def format_delta(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec}s" if sec else f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


class Antiraid(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.join_times = defaultdict(deque)       # guild_id -> deque[datetime] (rolling burst window)
        self.recent_joiners = defaultdict(deque)    # guild_id -> deque[(datetime, member_id)] for burst response
        self.raid_active = {}                       # guild_id -> bool
        self.lockdown_until = {}                     # guild_id -> datetime
        self.saved_verification_level = {}           # guild_id -> discord.VerificationLevel (to restore after lockdown)
        self.bot.loop.create_task(self.init_database())
        self.lockdown_watcher.start()

    def cog_unload(self):
        self.lockdown_watcher.cancel()

    def help_custom(self):
        emoji = LOCK
        label = "Raid Protection"
        description = "Shows you the commands of anti-raid"
        return emoji, label, description

    async def init_database(self):
        try:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS antiraid_config (
                        guild_id INTEGER PRIMARY KEY,
                        enabled INTEGER DEFAULT 0,
                        join_threshold INTEGER DEFAULT 6,
                        time_window_seconds INTEGER DEFAULT 12,
                        action TEXT DEFAULT 'kick',
                        auto_lockdown INTEGER DEFAULT 1,
                        lockdown_duration_minutes INTEGER DEFAULT 15,
                        revoke_invites INTEGER DEFAULT 1,
                        min_account_age_hours INTEGER DEFAULT 24,
                        min_age_action TEXT DEFAULT 'kick',
                        log_channel_id INTEGER
                    )
                """)
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS antiraid_whitelist (
                        guild_id INTEGER,
                        user_id INTEGER,
                        PRIMARY KEY (guild_id, user_id)
                    )
                """)
                await db.commit()
        except Exception as e:
            logger.error(f"Error creating antiraid tables: {e}")

    async def get_config(self, guild_id: int) -> Optional[dict]:
        try:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute("SELECT * FROM antiraid_config WHERE guild_id = ?", (guild_id,)) as cursor:
                    row = await cursor.fetchone()
                    return dict(row) if row else None
        except Exception as e:
            logger.error(f"Error fetching antiraid config: {e}")
            return None

    async def ensure_config(self, guild_id: int) -> dict:
        config = await self.get_config(guild_id)
        if config:
            return config
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("INSERT OR IGNORE INTO antiraid_config (guild_id) VALUES (?)", (guild_id,))
            await db.commit()
        return await self.get_config(guild_id)

    async def is_whitelisted(self, guild_id: int, user_id: int) -> bool:
        try:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                async with db.execute(
                    "SELECT 1 FROM antiraid_whitelist WHERE guild_id = ? AND user_id = ?",
                    (guild_id, user_id)
                ) as cursor:
                    return await cursor.fetchone() is not None
        except Exception as e:
            logger.error(f"Error checking antiraid whitelist: {e}")
            return False

    async def log_event(self, guild: discord.Guild, config: dict, embed: discord.Embed):
        log_channel_id = config.get('log_channel_id')
        channel = guild.get_channel(log_channel_id) if log_channel_id else None
        if not channel:
            channel = guild.system_channel
        if channel:
            try:
                await channel.send(embed=embed)
            except discord.Forbidden:
                logger.warning(f"Cannot send antiraid log in {guild.name}")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return

        guild = member.guild
        config = await self.get_config(guild.id)
        if not config or not config.get('enabled'):
            return

        if await self.is_whitelisted(guild.id, member.id):
            return

        now = datetime.now(timezone.utc)

        # --- Fresh-account filter (catches slow, spread-out trickle raids) ---
        min_age_hours = config.get('min_account_age_hours', 0) or 0
        if min_age_hours > 0:
            account_age = now - member.created_at
            if account_age < timedelta(hours=min_age_hours):
                action = config.get('min_age_action', 'kick')
                try:
                    reason = f"Anti-raid: account younger than {min_age_hours}h (created {format_delta(int(account_age.total_seconds()))} ago)"
                    if action == 'ban':
                        await guild.ban(member, reason=reason, delete_message_seconds=0)
                    else:
                        await guild.kick(member, reason=reason)

                    embed = discord.Embed(
                        title=f"{ZWARNING} New Account Removed",
                        description=f"**{member}** (`{member.id}`) was {action}ned automatically.\n"
                        f"Account created **{format_delta(int(account_age.total_seconds()))}** ago "
                        f"(minimum required: {min_age_hours}h).",
                        color=DISCORD_COLORS['warning'],
                        timestamp=now
                    )
                    await self.log_event(guild, config, embed)
                except discord.Forbidden:
                    logger.warning(f"Cannot {action} member for min-age violation in {guild.name}")
                except Exception as e:
                    logger.error(f"Error enforcing min account age: {e}")
                return

        # --- Burst-flood detection (catches fast raids) ---
        window = config.get('time_window_seconds', 12)
        threshold = config.get('join_threshold', 6)

        dq = self.join_times[guild.id]
        dq.append(now)
        while dq and (now - dq[0]).total_seconds() > window:
            dq.popleft()

        recent = self.recent_joiners[guild.id]
        recent.append((now, member.id))
        while recent and (now - recent[0][0]).total_seconds() > window:
            recent.popleft()

        if len(dq) >= threshold and not self.raid_active.get(guild.id):
            self.raid_active[guild.id] = True
            await self.trigger_raid_response(guild, config, list(recent))

    async def trigger_raid_response(self, guild: discord.Guild, config: dict, joiners: list):
        now = datetime.now(timezone.utc)
        duration_minutes = config.get('lockdown_duration_minutes', 15)
        action = config.get('action', 'kick')
        acted_on = 0
        failed = 0

        if config.get('auto_lockdown', 1):
            try:
                if guild.id not in self.saved_verification_level:
                    self.saved_verification_level[guild.id] = guild.verification_level
                await guild.edit(
                    verification_level=discord.VerificationLevel.highest,
                    reason="Anti-raid: automatic lockdown triggered"
                )
            except discord.Forbidden:
                logger.warning(f"Cannot raise verification level in {guild.name}")
            except Exception as e:
                logger.error(f"Error setting verification level during raid: {e}")

            self.lockdown_until[guild.id] = now + timedelta(minutes=duration_minutes)

        if config.get('revoke_invites', 1):
            try:
                invites = await guild.invites()
                for invite in invites:
                    try:
                        await invite.delete(reason="Anti-raid: revoking invites during raid")
                    except discord.Forbidden:
                        pass
            except discord.Forbidden:
                logger.warning(f"Cannot fetch/revoke invites in {guild.name}")
            except Exception as e:
                logger.error(f"Error revoking invites during raid: {e}")

        for join_time, member_id in joiners:
            member = guild.get_member(member_id)
            if not member:
                continue
            if await self.is_whitelisted(guild.id, member_id):
                continue
            try:
                reason = "Anti-raid: mass-join flood detected"
                if action == 'ban':
                    await member.ban(reason=reason, delete_message_seconds=0)
                else:
                    await member.kick(reason=reason)
                acted_on += 1
            except discord.Forbidden:
                failed += 1
            except Exception as e:
                logger.error(f"Error acting on raid joiner {member_id}: {e}")
                failed += 1

        embed = discord.Embed(
            title=f"{ZSAFE} Raid Detected — Lockdown Activated",
            description=f"**{len(joiners)}** members joined within the detection window.\n\n"
            f"**Action taken:** {action.title()}ed {acted_on} member(s)"
            + (f" ({failed} failed — check bot permissions)" if failed else "") + "\n"
            + (f"**Verification level:** raised to Highest for {format_delta(duration_minutes * 60)}\n" if config.get('auto_lockdown', 1) else "")
            + (f"**Invites:** revoked\n" if config.get('revoke_invites', 1) else ""),
            color=DISCORD_COLORS['error'],
            timestamp=now
        )
        await self.log_event(guild, config, embed)

    @tasks.loop(seconds=30)
    async def lockdown_watcher(self):
        now = datetime.now(timezone.utc)
        for guild_id in list(self.lockdown_until.keys()):
            if now < self.lockdown_until[guild_id]:
                continue

            guild = self.bot.get_guild(guild_id)
            del self.lockdown_until[guild_id]
            self.raid_active[guild_id] = False

            if not guild:
                self.saved_verification_level.pop(guild_id, None)
                continue

            previous_level = self.saved_verification_level.pop(guild_id, None)
            if previous_level is not None:
                try:
                    await guild.edit(verification_level=previous_level, reason="Anti-raid: lockdown expired")
                except discord.Forbidden:
                    logger.warning(f"Cannot restore verification level in {guild.name}")
                except Exception as e:
                    logger.error(f"Error restoring verification level: {e}")

            config = await self.get_config(guild_id)
            if config:
                embed = discord.Embed(
                    title=f"{TICK} Lockdown Lifted",
                    description="No further suspicious joins detected. Verification level restored to normal.",
                    color=DISCORD_COLORS['success'],
                    timestamp=now
                )
                await self.log_event(guild, config, embed)

    @lockdown_watcher.before_loop
    async def before_lockdown_watcher(self):
        await self.bot.wait_until_ready()

    # ---------------------- Commands ----------------------

    @commands.group(name="antiraid", invoke_without_command=True, description="Anti-raid protection settings")
    @blacklist_check()
    @ignore_check()
    @commands.guild_only()
    async def antiraid(self, ctx):
        config = await self.get_config(ctx.guild.id)
        if not config:
            embed = discord.Embed(
                title=f"{ZSAFE} Anti-Raid Protection",
                description="Not configured yet. Run `antiraid enable` to turn it on with default settings.",
                color=DISCORD_COLORS['info']
            )
            return await ctx.send(embed=embed)
        await self.send_status(ctx, config)

    async def send_status(self, ctx, config: dict):
        status = f"{TICK} Enabled" if config.get('enabled') else f"{CROSS} Disabled"
        raid_state = "🔴 Active" if self.raid_active.get(ctx.guild.id) else "🟢 Normal"
        log_channel = ctx.guild.get_channel(config.get('log_channel_id')) if config.get('log_channel_id') else None

        embed = discord.Embed(
            title=f"{ZSAFE} Anti-Raid Protection — {status}",
            color=DISCORD_COLORS['info']
        )
        embed.add_field(
            name="Flood Detection",
            value=f"**Threshold:** {config['join_threshold']} joins / {config['time_window_seconds']}s\n"
            f"**Action:** {config['action'].title()}\n"
            f"**Auto-lockdown:** {'On' if config['auto_lockdown'] else 'Off'} ({config['lockdown_duration_minutes']}m)\n"
            f"**Revoke invites on raid:** {'On' if config['revoke_invites'] else 'Off'}",
            inline=False
        )
        embed.add_field(
            name="New-Account Filter",
            value=f"**Minimum age:** {config['min_account_age_hours']}h\n"
            f"**Action:** {config['min_age_action'].title()}",
            inline=False
        )
        embed.add_field(
            name="Current State",
            value=f"**Raid status:** {raid_state}\n"
            f"**Log channel:** {log_channel.mention if log_channel else 'System channel (fallback)'}",
            inline=False
        )
        await ctx.send(embed=embed)

    @antiraid.command(name="enable", description="Enable anti-raid protection")
    @commands.has_permissions(administrator=True)
    async def antiraid_enable(self, ctx):
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET enabled = 1 WHERE guild_id = ?", (ctx.guild.id,))
            await db.commit()
        embed = discord.Embed(
            title=f"{TICK} Anti-Raid Enabled",
            description="Default settings: 6 joins/12s triggers lockdown, accounts under 24h old are kicked on join.\n"
            "Adjust with `antiraid threshold`, `antiraid minage`, `antiraid action`, `antiraid logchannel`.",
            color=DISCORD_COLORS['success']
        )
        await ctx.send(embed=embed)

    @antiraid.command(name="disable", description="Disable anti-raid protection")
    @commands.has_permissions(administrator=True)
    async def antiraid_disable(self, ctx):
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET enabled = 0 WHERE guild_id = ?", (ctx.guild.id,))
            await db.commit()
        embed = discord.Embed(
            title=f"{CROSS} Anti-Raid Disabled",
            color=DISCORD_COLORS['warning']
        )
        await ctx.send(embed=embed)

    @antiraid.command(name="threshold", description="Set flood detection threshold")
    @commands.has_permissions(administrator=True)
    async def antiraid_threshold(self, ctx, joins: int, seconds: int):
        if joins < 2 or joins > 50:
            return await ctx.send(f"{CROSS} Joins must be between 2 and 50.")
        if seconds < 5 or seconds > 300:
            return await ctx.send(f"{CROSS} Window must be between 5 and 300 seconds.")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "UPDATE antiraid_config SET join_threshold = ?, time_window_seconds = ? WHERE guild_id = ?",
                (joins, seconds, ctx.guild.id)
            )
            await db.commit()
        await ctx.send(f"{TICK} Flood threshold set to **{joins} joins / {seconds}s**.")

    @antiraid.command(name="minage", description="Set minimum account age required to join")
    @commands.has_permissions(administrator=True)
    async def antiraid_minage(self, ctx, hours: int):
        if hours < 0 or hours > 8760:
            return await ctx.send(f"{CROSS} Hours must be between 0 (disabled) and 8760 (1 year).")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "UPDATE antiraid_config SET min_account_age_hours = ? WHERE guild_id = ?",
                (hours, ctx.guild.id)
            )
            await db.commit()
        if hours == 0:
            await ctx.send(f"{TICK} Minimum account age filter disabled.")
        else:
            await ctx.send(f"{TICK} Minimum account age set to **{hours} hours**. Newer accounts will be removed on join.")

    @antiraid.command(name="action", description="Set action for flood raids (kick/ban)")
    @commands.has_permissions(administrator=True)
    async def antiraid_action(self, ctx, action: str):
        action = action.lower()
        if action not in ('kick', 'ban'):
            return await ctx.send(f"{CROSS} Action must be `kick` or `ban`.")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET action = ? WHERE guild_id = ?", (action, ctx.guild.id))
            await db.commit()
        await ctx.send(f"{TICK} Flood raid action set to **{action}**.")

    @antiraid.command(name="minageaction", description="Set action for the new-account filter (kick/ban)")
    @commands.has_permissions(administrator=True)
    async def antiraid_minageaction(self, ctx, action: str):
        action = action.lower()
        if action not in ('kick', 'ban'):
            return await ctx.send(f"{CROSS} Action must be `kick` or `ban`.")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET min_age_action = ? WHERE guild_id = ?", (action, ctx.guild.id))
            await db.commit()
        await ctx.send(f"{TICK} New-account filter action set to **{action}**.")

    @antiraid.command(name="lockdown", description="Toggle automatic verification-level lockdown during raids")
    @commands.has_permissions(administrator=True)
    async def antiraid_lockdown_toggle(self, ctx, state: str):
        state = state.lower()
        if state not in ('on', 'off'):
            return await ctx.send(f"{CROSS} State must be `on` or `off`.")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET auto_lockdown = ? WHERE guild_id = ?", (1 if state == 'on' else 0, ctx.guild.id))
            await db.commit()
        await ctx.send(f"{TICK} Auto-lockdown turned **{state}**.")

    @antiraid.command(name="lockdownduration", description="Set how long a lockdown lasts, in minutes")
    @commands.has_permissions(administrator=True)
    async def antiraid_lockdown_duration(self, ctx, minutes: int):
        if minutes < 1 or minutes > 1440:
            return await ctx.send(f"{CROSS} Minutes must be between 1 and 1440 (24h).")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET lockdown_duration_minutes = ? WHERE guild_id = ?", (minutes, ctx.guild.id))
            await db.commit()
        await ctx.send(f"{TICK} Lockdown duration set to **{minutes} minute(s)**.")

    @antiraid.command(name="revokeinvites", description="Toggle revoking all invites automatically during a raid")
    @commands.has_permissions(administrator=True)
    async def antiraid_revoke_invites(self, ctx, state: str):
        state = state.lower()
        if state not in ('on', 'off'):
            return await ctx.send(f"{CROSS} State must be `on` or `off`.")
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET revoke_invites = ? WHERE guild_id = ?", (1 if state == 'on' else 0, ctx.guild.id))
            await db.commit()
        await ctx.send(f"{TICK} Invite revocation on raid turned **{state}**.")

    @antiraid.command(name="logchannel", description="Set the channel anti-raid alerts are sent to")
    @commands.has_permissions(administrator=True)
    async def antiraid_logchannel(self, ctx, channel: discord.TextChannel):
        await self.ensure_config(ctx.guild.id)
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE antiraid_config SET log_channel_id = ? WHERE guild_id = ?", (channel.id, ctx.guild.id))
            await db.commit()
        await ctx.send(f"{TICK} Anti-raid alerts will be sent to {channel.mention}.")

    @antiraid.command(name="whitelist", description="Exempt a user from anti-raid checks")
    @commands.has_permissions(administrator=True)
    async def antiraid_whitelist(self, ctx, member: discord.Member):
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("INSERT OR IGNORE INTO antiraid_whitelist (guild_id, user_id) VALUES (?, ?)", (ctx.guild.id, member.id))
            await db.commit()
        await ctx.send(f"{TICK} {member.mention} is now exempt from anti-raid checks.")

    @antiraid.command(name="unwhitelist", description="Remove a user's anti-raid exemption")
    @commands.has_permissions(administrator=True)
    async def antiraid_unwhitelist(self, ctx, member: discord.Member):
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("DELETE FROM antiraid_whitelist WHERE guild_id = ? AND user_id = ?", (ctx.guild.id, member.id))
            await db.commit()
        await ctx.send(f"{TICK} {member.mention}'s anti-raid exemption was removed.")

    @antiraid.command(name="status", description="Show current anti-raid configuration")
    async def antiraid_status(self, ctx):
        config = await self.get_config(ctx.guild.id)
        if not config:
            return await ctx.send(f"{CROSS} Anti-raid has not been configured. Run `antiraid enable` first.")
        await self.send_status(ctx, config)

    @antiraid.command(name="unlock", description="Manually end an active lockdown right now")
    @commands.has_permissions(administrator=True)
    async def antiraid_unlock(self, ctx):
        guild_id = ctx.guild.id
        if guild_id not in self.lockdown_until:
            return await ctx.send(f"{CROSS} There's no active lockdown right now.")

        previous_level = self.saved_verification_level.pop(guild_id, None)
        del self.lockdown_until[guild_id]
        self.raid_active[guild_id] = False

        if previous_level is not None:
            try:
                await ctx.guild.edit(verification_level=previous_level, reason=f"Anti-raid: manually unlocked by {ctx.author}")
            except discord.Forbidden:
                await ctx.send(f"{ZWARNING} Couldn't restore verification level automatically — check my permissions.")

        await ctx.send(f"{TICK} Lockdown ended and verification level restored.")

    @antiraid.command(name="trigger", description="Manually trigger raid lockdown right now (for testing or a suspected incoming raid)")
    @commands.has_permissions(administrator=True)
    async def antiraid_trigger(self, ctx):
        config = await self.ensure_config(ctx.guild.id)
        self.raid_active[ctx.guild.id] = True
        await self.trigger_raid_response(ctx.guild, config, [])
        await ctx.send(f"{TICK} Manual lockdown activated.")


async def setup(bot):
    await bot.add_cog(Antiraid(bot))
