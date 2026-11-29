"""Ricerca su YouTube e audio da riprodurre nei vocali (usato da cogs/music.py).

- search(testo)        → primi risultati di YouTube per una ricerca in linguaggio naturale
- video_id(link)       → ID del video se il testo è un link YouTube (watch, youtu.be, shorts, music), altrimenti None
- link_info(link)      → titolo e canale di un link, veloce (per i suggerimenti mentre si scrive)
- prepare(track)       → inizia a scaricare l'audio in un buffer in memoria (AudioBuffer); usato anche per
                         preparare in anticipo il brano successivo
- audio_source(track)  → audio pronto per Discord: buffer pieno a sufficienza, poi ffmpeg lo converte.
                         (ffmpeg non può leggere direttamente il link dello stream: YouTube lo blocca con errore
                         403, mentre yt-dlp scarica a blocchi come un browser)

Servono: yt-dlp (libreria Python), ffmpeg e un motore JavaScript (Node.js o Deno) installati sul computer.
yt-dlp lavora in modo bloccante: qui viene sempre eseguito in un thread separato, così il bot non si ferma.
"""
import asyncio
import json
import re
import select
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import aiohttp
import discord
import yt_dlp

SEARCH_RESULTS = 5          # risultati proposti mentre si scrive (Discord ne mostra al massimo 25)
SEARCH_TIMEOUT = 2.0        # tempo massimo della ricerca veloce prima di usare yt-dlp
EXTRACT_KEEP_SECONDS = 1800 # per quanto si tengono i dati di un video estratto in anticipo (lo stream dura ore)
MAX_EARLY_EXTRACTIONS = 2   # estrazioni anticipate contemporanee (mentre si sceglie nel menu di /play)
CACHE_SECONDS = 600         # per quanto si ricordano i risultati di una ricerca
FFMPEG_OPTIONS = "-vn"      # solo audio
START_BUFFER_SECONDS = 2    # secondi di audio scaricati prima di iniziare a suonare
MIN_START_BYTES = 64_000    # minimo di dati prima di iniziare (anche se il bitrate è basso)
MAX_AHEAD_MB = 64           # massimo di audio non ancora suonato tenuto in memoria
CHUNK_SIZE = 64 * 1024      # dimensione di un blocco letto da yt-dlp
WARM_PACKETS = 50           # pacchetti (da 20 ms) convertiti prima di iniziare a suonare
BITRATE_KBPS = 128          # qualità dell'audio mandato a Discord (kbit/s). 64 provato: peggio, scatti uguali
SEND_WAIT_MS = 15            # se la rete è occupata, quanto aspettare per mandare un pacchetto prima di perderlo
LAG_MS = 60                 # un pacchetto chiesto con più di questo ritardo (normale: 20 ms) è uno scatto lato bot

YDL_BASE = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "js_runtimes": {"node": {}, "deno": {}}}  # motore JS necessario a yt-dlp per YouTube
YDL_SEARCH = YDL_BASE | {"extract_flat": "in_playlist"}
YDL_STREAM = YDL_BASE | {"format": "bestaudio/best"}

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


@dataclass
class Track:
    id: str
    title: str
    channel: str | None = None
    duration: int | None = None  # secondi (None se sconosciuta o diretta)

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"

    @property
    def thumbnail(self) -> str:
        return f"https://i.ytimg.com/vi/{self.id}/hqdefault.jpg"

    @property
    def length(self) -> str:
        if not self.duration:
            return "?"
        minutes, seconds = divmod(int(self.duration), 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"

    def label(self) -> str:
        """Testo della proposta nel menu di /play (Discord: max 100 caratteri)."""
        extra = " · ".join(part for part in (self.channel, self.length if self.duration else None) if part)
        suffix = f" — {extra}" if extra else ""
        title = self.title if len(self.title) + len(suffix) <= 100 else self.title[:97 - len(suffix)] + "…"
        return (title + suffix)[:100]


def video_id(text: str) -> str | None:
    """ID del video se `text` è un link a un video YouTube, altrimenti None."""
    text = text.strip()
    if not text.startswith(("http://", "https://")):
        text = "https://" + text if text.split("/")[0] in YOUTUBE_HOSTS else text
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    if parsed.hostname not in YOUTUBE_HOSTS:
        return None
    if parsed.hostname == "youtu.be":
        candidate = parsed.path.lstrip("/").split("/")[0]
    elif parsed.path.startswith(("/shorts/", "/live/", "/embed/")):
        candidate = parsed.path.split("/")[2] if len(parsed.path.split("/")) > 2 else ""
    else:
        candidate = parse_qs(parsed.query).get("v", [""])[0]
    return candidate if VIDEO_ID.match(candidate) else None


def is_link(text: str) -> bool:
    text = text.strip()
    return text.startswith(("http://", "https://", "www.")) or text.split("/")[0] in YOUTUBE_HOSTS


# --- Ricerca (con memoria: Discord chiede i suggerimenti a ogni lettera scritta) ---

_cache: dict[str, tuple[float, list[Track]]] = {}


def _search_blocking(query: str, limit: int) -> list[Track]:
    with yt_dlp.YoutubeDL(YDL_SEARCH) as ydl:
        result = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    tracks = []
    for entry in result.get("entries") or []:
        if entry and entry.get("id") and VIDEO_ID.match(entry["id"]):
            tracks.append(Track(entry["id"], entry.get("title") or "Senza titolo",
                                entry.get("channel") or entry.get("uploader"), entry.get("duration")))
    return tracks


# Ricerca veloce: la stessa richiesta che fa il sito di YouTube (~0,4 s, contro ~0,7 s di yt-dlp).
# Se YouTube cambia formato e non trova nulla, si usa yt-dlp.
SEARCH_URL = "https://www.youtube.com/youtubei/v1/search?prettyPrint=false"
SEARCH_CONTEXT = {"client": {"clientName": "WEB", "clientVersion": "2.20251120.01.00", "hl": "it", "gl": "IT"}}
SEARCH_ONLY_VIDEOS = "EgIQAQ%3D%3D"  # filtro "solo video"
_session: aiohttp.ClientSession | None = None


def _video_renderers(data):
    if isinstance(data, dict):
        if "videoRenderer" in data:
            yield data["videoRenderer"]
        for value in data.values():
            yield from _video_renderers(value)
    elif isinstance(data, list):
        for value in data:
            yield from _video_renderers(value)


def _seconds(text: str | None) -> int | None:
    """"3:36" o "1:02:03" → secondi."""
    try:
        total = 0
        for part in (text or "").split(":"):
            total = total * 60 + int(part)
        return total or None
    except ValueError:
        return None


def parse_search(data: dict, limit: int) -> list[Track]:
    """Risultati della ricerca veloce di YouTube → Track."""
    tracks = []
    for video in _video_renderers(data):
        vid = video.get("videoId")
        if not vid or not VIDEO_ID.match(vid):
            continue
        title = "".join(run.get("text", "") for run in video.get("title", {}).get("runs", [])) or "Senza titolo"
        owner = (video.get("ownerText") or video.get("longBylineText") or {}).get("runs") or [{}]
        tracks.append(Track(vid, title, owner[0].get("text"), _seconds((video.get("lengthText") or {}).get("simpleText"))))
        if len(tracks) >= limit:
            break
    return tracks


async def _search_fast(query: str, limit: int) -> list[Track]:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=SEARCH_TIMEOUT))
    payload = {"context": SEARCH_CONTEXT, "query": query, "params": SEARCH_ONLY_VIDEOS}
    async with _session.post(SEARCH_URL, json=payload) as response:
        response.raise_for_status()
        return parse_search(await response.json(), limit)


async def search(query: str, limit: int = SEARCH_RESULTS) -> list[Track]:
    key = f"{limit}:{query.strip().lower()}"
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        tracks = await _search_fast(query.strip(), limit)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        tracks = []
    if not tracks:
        tracks = await asyncio.to_thread(_search_blocking, query.strip(), limit)
    _cache[key] = (time.monotonic(), tracks)
    if len(_cache) > 200:  # tiene la memoria piccola
        for old in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
            _cache.pop(old, None)
    return tracks


async def link_info(vid: str) -> Track:
    """Titolo e canale di un video, in meno di un secondo (oEmbed di YouTube). Senza durata."""
    url = f"https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v={vid}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as session:
            async with session.get(url) as response:
                if response.status == 200:
                    data = await response.json()
                    return Track(vid, data.get("title") or "Video YouTube", data.get("author_name"))
    except (aiohttp.ClientError, asyncio.TimeoutError):
        pass
    return Track(vid, "Video YouTube")


# --- Audio ---

def _extract_blocking(url: str) -> dict:
    with yt_dlp.YoutubeDL(YDL_STREAM) as ydl:
        return ydl.sanitize_info(ydl.extract_info(url, download=False))


async def resolve(text: str) -> Track | None:
    """Da un testo di /play a un video: link → quel video, ricerca → primo risultato."""
    vid = video_id(text)
    if vid:
        return await link_info(vid)
    if is_link(text):
        return None  # link non YouTube o non a un video
    results = await search(text, 1)
    return results[0] if results else None


class AudioBuffer:
    """Audio di un brano scaricato a blocchi in memoria, prima e durante la riproduzione.

    Un processo yt-dlp scarica l'audio; un thread ("downloader") legge i blocchi e li mette in coda in memoria.
    Il brano parte solo quando il buffer contiene START_BUFFER_SECONDS di audio (o il brano intero): così
    ffmpeg legge sempre da memoria e i rallentamenti della rete non arrivano a Discord (prima, ogni attesa
    faceva "recuperare" il riproduttore con raffiche di pacchetti, cioè scatti).
    I blocchi già passati a ffmpeg vengono liberati; se in memoria ci sono più di MAX_AHEAD_MB non ancora
    suonati, il download si ferma finché non si libera spazio."""

    def __init__(self, info: dict):
        bitrate = info.get("abr") or info.get("tbr") or 160  # kbit/s
        self.start_bytes = max(MIN_START_BYTES, int(bitrate * 125 * START_BUFFER_SECONDS))
        self.chunks: deque[bytes] = deque()
        self.buffered = 0          # byte in memoria non ancora passati a ffmpeg
        self.downloaded = 0        # byte scaricati in totale
        self.done = False          # download finito (o fallito)
        self.closed = False
        self.ready = threading.Event()  # abbastanza dati per iniziare
        self.cond = threading.Condition()
        self.started_at = time.monotonic()
        self.ready_after: float | None = None
        self.process = subprocess.Popen(
            [sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--load-info-json", "-",
             "-f", "bestaudio/best", "-o", "-"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        self.process.stdin.write(json.dumps(info).encode("utf-8"))  # dati del video già estratti: niente file
        self.process.stdin.close()
        threading.Thread(target=self._download, daemon=True, name="music-download").start()

    def _download(self) -> None:
        try:
            while not self.closed:
                block = self.process.stdout.read(CHUNK_SIZE)
                if not block:
                    break
                with self.cond:
                    while self.buffered > MAX_AHEAD_MB * 1_000_000 and not self.closed:
                        self.cond.wait()  # troppo in anticipo: aspetta che ffmpeg consumi
                    self.chunks.append(block)
                    self.buffered += len(block)
                    self.downloaded += len(block)
                    self.cond.notify_all()
                if self.downloaded >= self.start_bytes:
                    self._mark_ready()
        except Exception:  # download interrotto (stop/skip) o programma in chiusura
            pass
        finally:
            with self.cond:
                self.done = True
                self.cond.notify_all()
            self._mark_ready()

    def _mark_ready(self) -> None:
        if not self.ready.is_set():
            self.ready_after = time.monotonic() - self.started_at
            self.ready.set()

    async def wait_ready(self, timeout: float = 60) -> bool:
        """Aspetta il buffer iniziale. False se non arriva nulla (errore o tempo scaduto)."""
        await asyncio.to_thread(self.ready.wait, timeout)
        return self.downloaded > 0

    def source(self) -> "BufferedAudio":
        return BufferedAudio(self)

    def next_block(self) -> bytes | None:
        """Prossimo blocco per ffmpeg (aspetta se il download è indietro). None = finito."""
        with self.cond:
            while not self.chunks and not self.done and not self.closed:
                self.cond.wait(1)
            if not self.chunks or self.closed:
                return None
            block = self.chunks.popleft()
            self.buffered -= len(block)
            self.cond.notify_all()
            return block

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.chunks.clear()
            self.cond.notify_all()
        if self.process.poll() is None:
            self.process.kill()


# --- Orologio del riproduttore ---
# discord.py decide quando mandare ogni pacchetto (ogni 20 ms) con time.perf_counter(). Su Linux quell'orologio
# viene rallentato o accelerato dal servizio dell'ora (chrony/NTP) mentre corregge un orario sbagliato: con il PC
# avanti di 30 minuti andava più lento dell'8,3%, il bot mandava ~46 pacchetti al secondo invece di 50 e chi
# ascoltava restava senza audio ogni tanto ("buffering"). L'orologio RAW non viene mai corretto: va al ritmo vero.
RAW_CLOCK = getattr(time, "CLOCK_MONOTONIC_RAW", None)


def real_time() -> float:
    """Secondi al ritmo reale (non rallentati dalle correzioni dell'ora del sistema)."""
    return time.clock_gettime(RAW_CLOCK) if RAW_CLOCK is not None else time.perf_counter()


def clock_drift(seconds: float = 2.0) -> float:
    """Quanto l'orologio del sistema va più lento (<0) o veloce (>0) di quello reale, in %. Bloccante."""
    system, real = time.perf_counter(), real_time()
    time.sleep(seconds)
    return ((time.perf_counter() - system) / (real_time() - real) - 1) * 100


def real_sleep(seconds: float) -> None:
    """Aspetta `seconds` al ritmo reale (anche time.sleep viene rallentato con l'orologio del sistema)."""
    end = real_time() + seconds
    while (left := end - real_time()) > 0:
        time.sleep(left * 0.85 if left > 0.002 else left)  # a piccoli passi, senza superare la scadenza


class _PlayerClock:
    """Sostituisce il modulo `time` dentro discord.player: perf_counter e sleep al ritmo reale."""
    perf_counter = staticmethod(real_time)
    sleep = staticmethod(real_sleep)


def use_real_clock() -> bool:
    """Fa mandare i pacchetti a discord.py al ritmo reale. True se attivo (Linux/macOS; su Windows non serve)."""
    if RAW_CLOCK is None:
        return False
    discord.player.time = _PlayerClock
    return True


class FfmpegLog:
    """Riceve i messaggi di ffmpeg (discord.py glieli passa con write()) e li scrive nel log, riga per riga.
    Ignora quelli dopo /stop o /skip (ffmpeg chiuso apposta)."""

    def __init__(self, buffer: "AudioBuffer"):
        self.buffer = buffer
        self.pending = b""

    def write(self, data: bytes) -> None:
        self.pending += data
        *lines, self.pending = self.pending.split(b"\n")
        for line in lines:
            text = line.decode("utf-8", "replace").strip()
            if text and not self.buffer.closed:
                print(f"Musica · avviso di ffmpeg: {text}")


class BufferedAudio(discord.FFmpegOpusAudio):
    """ffmpeg che legge l'audio dal buffer in memoria (un thread "feeder" gli passa i blocchi)."""

    def __init__(self, buffer: AudioBuffer):
        self.buffer = buffer
        self.warmed: deque[bytes] = deque()
        # Misura degli scatti: se il bot chiede/riceve i pacchetti in ritardo, lo scatto nasce nel bot;
        # se qui è tutto regolare ma si sente a scatti, il problema è nella rete (bot → Discord → chi ascolta).
        self.last_read: float | None = None
        self.late = 0              # pacchetti chiesti in ritardo dal riproduttore di discord.py
        self.worst_late = 0.0
        self.slow = 0              # pacchetti che ffmpeg ha dato in ritardo
        self.worst_slow = 0.0
        self.packets = 0
        self.worst_gap = 0.0       # attesa più lunga tra due pacchetti (normale: ~20 ms)
        self.first_read: tuple[float, float] | None = None  # (orologio reale, orologio del sistema) al primo pacchetto
        self.send_retried = 0      # pacchetti mandati al secondo tentativo (rete occupata un attimo)
        self.send_dropped = 0      # pacchetti persi: la rete del computer non li ha accettati
        self.unencrypted = 0       # pacchetti mandati senza cifratura E2EE (Discord li scarta)
        # Gli avvisi di ffmpeg (dati rovinati, ecc.: possibili scatti) vanno nel log; quelli dopo stop/skip no
        super().__init__("pipe:0", options=FFMPEG_OPTIONS, bitrate=BITRATE_KBPS, stderr=FfmpegLog(buffer))

    def warm_up(self, packets: int = WARM_PACKETS) -> None:
        """Converte in anticipo i primi pacchetti (1 secondo): l'avvio di ffmpeg (~100 ms) avviene prima che
        Discord inizi a suonare, così il riproduttore non deve "recuperare" con una raffica all'inizio.
        Bloccante: va chiamato in un thread."""
        for _ in range(packets):
            packet = super().read()
            if not packet:
                break
            self.warmed.append(packet)

    def read(self) -> bytes:
        start = real_time()
        if self.first_read is None:
            self.first_read = (start, time.perf_counter())
        if self.last_read is not None:
            gap = start - self.last_read
            self.worst_gap = max(self.worst_gap, gap)
            if gap * 1000 > LAG_MS:
                self.late += 1
                self.worst_late = max(self.worst_late, gap)
        packet = self.warmed.popleft() if self.warmed else super().read()
        self.last_read = real_time()
        if (took := self.last_read - start) * 1000 > LAG_MS:
            self.slow += 1
            self.worst_slow = max(self.worst_slow, took)
        self.packets += 1
        return packet

    def resumed(self) -> None:
        """Da chiamare dopo /resume: la pausa non è uno scatto."""
        self.last_read = None

    def lag_report(self) -> str:
        """Riassunto degli scatti lato bot di questo brano (scritto nel log a fine brano)."""
        rate = ""
        if self.first_read and self.packets > 50:
            real = real_time() - self.first_read[0]
            rate = f"; {self.packets / real:.1f} pacchetti/s reali (giusto: 50)"
            drift = ((time.perf_counter() - self.first_read[1]) / real - 1) * 100
            if abs(drift) > 0.5:
                rate += f"; ATTENZIONE orologio del PC {drift:+.1f}% (ora sbagliata in correzione)"
        sent = rate + (f"; invio: {self.send_dropped} persi, {self.send_retried} al 2° tentativo, "
                f"{self.unencrypted} senza cifratura")
        if self.send_dropped or self.unencrypted:
            sent = sent.replace("; invio:", "; PROBLEMI DI INVIO:")
        if not self.late and not self.slow:
            return (f"audio regolare lato bot ({self.packets * 0.02:.0f} s suonati, nessun ritardo; "
                    f"attesa massima tra due pacchetti {self.worst_gap * 1000:.0f} ms{sent})")
        parts = []
        if self.late:
            parts.append(f"{self.late} pacchetti chiesti in ritardo (max {self.worst_late * 1000:.0f} ms: "
                         f"bot/computer rallentato)")
        if self.slow:
            parts.append(f"{self.slow} pacchetti arrivati lenti da ffmpeg (max {self.worst_slow * 1000:.0f} ms: "
                         f"download o conversione indietro)")
        return f"SCATTI lato bot su {self.packets * 0.02:.0f} s: " + "; ".join(parts) + sent

    def _spawn_process(self, args, **subprocess_kwargs) -> subprocess.Popen:
        subprocess_kwargs["stdin"] = subprocess.PIPE
        process = super()._spawn_process(args, **subprocess_kwargs)
        threading.Thread(target=self._feed, args=(process.stdin,), daemon=True, name="music-feed").start()
        return process

    def _feed(self, stdin) -> None:
        try:
            while (block := self.buffer.next_block()) is not None:
                stdin.write(block)
        except Exception:  # ffmpeg chiuso (stop/skip) o programma in chiusura
            pass
        finally:
            try:
                stdin.close()
            except Exception:  # già chiuso da discord.py (skip/stop)
                pass

    def cleanup(self) -> None:
        try:
            self.buffer.close()
        finally:
            super().cleanup()


def watch_sending(voice_client: discord.VoiceClient, source: BufferedAudio) -> None:
    """Controlla l'invio dei pacchetti a Discord mentre suona `source` e lo rende più robusto.

    discord.py manda l'audio con un socket UDP "non bloccante": se in quell'istante la scheda di rete è occupata
    (Wi-Fi), il pacchetto viene buttato via senza dirlo a nessuno, e chi ascolta sente uno scatto anche se il bot
    è puntuale. Qui: se la rete è occupata si aspetta fino a SEND_WAIT_MS e si riprova; i pacchetti persi
    comunque e quelli mandati senza cifratura E2EE (DAVE non pronto) vengono contati nel report del brano."""
    connection = voice_client._connection
    connection.music_source = source  # i contatori vanno al brano che sta suonando
    if getattr(connection, "music_watched", False):
        return
    original = connection.send_packet

    def send_packet(packet: bytes) -> None:
        target = getattr(connection, "music_source", None)
        if target is not None and connection.dave_protocol_version and not connection.can_encrypt:
            target.unencrypted += 1
        try:
            original(packet)
        except BlockingIOError:
            _, writable, _ = select.select([], [connection.socket], [], SEND_WAIT_MS / 1000)
            try:
                if not writable:
                    raise BlockingIOError
                original(packet)
                if target is not None:
                    target.send_retried += 1
            except OSError:
                if target is not None:
                    target.send_dropped += 1
                raise
        except OSError:
            if target is not None:
                target.send_dropped += 1
            raise

    connection.send_packet = send_packet
    connection.music_watched = True


# --- Estrazione anticipata ---
# Dopo l'estrazione YouTube fa aspettare ~6 secondi prima di poter scaricare l'audio (yt-dlp: "Sleeping 6.00
# seconds as required by the site"). L'attesa parte dall'estrazione: farla mentre l'utente sceglie nel menu di
# /play (extract_early) fa partire la musica quasi subito.
_extractions: dict[str, tuple[float, asyncio.Task]] = {}
_waiting_early: set[str] = set()  # estrazioni anticipate ancora in attesa del loro turno
_early_slots = asyncio.Semaphore(MAX_EARLY_EXTRACTIONS)


def _drop_old_extractions() -> None:
    now = time.monotonic()
    for vid, (started, task) in list(_extractions.items()):
        if now - started > EXTRACT_KEEP_SECONDS or (task.done() and (task.cancelled() or task.exception())):
            _extractions.pop(vid, None)


def extraction(vid: str, early: bool = False) -> asyncio.Task:
    """Estrazione del video `vid` (già avviata o nuova). `early`: anticipata, al massimo MAX_EARLY_EXTRACTIONS
    alla volta."""
    _drop_old_extractions()
    if vid in _extractions:
        return _extractions[vid][1]

    async def run() -> dict:
        if not early:
            return await asyncio.to_thread(_extract_blocking, f"https://www.youtube.com/watch?v={vid}")
        try:
            await _early_slots.acquire()
        finally:
            _waiting_early.discard(vid)
        try:
            return await asyncio.to_thread(_extract_blocking, f"https://www.youtube.com/watch?v={vid}")
        finally:
            _early_slots.release()

    if early:
        _waiting_early.add(vid)  # subito: una proposta più nuova può scartarla prima che inizi
    task = asyncio.create_task(run())
    task.add_done_callback(lambda t: t.cancelled() or t.exception())  # niente "exception was never retrieved"
    _extractions[vid] = (time.monotonic(), task)
    return task


def extract_early(vid: str, replaces: str | None = None) -> None:
    """Inizia a estrarre il video in anticipo (proposto nel menu di /play): se poi viene scelto parte prima.
    `replaces`: proposta precedente della stessa persona; se è ancora in attesa del suo turno viene scartata."""
    if replaces and replaces != vid and replaces in _waiting_early and replaces in _extractions:
        _extractions.pop(replaces)[1].cancel()
    extraction(vid, early=True)


async def prepare(track: Track) -> AudioBuffer:
    """Estrae il video (o usa l'estrazione anticipata) e inizia a scaricarne l'audio nel buffer. Aggiorna titolo,
    canale e durata del brano. Lo stream scade dopo qualche ora: va preparato poco prima di suonare."""
    info = await extraction(track.id)
    track.title = info.get("title") or track.title
    track.channel = info.get("channel") or info.get("uploader") or track.channel
    track.duration = info.get("duration") or track.duration
    return await asyncio.to_thread(AudioBuffer, info)  # scrivere i dati a yt-dlp aspetta che li legga


async def audio_source(track: Track) -> BufferedAudio:
    """Audio pronto da suonare: prepara il buffer e aspetta che sia abbastanza pieno."""
    buffer = await prepare(track)
    if not await buffer.wait_ready():
        buffer.close()
        raise RuntimeError("download dell'audio non riuscito")
    source = buffer.source()
    await asyncio.to_thread(source.warm_up)
    return source
