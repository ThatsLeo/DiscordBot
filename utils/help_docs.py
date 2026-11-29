"""Documentazione dei comandi per /help.

Ogni comando slash dichiara la sua guida accanto al codice con `extras=doc(...)`:

    @app_commands.command(
        name="warn", description="...",
        extras=doc("Warn", "Cosa fa il comando, spiegato per esteso.",
                   notes=["Cosa sapere", ...], examples=["/warn user:@Mario reason:spam"]),
    )

/help legge da solo nome, descrizione, parametri (tipo, limiti, obbligatori) e permessi;
`doc()` aggiunge categoria, spiegazione, note ed esempi. Un comando senza `doc()` compare
comunque in /help, ma all'avvio il bot lo segnala come "senza guida".
"""

# Ordine delle categorie in /help
CATEGORIES = ["Generale", "Musica", "Moderazione", "Warn", "Ticket", "Server", "Test"]

# Funzioni che il bot svolge da solo, senza comandi (mostrate in /help)
AUTOMATIC_FEATURES = [
    ("Benvenuto", "Quando entra un nuovo membro invia il messaggio con la GIF in `WELCOME_CHANNEL_ID`."),
    ("Log messaggi", "Messaggi cancellati (con chi li ha cancellati, foto/GIF/video recuperati e adesivi), "
                     "modificati e cancellazioni multiple → `LOG_MSG_CHANNEL_ID`."),
    ("Log membri", "Entrate (con l'invito usato), uscite, kick, ban, timeout, nickname, nome utente e avatar, "
                   "con il moderatore dal registro di controllo → `LOG_MEMBERS_CHANNEL_ID`."),
    ("Log ruoli", "Ruoli dati o tolti ai membri, ruoli creati, eliminati e modificati (con i permessi cambiati) "
                  "→ `LOG_ROLES_CHANNEL_ID`."),
    ("Log canali", "Canali creati, eliminati e modificati, con il dettaglio dei permessi (non le modifiche dei bot "
                   "contatori) → `LOG_CHANNELS_CHANNEL_ID`."),
    ("Log voice", "Entrate, uscite, spostamenti (con chi ha spostato o disconnesso), microfono, cuffie, "
                  "live e webcam → `LOG_VOICE_CHANNEL_ID`."),
    ("Log comandi", "Ogni comando slash usato, con i parametri → `LOG_COMMANDS_CHANNEL_ID`."),
    ("Log server", "Impostazioni del server, emoji, sticker, bot aggiunti, boost, webhook ed eventi programmati "
                   "→ `LOG_SERVER_CHANNEL_ID`."),
    ("Log thread", "Thread creati, modificati (nome, archiviato, bloccato) e cancellati → `LOG_THREAD_CHANNEL_ID`."),
    ("Log inviti", "Inviti creati e cancellati → `LOG_INVITE_CHANNEL_ID`."),
    ("Log moderazione", "Ban, sban, kick e timeout fatti dal menu di Discord e azioni/regole dell'AutoMod "
                        "→ `LOG_MODS_CHANNEL_ID`. Le azioni fatte con i comandi del bot sono registrate dai comandi."),
    ("Scadenza warn", "I warn durano un numero di giorni: ogni giorno alle 00:01 (ora italiana) e a ogni avvio il "
                      "bot toglie e cancella quelli arrivati al giorno di scadenza (log in `LOG_MODS_CHANNEL_ID`)."),
    ("Warn a mano", "Ogni membro ha un solo ruolo warn (Warn 2 sostituisce Warn 1). Se lo staff cambia a mano il "
                    "ruolo warn, il bot porta il database a quel livello e lo registra con chi l'ha fatto. Se lo fa chi non ha il permesso Metti in timeout i membri, la "
                    "modifica viene annullata. All'avvio il database viene riallineato ai ruoli reali."),
    ("Permaban", "Al 3° warn (o con il ruolo Permaban dato a mano) il membro perde i ruoli e non vede più "
                 "i canali; se entra in un vocale (con permessi personali) viene disconnesso subito; se esce e rientra il ruolo torna; dopo 30 giorni il bot gli apre un canale privato "
                 "con lo staff per chiedere lo sban (controllo ogni giorno alle 00:02 e all'avvio)."),
    ("Musica", "Il bot esce da solo dal vocale 2 minuti dopo la fine della coda di `/play`, o 30 secondi dopo "
               "essere rimasto da solo nel canale. Mentre è in vocale, nel server prende a caso il nome di un "
               "capitano (Kenpachi Zaraki, Tōshirō Hitsugaya, Shunsui Kyōraku, Byakuya Kuchiki) e quando esce "
               "torna al nome normale."),
    ("Backup", "Ogni giorno alle 03:00 (ora italiana) copia il database in `data/` e tiene solo gli ultimi 5 "
               "backup."),
    ("Ticket", "A ogni avvio il bot ripubblica il pannello in `TICKET_PANEL_CHANNEL_ID` se manca. I pulsanti dei ticket funzionano anche dopo un riavvio; se un canale ticket viene eliminato "
               "a mano, il ticket viene chiuso nel database."),
]


def doc(
    category: str,
    details: str,
    *,
    notes: list[str] | None = None,
    examples: list[str] | None = None,
    who: str | None = None,
    permissions: list[str] | None = None,
) -> dict:
    """Guida di un comando.

    category    — una delle CATEGORIES (per i sottocomandi si eredita dal gruppo se omessa: usa "")
    details     — spiegazione completa di cosa fa
    notes       — cose da sapere (limiti, casi particolari, dove finiscono i log, ...)
    examples    — esempi d'uso pronti da copiare
    who         — chi può usarlo, se non basta il permesso Discord (es. "Staff o chi ha aperto il ticket")
    permissions — permessi richiesti per vederlo in /help, per i sottocomandi (es. ["administrator"])
    """
    return {
        "category": category,
        "details": details,
        "notes": notes or [],
        "examples": examples or [],
        "who": who,
        "permissions": permissions or [],
    }
