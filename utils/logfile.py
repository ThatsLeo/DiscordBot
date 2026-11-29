"""Log su file e sorveglianza del ciclo principale.

- setup(): tutto ciò che il bot scrive nel terminale (print, errori, log di discord.py) va ANCHE in
  data/logs/bot.log (5 MB per file, ultimi 3 file), con data e ora. Utile per capire cosa è successo
  quando il terminale non è a portata di mano.
- LoopWatchdog: se il ciclo principale (asyncio) resta bloccato più di BLOCK_SECONDS, scrive nel log dove
  è fermo il codice. Un blocco di oltre 3 secondi fa comparire "L'applicazione non ha risposto" su Discord.
"""
import asyncio
import logging
import re
import sys
import threading
import time
import traceback
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path(__file__).parent.parent / "data" / "logs"
LOG_FILE = LOG_DIR / "bot.log"
MAX_BYTES = 5_000_000
BACKUPS = 3
BLOCK_SECONDS = 2.0

_file_handler: RotatingFileHandler | None = None
ANSI_COLORS = re.compile(r"\x1b\[[0-9;]*m")  # colori del terminale: nel file non servono


class _Tee:
    """Scrive sia nel terminale sia nel file di log (per print e tracce di errore)."""

    def __init__(self, stream):
        self.stream = stream
        self._at_line_start = True

    def write(self, text: str) -> int:
        self.stream.write(text)
        if _file_handler is not None and text:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            out = []
            for piece in text.splitlines(keepends=True):
                out.append((f"{stamp} " if self._at_line_start else "") + piece)
                self._at_line_start = piece.endswith("\n")
            try:
                _file_handler.acquire()
                _file_handler.stream.write(ANSI_COLORS.sub("", "".join(out)))
                _file_handler.stream.flush()
                if _file_handler.shouldRollover(logging.makeLogRecord({"msg": ""})):
                    _file_handler.doRollover()
            except Exception:
                pass
            finally:
                _file_handler.release()
        return len(text)

    def flush(self) -> None:
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def setup() -> Path:
    """Attiva il log su file. Va chiamata una volta, all'avvio."""
    global _file_handler
    if _file_handler is not None:
        return LOG_FILE
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _file_handler = RotatingFileHandler(LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    sys.stdout = _Tee(sys.stdout)
    sys.stderr = _Tee(sys.stderr)  # anche i log di discord.py (scritti su stderr) finiscono nel file
    return LOG_FILE


class LoopWatchdog:
    """Un thread controlla che il ciclo principale "batta" ogni 0,25 s; se è fermo da più di BLOCK_SECONDS
    scrive nel log la traccia del punto in cui è bloccato (una volta per blocco)."""

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.last_beat = time.monotonic()
        self.main_thread_id = threading.get_ident()

    def start(self) -> None:
        self.loop.create_task(self._beat())
        threading.Thread(target=self._watch, daemon=True, name="loop-watchdog").start()

    async def _beat(self) -> None:
        while True:
            self.last_beat = time.monotonic()
            await asyncio.sleep(0.25)

    def _watch(self) -> None:
        reported = False
        while True:
            time.sleep(0.5)
            stuck = time.monotonic() - self.last_beat
            if stuck > BLOCK_SECONDS and not reported:
                frame = sys._current_frames().get(self.main_thread_id)
                stack = "".join(traceback.format_stack(frame)) if frame else "(traccia non disponibile)"
                print(f"ATTENZIONE: ciclo principale bloccato da {stuck:.1f} s (Discord mostrerà "
                      f"\"non ha risposto\"). Il codice è fermo qui:\n{stack}", file=sys.stderr)
                reported = True
            elif stuck <= BLOCK_SECONDS and reported:
                print(f"Ciclo principale sbloccato.", file=sys.stderr)
                reported = False
