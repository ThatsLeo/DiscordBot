"""Configurazione letta dal file .env (stessi nomi delle variabili)."""
import os

from dotenv import load_dotenv

load_dotenv()


def _get_id(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    if not value.isdigit():
        print(f"ATTENZIONE: {name} non impostato nel .env, la funzione collegata è disattivata")
        return None
    return int(value)


def _get_ids(name: str) -> list[int]:
    """Più ID separati da virgola, es. NOME = "123, 456"."""
    return [int(part) for part in os.getenv(name, "").replace(" ", "").split(",") if part.isdigit()]


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

TESTING_CHANNEL_ID = _get_id("TESTING_CHANNEL_ID")

WELCOME_CHANNEL_ID = _get_id("WELCOME_CHANNEL_ID")
LOG_MSG_CHANNEL_ID = _get_id("LOG_MSG_CHANNEL_ID")
LOG_MEMBERS_CHANNEL_ID = _get_id("LOG_MEMBERS_CHANNEL_ID")
LOG_THREAD_CHANNEL_ID = _get_id("LOG_THREAD_CHANNEL_ID")
LOG_INVITE_CHANNEL_ID = _get_id("LOG_INVITE_CHANNEL_ID")
LOG_MODS_CHANNEL_ID = _get_id("LOG_MODS_CHANNEL_ID")
LOG_TICKET_CHANNEL_ID = _get_id("LOG_TICKET_CHANNEL_ID")
LOG_ROLES_CHANNEL_ID = _get_id("LOG_ROLES_CHANNEL_ID")
LOG_CHANNELS_CHANNEL_ID = _get_id("LOG_CHANNELS_CHANNEL_ID")
LOG_VOICE_CHANNEL_ID = _get_id("LOG_VOICE_CHANNEL_ID")
LOG_COMMANDS_CHANNEL_ID = _get_id("LOG_COMMANDS_CHANNEL_ID")
LOG_SERVER_CHANNEL_ID = _get_id("LOG_SERVER_CHANNEL_ID")

WARN_1_ROLE_ID = _get_id("WARN_1_ROLE_ID")
WARN_2_ROLE_ID = _get_id("WARN_2_ROLE_ID")
PERMABAN_ROLE_ID = _get_id("PERMABAN_ROLE_ID")
PERMABAN_CATEGORY_ID = _get_id("PERMABAN_CATEGORY_ID")
PERMABAN_VIEWER_IDS = _get_ids("PERMABAN_VIEWER_IDS")

TICKET_PANEL_CHANNEL_ID = _get_id("TICKET_PANEL_CHANNEL_ID")
TICKET_CATEGORY_ID = _get_id("TICKET_CATEGORY_ID")
TICKET_STAFF_ROLE_ID = _get_id("TICKET_STAFF_ROLE_ID")
