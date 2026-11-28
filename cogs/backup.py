"""Backup automatico del database, una volta al giorno (ora italiana).

Usa database.backup(): copia in data/bot.db.backup-AAAAMMGG-HHMMSS e tiene solo gli ultimi MAX_BACKUPS.
"""
import datetime

from discord.ext import commands, tasks

from utils import database as db

BACKUP_TIME = datetime.time(hour=3, minute=0, tzinfo=db.TIMEZONE)  # di notte, quando il server è più tranquillo


def list_backups() -> list:
    return sorted(db.DB_PATH.parent.glob(f"{db.DB_PATH.name}.backup-*"))


class Backup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.daily_backup.start()

    def cog_unload(self):
        self.daily_backup.cancel()

    @tasks.loop(time=BACKUP_TIME)
    async def daily_backup(self):
        path = db.backup()
        if path:
            print(f"Backup giornaliero del database: {path.name}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Backup(bot))
