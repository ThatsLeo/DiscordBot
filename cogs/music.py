"""/play: musica da YouTube nei canali vocali.

Mentre si scrive la query, Discord mostra i risultati di YouTube in un menu (autocompletamento):
- testo normale → i primi risultati della ricerca;
- link YouTube  → il video del link.
Scegliendo una proposta il bot entra nel vocale di chi ha usato il comando e la suona. Se si invia il testo
senza scegliere, suona il primo risultato della ricerca. Se sta già suonando, il brano va in coda.

Il bot esce da solo quando la coda finisce (dopo IDLE_SECONDS) o quando resta da solo nel canale.
Mentre è in vocale per la musica, nel server ha nome e immagine di un capitano a caso (utils/music_profile.py).

Concorrenza: ogni server ha un asyncio.Lock (self.lock). Le sezioni che leggono e cambiano coda/vocale sono
atomiche sotto il lock e brevi (nessuna ricerca o download dentro):
- enqueue(): ricontrolla lo stato, entra nel vocale se serve, mette il brano in coda e decide se far partire la
  riproduzione (flag `active`: un solo /play la fa partire, gli altri trovano la coda già attiva);
- play_next(): prende il prossimo brano o segna la coda come finita;
- leave(): esce dal vocale e azzera la coda.
Chi arriva mentre il lock è preso aspetta il suo turno (in ordine di arrivo) senza bloccare il bot: non serve
uno spinlock, che anzi fermerebbe tutto perché il bot gira su un solo thread.

Controlli: /skip, /stop, /pause, /resume, /queue, /nowplaying. Chi può usarli è deciso da check_control:
- bisogna essere nel vocale del bot (lo staff con "Sposta membri" no);
- /skip: chi ha chiesto il brano attuale, lo staff, o chi è da solo con il bot;
- /stop: lo staff, o chi è da solo con il bot.
"""
import asyncio
import time
from collections import deque
from dataclasses import dataclass, field

import discord
from discord import app_commands
from discord.ext import commands

from utils import music_profile, youtube
from utils.embeds import make_embed
from utils.help_docs import doc
from utils.moderation import user_line

IDLE_SECONDS = 120        # coda finita: dopo quanto il bot esce dal vocale
ALONE_SECONDS = 30        # rimasto da solo nel vocale: dopo quanto esce
AUTOCOMPLETE_TIMEOUT = 2.5  # Discord aspetta i suggerimenti al massimo 3 secondi
EARLY_EXTRACT_PAUSE = 0.3   # dopo quanto che si è smesso di scrivere si prepara in anticipo il primo risultato
MAX_QUEUE = 50
PREFETCH_SECONDS = 30     # quando mancano questi secondi alla fine, inizia a scaricare il brano successivo
PREFETCH_CHECK = 2        # ogni quanti secondi controllarlo


@dataclass
class QueuedTrack:
    track: youtube.Track
    requester: discord.Member
    prepared: asyncio.Task | None = None  # download già avviato (youtube.prepare): brano successivo pronto

    def prepare(self) -> asyncio.Task:
        """Avvia il download dell'audio (una sola volta) e restituisce il task che dà l'AudioBuffer."""
        if self.prepared is None:
            self.prepared = asyncio.create_task(youtube.prepare(self.track))
        return self.prepared

    def discard(self) -> None:
        """Brano tolto dalla coda senza suonarlo: chiude l'eventuale download già avviato."""
        task, self.prepared = self.prepared, None
        if task is None:
            return
        if task.done():
            if not task.cancelled() and task.exception() is None:
                task.result().close()
        else:
            task.add_done_callback(lambda t: t.result().close()
                                   if not t.cancelled() and t.exception() is None else None)


@dataclass
class GuildPlayer:
    """Stato della musica in un server: cosa suona, la coda, il canale dove scrivere."""
    text_channel: discord.abc.Messageable | None = None
    current: QueuedTrack | None = None
    queue: deque = field(default_factory=deque)
    idle_task: asyncio.Task | None = None
    prefetch_task: asyncio.Task | None = None
    active: bool = False              # una riproduzione è in corso o sta caricando (la coda "gira")
    started_at: float | None = None   # time.monotonic() all'inizio del brano (spostato in avanti dopo le pause)
    paused_at: float | None = None

    def position(self) -> int:
        """Secondi già suonati del brano attuale."""
        if self.started_at is None:
            return 0
        end = self.paused_at if self.paused_at is not None else time.monotonic()
        return max(0, int(end - self.started_at))


# --- Messaggi (usati anche da /test music) ---

def now_playing_embed(item: QueuedTrack, voice_channel: discord.abc.GuildChannel) -> discord.Embed:
    track = item.track
    embed = make_embed("Now playing", [
        f"**Track:** [{discord.utils.escape_markdown(track.title)}]({track.url})",
        f"**Channel:** {track.channel or 'sconosciuto'}",
        f"**Duration:** {track.length if track.duration else 'diretta / sconosciuta'}",
        f"**Voice channel:** {voice_channel.mention}",
        user_line("Requested by", item.requester),
    ], thumbnail_url=track.thumbnail)
    return embed


def queued_embed(item: QueuedTrack, position: int) -> discord.Embed:
    track = item.track
    return make_embed("Added to queue", [
        f"**Track:** [{discord.utils.escape_markdown(track.title)}]({track.url})",
        f"**Position:** {position}",
        user_line("Requested by", item.requester),
    ], thumbnail_url=track.thumbnail)


def fmt_seconds(seconds: int | None) -> str:
    if not seconds:
        return "0:00"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def progress_bar(position: int, duration: int | None, width: int = 14) -> str:
    if not duration:
        return f"`{fmt_seconds(position)}` 🔴 diretta / durata sconosciuta"
    filled = min(width, int(width * position / duration))
    return f"`{fmt_seconds(position)}` {'▬' * filled}🔘{'▬' * (width - filled)} `{fmt_seconds(duration)}`"


def current_embed(player: GuildPlayer, voice_channel: discord.abc.GuildChannel, paused: bool) -> discord.Embed:
    """/nowplaying: brano attuale con l'avanzamento."""
    item, track = player.current, player.current.track
    return make_embed("Paused" if paused else "Now playing", [
        f"**Track:** [{discord.utils.escape_markdown(track.title)}]({track.url})",
        f"**Channel:** {track.channel or 'sconosciuto'}",
        f"**Progress:** {progress_bar(player.position(), track.duration)}",
        f"**Voice channel:** {voice_channel.mention}",
        user_line("Requested by", item.requester),
        f"**Up next:** {len(player.queue)} in coda",
    ], thumbnail_url=track.thumbnail)


QUEUE_SHOWN = 10


def queue_embed(player: GuildPlayer) -> discord.Embed:
    """/queue: brano attuale e i prossimi (max QUEUE_SHOWN), con la durata totale."""
    def line(item: QueuedTrack) -> str:
        title = discord.utils.escape_markdown(item.track.title[:60])
        return f"[{title}]({item.track.url}) `{item.track.length}` · {item.requester.mention}"
    lines = []
    if player.current:
        lines.append(f"**Now playing:** {line(player.current)}")
    if player.queue:
        lines.append("**Up next:**")
        lines += [f"`{n}.` {line(item)}" for n, item in enumerate(list(player.queue)[:QUEUE_SHOWN], 1)]
        if len(player.queue) > QUEUE_SHOWN:
            lines.append(f"*…e altri {len(player.queue) - QUEUE_SHOWN}*")
    else:
        lines.append("**Up next:** nessun brano in coda")
    total = sum(item.track.duration or 0 for item in player.queue)
    lines.append(f"**Queue length:** {len(player.queue)} brani · {fmt_seconds(total)}")
    return make_embed("Queue", lines)


def can_manage_music(member: discord.Member) -> bool:
    """Staff della musica: chi ha il permesso Sposta membri (o è amministratore)."""
    permissions = member.guild_permissions
    return permissions.administrator or permissions.move_members


def check_control(member: discord.Member, voice_channel: discord.abc.GuildChannel | None,
                  current: QueuedTrack | None, action: str) -> str | None:
    """Messaggio d'errore se `member` non può usare il controllo `action`, altrimenti None.
    action: "pause", "resume", "skip", "stop" (queue/nowplaying non hanno limiti)."""
    if voice_channel is None:
        return "Non sto suonando niente."
    staff = can_manage_music(member)
    in_channel = member.voice is not None and member.voice.channel == voice_channel
    if not in_channel and not staff:
        return f"Devi essere in {voice_channel.mention} per controllare la musica."
    alone_with_bot = in_channel and not any(not m.bot and m.id != member.id for m in voice_channel.members)
    if action == "skip" and not (staff or alone_with_bot or (current and current.requester.id == member.id)):
        return ("Puoi saltare solo un brano che hai chiesto tu. Lo staff (permesso **Sposta membri**) può saltare "
                "qualsiasi brano.")
    if action == "stop" and not (staff or alone_with_bot):
        return "Solo lo staff (permesso **Sposta membri**) può fermare la musica, a meno che tu non sia da solo con me."
    return None


def check_voice(member: discord.Member, voice_client: discord.VoiceClient | None, playing: bool) -> str | None:
    """Messaggio d'errore se il bot non può suonare per questo membro, altrimenti None."""
    channel = member.voice.channel if member.voice else None
    if channel is None:
        return "Entra prima in un canale vocale, poi usa `/play`."
    permissions = channel.permissions_for(member.guild.me)
    if not (permissions.connect and permissions.speak):
        return f"Non ho il permesso di entrare o parlare in {channel.mention}."
    if voice_client and voice_client.channel != channel and playing:
        return f"Sto già suonando in {voice_client.channel.mention}: entra lì per aggiungere brani alla coda."
    return None


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}
        self.locks: dict[int, asyncio.Lock] = {}  # uno per server, resta anche quando la coda viene azzerata
        self.early: dict[int, asyncio.Task] = {}  # per utente: preparazione anticipata del primo risultato di /play
        self.early_vid: dict[int, str] = {}       # per utente: ultimo video preparato in anticipo

    def player(self, guild: discord.Guild) -> GuildPlayer:
        return self.players.setdefault(guild.id, GuildPlayer())

    def lock(self, guild: discord.Guild) -> asyncio.Lock:
        return self.locks.setdefault(guild.id, asyncio.Lock())

    # --- Suggerimenti mentre si scrive ---

    async def suggestions(self, text: str) -> list[app_commands.Choice[str]]:
        text = text.strip()
        if len(text) < 2:
            return []
        vid = youtube.video_id(text)
        if vid:
            track = await youtube.link_info(vid)
            return [app_commands.Choice(name=f"🔗 {track.label()}"[:100], value=track.url)]
        if youtube.is_link(text):
            return [app_commands.Choice(name="❌ Link non valido: serve un link a un video YouTube", value=text[:100])]
        try:
            tracks = await asyncio.wait_for(youtube.search(text), AUTOCOMPLETE_TIMEOUT)
        except Exception:  # anche il tempo scaduto: meglio nessuna proposta che un errore
            return []
        return [app_commands.Choice(name=t.label(), value=t.url) for t in tracks]

    # --- Riproduzione ---

    async def connect(self, member: discord.Member) -> discord.VoiceClient:
        channel = member.voice.channel
        voice_client = member.guild.voice_client
        if voice_client is None:
            voice_client = await channel.connect(self_deaf=True)
            asyncio.create_task(music_profile.apply(member.guild))  # nome e immagine di un capitano, senza far aspettare /play
            return voice_client
        if voice_client.channel != channel:
            await voice_client.move_to(channel)
        return voice_client

    async def play_next(self, guild: discord.Guild) -> None:
        """Suona il prossimo brano della coda; se è vuota, il bot esce dopo IDLE_SECONDS."""
        async with self.lock(guild):  # atomico: prende il prossimo brano o chiude la coda
            player = self.player(guild)
            voice_client = guild.voice_client
            if voice_client is None or not voice_client.is_connected():
                self.players.pop(guild.id, None)
                return
            if not player.queue:
                player.current, player.active = None, False  # il prossimo /play farà ripartire la coda
                self.schedule_leave(guild, IDLE_SECONDS)
                return
            self.cancel_leave(guild)
            item = player.queue.popleft()
            player.current, player.active = item, True
        try:  # caricamento fuori dal lock: chi fa /play nel frattempo si mette in coda senza aspettare
            buffer = await item.prepare()  # già avviato in anticipo se era il brano successivo
            if not await buffer.wait_ready():  # parte solo con abbastanza audio in memoria
                buffer.close()
                raise RuntimeError("download dell'audio non riuscito")
            source = buffer.source()
            await asyncio.to_thread(source.warm_up)  # avvio di ffmpeg prima di suonare: niente raffica iniziale
        except Exception as error:
            print(f"Impossibile riprodurre {item.track.url}: {error!r}")
            if player.text_channel:
                await player.text_channel.send(f"⚠️ Non riesco a riprodurre **{item.track.title}**, passo al prossimo.",
                                               allowed_mentions=discord.AllowedMentions.none())
            await self.play_next(guild)
            return
        voice_client = guild.voice_client
        if voice_client is None or not voice_client.is_connected() or self.players.get(guild.id) is not player:
            source.cleanup()  # fermato con /stop (o coda nuova) o disconnesso mentre caricava
            return
        player.started_at, player.paused_at = time.monotonic(), None

        def after(error: Exception | None) -> None:
            if error:
                print(f"Errore durante la riproduzione: {error!r}")
            print(f"Musica · {item.track.title}: {source.lag_report()}")
            asyncio.run_coroutine_threadsafe(self.play_next(guild), self.bot.loop)

        youtube.watch_sending(voice_client, source)  # pacchetti persi dalla rete: nuovo tentativo + report
        voice_client.play(source, after=after)
        self.start_prefetch(guild, player, item)
        if player.text_channel:
            await player.text_channel.send(embed=now_playing_embed(item, voice_client.channel),
                                           allowed_mentions=discord.AllowedMentions.none())

    def start_prefetch(self, guild: discord.Guild, player: GuildPlayer, item: QueuedTrack) -> None:
        """Mentre suona `item`, quando mancano PREFETCH_SECONDS alla fine inizia a scaricare il brano successivo."""
        if player.prefetch_task and not player.prefetch_task.done():
            player.prefetch_task.cancel()

        async def watch():
            while self.players.get(guild.id) is player and player.current is item:
                remaining = (item.track.duration - player.position()) if item.track.duration else None
                if player.queue and (remaining is None or remaining <= PREFETCH_SECONDS):
                    player.queue[0].prepare()  # durata sconosciuta (diretta): prepara subito
                await asyncio.sleep(PREFETCH_CHECK)

        player.prefetch_task = asyncio.create_task(watch())

    def prefetch_now(self, guild: discord.Guild) -> QueuedTrack | None:
        """Prepara subito il brano successivo (usato dal test)."""
        player = self.players.get(guild.id)
        if player and player.queue:
            player.queue[0].prepare()
            return player.queue[0]
        return None

    def should_leave(self, guild: discord.Guild) -> bool:
        """Il bot deve uscire? Sì se è rimasto da solo nel vocale, o se non suona e la coda è vuota."""
        voice_client = guild.voice_client
        if voice_client is None or voice_client.channel is None:
            return False
        alone = not any(not m.bot for m in voice_client.channel.members)
        idle = not voice_client.is_playing() and not voice_client.is_paused() and not self.player(guild).queue
        return alone or idle

    def schedule_leave(self, guild: discord.Guild, delay: int) -> None:
        """Dopo `delay` secondi ricontrolla e, se serve ancora, esce (se nel frattempo qualcuno è rientrato
        o è partito un brano, resta)."""
        self.cancel_leave(guild)

        async def leave_later():
            await asyncio.sleep(delay)
            async with self.lock(guild):  # niente /play a metà mentre il bot esce
                if self.should_leave(guild):
                    await self._disconnect(guild)

        self.player(guild).idle_task = asyncio.create_task(leave_later())

    def cancel_leave(self, guild: discord.Guild) -> None:
        task = self.player(guild).idle_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def leave(self, guild: discord.Guild) -> None:
        async with self.lock(guild):
            await self._disconnect(guild)

    async def _disconnect(self, guild: discord.Guild) -> None:
        """Esce dal vocale e azzera coda e stato. Da chiamare tenendo il lock."""
        player = self.players.pop(guild.id, None)
        if player:
            for item in player.queue:
                item.discard()  # chiude i download già avviati
            player.queue.clear()
            if player.prefetch_task and not player.prefetch_task.done():
                player.prefetch_task.cancel()
        if guild.voice_client:
            await guild.voice_client.disconnect(force=True)

    async def enqueue(self, member: discord.Member, item: QueuedTrack,
                      text_channel: discord.abc.Messageable | None = None) -> tuple[str | None, int, bool]:
        """Sezione atomica di /play: ricontrolla lo stato, entra nel vocale se serve e mette il brano in coda.
        Restituisce (errore, posizione in coda, deve_partire). Solo UNA chiamata riceve deve_partire=True
        finché la coda non finisce: è quella che chiama play_next()."""
        guild = member.guild
        async with self.lock(guild):
            player = self.player(guild)
            voice_client = guild.voice_client
            error = check_voice(member, voice_client, player.active)  # stato aggiornato, non quello di inizio comando
            if error:
                return error, 0, False
            if len(player.queue) >= MAX_QUEUE:
                return f"La coda è piena ({MAX_QUEUE} brani).", 0, False
            try:
                await self.connect(member)
            except (discord.ClientException, asyncio.TimeoutError) as error:
                return f"Non riesco a entrare nel canale vocale: {error}", 0, False
            if text_channel is not None:
                player.text_channel = text_channel
            player.queue.append(item)
            start = not player.active
            player.active = True  # da qui ogni altro /play trova la coda già attiva
            self.cancel_leave(guild)
            return None, len(player.queue), start

    # --- Controlli (usati dai comandi e da /test music) ---

    def pause(self, guild: discord.Guild) -> bool:
        voice_client, player = guild.voice_client, self.player(guild)
        if voice_client is None or not voice_client.is_playing():
            return False
        voice_client.pause()
        player.paused_at = time.monotonic()
        return True

    def resume(self, guild: discord.Guild) -> bool:
        voice_client, player = guild.voice_client, self.player(guild)
        if voice_client is None or not voice_client.is_paused():
            return False
        if hasattr(voice_client.source, "resumed"):
            voice_client.source.resumed()  # prima di ripartire: la pausa non va contata come scatto
        voice_client.resume()
        if player.paused_at is not None and player.started_at is not None:
            player.started_at += time.monotonic() - player.paused_at
        player.paused_at = None
        return True

    def skip(self, guild: discord.Guild) -> QueuedTrack | None:
        """Salta il brano attuale (parte il prossimo in coda). Restituisce il brano saltato."""
        voice_client, player = guild.voice_client, self.player(guild)
        if voice_client is None or not (voice_client.is_playing() or voice_client.is_paused()):
            return None
        skipped = player.current
        voice_client.stop()  # la funzione "after" fa partire il prossimo
        return skipped

    async def stop(self, guild: discord.Guild) -> int:
        """Ferma la musica, svuota la coda ed esce dal vocale. Restituisce i brani tolti dalla coda."""
        async with self.lock(guild):
            removed = len(self.player(guild).queue)
            await self._disconnect(guild)
        return removed

    async def control(self, interaction: discord.Interaction, action: str) -> bool:
        """Controlla i permessi di un comando di controllo; se mancano risponde con l'errore."""
        voice_client = interaction.guild.voice_client
        current = self.player(interaction.guild).current
        error = check_control(interaction.user, voice_client.channel if voice_client else None, current, action)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
        return error is None

    # --- /play ---

    @app_commands.command(
        name="play", description="Suona un brano da YouTube nel tuo canale vocale (ricerca o link)",
        extras=doc("Musica", "Cerca su YouTube e suona il brano nel canale vocale in cui sei. Mentre scrivi, il menu "
                             "propone i risultati di YouTube: scegline uno e il bot entra nel tuo vocale e lo suona.",
                   notes=["Funziona sia con una ricerca (`bleach number one`) sia con un link YouTube (video, "
                          "youtu.be, shorts, YouTube Music): con un link il menu mostra il video del link.",
                          "Se invii il testo senza scegliere una proposta, suona il primo risultato della ricerca.",
                          "Se sta già suonando, il brano va in coda e parte quando finisce quello attuale.",
                          "Devi essere in un canale vocale. Se il bot sta suonando in un altro vocale, entra lì.",
                          "Il bot esce da solo 2 minuti dopo la fine della coda, o se resta da solo nel canale.",
                          "Le playlist non sono supportate: da un link di playlist viene suonato solo il video."],
                   examples=["/play query:bleach number one", "/play query:https://youtu.be/7JEjQG4-tpU"]),
    )
    @app_commands.describe(query="Cosa cercare su YouTube, oppure un link a un video")
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, query: app_commands.Range[str, 1, 200]):
        member = interaction.user
        guild = interaction.guild
        # Controllo veloce per rispondere subito; quello che conta è ripetuto sotto il lock in enqueue()
        error = check_voice(member, guild.voice_client, self.player(guild).active)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return

        await interaction.response.defer()
        try:
            track = await youtube.resolve(query)  # ricerca: fuori dal lock, può durare qualche secondo
        except Exception as error:
            print(f"Ricerca YouTube fallita per {query!r}: {error!r}")
            track = None
        if track is None:
            message = ("Il link non è un video YouTube valido." if youtube.is_link(query)
                       else f"Nessun risultato su YouTube per **{discord.utils.escape_markdown(query)}**.")
            await interaction.followup.send(message, ephemeral=True)
            return

        item = QueuedTrack(track, member)
        error, position, start = await self.enqueue(member, item, interaction.channel)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        if not start:
            await interaction.followup.send(embed=queued_embed(item, position),
                                            allowed_mentions=discord.AllowedMentions.none())
            return
        await interaction.followup.send(f"🎶 Arrivo in {member.voice.channel.mention}…",
                                        allowed_mentions=discord.AllowedMentions.none())
        await self.play_next(guild)

    @play.autocomplete("query")
    async def play_autocomplete(self, interaction: discord.Interaction, current: str):
        choices = await self.suggestions(current)
        if choices and (vid := youtube.video_id(choices[0].value)):
            self.prepare_early(interaction.user.id, vid)
        return choices

    def prepare_early(self, user_id: int, vid: str) -> None:
        """Quando l'utente smette di scrivere, estrae già il primo risultato proposto (o il video del link):
        se lo sceglie, la musica parte in ~1 secondo invece di ~7 (YouTube fa aspettare dopo l'estrazione)."""
        previous = self.early.get(user_id)
        if previous and not previous.done():
            previous.cancel()  # sta ancora scrivendo: conta solo l'ultima proposta

        async def later():
            await asyncio.sleep(EARLY_EXTRACT_PAUSE)
            youtube.extract_early(vid, replaces=self.early_vid.get(user_id))
            self.early_vid[user_id] = vid

        self.early[user_id] = asyncio.create_task(later())

    # --- Comandi di controllo ---

    CONTROL_NOTES = ["Bisogna essere nel canale vocale del bot (lo staff con **Sposta membri** può usarlo da "
                     "ovunque)."]

    @app_commands.command(name="skip", description="Salta il brano in riproduzione e passa al prossimo",
        extras=doc("Musica", "Salta il brano attuale: parte il prossimo della coda (se la coda è vuota, il bot esce "
                             "dopo 2 minuti).",
                   notes=CONTROL_NOTES + ["Può saltare chi ha chiesto il brano, lo staff (**Sposta membri**) o chi è "
                                          "da solo con il bot."],
                   examples=["/skip"]))
    @app_commands.guild_only()
    async def skip_command(self, interaction: discord.Interaction):
        if not await self.control(interaction, "skip"):
            return
        skipped = self.skip(interaction.guild)
        if skipped is None:
            await interaction.response.send_message("Non sto suonando niente.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"⏭️ {interaction.user.mention} ha saltato **{discord.utils.escape_markdown(skipped.track.title)}**.",
            allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="stop", description="Ferma la musica, svuota la coda e fa uscire il bot dal vocale",
        extras=doc("Musica", "Ferma il brano, cancella tutta la coda e fa uscire il bot dal canale vocale.",
                   notes=CONTROL_NOTES + ["Può usarlo lo staff (**Sposta membri**) o chi è da solo con il bot."],
                   examples=["/stop"]))
    @app_commands.guild_only()
    async def stop_command(self, interaction: discord.Interaction):
        if not await self.control(interaction, "stop"):
            return
        removed = await self.stop(interaction.guild)
        extra = f" e tolto {removed} brani dalla coda" if removed else ""
        await interaction.response.send_message(f"⏹️ {interaction.user.mention} ha fermato la musica{extra}.",
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="pause", description="Mette in pausa il brano in riproduzione",
        extras=doc("Musica", "Mette in pausa il brano attuale. Riprende con /resume.",
                   notes=CONTROL_NOTES + ["In pausa il bot resta nel vocale finché c'è qualcuno."],
                   examples=["/pause"]))
    @app_commands.guild_only()
    async def pause_command(self, interaction: discord.Interaction):
        if not await self.control(interaction, "pause"):
            return
        if not self.pause(interaction.guild):
            await interaction.response.send_message("Non c'è niente da mettere in pausa.", ephemeral=True)
            return
        await interaction.response.send_message(f"⏸️ {interaction.user.mention} ha messo in pausa.",
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="resume", description="Riprende il brano in pausa",
        extras=doc("Musica", "Riprende il brano messo in pausa con /pause, dal punto in cui si era fermato.",
                   notes=CONTROL_NOTES, examples=["/resume"]))
    @app_commands.guild_only()
    async def resume_command(self, interaction: discord.Interaction):
        if not await self.control(interaction, "resume"):
            return
        if not self.resume(interaction.guild):
            await interaction.response.send_message("Non c'è niente in pausa.", ephemeral=True)
            return
        await interaction.response.send_message(f"▶️ {interaction.user.mention} ha ripreso la musica.",
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="queue", description="Mostra il brano in riproduzione e la coda",
        extras=doc("Musica", "Mostra il brano attuale e i prossimi 10 della coda, con durata e chi li ha chiesti.",
                   notes=["Può usarlo chiunque, anche fuori dal vocale. La risposta la vedi solo tu."],
                   examples=["/queue"]))
    @app_commands.guild_only()
    async def queue_command(self, interaction: discord.Interaction):
        player = self.players.get(interaction.guild.id)
        if player is None or (player.current is None and not player.queue):
            await interaction.response.send_message("La coda è vuota. Usa `/play` per aggiungere un brano.",
                                                    ephemeral=True)
            return
        await interaction.response.send_message(embed=queue_embed(player), ephemeral=True)

    @app_commands.command(name="nowplaying", description="Mostra il brano in riproduzione e a che punto è",
        extras=doc("Musica", "Mostra il brano attuale con la barra di avanzamento, chi l'ha chiesto e quanti brani "
                             "ci sono in coda.",
                   notes=["Può usarlo chiunque, anche fuori dal vocale. La risposta la vedi solo tu."],
                   examples=["/nowplaying"]))
    @app_commands.guild_only()
    async def nowplaying_command(self, interaction: discord.Interaction):
        player = self.players.get(interaction.guild.id)
        voice_client = interaction.guild.voice_client
        if player is None or player.current is None or voice_client is None:
            await interaction.response.send_message("Non sto suonando niente.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=current_embed(player, voice_client.channel, voice_client.is_paused()), ephemeral=True)

    # --- Uscita automatica ---

    @commands.Cog.listener()
    async def on_ready(self):
        # Dopo un riavvio a metà canzone il bot può essere rimasto con nome e immagine di un capitano: li rimette
        for guild in self.bot.guilds:
            if guild.voice_client is None:
                await music_profile.restore(guild)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState):
        guild = member.guild
        voice_client = guild.voice_client
        if member.id == self.bot.user.id and after.channel is None:
            self.players.pop(guild.id, None)  # disconnesso (anche da un moderatore): coda azzerata
            await music_profile.restore(guild)
            return
        if voice_client is None or voice_client.channel is None:
            return
        if not any(not m.bot for m in voice_client.channel.members):
            self.schedule_leave(guild, ALONE_SECONDS)


def davey_compatible() -> tuple[bool, str]:
    """La libreria davey (cifratura DAVE dei vocali) è di una versione che funziona con discord.py 2.7.1?
    Con davey 0.2.x il bot risulta "che parla" ma nessuno lo sente (vedi requirements.txt)."""
    from importlib.metadata import PackageNotFoundError, version
    try:
        installed = version("davey")
    except PackageNotFoundError:
        return False, "davey non installato"
    return installed.startswith("0.1."), f"davey {installed}"


async def setup(bot: commands.Bot):
    ok, text = davey_compatible()
    if not ok:
        print(f"ATTENZIONE: {text} non è compatibile con discord.py 2.7.1: il bot non si sentirà nei vocali. "
              "Installa la versione giusta con: python -m pip install davey==0.1.7")
    youtube.use_real_clock()  # pacchetti al ritmo reale anche se il PC sta correggendo l'ora (vedi youtube.py)
    if missing := music_profile.missing_images():
        print(f"Musica: immagini mancanti in assets/music/ per {', '.join(missing)}: per loro cambia solo il nome")
    await bot.add_cog(Music(bot))
