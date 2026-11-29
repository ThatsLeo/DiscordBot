"""Nome e immagine del bot in un server mentre suona musica.

Quando il bot entra in un vocale per /play prende a caso uno dei capitani di MUSIC_PROFILES: il soprannome nel
server e la sua immagine (file in assets/music/). Quando esce dal vocale torna al soprannome e all'immagine di
prima. Cambiano solo nome e immagine NEL SERVER: quelli veri del bot (Developer Portal) restano uguali.

Il profilo di prima viene salvato anche su disco (data/music_profile/): se il bot si riavvia mentre suona, al
riavvio lo rimette comunque.
"""
import asyncio
import json
import random
import unicodedata
from pathlib import Path

import discord

# Nome del capitano → file della sua immagine in assets/music/ (PNG, JPG, GIF o WEBP).
# Se l'immagine manca il bot cambia solo il nome.
MUSIC_PROFILES = {
    "Kenpachi Zaraki": "Kenpachi Zaraki.webp",
    "Tōshirō Hitsugaya": "Tōshirō Hitsugaya.jpg",
    "Shunsui Kyōraku": "Shunsui Kyōraku.jpg",
    "Byakuya Kuchiki": "Byakuya Kuchiki.webp",
}
MUSIC_NICKNAMES = list(MUSIC_PROFILES)
IMAGES_DIR = Path(__file__).resolve().parent.parent / "assets" / "music"
SAVED_DIR = Path(__file__).resolve().parent.parent / "data" / "music_profile"
EDIT_TIMEOUT = 15  # secondi: se Discord fa aspettare troppo (limite ai cambi d'immagine) si cambia solo il nome


def pick_nickname(current: str | None) -> str:
    """Capitano a caso, diverso da quello attuale (se possibile)."""
    choices = [name for name in MUSIC_NICKNAMES if name != current] or MUSIC_NICKNAMES
    return random.choice(choices)


def profile_image(name: str) -> Path | None:
    """File dell'immagine del capitano `name`, o None se manca."""
    filename = MUSIC_PROFILES.get(name)
    if not filename:
        return None
    for form in ("NFC", "NFD"):  # "ō" può essere scritto in due modi nel nome del file (dipende dal sistema)
        path = IMAGES_DIR / unicodedata.normalize(form, filename)
        if path.is_file():
            return path
    return None


def missing_images() -> list[str]:
    """Capitani senza immagine in assets/music/ (mostrati all'avvio e in /test)."""
    return [name for name in MUSIC_NICKNAMES if profile_image(name) is None]


def is_music_profile_change(member: discord.Member, before_nick: str | None, after_nick: str | None) -> bool:
    """Il cambio di nome/immagine del membro è quello automatico della musica? (il log membri lo ignora)"""
    return member.id == member.guild.me.id and (before_nick in MUSIC_NICKNAMES or after_nick in MUSIC_NICKNAMES)


# --- Profilo di prima (in memoria e su disco) ---

def _saved_paths(guild_id: int) -> tuple[Path, Path]:
    return SAVED_DIR / f"{guild_id}.json", SAVED_DIR / f"{guild_id}.avatar"


def has_saved(guild_id: int) -> bool:
    """Il bot ha in questo momento il profilo della musica (c'è un profilo di prima da rimettere)?"""
    return _saved_paths(guild_id)[0].is_file()


def save_original(guild_id: int, nick: str | None, avatar: bytes | None, image_changed: bool = False) -> None:
    """Salva nome e immagine di prima. `image_changed`: l'immagine attuale del bot NON è quella di prima
    (è di un capitano, o /bot-avatar ne ha scelta una nuova), quindi all'uscita va rimessa."""
    info, image = _saved_paths(guild_id)
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    if avatar is None:
        image.unlink(missing_ok=True)
    else:
        image.write_bytes(avatar)
    info.write_text(json.dumps({"nick": nick, "avatar": avatar is not None, "image_changed": image_changed}),
                    encoding="utf-8")


def load_original(guild_id: int) -> tuple[str | None, bytes | None, bool]:
    """(nome di prima, immagine di prima, l'immagine attuale è diversa da quella di prima)"""
    info, image = _saved_paths(guild_id)
    data = json.loads(info.read_text(encoding="utf-8"))
    avatar = image.read_bytes() if data.get("avatar") and image.is_file() else None
    return data.get("nick"), avatar, bool(data.get("image_changed"))


def update_saved_avatar(guild_id: int, avatar: bytes | None) -> None:
    """/bot-avatar mentre il bot suona: la nuova immagine diventa quella da rimettere all'uscita."""
    nick, _, _ = load_original(guild_id)
    save_original(guild_id, nick, avatar, image_changed=True)


def clear_saved(guild_id: int) -> None:
    for path in _saved_paths(guild_id):
        path.unlink(missing_ok=True)


# --- Cambio e ripristino ---

async def _edit(me: discord.Member, **fields) -> str | None:
    """Modifica il profilo del bot nel server. Se c'è un'immagine e Discord non la accetta (o fa aspettare
    troppo), riprova con il solo nome. Restituisce "all" (tutto cambiato), "nick" (solo il nome) o None."""
    try:
        await asyncio.wait_for(me.edit(**fields), EDIT_TIMEOUT)
        return "all"
    except (discord.HTTPException, asyncio.TimeoutError) as error:
        if "avatar" not in fields:
            print(f"Musica: impossibile cambiare il nome del bot: {error!r}")
            return None
        print(f"Musica: immagine del bot non cambiata ({error!r}), cambio solo il nome")
    try:
        await me.edit(nick=fields.get("nick"))
        return "nick"
    except discord.HTTPException as error:
        print(f"Musica: impossibile cambiare il nome del bot: {error!r}")
        return None


async def apply(guild: discord.Guild, with_image: bool = True) -> str | None:
    """Dà al bot un capitano a caso (nome + immagine). Restituisce il nome scelto, None se non può."""
    me = guild.me
    if not me.guild_permissions.change_nickname:
        print(f"Musica: manca il permesso 'Cambia nickname' al bot in {guild.name}, il nome resta uguale")
        return None
    if not has_saved(guild.id):  # salva com'era prima (solo la prima volta: non il profilo di un capitano)
        avatar = await me.guild_avatar.read() if me.guild_avatar else None
        save_original(guild.id, me.nick, avatar)
    original_nick, original_avatar, image_changed = load_original(guild.id)
    name = pick_nickname(me.nick)
    fields = {"nick": name}
    image = profile_image(name) if with_image else None
    if image:
        fields["avatar"] = image.read_bytes()
    elif image_changed:  # capitano senza immagine: torna l'immagine di prima, non quella del capitano precedente
        fields["avatar"] = original_avatar
    result = await _edit(me, **fields)
    if result == "all" and "avatar" in fields:
        save_original(guild.id, original_nick, original_avatar, image_changed=image is not None)
    return name if result else None


async def restore(guild: discord.Guild) -> None:
    """Rimette il nome e l'immagine che il bot aveva prima della musica."""
    if not has_saved(guild.id):
        return
    nick, avatar, image_changed = load_original(guild.id)
    fields = {"nick": nick}
    if image_changed:  # l'immagine si rimette solo se è cambiata (Discord limita i cambi d'immagine)
        fields["avatar"] = avatar
    me = guild.me
    if await _edit(me, **fields) == "all":  # se l'immagine non è tornata, si riprova alla prossima uscita
        clear_saved(guild.id)
