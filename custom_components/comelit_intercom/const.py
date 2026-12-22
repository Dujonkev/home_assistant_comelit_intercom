"""Constants for the Comelit ViP integration."""

from __future__ import annotations

DOMAIN = "comelit_intercom"
BASE_URL = "https://api.comelitgroup.com"
CLIENT_ID = "kgDV0WRlQcSF4jPsz887lOTPyVVtP7Oh"
REDIRECT_URI = "https://app.comelitgroup.com/oauth_redirect/comelit"
ICE_SERVERS = (
    "stun:stun1.l.google.com:19302",
    "stun:stun2.l.google.com:19302",
    "stun:stun.cloud.comelitgroup.com:3478",
)
CONF_RESOLUTION = "resolution"
DEFAULT_RESOLUTION = "HD"
# Keep the monitor connection warm between thumbnails so a second view is instant.
IDLE_TIMEOUT = 60
STARTUP_TIMEOUT = 60
FRAME_TIMEOUT = 10
RETRY_DELAY = 10
# HA abandons a thumbnail after 10 s: answer before that with the last good image.
THUMBNAIL_WAIT = 8
LAST_IMAGE_MAX_AGE = 120
DISCOVERY_TIMEOUT = 20
# Seconds a lock entity shows "open" after a release command was accepted.
LOCK_OPEN_DISPLAY = 5
# Ring detection from the Comelit app's notification on a phone (HA companion app).
CONF_NOTIFY_SENSORS = "notification_sensors"
CONF_NOTIFY_PACKAGE = "notification_package"
DEFAULT_NOTIFY_PACKAGE = "com.comelit.bigapp"
CONF_IGNORED_KEYWORDS = "ignored_keywords"
DEFAULT_IGNORED_KEYWORDS = (
    "service is running",
    "appel manqué",
    "missed call",
)
CONF_SNAPSHOT_ON_RING = "snapshot_on_ring"
# The app updates its call notification while ringing: one ring per window.
RING_DEBOUNCE = 30
# Longest wait for the first frame of the comelit_intercom.snapshot action.
SNAPSHOT_TIMEOUT = 75
