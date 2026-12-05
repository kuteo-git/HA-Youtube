"""Names shared by the integration's setup, config flow and entity."""
DOMAIN = "pytube_player"

CONF_SERVER = "server"
CONF_TARGET = "target"
# A speaker's file-name stem, fixed when it is added: its entity's unique id and its songs' cache
# names, so renaming the speaker changes neither.
CONF_KEY = "key"

SUBENTRY_SPEAKER = "speaker"
