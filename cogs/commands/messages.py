
import discord
from utils.emoji import ARROWRED
from discord.ui import LayoutView, TextDisplay, Separator, Container
from discord.ext import commands, tasks
import aiosqlite
from collections import Counter
from datetime import datetime
from utils.config import *

DB_PATH = "db/messages.db"


class MessagesView(LayoutView):
    def __init__(self, member, total, today_count, daily_average, author):
        super().__init__(timeout=None)

        self.add_item(
            Container(
                TextDisplay(f"**Messages Stats for {member.display_name}**"),
                Separator(visible=True),
                TextDisplay(
                    f"**User**: {member.mention}\n\n"
                    f"**Daily Messages**: {daily_average}\n"
                    f"**Today Messages**: {today_count}\n"
                    f"**Total Messages**: {total}\n\n"
                    f"**{ARROWRED}Upgrade Your Experience With [{BRAND_NAME} Noprefix]({serverLink})**"
                ),
            )
        )


class Messages(commands.Cog):
    """Per-user message counters.

    Previously every single message in every server opened a blocking
    ``sqlite3`` connection on the event loop (CREATE TABLE + SELECT + UPDATE +
    fsync'd commit), which stalls the whole bot. Counts are now collected in
    memory and written to the database in one batched transaction every few
    seconds using the async driver.
    """

    def __init__(self, client):
        self.client = client
        self._pending = Counter()      # (guild_id, user_id, date) -> new messages
        self._ready = False
        self.flush_loop.start()

    async def cog_unload(self):
        self.flush_loop.cancel()
        await self._flush()

    async def _ensure_table(self, db):
        if self._ready:
            return
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                guild_id INTEGER,
                user_id INTEGER,
                date TEXT,
                count INTEGER
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_lookup ON messages (guild_id, user_id, date)"
        )
        await db.commit()
        self._ready = True

    async def _flush(self):
        if not self._pending:
            return
        batch, self._pending = self._pending, Counter()
        try:
            async with aiosqlite.connect(DB_PATH) as db:
                await self._ensure_table(db)
                for (guild_id, user_id, date), n in batch.items():
                    cur = await db.execute(
                        "UPDATE messages SET count = count + ? WHERE guild_id = ? AND user_id = ? AND date = ?",
                        (n, guild_id, user_id, date),
                    )
                    if cur.rowcount == 0:
                        await db.execute(
                            "INSERT INTO messages (guild_id, user_id, date, count) VALUES (?, ?, ?, ?)",
                            (guild_id, user_id, date, n),
                        )
                await db.commit()
        except Exception as e:
            # put the counts back so nothing is lost, try again next cycle
            self._pending.update(batch)
            print(f"[messages] flush failed, will retry: {e}")

    @tasks.loop(seconds=10)
    async def flush_loop(self):
        await self._flush()

    @flush_loop.before_loop
    async def _before_flush(self):
        await self.client.wait_until_ready()

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild:
            return
        today = datetime.utcnow().strftime("%Y-%m-%d")
        self._pending[(message.guild.id, message.author.id, today)] += 1

    @commands.command(name="messages", aliases=["msg"])
    async def messages(self, ctx, member: discord.Member = None):
        member = member or ctx.author
        today = datetime.utcnow().strftime("%Y-%m-%d")

        await self._flush()  # make sure the numbers shown are up to date

        async with aiosqlite.connect(DB_PATH) as db:
            await self._ensure_table(db)
            async with db.execute(
                "SELECT date, count FROM messages WHERE guild_id = ? AND user_id = ?",
                (ctx.guild.id, member.id),
            ) as cur:
                data = await cur.fetchall()

        total = sum(row[1] for row in data)
        today_count = sum(row[1] for row in data if row[0] == today)
        unique_days = set(row[0] for row in data)
        daily_average = round(total / len(unique_days), 2) if unique_days else 0

        view = MessagesView(member, total, today_count, daily_average, ctx.author)
        await ctx.send(view=view)


async def setup(client):
    await client.add_cog(Messages(client))
