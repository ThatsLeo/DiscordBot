"""Copia temporanea di foto, GIF e video dei messaggi, per poterli mostrare nel log se il messaggio
viene cancellato (dopo la cancellazione i link di Discord smettono di funzionare).

I file stanno in data/media_cache/<id messaggio>/ e vengono cancellati dopo MAX_AGE_HOURS ore,
o prima se lo spazio totale supera MAX_TOTAL_MB.
"""
import shutil
import time
from pathlib import Path

import discord

CACHE_DIR = Path(__file__).parent.parent / "data" / "media_cache"
MAX_FILE_MB = 8
MAX_TOTAL_MB = 500
MAX_AGE_HOURS = 6
MEDIA_TYPES = ("image/", "video/")


def is_media(attachment: discord.Attachment) -> bool:
    return (attachment.content_type or "").startswith(MEDIA_TYPES) and attachment.size <= MAX_FILE_MB * 1024 * 1024


def safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[:80] or "file"


async def save(message: discord.Message) -> int:
    """Salva i media del messaggio. Restituisce quanti file sono stati salvati."""
    media = [a for a in message.attachments if is_media(a)]
    if not media:
        return 0
    folder = CACHE_DIR / str(message.id)
    folder.mkdir(parents=True, exist_ok=True)
    saved = 0
    for index, attachment in enumerate(media):
        try:
            await attachment.save(folder / f"{index}_{safe_name(attachment.filename)}")
            saved += 1
        except (discord.HTTPException, OSError):
            pass
    return saved


def get(message_id: int) -> list[Path]:
    folder = CACHE_DIR / str(message_id)
    return sorted(folder.iterdir()) if folder.is_dir() else []


def remove(message_id: int) -> None:
    shutil.rmtree(CACHE_DIR / str(message_id), ignore_errors=True)


def files_for_upload(message_id: int, limit_bytes: int, max_files: int = 10) -> list[discord.File]:
    """File salvati pronti da allegare al log, entro i limiti di Discord (numero e dimensione)."""
    files, total = [], 0
    for path in get(message_id)[:max_files]:
        size = path.stat().st_size
        if total + size > limit_bytes:
            break
        total += size
        files.append(discord.File(path, filename=path.name.split("_", 1)[-1]))
    return files


def cleanup() -> int:
    """Cancella le cartelle troppo vecchie e, se serve, le più vecchie finché si rientra nello spazio massimo."""
    if not CACHE_DIR.is_dir():
        return 0
    now = time.time()
    folders = sorted((p for p in CACHE_DIR.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    removed = 0
    for folder in list(folders):
        if now - folder.stat().st_mtime > MAX_AGE_HOURS * 3600:
            shutil.rmtree(folder, ignore_errors=True)
            folders.remove(folder)
            removed += 1
    total = sum(f.stat().st_size for folder in folders for f in folder.iterdir())
    while folders and total > MAX_TOTAL_MB * 1024 * 1024:
        folder = folders.pop(0)
        total -= sum(f.stat().st_size for f in folder.iterdir())
        shutil.rmtree(folder, ignore_errors=True)
        removed += 1
    return removed
