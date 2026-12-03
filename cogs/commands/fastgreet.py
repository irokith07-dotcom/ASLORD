
import discord
from discord.ext import commands
from utils.Tools import is_admin_or_permanent_owner
import aiosqlite
import sqlite3
import asyncio
import os

DB_PATH = "./db/fastgreet.db"

class FastGreet(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        os.makedirs("./db", exist_ok=True)
        self.init_db()

    def init_db(self):
        # one-time, at startup only - fine to be synchronous here
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS greet_channels (
                    guild_id INTEGER,
                    channel_id INTEGER,
                    PRIMARY KEY (guild_id, channel_id)
                )
            """)

    @commands.command(name="fastgreet_add")
    @is_admin_or_permanent_owner()
    async def add_greet_channel(self, ctx, channel: discord.TextChannel):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("""
                INSERT OR IGNORE INTO greet_channels (guild_id, channel_id)
                VALUES (?, ?)
            """, (ctx.guild.id, channel.id))
            await db.commit()
        await ctx.send(f"✅ {channel.mention} added as a greet channel.")

    @commands.command(name="fastgreet_remove")
    @is_admin_or_permanent_owner()
    async def remove_greet_channel(self, ctx, channel: discord.TextChannel):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("""
                DELETE FROM greet_channels WHERE guild_id = ? AND channel_id = ?
            """, (ctx.guild.id, channel.id))
            await db.commit()
        await ctx.send(f"❌ {channel.mention} removed from greet channels.")

    @commands.command(name="fastgreet_list")
    async def list_greet_channels(self, ctx):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("""
                SELECT channel_id FROM greet_channels WHERE guild_id = ?
            """, (ctx.guild.id,)) as cursor:
                rows = await cursor.fetchall()

        if not rows:
            await ctx.send("⚠️ No greet channels configured.")
            return

        channels = [f"<#{cid[0]}>" for cid in rows]
        await ctx.send("📋 Greet Channels: " + ", ".join(channels))

    async def _greet_in(self, channel, member):
        try:
            msg = await channel.send(f"{member.mention} Welcome!")
            await asyncio.sleep(2)
            await msg.delete()
        except discord.HTTPException:
            pass  # missing permissions / message already gone

    @commands.Cog.listener()
    async def on_member_join(self, member):
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("""
                SELECT channel_id FROM greet_channels WHERE guild_id = ?
            """, (member.guild.id,)) as cursor:
                channels = [row[0] for row in await cursor.fetchall()]

        # greet in all channels at once instead of one after another
        tasks = []
        for channel_id in channels:
            channel = self.bot.get_channel(channel_id)
            if channel:
                tasks.append(self._greet_in(channel, member))
        if tasks:
            await asyncio.gather(*tasks)

async def setup(bot):
    await bot.add_cog(FastGreet(bot))
