# Guida al bot Aizen · Soul Society

Questa guida spiega come è fatto il bot, come si avvia, cosa si può configurare, chi può fare cosa e dove
mettere le mani per cambiare o aggiungere qualcosa. Le regole per scrivere nuovo codice sono anche in
`CLAUDE.md`.

---

## Indice
1. [Panoramica](#1-panoramica)
2. [Installazione e avvio](#2-installazione-e-avvio)
3. [Struttura del progetto](#3-struttura-del-progetto)
4. [Configurazione: il file .env](#4-configurazione-il-file-env)
5. [Impostazioni nel codice](#5-impostazioni-nel-codice)
6. [Gerarchia e permessi](#6-gerarchia-e-permessi)
7. [Le funzioni nel dettaglio](#7-le-funzioni-nel-dettaglio)
8. [Database e backup](#8-database-e-backup)
9. [Test](#9-test)
10. [Come aggiungere o modificare qualcosa](#10-come-aggiungere-o-modificare-qualcosa)
11. [Problemi comuni](#11-problemi-comuni)
12. [Cose da sapere](#12-cose-da-sapere)

---

## 1. Panoramica

Il bot (account **Aizen#0061**) gestisce il server **𝓢𝓞𝓤𝓛 𝓢𝓞𝓒𝓘𝓔𝓣𝓨**. È scritto in Python con la
libreria **discord.py 2.x**. Fa queste cose:

| Area | Cosa fa |
|---|---|
| Benvenuto | Messaggio con GIF quando entra un nuovo membro |
| Regolamento | `/regole` pubblica le regole |
| Musica | `/play` suona brani da YouTube nei canali vocali; `/skip`, `/stop`, `/pause`, `/resume`, `/queue`, `/nowplaying` |
| Moderazione | `/timeout`, `/untimeout`, `/ban`, `/kick`, `/clear`, `/assegna` |
| Warn | Sistema disciplinare a livelli: Warn 1 → Warn 2 → Permaban, con scadenze a giorni |
| Permaban | Al 3° warn il membro perde i ruoli e può chiedere lo sban dopo 30 giorni |
| Ticket | Canali privati di assistenza tra utenti e staff, con trascrizione |
| Log | 13 canali di log: messaggi, membri, ruoli, canali, voice, moderazione, ecc. |
| Guida | `/help` mostra ogni comando con spiegazione, parametri, permessi ed esempi |
| Test | `/test …` prova ogni funzione senza effetti sui membri |
| Backup | Copia del database ogni notte |

---

## 2. Installazione e avvio

### Requisiti
- Python 3.12 o più recente (il progetto usa 3.14)
- Le librerie in `requirements.txt` (`discord.py` con il supporto vocale, `python-dotenv`, `yt-dlp`)
- Per la musica (`/play`), installati sul computer:
  - **ffmpeg**, che converte l'audio per Discord;
  - **Node.js** (o Deno), che yt-dlp usa per leggere YouTube.

  | Sistema | Comandi |
  |---|---|
  | Fedora | `sudo dnf install ffmpeg nodejs` |
  | Ubuntu / Debian | `sudo apt install ffmpeg nodejs` |
  | macOS (Homebrew) | `brew install ffmpeg node` |
  | Windows | `winget install Gyan.FFmpeg` e `winget install OpenJS.NodeJS.LTS`, poi chiudi e riapri il terminale |

  Senza ffmpeg o Node il resto del bot funziona, ma `/play` no. Si controlla con `/test music`.

### Prima installazione
Apri un terminale nella cartella del progetto (`DiscordBot`) ed esegui i comandi del tuo sistema.

**Linux / macOS**
```bash
# Crea l'ambiente virtuale (.venv) con le librerie del bot
python3 -m venv .venv

# Attiva l'ambiente virtuale: va fatto in ogni nuovo terminale prima di avviare il bot,
# altrimenti l'interprete non trova le librerie
source .venv/bin/activate

# Installa le librerie
python -m pip install -r requirements.txt
```

**Windows (PowerShell)**
```powershell
# Crea l'ambiente virtuale (.venv) con le librerie del bot
py -m venv .venv

# Attiva l'ambiente virtuale: va fatto in ogni nuovo terminale prima di avviare il bot,
# altrimenti l'interprete non trova le librerie
.venv\Scripts\Activate.ps1

# Installa le librerie
python -m pip install -r requirements.txt
```
Se PowerShell blocca l'attivazione con un errore sugli *script disabilitati*, consenti gli script per il
tuo utente (una volta sola) e riprova:
```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**Windows (Prompt dei comandi, cmd)**
```bat
py -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
```

Su Windows, se il comando `py` non esiste, installa Python da https://www.python.org/downloads/ spuntando
*Add python.exe to PATH*, oppure usa `python` al posto di `py`.

Quando l'ambiente virtuale è attivo, all'inizio della riga del terminale compare `(.venv)`.

**Se sposti il progetto su un altro computer o sistema** (es. da Linux a Windows) non copiare la cartella
`.venv`: non funziona su un sistema diverso. Cancellala e rifai i passaggi qui sopra. Vanno invece copiati il
file `.env` e la cartella `data/` (database e backup).

Poi crea il file `.env` (vedi [sezione 4](#4-configurazione-il-file-env)).

### Avvio
Con l'ambiente virtuale attivo (vedi sopra), lo stesso comando vale su tutti i sistemi:
```bash
python bot.py
```
Senza attivarlo si può usare direttamente il Python dell'ambiente virtuale:

| Sistema | Comando |
|---|---|
| Linux / macOS | `.venv/bin/python bot.py` |
| Windows | `.venv\Scripts\python.exe bot.py` |

All'avvio il bot stampa i moduli caricati, i comandi sincronizzati con Discord e
`Connesso come Aizen#0061`. Si ferma con `Ctrl+C` (su tutti i sistemi).

**Avvia una sola copia del bot alla volta.** Due copie accese insieme rispondono due volte agli eventi e
usano lo stesso database, con risultati sbagliati (log doppi, warn duplicati).

Tutto ciò che il bot scrive nel terminale (errori compresi) viene salvato anche in **`data/logs/bot.log`**
(5 MB per file, si tengono gli ultimi 3). Se il bot si blocca per più di 2 secondi, nel log compare il
punto del codice in cui è fermo (`utils/logfile.py`).

### Impostazioni nel Discord Developer Portal
Le trovi in https://discord.com/developers/applications, applicazione del bot:
- **Bot → Privileged Gateway Intents**: vanno attivati tutti e tre (*Presence*, *Server Members*,
  *Message Content*). Senza, il bot non si avvia (errore `PrivilegedIntentsRequired`).
- **Bot → Token**: è la password del bot e va solo nel `.env`. Se finisce in mano a qualcuno, premi *Reset
  Token* e aggiorna il `.env`.
- **Link di invito**: scope `bot` + `applications.commands`, permessi `8` (Amministratore).

---

## 3. Struttura del progetto

```
DiscordBot/
├── bot.py              Avvio: carica da solo ogni file in cogs/ e sincronizza i comandi slash
├── config.py           Legge il .env (stessi nomi delle variabili)
├── .env                Token e ID di canali/ruoli (SEGRETO, escluso da git)
├── requirements.txt    Librerie Python
├── CLAUDE.md           Regole per chi scrive codice nel progetto
├── GUIDA.md            Questo file
├── assets/
│   ├── welcome.gif     GIF del messaggio di benvenuto
│   ├── regole.txt      Testo del regolamento usato da /regole
│   └── music/          Immagini dei capitani usate dal bot mentre suona
├── data/               Creata dal bot, esclusa da git
│   ├── bot.db          Database SQLite (warn, permaban, ticket)
│   ├── bot.db.backup-* Backup del database (ultimi 5)
│   ├── media_cache/    Copia temporanea di foto/video dei messaggi (max 6 ore)
│   └── music_profile/  Nome e immagine del bot di prima, mentre ha quelli di un capitano
├── cogs/               Un file per funzione (vedi tabella sotto)
└── utils/              Codice in comune tra più moduli
```

### I moduli in `cogs/`
Il bot carica in automatico ogni file `.py` in `cogs/`. Per disattivare un modulo basta rinominarlo con
`_` davanti (es. `_log_voice.py`).

| File | Cosa contiene |
|---|---|
| `general.py` | `/ping`, `/saluta` e i comandi di esempio con prefisso `!ciao`, `!somma` |
| `music.py` | `/play` e i comandi di controllo: suggerimenti da YouTube, vocale, coda, permessi (`check_control`), uscita automatica, nome del bot durante la musica |
| `bot_profile.py` | `/bot-avatar`: immagine del bot solo in questo server |
| `help.py` | `/help` |
| `welcome.py` | Messaggio di benvenuto |
| `rules.py` | `/regole` |
| `moderation.py` | `/timeout`, `/untimeout`, `/ban`, `/kick`, `/clear` |
| `roles.py` | `/assegna` |
| `warns.py` | `/warn`, `/warnings`, `/unwarn`, scadenze, ruoli warn cambiati a mano |
| `permaban.py` | Permaban con ruolo, canali di sban, `/unpermaban` |
| `tickets.py` | Sistema ticket e comandi `/ticket …` |
| `backup.py` | Backup giornaliero del database |
| `testing.py` | Comandi `/test …` |
| `log_msg.py` | Log messaggi |
| `log_members.py` | Log membri (riempie anche la memoria del registro di controllo, vedi `utils/audit.py`) |
| `log_roles.py` | Log ruoli |
| `log_channels.py` | Log canali |
| `log_voice.py` | Log vocali |
| `log_commands.py` | Log comandi usati |
| `log_server.py` | Log server (impostazioni, emoji, boost, webhook, eventi) |
| `log_thread.py` | Log thread |
| `log_invite.py` | Log inviti |
| `log_mods.py` | Sanzioni date dal menu di Discord |
| `log_automod.py` | Azioni e regole dell'AutoMod |

### Il codice in comune in `utils/`
| File | Cosa contiene |
|---|---|
| `embeds.py` | Stile dei messaggi di log (`make_embed`), colore `LOG_COLOR`, `send_log` |
| `moderation.py` | Controlli sulle sanzioni (`check_target`), stile e invio dei log di moderazione |
| `database.py` | Tutto il database: tabelle, letture, scritture, backup |
| `audit.py` | Scopre *chi* ha fatto un'azione leggendo il registro di controllo |
| `help_docs.py` | Formato della guida dei comandi (`doc()`) ed elenco delle funzioni automatiche |
| `invite_tracker.py` | Scopre con quale invito è entrato un membro |
| `youtube.py` | Ricerca su YouTube, riconoscimento dei link, audio per Discord (yt-dlp + ffmpeg) |
| `music_profile.py` | Nome e immagine del bot (un capitano a caso) mentre suona, e ritorno a quelli di prima |
| `voice_audit.py` | Scopre chi ha spostato o disconnesso un membro da un vocale |
| `_voice_audit_selftest.py` | Simulazione usata da `/test voice-audit` |
| `_permissions_selftest.py` | Tabella di chi deve poter usare ogni comando (`POLICY`) e verifica usata da `/test permissions` |
| `media_cache.py` | Salva foto/video dei messaggi per i log dei messaggi cancellati |
| `permissions_diff.py` | Descrive in modo leggibile i permessi cambiati |

---

## 4. Configurazione: il file `.env`

Ogni riga è `NOME = "valore"`. Gli ID si copiano da Discord con la *Modalità sviluppatore* attiva
(Impostazioni → Avanzate), poi clic destro su un canale o ruolo → *Copia ID*.
Se una variabile è vuota, all'avvio il bot stampa un avviso e la funzione collegata resta spenta.
Il resto del bot continua a funzionare. Dopo una modifica al `.env` bisogna **riavviare il bot**.

| Variabile | Cosa indica | Canale/ruolo attuale |
|---|---|---|
| `BOT_TOKEN` | Token del bot (segreto) | — |
| `TESTING_CHANNEL_ID` | Canale dove vanno tutti i test | `test` |
| `WELCOME_CHANNEL_ID` | Canale del benvenuto | 👋┃ᴡᴇʟᴄᴏᴍᴇ |
| `LOG_MSG_CHANNEL_ID` | Log messaggi | log-messaggi |
| `LOG_MEMBERS_CHANNEL_ID` | Log membri | log-membri |
| `LOG_THREAD_CHANNEL_ID` | Log thread | log-threads |
| `LOG_INVITE_CHANNEL_ID` | Log inviti | log-invite |
| `LOG_MODS_CHANNEL_ID` | Log moderazione (sanzioni, warn, AutoMod) | log-moderazione |
| `LOG_TICKET_CHANNEL_ID` | Log e trascrizioni dei ticket | log-ticket |
| `LOG_ROLES_CHANNEL_ID` | Log ruoli | log-ruoli |
| `LOG_CHANNELS_CHANNEL_ID` | Log canali | log-canali |
| `LOG_VOICE_CHANNEL_ID` | Log vocali | log-voice |
| `LOG_COMMANDS_CHANNEL_ID` | Log comandi usati | log-comandi |
| `LOG_SERVER_CHANNEL_ID` | Log server | log-server |
| `WARN_1_ROLE_ID` | Ruolo del primo warn | 🛑・Warn 1 |
| `WARN_2_ROLE_ID` | Ruolo del secondo warn | ⚠️・Warn 2 |
| `PERMABAN_ROLE_ID` | Ruolo del permaban | ☢️Permaban☢️ |
| `PERMABAN_CATEGORY_ID` | Categoria dei canali di sban | ☢️ PERMABAN (creata dal bot) |
| `PERMABAN_VIEWER_IDS` | Ruoli o membri (ID separati da virgola) che vedono la categoria permaban e i canali di sban, oltre allo staff | 🎓・Owner, 👑・Co-Owner, Signor folzforts |
| `TICKET_PANEL_CHANNEL_ID` | Canale con il pannello per aprire i ticket (pubblicato in automatico) | 🎫┃ᴛɪᴄᴋᴇᴛ |
| `TICKET_CATEGORY_ID` | Categoria dove nascono i ticket | Tickets |
| `TICKET_STAFF_ROLE_ID` | Ruolo dello staff (ticket e canali di sban) | 💠・Staff Team |

Per controllare che tutto sia a posto usa **`/test status`**: per ogni variabile mostra ✅ se la trova e il
bot ha i permessi, ❌ o ⚠️ altrimenti.

---

## 5. Impostazioni nel codice

Questi valori non sono nel `.env` perché cambiano raramente. Sono tutti in cima ai rispettivi file. Dopo una
modifica bisogna riavviare il bot.

### Testi e aspetto
| Cosa | File | Costante |
|---|---|---|
| Testo del benvenuto (titolo, descrizione, riga sopra) | `cogs/welcome.py` | `WELCOME_TITLE`, `WELCOME_DESCRIPTION`, `WELCOME_CONTENT` |
| GIF del benvenuto | `assets/welcome.gif` | (sostituisci il file, max ~10 MB) |
| Colore del benvenuto e delle regole | `cogs/welcome.py`, `cogs/rules.py` | `WELCOME_COLOR`, `RULES_COLOR` |
| Testo del regolamento | `assets/regole.txt` | (modifica il file e ripubblica con `/regole`) |
| Titolo del regolamento | `cogs/rules.py` | `RULES_TITLE` |
| GIF nel messaggio di benvenuto del ticket (versione piccola) | `assets/ticket_small.gif` | (rigenerala se cambi `ticket.gif`: vedi sotto) |
| Pannello dei ticket (testi, regole, GIF, footer, pulsante) | `cogs/tickets.py` | `PANEL_*` (es. `PANEL_TITLE`, `PANEL_RULES`) e la GIF `assets/ticket.gif` — al riavvio il bot sostituisce da solo il pannello pubblicato con quello nuovo |
| Colore di tutti i log | `utils/embeds.py` | `LOG_COLOR` |

Nei testi del benvenuto si possono usare `{mention}`, `{name}`, `{server}` e `{count}` (numero di membri).

**Rigenerare la GIF piccola del ticket** (serve [ImageMagick](https://imagemagick.org/script/download.php),
su Windows va installato; `300x` è la larghezza in pixel):

| Sistema | Comando |
|---|---|
| Linux / macOS | `magick assets/ticket.gif -coalesce -resize 300x -layers Optimize assets/ticket_small.gif` |
| Windows | `magick assets\ticket.gif -coalesce -resize 300x -layers Optimize assets\ticket_small.gif` |

### Durate e orari
| Cosa | File | Costante | Valore |
|---|---|---|---|
| Durata Warn 1 / Warn 2 | `utils/database.py` | `DEFAULT_WARN_LEVELS` | 30 giorni / 14–30 giorni |
| Controllo scadenza warn | `cogs/warns.py` | `EXPIRY_CHECK_TIME` | ogni giorno alle 00:01 |
| Giorni prima della richiesta di sban | `cogs/permaban.py` | `APPEAL_DAYS` | 30 |
| Warn dati dopo lo sban | `cogs/permaban.py` | `UNBAN_WARN_DAYS` | 30 + 30 giorni |
| Controllo canali di sban | `cogs/permaban.py` | `DAILY_CHECK_TIME` | ogni giorno alle 00:02 |
| Backup giornaliero | `cogs/backup.py` | `BACKUP_TIME` | 03:00 |
| Numero di backup tenuti | `utils/database.py` | `MAX_BACKUPS` | 5 |
| Fuso orario dei "giorni" | `utils/database.py` | `TIMEZONE` | Europe/Rome |
| Attesa prima di eliminare un ticket chiuso | `cogs/tickets.py` | `DELETE_DELAY` | 5 secondi |

**Attenzione:** le durate dei warn sono salvate nel database la prima volta che parte il bot. Se cambi
`DEFAULT_WARN_LEVELS` dopo, devi aggiornare anche la tabella `warn_levels` del database.

### Musica
| Cosa | File | Costante | Valore |
|---|---|---|---|
| Risultati proposti mentre si scrive | `utils/youtube.py` | `SEARCH_RESULTS` | 5 |
| Uscita dal vocale dopo la fine della coda | `cogs/music.py` | `IDLE_SECONDS` | 120 secondi |
| Uscita se il bot resta da solo nel vocale | `cogs/music.py` | `ALONE_SECONDS` | 30 secondi |
| Brani massimi in coda | `cogs/music.py` | `MAX_QUEUE` | 50 |
| Audio scaricato prima di iniziare a suonare | `utils/youtube.py` | `START_BUFFER_SECONDS` | 2 secondi |
| Pausa nella scrittura dopo cui si prepara il primo risultato di `/play` | `cogs/music.py` | `EARLY_EXTRACT_PAUSE` | 0,3 secondi |
| Qualità dell'audio mandato a Discord | `utils/youtube.py` | `BITRATE_KBPS` | 128 kbit/s |
| Massimo audio non ancora suonato in memoria | `utils/youtube.py` | `MAX_AHEAD_MB` | 64 MB |
| Quando iniziare a scaricare il brano successivo | `cogs/music.py` | `PREFETCH_SECONDS` | 30 secondi prima della fine |
| Brani mostrati da `/queue` | `cogs/music.py` | `QUEUE_SHOWN` | 10 |
| Nome e immagine del bot mentre suona (uno a caso) | `utils/music_profile.py` | `MUSIC_PROFILES` | Kenpachi Zaraki, Tōshirō Hitsugaya, Shunsui Kyōraku, Byakuya Kuchiki (immagini in `assets/music/`) |
| Peso massimo dell'immagine di `/bot-avatar` | `cogs/bot_profile.py` | `MAX_AVATAR_MB` | 8 MB |

### Log
| Cosa | File | Costante | Valore |
|---|---|---|---|
| Ignorare le modifiche ai canali fatte da altri bot (es. contatori) | `cogs/log_channels.py` | `IGNORE_BOT_UPDATES` | `True` |
| Durata della copia di foto/video | `utils/media_cache.py` | `MAX_AGE_HOURS` | 6 ore |
| Spazio massimo per foto/video | `utils/media_cache.py` | `MAX_TOTAL_MB` | 500 MB |
| Peso massimo di un singolo file salvato | `utils/media_cache.py` | `MAX_FILE_MB` | 8 MB |
| Messaggi mostrati nel log di cancellazione multipla | `cogs/log_msg.py` | `BULK_SUMMARY_LINES` | 20 |

---

## 6. Gerarchia e permessi

### Il ruolo del bot
Su Discord un bot può gestire solo i membri e i ruoli che stanno **sotto** il suo ruolo più alto (il ruolo
`Aizen`). Anche se il bot è amministratore:
- non può sanzionare chi ha un ruolo pari o superiore al suo;
- non può dare o togliere ruoli che stanno sopra il suo.

Se un comando risponde *"Il mio ruolo è troppo in basso"*, sposta il ruolo `Aizen` più in alto in
Impostazioni server → Ruoli. I ruoli Warn 1, Warn 2 e Permaban devono stare sotto il ruolo del bot.

### Regole sulle sanzioni (uguali per tutti i comandi)
I controlli sono in `check_target` (`utils/moderation.py`). Una sanzione viene rifiutata se il bersaglio è:
- chi usa il comando;
- il bot;
- il proprietario del server;
- un membro con un ruolo **pari o superiore** a quello di chi usa il comando (non vale per il proprietario);
- un membro con un ruolo pari o superiore a quello del bot;
- un amministratore, nel caso del timeout (Discord non lo permette).

### Chi può usare cosa
I permessi sono quelli di Discord (Impostazioni server → Ruoli → Permessi). I comandi compaiono nel menu
solo a chi ha il permesso necessario.

| Comando | Permesso richiesto |
|---|---|
| `/help`, `/ping`, `/saluta`, `/play`, `/queue`, `/nowplaying` | Tutti (per `/play` bisogna essere in un canale vocale) |
| `/pause`, `/resume` | Chi è nel vocale del bot, o lo staff con *Sposta membri* |
| `/skip` | Chi ha chiesto il brano attuale, chi è da solo con il bot, o lo staff con *Sposta membri* |
| `/stop` | Chi è da solo con il bot, o lo staff con *Sposta membri* |
| `/ticket close` | Chi ha aperto il ticket o lo staff |
| `/ticket claim`, `/ticket add`, `/ticket remove` | Ruolo staff (`TICKET_STAFF_ROLE_ID`) o *Gestisci canali* |
| `/clear` | Gestisci messaggi |
| `/timeout`, `/untimeout` | Metti in timeout i membri |
| `/warn`, `/unwarn`, `/warnings` | Metti in timeout i membri |
| `/kick` | Espelli membri |
| `/ban`, `/unpermaban` | Banna membri |
| `/assegna` | Gestisci ruoli (i ruoli con permessi da amministratore li assegna solo un amministratore) |
| `/regole`, `/ticket-panel`, `/bot-avatar`, `/test …` | Amministratore |

Ogni comando ha due livelli di protezione: chi lo **vede** nel menu (`default_permissions`) e chi lo può
**eseguire davvero** (`checks.has_permissions`, controllato dal bot a ogni uso). Il secondo è quello che conta:
lo staff può cambiare la visibilità da Impostazioni → Integrazioni, ma il controllo resta. Per verificare che
sia tutto corretto usa **`/test permissions`**: la tabella di riferimento è `POLICY` in
`utils/_permissions_selftest.py`.

Per restringere ancora di più un comando (es. permetterlo solo a un ruolo specifico) non serve toccare il
codice: Impostazioni server → Integrazioni → Aizen → scegli il comando → aggiungi ruoli o canali.

### Modifiche fatte a mano dallo staff
- **Ruoli Warn 1 / Warn 2 e Permaban**: dare o togliere a mano questi ruoli equivale a usare i comandi. Il
  bot aggiorna il database e scrive nel log chi l'ha fatto. Se a farlo è chi non ha il permesso *Metti in
  timeout i membri*, il bot annulla la modifica.
- **Sanzioni dal menu di Discord** (ban, kick, timeout con clic destro): vengono registrate nei log con il
  moderatore che le ha date.

---

## 7. Le funzioni nel dettaglio

Per i dettagli di ogni comando (parametri, esempi) usa **`/help`** oppure `/help comando:<nome>` nel server:
la guida viene generata dal codice ed è sempre aggiornata.

### Benvenuto
Quando entra un membro (esclusi bot e chi è in permaban), il bot manda in `WELCOME_CHANNEL_ID`:
- una riga di testo che menziona il nuovo membro (così riceve la notifica);
- un riquadro con titolo, descrizione, numero di membri, avatar e la GIF in fondo.

### Moderazione
- `/timeout` blocca scrittura e vocali per 1–40320 minuti (28 giorni) e disconnette dai vocali.
- `/ban` funziona anche su chi non è nel server, usando il suo ID.
- `/clear` cancella gli ultimi messaggi del canale, anche di un solo utente. Discord non permette di
  cancellare in blocco i messaggi più vecchi di **14 giorni**.
- Ogni sanzione risponde nel canale e va anche in `LOG_MODS_CHANNEL_ID`.

### Sistema warn (`cogs/warns.py`)
Le regole vengono dal canale 🚫┃ꜱᴀɴᴢɪᴏɴɪ:

| Warn | Effetto |
|---|---|
| 1° | Ruolo **Warn 1** per 30 giorni |
| 2° | Ruolo **Warn 2** per 14–30 giorni (parametro `days`), che si aggiungono ai giorni rimanenti del Warn 1. Il ruolo Warn 1 viene tolto e i due warn scadono lo stesso giorno. |
| 3° | **Permaban** (vedi sotto) |

- **Un solo ruolo alla volta**: il membro ha sempre e solo il ruolo del suo livello attuale.
- **A giorni**: ogni warn ha il giorno in cui è stato dato e il giorno in cui scade. Ogni giorno alle 00:01
  (e a ogni avvio, per recuperare i giorni a bot spento) il bot toglie i warn scaduti.
- **Nessuno storico**: un warn scaduto o tolto viene cancellato dal database.
- `/warn amount:N` assegna N warn insieme, partendo dal livello attuale: da nessun warn `amount:2` dà
  Warn 1 + Warn 2; da Warn 1 `amount:2` porta al Permaban; **`amount:3` dà sempre il Permaban diretto**.
  Il calcolo è in `plan_warn_levels` (`cogs/warns.py`).
- `/unwarn amount:2` toglie tutti e due i warn. Se il membro ne ha uno solo, toglie quello senza errori.
  Togliendo solo il Warn 2, torna il Warn 1 con la sua scadenza originale.

### Permaban (`cogs/permaban.py`)
Il permaban **non** è un ban di Discord: il membro resta nel server ma non vede più nulla.
1. Al 3° warn (o se lo staff gli dà il ruolo Permaban) il bot salva i suoi ruoli nel database, glieli toglie
   e gli lascia solo **Permaban**. Funziona perché nel server `@everyone` non ha permessi: i canali si
   vedono solo grazie ai ruoli.
2. **Vocali**: se riesce a entrare in un canale vocale (succede solo se qualcuno gli ha dato permessi
   personali su quel canale, per esempio a mano o con TempVoice) viene disconnesso subito, e il log di
   moderazione lo segnala come *Permaban voice blocked*.
   Se esce e rientra, riceve di nuovo il ruolo. Se qualcuno (o la verifica) gli dà altri ruoli, il bot li
   toglie.
3. Dopo **30 giorni** il bot apre un canale privato `sban-nome` nella categoria `PERMABAN_CATEGORY_ID`,
   visibile solo a lui e allo staff.
4. `/unpermaban` (o togliere a mano il ruolo) restituisce i ruoli salvati, chiude il canale con la
   trascrizione nel log e dà **Warn 1 + Warn 2 per 30 + 30 giorni**, come da regolamento.

Differenza dal ban: chi è in permaban può ancora scrivere in privato agli altri membri. Per i casi gravi
(raid, account compromessi) usa `/ban`.

### Musica (`cogs/music.py`)
1. Scrivi `/play` e nel campo `query` una ricerca (es. `bleach number one`) o un link YouTube (video,
   `youtu.be`, shorts, YouTube Music).
2. Mentre scrivi, il menu propone i risultati di YouTube (con un link, il video del link). Scegline uno.
3. Il bot entra nel canale vocale in cui sei e lo suona, scrivendo *Now playing* nel canale del comando.
   Se invii il testo senza scegliere, suona il primo risultato.
4. Se sta già suonando, il brano va in coda. Se il bot è in un altro vocale, devi entrare lì.
5. Esce da solo 2 minuti dopo la fine della coda, o 30 secondi dopo essere rimasto da solo.
6. Mentre è in vocale, nel server prende nome e immagine di un capitano scelto a caso (`MUSIC_PROFILES` in
   `utils/music_profile.py`, che abbina ogni nome al file della sua immagine in `assets/music/`; se un'immagine manca
   cambia solo il nome). Quando esce torna al nome e all'immagine di prima, anche dopo un riavvio. Cambiano
   solo nome e immagine nel server (serve il permesso *Cambia nickname*), non quelli veri del bot, e il log
   membri non registra questi cambi.

| Comando | Cosa fa |
|---|---|
| `/skip` | Salta il brano attuale e passa al prossimo della coda |
| `/stop` | Ferma la musica, svuota la coda e fa uscire il bot |
| `/pause` / `/resume` | Mette in pausa e riprende dal punto in cui si era fermato |
| `/queue` | Brano attuale e prossimi 10, con durata e chi li ha chiesti (risposta visibile solo a te) |
| `/nowplaying` | Brano attuale con la barra di avanzamento (risposta visibile solo a te) |

Chi può usarli lo decide `check_control` in `cogs/music.py` (vedi la tabella dei permessi nella sezione 6):
bisogna essere nel vocale del bot; `/skip` è per chi ha chiesto il brano, `/stop` per lo staff (*Sposta
membri*); chi è da solo con il bot può usarli tutti. Per cambiare queste regole basta modificare quella
funzione: `/test permissions` e `/test music` la provano direttamente.

**Più `/play` insieme**: ogni server ha un *lock* (`asyncio.Lock`). Le operazioni sulla coda (entrare nel
vocale, mettere in coda e decidere chi fa partire la musica, passare al brano successivo, uscire) avvengono
una alla volta sotto il lock e durano un attimo; ricerca e download restano fuori. Chi arriva mentre il lock è
preso aspetta il suo turno in ordine di arrivo, senza bloccare il resto del bot. Un solo `/play` fa partire la
riproduzione: gli altri trovano la coda già attiva e si aggiungono. Codice: `enqueue()` e `play_next()` in
`cogs/music.py`; `/test music` lo prova con 3 `/play` lanciati nello stesso istante.

Come funziona l'audio (`utils/youtube.py`):
0. Mentre si scrive in `/play`, i suggerimenti arrivano dalla ricerca di YouTube (`search()`); quando si smette
   di scrivere, il bot prepara già il primo risultato (`extract_early()`), così se viene scelto parte subito.
1. yt-dlp trova il video e ne scarica l'audio in un **buffer in memoria** (`AudioBuffer`); un thread continua a
   riempirlo mentre il brano suona.
2. Il brano parte quando nel buffer ci sono almeno `START_BUFFER_SECONDS` di audio; ffmpeg legge dal buffer
   e converte in Opus, il formato di Discord.
3. Il riproduttore di discord.py manda a Discord un pacchetto ogni 20 ms, misurati con l'orologio hardware del
   computer (`use_real_clock()`), così il ritmo resta giusto anche mentre il sistema corregge l'ora.
4. Quando mancano `PREFETCH_SECONDS` alla fine, il bot inizia a scaricare il brano successivo della coda.

A fine brano il log (`data/logs/bot.log`) scrive una riga `Musica · <titolo>: ...` con la regolarità
dell'invio (pacchetti al secondo, ritardi, pacchetti persi). Se c'è scritto "audio regolare lato bot" e la
musica scatta, il problema è nella rete; se segnala l'orologio del PC in correzione, sistema l'ora con
`sudo chronyc makestep` (Linux).

Se YouTube cambia qualcosa e `/play` smette di funzionare, di solito basta aggiornare yt-dlp:
`python -m pip install -U "yt-dlp[default]"` (con l'ambiente virtuale attivo), poi riavviare il bot.

### Immagine del bot (`cogs/bot_profile.py`)
`/bot-avatar immagine:<file>` cambia l'immagine del bot **solo in questo server** (PNG, JPG, GIF o WEBP, massimo
8 MB); `/bot-avatar ripristina:True` rimette quella normale; senza opzioni mostra quella attuale. Il nome e
l'immagine veri del bot (Developer Portal) non cambiano. Se il bot sta suonando (ha l'immagine di un capitano),
la nuova immagine viene messa quando esce dal vocale. Discord limita i cambi d'immagine: se se ne fanno molti di
seguito può volerci qualche minuto.

### Ticket (`cogs/tickets.py`)
1. A ogni avvio il bot controlla che in `TICKET_PANEL_CHANNEL_ID` ci sia il pannello **🌸 Sportello TICKET** con il
   pulsante *Apri un Ticket*: se manca (es. cancellato per errore) lo ripubblica, se hai cambiato testi o GIF
   cancella il vecchio messaggio e ne manda uno nuovo (così non compare la scritta "modificato"). `/ticket-panel` lo
   pubblica a mano nel canale in cui sei.
2. Il pulsante chiede il motivo e crea `ticket-0001-nome` in `TICKET_CATEGORY_ID`. Lo vedono solo l'utente
   e lo staff. Ogni utente può avere un solo ticket aperto alla volta.
3. Nel ticket ci sono i pulsanti *Prendi in carico* (solo staff) e *Chiudi* (con conferma).
4. Alla chiusura la conversazione viene salvata in un `.txt` e mandata in `LOG_TICKET_CHANNEL_ID`. Il canale
   viene eliminato dopo 5 secondi.

I pulsanti continuano a funzionare anche dopo un riavvio del bot.

### Log
Tutti i log hanno lo stesso stile: titolo in inglese, righe `Campo: valore`, colore azzurro. Dove serve,
il *Moderator* viene letto dal registro di controllo di Discord (*Not identified* se non c'è).

| Canale | Cosa registra |
|---|---|
| log-messaggi | Messaggi modificati e cancellati (con chi li ha cancellati, se è stato un moderatore; foto/GIF/video recuperati; adesivi); cancellazioni multiple; messaggi cancellati che il bot non aveva in memoria |
| log-membri | Entrate (con l'invito usato), uscite, kick, ban, timeout, nickname, nome utente, avatar |
| log-ruoli | Ruoli dati/tolti ai membri; ruoli creati, eliminati, modificati (con i permessi cambiati) |
| log-canali | Canali creati, eliminati, modificati (con i permessi cambiati per ogni ruolo) |
| log-voice | Entrate, uscite, spostamenti (con chi ha spostato o disconnesso), microfono, cuffie, live, webcam |
| log-moderazione | Sanzioni dei comandi, sanzioni dal menu di Discord, warn, permaban, AutoMod |
| log-comandi | Ogni comando slash usato, con i parametri |
| log-server | Impostazioni del server, emoji, sticker, bot aggiunti, boost, webhook, eventi programmati |
| log-threads | Thread creati, modificati, cancellati |
| log-invite | Inviti creati e cancellati |
| log-ticket | Apertura e chiusura dei ticket con trascrizione |

Le voci segnate *(probabile)* sono una deduzione, perché Discord non dà l'informazione precisa:
- **l'invito usato, quando è un invito monouso**: sparisce nel momento in cui viene usato, quindi il bot
  deduce quale fosse dall'invito appena scomparso;
- **chi ha spostato o disconnesso qualcuno da un vocale, solo se due moderatori diversi** spostano persone
  nello stesso canale nello stesso momento.

Come si scopre chi sposta o disconnette: il registro attività di Discord per queste azioni non dice *chi* è
stato spostato. Dice solo il moderatore, il canale e un contatore ("ha spostato 3 membri"), che aumenta
quando lo stesso moderatore ripete l'azione. Il bot ricorda i contatori: quando qualcuno cambia canale o esce
li rilegge, e se uno è aumentato attribuisce lo spostamento a quel moderatore. Se nessuno è aumentato, il
membro si è spostato o è uscito da solo. Il codice è in `utils/voice_audit.py`.

---

## 8. Database e backup

Il database è un file SQLite: `data/bot.db`. Tutto il codice che lo usa è in `utils/database.py`.

| Tabella | Contenuto |
|---|---|
| `warn_levels` | Regole dei warn (durate in giorni) |
| `warns` | **Solo i warn attivi**: membro, livello, motivo, moderatore, giorno di inizio e di scadenza |
| `permabans` | Membri in permaban, ruoli da restituire, giorno dello sban, canale di sban |
| `tickets` | Ticket aperti e chiusi |

- **Backup**: ogni notte alle 03:00 e prima di ogni modifica alla struttura del database. Si tengono gli
  ultimi 5 (`data/bot.db.backup-AAAAMMGG-HHMMSS`).
- **Ripristino**: con il bot spento, copia il backup voluto sopra `data/bot.db` (sostituisci il nome con
  quello del backup che vuoi):

  | Sistema | Comando |
  |---|---|
  | Linux / macOS | `cp data/bot.db.backup-20261126-030000 data/bot.db` |
  | Windows (PowerShell) | `Copy-Item data\bot.db.backup-20261126-030000 data\bot.db -Force` |
  | Windows (cmd) | `copy /Y data\bot.db.backup-20261126-030000 data\bot.db` |

  Oppure, da Esplora file / Finder: copia il file di backup nella cartella `data` e rinominalo `bot.db`.
- Per guardare il database si può usare un programma come *DB Browser for SQLite*, sempre a bot spento.

---

## 9. Test

Tutti i test si lanciano dal server con **`/test …`** (solo amministratori). I messaggi vanno in
`TESTING_CHANNEL_ID`, qualunque sia il canale da cui lanci il comando.
- I test *anteprima* mostrano i messaggi senza effetti reali.
- I test *reali* creano e poi cancellano thread, inviti, webhook e ticket di prova, oppure usano **il bot
  stesso** come membro di prova (warn a mano, permaban). Nessun membro reale viene toccato.
- **I test usano le funzioni vere del bot**, non una copia: i messaggi, i calcoli (es. le scadenze dei warn),
  le differenze "prima → dopo" dei log e i controlli dei permessi vengono dalle stesse funzioni usate dai
  comandi e dagli eventi. Se modifichi una funzione, il test relativo prova già la nuova versione senza
  bisogno di cambiarlo. Le modifiche "prima → dopo" sono simulate su canali, ruoli e membri veri del
  server, senza modificarli davvero.

| Comando | Cosa prova |
|---|---|
| `/test status` | Configurazione completa: canali, ruoli, permessi, database, backup, comandi senza guida |
| `/test music` | `/play`: suggerimenti (ricerca, link, link non valido), audio, poi in un vocale vuoto coda, `/pause`, `/resume`, `/skip`, `/stop` reali |
| `/test permissions` | Chi può usare ogni comando (controlli veri) e regole di gerarchia, `/assegna`, staff ticket |
| `/test all` | Tutti i test uno dopo l'altro |
| `/test welcome`, `/test rules` | Anteprime di benvenuto e regolamento |
| `/test messages`, `/test members`, `/test logs` | Anteprime dei log |
| `/test moderation`, `/test warns` | Anteprime di sanzioni e warn |
| `/test warn-expiry` | Calendario delle scadenze dei warn (sola lettura) |
| `/test clear`, `/test media` | `/clear` e recupero media (reali, nel canale di test) |
| `/test voice-audit` | Simulazione di chi sposta/disconnette dai vocali |
| `/test thread`, `/test invite`, `/test webhook` | Eventi reali con log nei canali veri |
| `/test tickets` | Apre, prende in carico e chiude un ticket di prova |
| `/test warn-manual`, `/test permaban` | Ruoli warn e permaban, sul bot stesso |
| `/test backup` | Rotazione dei backup su una copia del database |

---

## 10. Come aggiungere o modificare qualcosa

### Aggiungere un comando o una funzione
1. Crea un file in `cogs/` (o aggiungi a quello giusto). Viene caricato da solo all'avvio.
2. **Guida per `/help`**: ogni comando slash deve avere `extras=doc(...)` nel decoratore. Il formato è
   spiegato in `utils/help_docs.py`; per esempi, guarda un comando esistente come `/warn` in
   `cogs/warns.py`. All'avvio e in `/test status` il bot segnala i comandi senza guida.
3. **Funzioni automatiche** (eventi, controlli periodici): aggiungile all'elenco `AUTOMATIC_FEATURES` in
   `utils/help_docs.py`, così compaiono in `/help`.
4. **Test**: aggiungi in `cogs/testing.py`:
   - una funzione `run_<nome>(channel, …)`;
   - un sottocomando `/test <nome>` con la sua `doc()`;
   - la chiamata in `run_all()`.
5. **Permessi**: usa sia `@app_commands.default_permissions(...)` sia `@app_commands.checks.has_permissions(...)`,
   e aggiungi il comando a `POLICY` in `utils/_permissions_selftest.py` (altrimenti `/test permissions` lo
   segnala). Per le sanzioni usa `check_target` (`utils/moderation.py`).
6. **Test che usano le funzioni vere**: metti i messaggi e i calcoli del comando in funzioni separate
   (`..._embed`, `..._changes`, ecc.) usate sia dal comando sia dal test, come in `cogs/moderation.py`.

### Aggiungere un canale o un ruolo configurabile
1. Aggiungi la riga nel `.env`: `LOG_<NOME>_CHANNEL_ID = "123..."` oppure `<NOME>_ROLE_ID = "123..."`.
2. Aggiungi in `config.py`: `LOG_<NOME>_CHANNEL_ID = _get_id("LOG_<NOME>_CHANNEL_ID")`.
3. Aggiungilo ai controlli di `/test status` (`CHANNEL_SETTINGS` in `cogs/testing.py`).

### Aggiungere un log
Copia la struttura di un modulo `cogs/log_*.py`:
- le funzioni che costruiscono i messaggi (`..._embed`) stanno fuori dalla classe, così si possono usare
  anche nei test;
- per sapere chi ha fatto un'azione usa `audit.find_recent(...)` e `audit.moderator_line(...)`;
- per lo stile usa `make_embed(...)` e `send_log(...)` da `utils/embeds.py`.

### Modificare il database
Prima di cambiare la struttura delle tabelle chiama `database.backup()`. Poi scrivi una funzione di
migrazione come `_migrate_remove_history` in `utils/database.py`, chiamata da `init_db()`, così i database
esistenti vengono aggiornati da soli al primo avvio.

---

## 11. Problemi comuni

| Problema | Causa e soluzione |
|---|---|
| Il bot non si avvia: `PrivilegedIntentsRequired` | Attiva i tre *Privileged Gateway Intents* nel Developer Portal |
| Il bot in vocale ha il cerchio verde ma non si sente | Versione sbagliata di `davey` (cifratura dei vocali): serve la 0.1.7, la 0.2.x non funziona con discord.py 2.7.1. `python -m pip install davey==0.1.7` e riavvia (`/test music` lo controlla) |
| `/play` non suona o dà errore | Controlla che ffmpeg e Node.js siano installati e aggiorna yt-dlp (vedi *Musica*), poi `/test music` |
| La musica scatta | Leggi la riga `Musica · ...` nel log a fine brano (vedi *Musica*) |
| *"L'applicazione non ha risposto"* con il bot acceso | Guarda `data/logs/bot.log`: se il bot si è bloccato c'è una riga *ciclo principale bloccato* con il punto del codice |
| Un comando nuovo non compare | Riavvia il bot (sincronizza i comandi), poi riavvia Discord (Ctrl+R) |
| *"L'applicazione non ha risposto"* | Il bot è spento, oppure gira ancora il codice vecchio: riavvialo. Se resta, guarda l'errore nel terminale |
| *"Il mio ruolo è troppo in basso"* | Sposta il ruolo `Aizen` più in alto nella lista dei ruoli |
| Un log non arriva | `/test status`: controlla che il canale sia ✅ e che il bot abbia i permessi lì |
| Log o messaggi doppi | Ci sono due bot che fanno la stessa cosa (o due copie di questo bot accese) |
| Un messaggio cancellato non compare nel log | Era stato inviato prima dell'avvio del bot: compare senza contenuto |
| Nel log manca la foto di un messaggio cancellato | Il file superava 8 MB, era più vecchio di 6 ore o il bot era spento quando è stato inviato |

---

## 12. Cose da sapere

- **Il file `.env` è segreto**: contiene il token. Non va mai caricato su GitHub o condiviso (è già escluso
  in `.gitignore`, insieme a `data/`).
