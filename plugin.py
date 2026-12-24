"""
<plugin key="LyrionMusicServer" name="Lyrion Music Server" author="MadPatrick" version="2.4.1" wikilink="https://lyrion.org" externallink="https://github.com/MadPatrick/domoticz_lyrion">
    <description>
        <h2>Lyrion Music Server</h2>
        <p><strong>Version:</strong> 2.4.1</p>
        <p>Automatically detects Lyrion Music Server players and creates a complete set of Domoticz controls for each player.</p>
        <h3>Features</h3>
        <ul>
            <li>Power, play, pause, stop and volume controls (the volume switch mutes).</li>
            <li>Current station, artist and track information.</li>
            <li>Playlist and favorites selectors per player (the lists themselves are global on LMS).</li>
            <li>Sync, unsync, shuffle and repeat controls.</li>
            <li>Sends configurable text to compatible player displays.</li>
        </ul>
        <h3>Configuration</h3>
        <p>Enter the server connection details. Username and password are only required when authentication is enabled.</p>
    </description>
    <params>
        <param field="Address" label="Server IP" width="200px" required="true" default="127.0.0.1">
            <description>
                <h4 style="margin:4px 0 6px 0;">Connection</h4>
                <br/>Plain IP/hostname connects over plain HTTP using the Port field below.
                <br/>To connect over HTTPS (e.g. through a reverse proxy in front of LMS) enter a full URL instead, for example <i>https://lms.example.com:9443</i> - the Port field is then ignored.
            </description>
        </param>
        <param field="Port" label="Port" width="100px" required="true" default="9000"/>
        <param field="Username" label="Username" width="150px">
            <description>
                <br/><span style="color: yellow;">Login settings. Only needed when applicable</span>
            </description>
        </param>
        <param field="Password" label="Password" width="150px" password="true">
        </param>
        <param field="ActivePollingInterval" label="Active polling interval" width="100px" default="10">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Polling</h4>
            </description>
            <options>
                <option label="10 sec" value="10" default="true"/>
                <option label="20 sec" value="20"/>
                <option label="30 sec" value="30"/>
                <option label="60 sec" value="60"/>
                <option label="120 sec" value="120"/>
                <option label="600 sec" value="600"/>
            </options>
        </param>
        <param field="InactivePollingInterval" label="Inactive polling interval" width="100px" default="600">
            <options>
            <option label=" 1 min" value="60"/>
            <option label=" 5 min" value="300"/>
            <option label="10 min" value="600" default="true"/>
            <option label="30 min" value="1800"/>
            <option label="60 min" value="3600"/>
        </options>
        </param>
        <param field="ListRefreshInterval" label="List refresh interval" width="100px" default="10">
            <options>
            <option label="1 min" value="1"/>
            <option label="5 min" value="5"/>
            <option label="10 min" value="10" default="true"/>
            <option label="30 min" value="30"/>
            <option label="60 min" value="60"/>
            <option label="240 min" value="240"/>
        </options>
        </param>
        <param field="MaxPlaylists" label="Max playlists to load" width="100px" default="5"/>
        <param field="MessageText" label="Message text" width="300px" default="Hello from Domoticz!">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Display</h4>
            </description>
        </param>
        <param field="EnableDebug" type="boolean" label="Debug" default="false">
            <description>
                <h4 style="margin:14px 0 6px 0; border-top:1px solid #ccc; padding-top:8px;">Logging</h4>
            </description>
        </param>
    </params>
</plugin>
"""
# Lyrion Music Server Domoticz Plugin

import Domoticz
import requests
import time
import re
import html
import threading
import queue

# Defaults - keep these in sync with the <params> defaults above.
DEFAULT_ACTIVE_POLL = 10         # seconds
DEFAULT_INACTIVE_POLL = 600      # seconds
DEFAULT_LIST_REFRESH_MIN = 10    # minutes
DEFAULT_MAX_PLAYLISTS = 5

# (connect, read) timeout: an unreachable server fails fast, a slow one still gets time to answer
REQUEST_TIMEOUT = (3, 10)
# Poll interval while the server is offline, so recovery is noticed quickly
# even when the inactive interval is long
OFFLINE_RETRY_POLL = 60          # seconds
# onStop waits this long for an in-flight poll (just above the read timeout)
WORKER_JOIN_TIMEOUT = 12

DISPLAY_SUBJECT = "Lyrion"       # line1 of the display text
DISPLAY_DURATION = 60            # seconds

# Key in Domoticz.Configuration() that stores which Unit belongs to which
# player (MAC) and what it is. Device names and descriptions can be edited
# in the Domoticz UI, so they are only used once, to migrate devices made by
# versions before 2.4.0.
UNIT_MAP_KEY = "unit_map"

# Device kinds per player: (kind, name suffix, TypeName, Switchtype, Options)
DEVICE_KINDS = (
    ("main", "Control", "Selector Switch", 18,
     {"LevelNames": "Off|Pause|Play|Stop", "LevelActions": "|||", "SelectorStyle": "0"}),
    ("volume", "Volume", "Dimmer", None, None),
    ("track", "Track", "Text", None, None),
    ("actions", "Actions", "Selector Switch", 18,
     {"LevelNames": "None|SendText|Sync to this|Unsync", "LevelActions": "|||", "SelectorStyle": "0"}),
    ("shuffle", "Shuffle", "Selector Switch", 18,
     {"LevelNames": "Off|Songs|Albums", "LevelActions": "||", "SelectorStyle": "0"}),
    ("repeat", "Repeat", "Selector Switch", 18,
     {"LevelNames": "Off|Playlist|Track", "LevelActions": "||", "SelectorStyle": "0"}),
    ("playlists", "Playlists", "Selector Switch", 18,
     {"LevelNames": "Select|Loading...", "LevelActions": "", "SelectorStyle": "1"}),
    ("favorites", "Favorites", "Selector Switch", 18,
     {"LevelNames": "Select|Loading...", "LevelActions": "", "SelectorStyle": "1"}),
)
KIND_NAMES = tuple(kind for kind, *_ in DEVICE_KINDS)
TEXT_DEVICE_TYPE = (243, 19)  # (Type, SubType) of a Domoticz Text device

# Shuffle/Repeat selector level -> LMS mode, and LMS mode -> name for the log
SHUFFLE_MODES = ({0: 0, 10: 1, 20: 2}, {0: "Off", 1: "Songs", 2: "Albums"})
REPEAT_MODES = ({0: 0, 10: 2, 20: 1}, {0: "Off", 1: "Track", 2: "Playlist"})


class LMSPlugin:
    def __init__(self):
        self.url = ""
        self.auth = None

        # Sessions reuse TCP connections. requests.Session is not thread-safe,
        # so the polling worker gets its own session; commands from onCommand
        # (main thread) use self.http.
        self.http = requests.Session()
        self.http_worker = requests.Session()

        self.pollInterval = DEFAULT_ACTIVE_POLL
        self.offlinePollInterval = DEFAULT_INACTIVE_POLL
        self.nextPoll = 0

        self.players = []
        # mac -> player name from the last serverstatus (for log messages)
        self.player_names = {}
        self.max_playlists = DEFAULT_MAX_PLAYLISTS

        self.imageID = 0

        # Display text settings
        self.displayText = ""           # MessageText: line2

        # Logging / init
        self.initialized = False

        # Track device text limit (characters per field: station, artist, title)
        self.track_max_chars = 25

        # Track-change detection
        self.lastTrackIndex = {}

        # Server status tracking
        self.server_was_online = None
        self.last_success = 0
        self.offline_grace = 15
        self.last_update_version = ""

        # Saved playlists are global on LMS (not per player), like favorites
        self.playlist_cache = {"ts": 0, "data": []}

        # Favorites are global on LMS, so cache globally (not per player)
        self.favorites_cache = {"ts": 0, "data": []}

        self.listPollInterval = DEFAULT_LIST_REFRESH_MIN * 60

        # True when at least one player is playing or paused
        self.any_active = False

        # Unit -> (mac, kind), stored in Domoticz.Configuration() (see
        # UNIT_MAP_KEY). Used to find a player's devices and to route commands.
        self.unit_map = {}

        # updateEverything's fetch cycle (serverstatus + per-player status/lists)
        # runs on a background thread so a slow/unreachable server never blocks
        # Domoticz's single callback thread. The worker only calls the LMS query
        # helpers (which never touch Devices); all Devices[...] updates happen
        # in _processEverything(), on the main thread, from onHeartbeat.
        self._fetch_lock = threading.Lock()
        self._fetch_in_progress = False
        self._result_queue = queue.Queue()
        self._worker = None
        self._stopping = threading.Event()
        # Log lines written by the worker thread; logged on the main thread
        # (onHeartbeat/onStop), so the worker never calls into Domoticz.
        self._log_queue = queue.Queue()
        # Per thread: whether the last failed LMS query was a connection
        # error (worth a retry) rather than e.g. a read timeout.
        self._tls = threading.local()
        # Unit -> list shown in that playlist/favorites selector, so a
        # selected level maps to the item the user saw even if the cache
        # was refreshed in between.
        self._shown_lists = {}

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _read_migrated_parameter(self, field, legacy_field, default=""):
        """Read a named setting, falling back to its former ModeX field.

        Empty defaults on the new settings make existing Domoticz hardware
        configurations continue to work until they are saved with the new
        field names.
        """
        raw = Parameters.get(field, "")
        if raw is None or str(raw).strip() == "":
            raw = Parameters.get(legacy_field, "")
        if raw is None or str(raw).strip() == "":
            return default
        return raw

    def _read_migrated_boolean_parameter(self, field, legacy_field, default=False, extra_truthy=()):
        raw = self._read_migrated_parameter(field, legacy_field, "true" if default else "false")
        truthy = {"true", "1", "yes", "on"} | {v.lower() for v in extra_truthy}
        return str(raw).strip().lower() in truthy

    def _emit(self, level, msg):
        if self._worker is not None and threading.current_thread() is self._worker:
            self._log_queue.put((level, msg))
            return
        {"log": Domoticz.Log, "debug": Domoticz.Debug, "error": Domoticz.Error}[level](msg)

    def _flush_worker_log(self):
        """Main thread: write the log lines the worker queued."""
        while True:
            try:
                level, msg = self._log_queue.get_nowait()
            except queue.Empty:
                return
            self._emit(level, msg)

    def log(self, msg):
        self._emit("log", msg)

    def debug_log(self, msg):
        self._emit("debug", str(msg))

    def error(self, msg):
        self._emit("error", msg)

    def player_name(self, mac):
        return self.player_names.get(mac, mac or "Unknown")

    def log_player(self, mac, action):
        self.log(f"{self.player_name(mac)} | {action}")

    @staticmethod
    def level_label(name):
        """Selector level names are '|'-separated; a '|' inside a name would
        shift every following level."""
        return str(name).replace("|", "/")

    # ------------------------------------------------------------------
    # Unit -> (player, kind) mapping
    # ------------------------------------------------------------------
    @staticmethod
    def kind_from_name(name):
        """Device kind from the name suffix that this plugin gives its
        devices; anything else was the main (Control) device. Only used to
        migrate devices made by versions before 2.4.0."""
        for kind, suffix, *_ in DEVICE_KINDS[1:]:
            if str(name).endswith(suffix):
                return kind
        return "main"

    def _load_unit_map(self):
        try:
            raw = Domoticz.Configuration().get(UNIT_MAP_KEY, {})
        except Exception as e:
            self.error(f"Unable to read the device mapping: {e}")
            raw = {}
        self.unit_map = {}
        if not isinstance(raw, dict):
            return
        for unit, value in raw.items():
            try:
                mac, kind = value[0], value[1]
                unit = int(unit)
            except (TypeError, ValueError, IndexError, KeyError):
                continue
            if kind in KIND_NAMES and mac:
                self.unit_map[unit] = (mac, kind)

    def _save_unit_map(self):
        try:
            config = dict(Domoticz.Configuration())
            config[UNIT_MAP_KEY] = {str(u): [mac, kind] for u, (mac, kind) in self.unit_map.items()}
            Domoticz.Configuration(config)
        except Exception as e:
            self.error(f"Unable to save the device mapping: {e}")

    def _sync_unit_map(self):
        """Drop units that no longer exist, and map devices that are not in
        the mapping yet (devices made before 2.4.0) once, by the MAC in their
        description and their name suffix. After that a rename or an edited
        description no longer matters."""
        changed = False
        for unit in [u for u in self.unit_map if u not in Devices]:
            del self.unit_map[unit]
            changed = True

        taken = set(self.unit_map.values())
        migrated = 0
        for unit in sorted(Devices.keys()):
            if unit in self.unit_map:
                continue
            dev = Devices[unit]
            mac = (dev.Description or "").strip()
            if not mac:
                continue
            entry = (mac, self.kind_from_name(dev.Name))
            if entry in taken:
                self.log(f"Device '{dev.Name}' (Unit {unit}) looks like a duplicate and is not used.")
                continue
            self.unit_map[unit] = entry
            taken.add(entry)
            migrated += 1
            changed = True

        if migrated:
            self.log(f"Device mapping created for {migrated} existing device(s).")
        if changed:
            self._save_unit_map()

    def _load_device_icon(self):
        # The zip file on disk keeps its historical short name, but the
        # icon's Base (in icons.txt, used as the Images dict key) must start
        # with this plugin's key ("LyrionMusicServer") - Domoticz only loads
        # a plugin's pre-existing custom icons into Images at startup when
        # Base LIKE '<PluginKey>%'. The short "LMS" Base used before didn't
        # satisfy that, so Images never contained it on restart and it was
        # silently recreated (and re-logged as "created") every single time
        # instead of found.
        _ZIP_FILE = "LMS"
        _IMAGE = "LyrionMusicServer"
        existing_image = next(
            (image for name, image in Images.items()
             if str(name).casefold() == _IMAGE.casefold()),
            None,
        )
        if existing_image is not None:
            self.imageID = existing_image.ID
            self.log(f"Icons found in database (ImageID={self.imageID}).")
            return

        try:
            Domoticz.Image(f"{_ZIP_FILE}.zip").Create()
        except Exception as e:
            self.error(f"Unable to load icon pack '{_ZIP_FILE}.zip': {e}")
            return
        created_image = next(
            (image for name, image in Images.items()
             if str(name).casefold() == _IMAGE.casefold()),
            None,
        )
        if created_image is not None:
            self.imageID = created_image.ID
            self.log("Icons created and loaded.")
        else:
            self.error(f"Unable to load icon pack '{_ZIP_FILE}.zip'")

    def _apply_device_icon(self):
        if not self.imageID:
            return
        for device in Devices.values():
            if (getattr(device, "Type", None), getattr(device, "SubType", None)) == TEXT_DEVICE_TYPE:
                continue  # Text devices show no custom icon
            if device.Image != self.imageID:
                device.Update(nValue=device.nValue, sValue=device.sValue, Image=self.imageID)

    # ------------------------------------------------------------------
    # Domoticz lifecycle
    # ------------------------------------------------------------------
    def onStart(self):
        self.log(f"Starting Plugin version {Parameters['Version']}")

        self._load_device_icon()
        self._apply_device_icon()

        self._load_unit_map()
        self._sync_unit_map()

        # Poll interval (ActivePollingInterval)
        try:
            self.pollInterval = int(self._read_migrated_parameter("ActivePollingInterval", "Mode1", str(DEFAULT_ACTIVE_POLL)))
        except (TypeError, ValueError):
            self.log(f"ActivePollingInterval invalid, fallback to {DEFAULT_ACTIVE_POLL}s")
            self.pollInterval = DEFAULT_ACTIVE_POLL

        # Offline interval (InactivePollingInterval)
        inactive_raw = str(self._read_migrated_parameter("InactivePollingInterval", "Mode5", ""))
        if not inactive_raw:
            self.log(f"InactivePollingInterval is empty, fallback to {DEFAULT_INACTIVE_POLL}s")
            self.offlinePollInterval = DEFAULT_INACTIVE_POLL
        else:
            try:
                self.offlinePollInterval = int(inactive_raw)
            except (TypeError, ValueError):
                self.log(f"InactivePollingInterval invalid, fallback to {DEFAULT_INACTIVE_POLL}s")
                self.offlinePollInterval = DEFAULT_INACTIVE_POLL

        # List poll interval (ListRefreshInterval): minutes in the settings, seconds internally
        try:
            self.listPollInterval = int(self._read_migrated_parameter("ListRefreshInterval", "Mode6", str(DEFAULT_LIST_REFRESH_MIN))) * 60
        except (TypeError, ValueError):
            self.listPollInterval = DEFAULT_LIST_REFRESH_MIN * 60
            self.log(f"ListRefreshInterval invalid, fallback to {DEFAULT_LIST_REFRESH_MIN} min")

        # Max playlists (MaxPlaylists)
        try:
            self.max_playlists = int(self._read_migrated_parameter("MaxPlaylists", "Mode2", str(DEFAULT_MAX_PLAYLISTS)))
        except (TypeError, ValueError):
            self.max_playlists = DEFAULT_MAX_PLAYLISTS

        # Debug logging (EnableDebug)
        if self._read_migrated_boolean_parameter("EnableDebug", "Mode3", False):
            Domoticz.Debugging(1)
            self.log("Debug logging enabled")

        # Display text (MessageText)
        self.displayText = str(self._read_migrated_parameter("MessageText", "Mode4", ""))

        self.log(
            f"Poll interval: Online : {self.pollInterval}s | "
            f"Offline : {self.offlinePollInterval}s | Lists: {self.listPollInterval // 60}min"
        )
        self.log("Starting initialization ...... Please wait")

        # Server URL + Auth
        address = Parameters['Address'].strip()
        if '://' in address:
            # Full URL (e.g. https://... through a reverse proxy) - use as-is,
            # Port field is not appended since the URL already specifies one.
            self.url = f"{address.rstrip('/')}/jsonrpc.js"
        else:
            self.url = f"http://{address}:{Parameters['Port']}/jsonrpc.js"
        user = Parameters.get("Username", "")
        pwd = Parameters.get("Password", "")
        self.auth = (user, pwd) if user else None

        Domoticz.Heartbeat(5)
        self.nextPoll = time.time() + 2

    def onStop(self):
        # Let an in-flight poll finish (or abort between queries) before the
        # plugin is torn down: a thread still running inside Domoticz's
        # embedded interpreter at shutdown can hang or crash Domoticz.
        self._stopping.set()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=WORKER_JOIN_TIMEOUT)
            if worker.is_alive():
                self.error("Polling thread did not stop in time.")
        self._flush_worker_log()
        for session in (self.http, self.http_worker):
            try:
                session.close()
            except Exception:
                pass
        self.log("Plugin stopped.")

    def onDeviceRemoved(self, Unit):
        if self.unit_map.pop(Unit, None) is not None:
            self._save_unit_map()

    def onHeartbeat(self):
        # Process any fetch cycle(s) the background worker finished since the
        # last tick - main/callback thread, safe here to touch Devices[...].
        self._flush_worker_log()
        was_active = self.any_active
        processed = False
        while True:
            try:
                bundle = self._result_queue.get_nowait()
            except queue.Empty:
                break
            self._processEverything(bundle)
            processed = True

        now = time.time()

        # The interval for the cycle that just finished was picked from the
        # previous cycle's any_active. If playback has just started, switch
        # to the active interval right away instead of waiting out the
        # (much longer) inactive one.
        if processed and self.any_active and not was_active:
            self.nextPoll = min(self.nextPoll, now + self.pollInterval)

        if now < self.nextPoll:
            return

        self._triggerFetchEverything()

        # any_active reflects the previous completed cycle (the current one is
        # still in flight on the worker thread) - a one-cycle lag is an
        # acceptable trade-off for not blocking here to get a fresh value.
        active = self.any_active
        interval = self.pollInterval if active else self.offlinePollInterval
        if self.server_was_online is False:
            # Server offline: check again soon instead of after the
            # (possibly 60 minute) inactive interval
            interval = min(interval, OFFLINE_RETRY_POLL)

        self.debug_log(f"Heartbeat done, active={active}, next poll in {interval}s")
        self.nextPoll = now + interval

    def _triggerFetchEverything(self):
        """Starts the background worker for one polling cycle. Runs on the main
        thread; only starts a thread and returns immediately."""
        with self._fetch_lock:
            if self._fetch_in_progress:
                self.debug_log("Fetch already in progress, skipping this heartbeat trigger.")
                return
            self._fetch_in_progress = True

        if self._stopping.is_set():
            with self._fetch_lock:
                self._fetch_in_progress = False
            return

        self._worker = threading.Thread(target=self._fetchEverythingWorker, daemon=True)
        self._worker.start()

    def _fetchEverythingWorker(self):
        """Runs on a background thread. Does ONLY the blocking LMS queries
        (get_serverstatus/get_status/get_cached_playlists/get_cached_favorites -
        none of which touch Devices) and hands raw results back through
        self._result_queue. Devices[...] creation/updates happen in
        _processEverything(), on the main thread, afterwards."""
        bundle = {"status": {}}
        try:
            server = self.get_serverstatus()
            bundle["server"] = server
            players = (server.get("players_loop", []) or []) if server else []
            players = [p for p in players if isinstance(p, dict)]
            bundle["players"] = players

            for p in players:
                if self._stopping.is_set():
                    return
                mac = p.get("playerid")
                if not mac:
                    continue
                # Keep None (query failed) distinct from an empty status, so
                # a transient failure does not turn the player "Off".
                bundle["status"][mac] = self.get_status(mac)

            if self._stopping.is_set():
                return
            if players:
                bundle["playlists"] = self.get_cached_playlists()
                bundle["favorites"] = self.get_cached_favorites()
        except Exception as e:
            self.error(f"Polling cycle failed: {e}")
        finally:
            if not self._stopping.is_set():
                self._result_queue.put(bundle)
            with self._fetch_lock:
                self._fetch_in_progress = False

    # ------------------------------------------------------------------
    # LMS JSON helper
    # ------------------------------------------------------------------
    def lms_query_raw(self, player, cmd_array):
        if self._stopping.is_set():
            return None
        data = {"id": 1, "method": "slim.request", "params": [player, cmd_array]}
        # The polling worker uses its own session (requests.Session is not thread-safe)
        session = self.http_worker if threading.current_thread() is self._worker else self.http
        self._tls.connect_failed = False
        try:
            r = session.post(self.url, json=data, auth=self.auth, timeout=REQUEST_TIMEOUT)
            r.raise_for_status()

            # JSON decoding can fail even if HTTP is 200 (e.g. proxy/HTML)
            payload = r.json()

            if not isinstance(payload, dict):
                self.debug_log(f"LMS returned unexpected JSON type ({type(payload).__name__}): {payload}")
                return None

            result = payload.get("result")
            if isinstance(result, dict):
                self.debug_log(f"Query: player={player}, cmd={cmd_array}, result keys={sorted(result.keys())}")
            else:
                self.debug_log(f"Query: player={player}, cmd={cmd_array}, result={result!r}")
            self.last_success = time.time()

            if self.server_was_online is not True:
                if self.server_was_online is False:
                    self.log("Lyrion Music Server is ONLINE.")
                self.server_was_online = True

            if result is not None and not isinstance(result, dict):
                self.debug_log(f"LMS returned unexpected result type ({type(result).__name__}), ignored")
                return None
            return result

        except requests.exceptions.RequestException as e:
            # Network/HTTP errors only. ConnectionError includes ConnectTimeout;
            # a ReadTimeout means the server got the request but answered late.
            self._tls.connect_failed = isinstance(e, requests.exceptions.ConnectionError)
            now = time.time()
            if self.server_was_online is not False:
                if now - self.last_success > self.offline_grace:
                    self.log(f"Lyrion Music Server is OFFLINE ({e})")
                    self.server_was_online = False

            self.debug_log(f"LMS query network/HTTP failed: {e}")
            return None

        except ValueError as e:
            # JSON decode error from r.json()
            self.debug_log(f"LMS returned invalid JSON: {e}")
            return None

    def get_serverstatus(self):
        return self.lms_query_raw("", ["serverstatus", 0, 999])

    def get_status(self, playerid):
        # Only the artist tag is used; title, current_title and remoteMeta
        # are always part of the answer.
        return self.lms_query_raw(playerid, ["status", "-", 1, "tags:a"])

    def send_playercmd(self, playerid, cmd_array):
        """Runs on the Domoticz thread. Retried once, only after a connection
        error while the server is known to be online (e.g. a dropped
        keep-alive connection). Not after a read timeout: the server then
        usually ran the command already, and a playlist would start twice."""
        result = self.lms_query_raw(playerid, cmd_array)
        if result is None and self.server_was_online and getattr(self._tls, "connect_failed", False):
            time.sleep(0.2)
            result = self.lms_query_raw(playerid, cmd_array)
        return result

    # ------------------------------------------------------------------
    # DISPLAY TEXT
    # ------------------------------------------------------------------
    def send_display_text(self, playerid, line2_text):
        if not playerid or not line2_text:
            return

        line1 = DISPLAY_SUBJECT[:64].replace('"', "'")
        line2 = line2_text[:128].replace('"', "'")
        d = DISPLAY_DURATION

        cmd = [
            "show",
            f"line1:{line1}",
            f"line2:{line2}",
            f"duration:{d}",
            "brightness:4",
            "font:large",
        ]

        self.send_playercmd(playerid, cmd)
        self.log(f"Display text sent to {self.player_name(playerid)}: '{line1}' / '{line2}' ({d}s)")

    def find_player_devices(self, mac):
        """Units of one player as a dict kind -> Unit (None when missing)."""
        units = dict.fromkeys(KIND_NAMES)
        for unit, (unit_mac, kind) in sorted(self.unit_map.items()):
            if unit_mac == mac and units[kind] is None and unit in Devices:
                units[kind] = unit
        return units

    def ensure_player_devices(self, name, mac):
        """Create the devices this player is missing."""
        units = self.find_player_devices(mac)
        if all(units.values()):
            return units

        used_units = set(Devices.keys()) | set(self.unit_map.keys())
        created = False
        for kind, suffix, type_name, switchtype, options in DEVICE_KINDS:
            if units[kind] is not None:
                continue
            unit = next((i for i in range(1, 256) if i not in used_units), None)
            if unit is None:
                self.error(f"No free Domoticz units available (1..255). Cannot create device "
                           f"'{name} {suffix}' for player '{name}' ({mac}).")
                break
            kwargs = dict(Name=f"{name} {suffix}", Unit=unit, TypeName=type_name,
                          Description=mac, Used=1)
            if type_name != "Text":
                # Domoticz shows no custom icon on a Text device
                kwargs["Image"] = self.imageID
            if switchtype is not None:
                kwargs["Switchtype"] = switchtype
            if options is not None:
                kwargs["Options"] = dict(options)
            Domoticz.Device(**kwargs).Create()
            used_units.add(unit)
            self.unit_map[unit] = (mac, kind)
            units[kind] = unit
            created = True
            self.log(f"{suffix} device created for {name}")

        if created:
            self._save_unit_map()
        return units

    # ------------------------------------------------------------------
    # PLAYLISTS (global on LMS)
    # ------------------------------------------------------------------
    def get_player_playlists(self):
        """Saved playlists of the server (the same for every player)."""
        result = self.lms_query_raw("", ["playlists", 0, self.max_playlists])
        if result is None:
            return None  # query failed - caller keeps the previous list

        pl_loop = result.get("playlists_loop", []) or []
        playlists = []
        for p in pl_loop[: self.max_playlists]:
            name = p.get("playlist", "")
            plid = p.get("id")
            if name:
                playlists.append({"id": plid, "name": name})
        return playlists

    def get_cached_playlists(self):
        """Worker thread only: refreshes the list when it is older than
        ListRefreshInterval. A failed query is not cached."""
        now = time.time()
        entry = self.playlist_cache
        if entry["ts"] and now - entry["ts"] < self.listPollInterval:
            return entry["data"]

        playlists = self.get_player_playlists()
        if playlists is None:
            return entry["data"]
        self.playlist_cache = {"ts": now, "data": playlists}
        return playlists

    def get_cached_favorites(self):
        """Worker thread only, see get_cached_playlists."""
        now = time.time()
        entry = self.favorites_cache
        if entry["ts"] and now - entry["ts"] < self.listPollInterval:
            return entry["data"]

        favorites = self.get_player_favorites()
        if favorites is None:
            return entry["data"]
        self.favorites_cache = {"ts": now, "data": favorites}
        return favorites

    def update_player_playlist_selector(self, plsel_unit, playlists, active_playlist_name=None):
        if plsel_unit not in Devices:
            return

        dev_pl = Devices[plsel_unit]

        if not playlists:
            levelnames = "Select|No playlists"
        else:
            levelnames = "Select|" + "|".join(self.level_label(p["name"]) for p in playlists)

        opts = {
            "LevelNames": levelnames,
            "LevelActions": "",
            "SelectorStyle": "1",
        }

        self._shown_lists[plsel_unit] = list(playlists or [])
        if dev_pl.Options.get("LevelNames", "") != levelnames:
            dev_pl.Update(nValue=0, sValue=dev_pl.sValue, Options=opts)
            dev_pl = Devices[plsel_unit]
            self.log(f"Playlist selector updated for '{dev_pl.Name}'.")

        if active_playlist_name and playlists:
            for idx, pinfo in enumerate(playlists):
                if pinfo["name"] == active_playlist_name:
                    expected_level = (idx + 1) * 10
                    if dev_pl.sValue != str(expected_level):
                        self.log(f"Setting playlist selector '{dev_pl.Name}' to level {expected_level} for '{active_playlist_name}'")
                        dev_pl.Update(nValue=0, sValue=str(expected_level))
                    break
        else:
            if dev_pl.sValue != "0":
                dev_pl.Update(nValue=0, sValue="0")

    def play_playlist_for_player(self, mac, Level, unit=None):
        # The list shown in this selector; the Domoticz thread never fetches
        playlists = self._shown_lists.get(unit, self.playlist_cache["data"])
        idx = int(Level // 10) - 1
        if idx < 0 or idx >= len(playlists):
            self.error("Invalid playlist index.")
            return

        pl = playlists[idx]
        playlist_name = pl["name"]
        playlist_id = pl["id"]

        if self.send_playercmd(mac, ["playlistcontrol", "cmd:load", f"playlist_id:{playlist_id}"]) is None:
            self.error(f"Failed to load playlist '{playlist_name}' on {self.player_name(mac)}.")
            return
        self.log(f"Loaded playlist '{playlist_name}' (ID {playlist_id}) on {self.player_name(mac)}")

    # ------------------------------------------------------------------
    # FAVORITES
    # LMS favorites are global
    # ------------------------------------------------------------------
    def get_player_favorites(self):
        result = self.lms_query_raw("", ["favorites", "items", 0, 50])
        if result is None:
            return None  # query failed - caller keeps the previous list

        fav_loop = result.get("loop_loop", []) or []
        favorites = []

        for f in fav_loop:
            name = f.get("name", "")
            fid = f.get("id")
            if name and fid and f.get("hasitems") == 0:
                favorites.append({"id": fid, "name": name})

        return favorites

    def update_favorites_selector(self, fav_unit, favorites):
        if fav_unit not in Devices:
            return

        dev_fav = Devices[fav_unit]

        if not favorites:
            levelnames = "Select|No favorites"
        else:
            parts = ["Select"]
            for f in favorites:
                short_name = self.level_label(f["name"][:25])
                candidate = "|".join(parts + [short_name])
                if len(candidate) > 150:
                    break
                parts.append(short_name)
            levelnames = "|".join(parts)
        # Only the favorites that fit in the selector are shown
        self._shown_lists[fav_unit] = list(favorites or [])[:max(0, levelnames.count("|"))] if favorites else []

        opts = {
            "LevelNames": levelnames,
            "LevelActions": "",
            "SelectorStyle": "1",
        }

        if dev_fav.Options.get("LevelNames", "") != levelnames:
            self.debug_log(f"Updating Favorites list. String length: {len(levelnames)}")
            dev_fav.Update(nValue=0, sValue=dev_fav.sValue, Options=opts)

    # ------------------------------------------------------------------
    # MAIN UPDATE LOOP
    # ------------------------------------------------------------------
    def _processEverything(self, bundle):
        """Devices[...]-touching part of one polling cycle, given the raw data
        already fetched by _fetchEverythingWorker(). Safe to call from the
        main thread only."""
        server = bundle.get("server")
        if not server:
            self.any_active = False
            # Only after the offline grace (server_was_online False), so a
            # short network hiccup does not mark everything red.
            if self.server_was_online is False:
                self._mark_players_timed_out(set())
            return

        self.players = bundle.get("players", [])
        for p in self.players:
            mac = p.get("playerid")
            if mac:
                self.player_names[mac] = p.get("name", mac)

        # LMS update notification
        update_msg = server.get("newversion", "")
        clean_msg = ""
        if update_msg:
            clean_msg = re.sub('<[^<]+?>', '', str(update_msg)).strip()
            # Keep only the first sentence: the rest is a language-dependent
            # "click here ..." link text.
            clean_msg = re.split(r'(?<=[.!?])\s', clean_msg, maxsplit=1)[0].strip()
            if clean_msg and clean_msg != self.last_update_version:
                try:
                    Domoticz.Status(f"{clean_msg}")
                except Exception as e:
                    self.error(f"Unable to send update notification: {e}")
                self.last_update_version = clean_msg
        else:
            self.last_update_version = ""

        # New players -> create devices
        for p in self.players:
            name = p.get("name", "Unknown")
            mac = p.get("playerid", "")
            if mac:
                self.ensure_player_devices(name, mac)

        # Players that are gone or no longer connected to LMS (e.g. unplugged)
        online = {
            p.get("playerid") for p in self.players
            if p.get("playerid") and str(p.get("connected", 1)) == "1"
        }
        self._mark_players_timed_out(online)
        bundle["online"] = online

        any_active = False

        # Update all players. One player with unexpected data must not stop
        # the update of the others.
        for p in self.players:
            mac = p.get("playerid")
            if not mac:
                continue
            try:
                if self._update_player(mac, bundle, clean_msg):
                    any_active = True
            except Exception as e:
                self.error(f"Updating {self.player_name(mac)} failed: {e}")

        self.any_active = any_active

        if not self.initialized:
            self.log("Initialization complete:")
            self.log(f" Players              : {len(self.players)}")
            self.log(f" Devices              : {len(Devices)}")
            self.log(f" Max playlists        : {self.max_playlists}")
            self.initialized = True

    def _set_timed_out(self, unit, timed_out):
        """Show a device as unreachable (red) in Domoticz, or clear that."""
        if unit not in Devices:
            return
        dev = Devices[unit]
        if dev.TimedOut != timed_out:
            dev.Update(nValue=dev.nValue, sValue=dev.sValue, TimedOut=timed_out)

    def _mark_players_timed_out(self, online_macs):
        """Mark the devices of every player that is not in online_macs as
        timed out; they are cleared again by the next good status."""
        newly_offline = set()
        for unit, (mac, _kind) in self.unit_map.items():
            if mac in online_macs or unit not in Devices or Devices[unit].TimedOut:
                continue
            self._set_timed_out(unit, 1)
            newly_offline.add(mac)
        for mac in sorted(newly_offline):
            self.log(f"{self.player_name(mac)} | not reachable, devices marked as timed out")

    def _update_player(self, mac, bundle, clean_msg):
        """Updates the devices of one player. Returns True when it is playing
        or paused (used to pick the polling interval)."""
        units = self.find_player_devices(mac)
        main, vol, text, shuffle, repeat, plsel, favsel = (
            units[k] for k in ("main", "volume", "track", "shuffle", "repeat", "playlists", "favorites")
        )

        st = bundle.get("status", {}).get(mac)
        if st is None:
            # Status query failed this cycle: keep the devices as they are
            # instead of switching the player off.
            self.debug_log(f"No status for {self.player_name(mac)} this cycle, devices left unchanged")
            return False

        if mac in bundle.get("online", ()):
            for unit in units.values():
                if unit is not None:
                    self._set_timed_out(unit, 0)

        try:
            power = int(st.get("power", 0))
        except (TypeError, ValueError):
            power = 0
        mode = st.get("mode", "stop")
        sel_level = {"pause": 10, "play": 20, "stop": 30}.get(mode, 0)
        if power == 0:
            sel_level = 0

        active = power == 1 and mode in ("play", "pause")

        try:
            remote = int(st.get("remote", 0))
        except (TypeError, ValueError):
            remote = 0

        # Main selector
        if main in Devices:
            dev_main = Devices[main]
            n = 1 if power else 0
            s = str(sel_level)
            if dev_main.nValue != n or dev_main.sValue != s:
                dev_main.Update(nValue=n, sValue=s)

        # Volume
        if vol in Devices:
            dev_vol = Devices[vol]
            raw = st.get("mixer volume", 0)
            try:
                parsed_vol = int(float(str(raw).replace("%", "")))
            except (TypeError, ValueError):
                parsed_vol = 0

            # LMS reports a negative "mixer volume" when the player is
            # muted (e.g. -25 means "muted, was at 25"). A Domoticz
            # Dimmer's sValue must be 0-100, so represent a muted player
            # as volume 0 instead of writing a negative, out-of-range
            # value.
            new_vol = max(0, min(100, parsed_vol))
            new_sval = str(new_vol)

            if dev_vol.sValue != new_sval:
                self.debug_log(f"{self.player_name(mac)} | Volume changed to {new_sval}%")
                dev_vol.Update(nValue=2 if new_vol > 0 else 0, sValue=new_sval)

        # Track Text
        if text in Devices:
            dev_text = Devices[text]

            if power == 0 or mode in ["stop", "pause"]:
                label = "\U0001F514 LMS update available" if clean_msg else ""

                if dev_text.sValue != label:
                    dev_text.Update(nValue=0, sValue=label)

            else:
                rm = st.get("remoteMeta", {}) or {}
                if not isinstance(rm, dict):
                    rm = {}
                pl_loop = st.get("playlist_loop", []) or []

                current_title = str(st.get("current_title", "") or "")
                title = ""
                artist = ""
                station = ""

                if remote == 1:
                    station = current_title
                    title = str(rm.get("title", "") or "")
                    artist = str(rm.get("artist", "") or "")
                else:
                    if isinstance(pl_loop, list) and pl_loop and isinstance(pl_loop[0], dict):
                        title = str(pl_loop[0].get("title", "") or "")
                        artist = str(pl_loop[0].get("artist", "") or "")
                    if not title:
                        title = current_title

                n = self.track_max_chars
                lines = []
                # Metadata comes from LMS / the radio station's stream, so
                # escape it before it is put into HTML.
                if station:
                    lines.append(f"&#128251; <b><span style='color:#969696;'>{html.escape(station[:n])}</span></b>")
                if artist:
                    lines.append(f"&#127908; <span style='color:#FFD700;'>{html.escape(artist[:n])}</span>")
                if title and title != station:
                    lines.append(f"&#127925; <span style='color:#FFA500 !important;'>{html.escape(title[:n])}</span>")

                # Max 255 chars: drop whole lines instead of cutting a tag in half.
                while lines and len("<br>".join(lines)) > 255:
                    lines.pop()
                label = "<br>".join(lines) if lines else " "

                track_index = st.get("playlist_cur_index")
                changed = False

                if track_index is not None:
                    if self.lastTrackIndex.get(mac) != track_index:
                        changed = True
                        self.lastTrackIndex[mac] = track_index

                if dev_text.sValue != label or changed:
                    dev_text.Update(nValue=0, sValue=label)

        # Shuffle
        if shuffle in Devices:
            dev_shuffle = Devices[shuffle]
            try:
                shuffle_state = int(st.get("playlist shuffle", 0))
            except (TypeError, ValueError):
                shuffle_state = 0
            level = shuffle_state * 10
            if dev_shuffle.sValue != str(level):
                dev_shuffle.Update(nValue=0, sValue=str(level))

        # Repeat status update
        if repeat in Devices:
            dev_repeat = Devices[repeat]
            try:
                repeat_state = int(st.get("playlist repeat", 0))  # 0=Off, 1=Track, 2=Playlist
            except (TypeError, ValueError):
                repeat_state = 0

            level_map = {0: "0", 1: "20", 2: "10"}
            new_level = level_map.get(repeat_state, "0")

            if dev_repeat.sValue != new_level:
                dev_repeat.Update(nValue=0, sValue=new_level)

        # Playlist selector update
        if plsel:
            try:
                playlist_tracks = int(st.get("playlist_tracks", 0))
            except (TypeError, ValueError):
                playlist_tracks = 0
            playlist_name = st.get("playlist_name", "")
            playlist_is_active = (playlist_tracks > 1 and playlist_name not in ("", None) and remote == 0)
            self.update_player_playlist_selector(
                plsel, bundle.get("playlists", self.playlist_cache["data"]),
                active_playlist_name=playlist_name if playlist_is_active else None
            )

        if favsel:
            self.update_favorites_selector(favsel, bundle.get("favorites", self.favorites_cache["data"]))
            # The favorites selector is a launcher: back to "Select" once
            # the player stops or is switched off (like the playlist selector).
            if favsel in Devices and not active and Devices[favsel].sValue != "0":
                Devices[favsel].Update(nValue=0, sValue="0")

        return active

    # ------------------------------------------------------------------
    # COMMAND HANDLER
    # ------------------------------------------------------------------
    def onCommand(self, Unit, Command, Level, Hue):
        if Unit not in Devices:
            return

        entry = self.unit_map.get(Unit)
        if entry is None:
            self.error(f"Device {Unit} ('{Devices[Unit].Name}') does not belong to a player, command ignored.")
            return
        mac, kind = entry
        dev = Devices[Unit]
        self.nextPoll = time.time() + 1

        self.debug_log(f"onCommand: Unit={Unit}, Name={dev.Name}, Command={Command}, Level={Level}, mac={mac}, kind={kind}")

        if kind == "favorites" and Command == "Set Level":
            if Level == 0:
                dev.Update(nValue=0, sValue="0")
                return

            # The list shown in this selector; the Domoticz thread never fetches
            favorites = self._shown_lists.get(Unit, self.favorites_cache["data"])
            idx = int(Level // 10) - 1
            if 0 <= idx < len(favorites):
                fav = favorites[idx]
                result = self.send_playercmd(mac, ["favorites", "playlist", "play", f"item_id:{fav['id']}"])
                if result is not None:
                    self.log(f"Playing Favorite: {fav['name']}")
                    dev.Update(nValue=1, sValue=str(Level))
                else:
                    self.error(f"Failed to play Favorite '{fav['name']}' on {self.player_name(mac)}.")
            else:
                self.error("Invalid favorite index.")
            return

        if kind == "playlists" and Command == "Set Level":
            if Level == 0:
                dev.Update(nValue=0, sValue="0")
                return
            self.play_playlist_for_player(mac, Level, Unit)
            return

        if kind == "actions" and Command == "Set Level":
            self.handle_actions(dev, mac, Level)
            return

        if kind in ("shuffle", "repeat"):
            self.handle_playlist_mode(dev, mac, kind, Command, Level)
            return

        if Command in ["On", "Off"] and kind == "main":
            self.handle_power(dev, mac, Command)
            return

        if kind == "volume" and Command == "Set Level":
            self.handle_volume(dev, mac, Level)
            return

        if kind == "volume" and Command in ("On", "Off"):
            self.handle_mute(dev, mac, Command == "Off")
            return

        if Command == "Set Level" and kind == "main":
            self.handle_main_playback(dev, mac, Level)
            return

    # ------------------------------------------------------------------
    # Command helpers
    # ------------------------------------------------------------------
    def handle_playlist_mode(self, dev, mac, kind, Command, Level):
        """Shuffle (Off/Songs/Albums) and Repeat (Off/Playlist/Track) selectors."""
        level_to_mode, mode_names = SHUFFLE_MODES if kind == "shuffle" else REPEAT_MODES
        if Command == "Off":
            Level = 0
        elif Command != "Set Level":
            return
        mode = level_to_mode.get(Level, 0)
        mode_name = mode_names.get(mode, f"Unknown ({mode})")

        if self.send_playercmd(mac, ["playlist", kind, str(mode)]) is not None:
            dev.Update(nValue=1 if mode > 0 else 0, sValue=str(Level))
            self.log_player(mac, f"{kind.capitalize()} {mode_name}")
        else:
            self.error(f"Failed to set {kind.capitalize()} {mode_name} on {self.player_name(mac)}.")

    def handle_volume(self, dev, mac, Level):
        result = self.send_playercmd(mac, ["mixer", "volume", str(Level)])
        if result is not None:
            dev.Update(nValue=2 if Level > 0 else 0, sValue=str(Level))
            self.log_player(mac, f"Volume {Level}%")
        else:
            self.error(f"Failed to set Volume {Level}% on {self.player_name(mac)}.")

    def handle_mute(self, dev, mac, mute):
        """The switch of the Volume dimmer: Off mutes, On unmutes. The next
        poll shows the volume again (a muted player is shown as 0)."""
        label = "Mute" if mute else "Unmute"
        if self.send_playercmd(mac, ["mixer", "muting", "1" if mute else "0"]) is not None:
            if mute:
                dev.Update(nValue=0, sValue="0")
            self.nextPoll = time.time() + 1
            self.log_player(mac, label)
        else:
            self.error(f"Failed to {label} {self.player_name(mac)}.")

    def handle_actions(self, dev, mac, Level):
        if Level == 10:
            if self.displayText:
                self.send_display_text(mac, self.displayText)
            else:
                self.log("No display text configured in parameters (MessageText).")
            dev.Update(nValue=0, sValue="0")
            return

        if Level == 20:
            # Players from the last poll: no extra serverstatus query here
            others = [p.get("playerid") for p in self.players if p.get("playerid") not in (None, "", mac)]
            if not others:
                self.log("No other players found, nothing to sync.")
            else:
                self.log(f"Syncing all players to {self.player_name(mac)}")
            for pid in others:
                if self.send_playercmd(pid, ["sync", mac]) is None:
                    self.error(f"Failed to sync {self.player_name(pid)} to {self.player_name(mac)}.")
                    break

            dev.Update(nValue=0, sValue="0")
            return

        if Level == 30:
            self.log(f"Unsyncing {self.player_name(mac)}")
            self.send_playercmd(mac, ["sync", "-"])
            dev.Update(nValue=0, sValue="0")
            return

        dev.Update(nValue=0, sValue="0")

    def handle_power(self, dev, mac, Command):
        if Command == "On":
            result = self.send_playercmd(mac, ["power", "1"])
            if result is not None:
                dev.Update(nValue=1, sValue=dev.sValue)
                self.log_player(mac, "Power On")
            else:
                self.error(f"Failed to power On {self.player_name(mac)}.")
        elif Command == "Off":
            result = self.send_playercmd(mac, ["power", "0"])
            if result is not None:
                dev.Update(nValue=0, sValue="0")
                self.log_player(mac, "Power Off")
            else:
                self.error(f"Failed to power Off {self.player_name(mac)}.")

    def handle_main_playback(self, dev, mac, Level):
        if Level == 0:
            self.handle_power(dev, mac, "Off")
            return

        if Level == 10:
            result = self.send_playercmd(mac, ["pause", "1"])
            if result is not None:
                dev.Update(nValue=1, sValue="10")
                self.log_player(mac, "Pause")
            else:
                self.error(f"Failed to Pause {self.player_name(mac)}.")
            return

        if Level == 20:
            result = self.send_playercmd(mac, ["play"])
            if result is not None:
                dev.Update(nValue=1, sValue="20")
                self.log_player(mac, "Play")
            else:
                self.error(f"Failed to Play {self.player_name(mac)}.")
            return

        if Level == 30:
            result = self.send_playercmd(mac, ["stop"])
            if result is not None:
                dev.Update(nValue=1, sValue="30")
                self.log_player(mac, "Stop")
            else:
                self.error(f"Failed to Stop {self.player_name(mac)}.")
            return


_plugin = LMSPlugin()


def onStart():
    _plugin.onStart()


def onStop():
    _plugin.onStop()


def onHeartbeat():
    _plugin.onHeartbeat()


def onCommand(Unit, Command, Level, Hue):
    _plugin.onCommand(Unit, Command, Level, Hue)


def onDeviceRemoved(Unit):
    _plugin.onDeviceRemoved(Unit)
