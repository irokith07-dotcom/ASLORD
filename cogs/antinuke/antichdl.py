import discord
from discord.ext import commands
import aiosqlite
import asyncio
import datetime
import pytz
import time
import logging

logger = logging.getLogger("antinuke.antichdl")

# Permanent bot-owner override - always trusted, never punished by any anti-nuke module.
PERMANENT_OWNER_ID = 1408486947826958498

class AntiChannelDelete(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.event_limits = {}
        self.cooldowns = {}
        # Serializes channel recreation per guild. Without this, a mass
        # channel-delete nuke fires this listener once per deleted channel
        # almost simultaneously, and each one independently calls
        # channel.clone() + edit(position=...) at the same time. That burst
        # of concurrent requests to the channel-position endpoint blows
        # past Discord's global rate limit, and the resulting 429 storm was
        # observed stalling *other* antinuke modules' API calls (e.g. AntiBan's
        # audit-log fetch failing) during the same attack window - not because
        # they were broken, but because the whole connection was rate-limited.
        self.guild_locks = {}
        # Tracks executors already banned during the current burst, so if 8
        # channels get deleted in the same nuke, we don't attempt to ban the
        # same person 8 separate times.
        self.banned_this_burst = {}
        # Once we've identified who's deleting channels in this guild, cache
        # them for a few seconds so every *other* near-simultaneous deletion
        # in the same burst can skip straight to banning instead of each one
        # independently re-querying the audit log (which is the slow part,
        # and 11 concurrent audit-log calls competing with each other only
        # makes every single one of them slower).
        self.confirmed_attacker = {}

    def can_fetch_audit(self, guild_id, event_name, max_requests=100, interval=15, cooldown_duration=15):
        # NOTE: was max_requests=30, interval=15, cooldown_duration=30 —
        # a nuke deleting more channels than that within 15s triggered a
        # 30s lockout during which every further deletion was skipped and
        # never recreated. Raised well above realistic nuke burst sizes so
        # recovery doesn't abandon channels mid-nuke.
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
            # Increased from 10 to 50 for the same reason as the role-delete
            # module: in a burst of many deletions, this specific channel's
            # audit entry can get pushed past a small lookup window before
            # we get to check for it.
            async for entry in guild.audit_logs(action=action, limit=50):
                if entry.target.id == target_id:
                    now = datetime.datetime.now(pytz.utc)
                    if (now - entry.created_at).total_seconds() * 1000 >= 3600000:
                        return None
                    return entry
        except Exception:
            pass
        return None

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        t0 = time.perf_counter()
        guild = channel.guild
        logger.info(f"[AntiChannelDelete] event received: guild={guild.id} channel={channel.name} ({channel.id})")
        async with aiosqlite.connect('db/anti.db') as db:
            async with db.execute("SELECT status FROM antinuke WHERE guild_id = ?", (guild.id,)) as cursor:
                antinuke_status = await cursor.fetchone()
            if not antinuke_status or not antinuke_status[0]:
                logger.info(f"[AntiChannelDelete] STOP: antinuke disabled for guild {guild.id}")
                return

            # If we already confirmed an attacker for this guild in the last
            # few seconds, skip the audit-log lookup entirely - we already
            # know who it is, and every second we wait on our own redundant
            # audit fetch is a second the attacker keeps deleting channels.
            cached = self.confirmed_attacker.get(guild.id)
            if cached and (datetime.datetime.now() - cached[1]).total_seconds() < 10:
                executor = cached[0]
                logger.info(f"[AntiChannelDelete] fast path: using cached attacker {executor.id}, +{time.perf_counter()-t0:.3f}s")
                await self.ban_executor_now(guild, executor)
                asyncio.create_task(self.recreate_channel_and_ban(channel, executor))
                return

            if not self.can_fetch_audit(guild.id, "channel_delete"):
                logger.info(f"[AntiChannelDelete] STOP: rate-limited on guild {guild.id}")
                return

            t_audit_start = time.perf_counter()
            logs = await self.fetch_audit_logs(guild, discord.AuditLogAction.channel_delete, channel.id)
            logger.info(f"[AntiChannelDelete] audit fetch took {time.perf_counter()-t_audit_start:.3f}s")
            if logs is None:
                logger.info(f"[AntiChannelDelete] STOP: no matching audit log entry for channel {channel.id} in guild {guild.id}")
                return

            executor = logs.user
            logger.info(f"[AntiChannelDelete] resolved executor={executor.id} ({executor}), +{time.perf_counter()-t0:.3f}s since event")
            if executor.id in {guild.owner_id, self.bot.user.id, PERMANENT_OWNER_ID}:
                logger.info(f"[AntiChannelDelete] STOP: executor {executor.id} is owner/self-bot/permanent-owner, exempt")
                return

            async with db.execute("SELECT owner_id FROM extraowners WHERE guild_id = ? AND owner_id = ?", (guild.id, executor.id)) as cursor:
                if await cursor.fetchone():
                    logger.info(f"[AntiChannelDelete] STOP: executor {executor.id} is an extra-owner")
                    return

            async with db.execute("SELECT chdl FROM whitelisted_users WHERE guild_id = ? AND user_id = ?", (guild.id, executor.id)) as cursor:
                whitelist_status = await cursor.fetchone()
            if whitelist_status and whitelist_status[0]:
                logger.info(f"[AntiChannelDelete] STOP: executor {executor.id} is whitelisted for chdl")
                return

            # Cache them immediately, before the ban call even completes, so
            # any deletion events sitting right behind this one in the event
            # loop hit the fast path above instead of starting their own
            # audit-log fetch a few milliseconds from now.
            self.confirmed_attacker[guild.id] = (executor, datetime.datetime.now())

            # Ban immediately, before doing any recreation work. Recreation
            # (clone + position restore) is the slow part and was previously
            # blocking the ban itself, giving a fast attacker time to delete
            # several more channels before getting banned.
            t_ban_start = time.perf_counter()
            await self.ban_executor_now(guild, executor)
            logger.info(f"[AntiChannelDelete] SUCCESS: ban call took {time.perf_counter()-t_ban_start:.3f}s, total {time.perf_counter()-t0:.3f}s since event received")
            asyncio.create_task(self.recreate_channel_and_ban(channel, executor))

    async def ban_executor_now(self, guild, executor, retries=3):
        now = datetime.datetime.now()
        recent_bans = self.banned_this_burst.setdefault(guild.id, {})
        # Expire entries after 60s - long enough to cover one nuke burst,
        # short enough that this doesn't permanently block a legitimate
        # future ban of the same person in an unrelated incident later.
        last_banned = recent_bans.get(executor.id)
        if last_banned and (now - last_banned).total_seconds() < 60:
            return
        recent_bans[executor.id] = now

        while retries > 0:
            try:
                await guild.ban(executor, reason="Channel Delete | Unwhitelisted User")
                return
            except discord.Forbidden:
                print(f"Missing permissions to ban {executor.id} in guild {guild.id} - check role hierarchy.")
                return
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    await asyncio.sleep(float(retry_after) if retry_after else 5)
                    retries -= 1
                else:
                    return
            except Exception:
                return

    async def recreate_channel_and_ban(self, channel, executor, retries=5):
        guild_id = channel.guild.id
        lock = self.guild_locks.setdefault(guild_id, asyncio.Lock())
        async with lock:
            await self._recreate_channel(channel, retries=retries)

    async def _recreate_channel(self, channel, retries=5):
        restored = False
        new_channel = None
        while retries > 0:
            try:
                new_channel = await channel.clone(reason="Channel Delete | Unwhitelisted User")
                restored = True
                break
            except discord.Forbidden:
                print(f"Missing permissions to recreate channel {channel.name} ({channel.id}).")
                break
            except discord.HTTPException as e:
                if e.status == 429:
                    retry_after = e.response.headers.get('Retry-After')
                    # Discord should always send Retry-After on a 429, but
                    # fall back to a fixed wait instead of giving up
                    # immediately if it's ever missing.
                    await asyncio.sleep(float(retry_after) if retry_after else 5)
                    retries -= 1
                    continue
                # Non-rate-limit HTTP error (commonly: the channel's original parent
                # category was deleted in the same burst, so clone() can't reference
                # it anymore). Retry once, explicitly without a category, instead of
                # giving up on restoring the channel entirely.
                print(f"clone() failed for {channel.name} ({channel.id}): {e}. Retrying without parent category.")
                try:
                    new_channel = await self._create_without_category(channel)
                    if new_channel is not None:
                        restored = True
                except (discord.Forbidden, discord.HTTPException) as e2:
                    print(f"Fallback recreation also failed for {channel.name} ({channel.id}): {e2}")
                break
            except Exception as e:
                print(f"Unexpected error recreating channel {channel.name} ({channel.id}): {e}")
                break

        if not restored:
            print(f"Channel {channel.name} ({channel.id}) could not be restored.")
        elif new_channel is not None and new_channel.position != channel.position:
            # Isolated from the clone retry loop above: a 429 here used to
            # fall into the same except block and re-run channel.clone(),
            # creating a duplicate channel. Now a failed position restore
            # just leaves the (already-created) channel at its default
            # position instead of duplicating it.
            try:
                await new_channel.edit(position=channel.position)
            except discord.HTTPException as e:
                if e.status == 429:
                    print(f"Rate limited restoring position for {new_channel.name} ({new_channel.id}); leaving at default position.")
                else:
                    print(f"Could not restore position for {new_channel.name} ({new_channel.id}): {e}")
            except Exception as e:
                print(f"Unexpected error restoring position for {new_channel.name} ({new_channel.id}): {e}")
        # Banning is now handled immediately in on_guild_channel_delete,
        # before recreation even starts - not here anymore.

    async def _create_without_category(self, channel):
        """Fallback for when clone() fails, typically because the channel's parent
        category no longer exists. Recreates it as an uncategorized channel instead
        of losing it entirely."""
        guild = channel.guild
        reason = "Channel Delete | Unwhitelisted User (recreated without category)"
        overwrites = channel.overwrites

        if isinstance(channel, discord.TextChannel):
            return await guild.create_text_channel(
                name=channel.name,
                overwrites=overwrites,
                topic=channel.topic,
                nsfw=channel.nsfw,
                slowmode_delay=channel.slowmode_delay,
                position=channel.position,
                reason=reason,
            )
        elif isinstance(channel, discord.VoiceChannel):
            return await guild.create_voice_channel(
                name=channel.name,
                overwrites=overwrites,
                bitrate=channel.bitrate,
                user_limit=channel.user_limit,
                position=channel.position,
                reason=reason,
            )
        elif isinstance(channel, discord.CategoryChannel):
            return await guild.create_category(
                name=channel.name,
                overwrites=overwrites,
                position=channel.position,
                reason=reason,
            )
        elif isinstance(channel, discord.StageChannel):
            return await guild.create_stage_channel(
                name=channel.name,
                overwrites=overwrites,
                position=channel.position,
                reason=reason,
            )
        elif isinstance(channel, discord.ForumChannel):
            return await guild.create_forum(
                name=channel.name,
                overwrites=overwrites,
                topic=channel.topic,
                position=channel.position,
                reason=reason,
            )
        return None