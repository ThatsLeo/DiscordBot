import logging
from pathlib import Path

import discord
from discord.ext import commands

from config import BOT_TOKEN
from utils import logfile

if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN mancante: impostalo nel file .env")

COGS_DIR = Path(__file__).parent / "cogs"

# Intents.all() richiede tutti e tre i Privileged Gateway Intents attivi nel Developer Portal
# (Presence, Server Members, Message Content)
intents = discord.Intents.all()


class Bot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!",
                        intents=intents,
                        activity=discord.CustomActivity(name="Sta osservando la Soul Society"),
                        status=discord.Status.online
                        )

    async def setup_hook(self):
        logfile.LoopWatchdog(self.loop).start()  # segnala nel log se il bot si blocca (causa di "non ha risposto")
        # Carica automaticamente ogni file .py in cogs/ (esclusi quelli che iniziano con "_")
        for file in sorted(COGS_DIR.glob("*.py")):
            if not file.name.startswith("_"):
                await self.load_extension(f"cogs.{file.stem}")
                print(f"Caricato modulo: {file.stem}")
        synced = await self.tree.sync()
        print(f"Sincronizzati {len(synced)} slash command")

    async def on_ready(self):
        print(f"Connesso come {self.user} (id: {self.user.id})")
        print(f"Presente in {len(self.guilds)} server")


bot = Bot()

if __name__ == "__main__":
    print(f"Log anche nel file: {logfile.setup()}")
    bot.run(BOT_TOKEN, log_level=logging.INFO)
