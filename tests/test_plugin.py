"""Tests for the Lyrion plugin with a fake Domoticz module and a fake LMS.

Run from the repository root: python3 -m pytest -q tests
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))


class FakeDomoticz(types.ModuleType):
    """Minimal legacy Domoticz framework: devices, configuration, logging."""

    def __init__(self):
        super().__init__("Domoticz")
        self.devices = {}
        self.config = {}
        self.messages = []
        fake = self

        class Device:
            def __init__(self, Name, Unit, TypeName=None, Switchtype=None, Options=None,
                         Image=0, Description="", Used=1):
                self.Name = Name
                self.Unit = Unit
                self.TypeName = TypeName
                self.Description = Description
                self.Options = Options or {}
                self.Image = Image
                self.nValue = 0
                self.sValue = "0"
                self.TimedOut = 0

            def Create(self):
                fake.devices[self.Unit] = self

            def Update(self, nValue, sValue, Options=None, TimedOut=0, Image=None):
                self.nValue = nValue
                self.sValue = sValue
                self.TimedOut = TimedOut
                if Options is not None:
                    self.Options = Options
                if Image is not None:
                    self.Image = Image

        class Image:
            def __init__(self, filename):
                pass

            def Create(self):
                pass

        self.Device = Device
        self.Image = Image

    def Configuration(self, new=None):
        if new is not None:
            self.config = dict(new)
        return dict(self.config)

    def Log(self, message):
        self.messages.append(("log", message))

    def Status(self, message):
        self.messages.append(("status", message))

    def Error(self, message):
        self.messages.append(("error", message))

    def Debug(self, message):
        pass

    def Debugging(self, level):
        pass

    def Heartbeat(self, seconds):
        pass

    def errors(self):
        return [m for kind, m in self.messages if kind == "error"]


fake_domoticz = FakeDomoticz()
sys.modules.setdefault("Domoticz", fake_domoticz)

import plugin  # noqa: E402

MAC = "00:04:20:aa:bb:cc"
OTHER_MAC = "00:04:20:dd:ee:ff"

PARAMETERS = {
    "Version": "2.4.1", "Address": "127.0.0.1", "Port": "9000", "Username": "", "Password": "",
    "ActivePollingInterval": "10", "InactivePollingInterval": "600", "ListRefreshInterval": "10",
    "MaxPlaylists": "5", "MessageText": "Hello", "EnableDebug": "false",
}

OLD_DEVICE_NAMES = ["Control", "Volume", "Track", "Actions", "Shuffle", "Repeat", "Playlists", "Favorites"]


class FakeLMS:
    """Answers lms_query_raw() like a Lyrion Music Server with two players."""

    def __init__(self, plugin_instance):
        self.plugin = plugin_instance
        self.online = True
        self.sent = []
        self.players = [
            {"playerid": MAC, "name": "Living", "connected": 1},
            {"playerid": OTHER_MAC, "name": "Kitchen", "connected": 1},
        ]
        self.status = {
            "power": 1, "mode": "play", "mixer volume": 30, "remote": 0,
            "playlist_loop": [{"title": "Song", "artist": "Band"}],
            "playlist shuffle": 0, "playlist repeat": 0, "playlist_tracks": 1,
        }

    def query(self, player, cmd):
        if not self.online:
            self.plugin.server_was_online = False
            return None
        self.plugin.server_was_online = True
        self.sent.append((player, cmd))
        if cmd[0] == "serverstatus":
            return {"players_loop": [dict(p) for p in self.players]}
        if cmd[0] == "status":
            return dict(self.status)
        if cmd[0] == "playlists":
            return {"playlists_loop": [{"playlist": "Rock | 80s", "id": 11}, {"playlist": "Jazz", "id": 12}]}
        if cmd[0] == "favorites":
            return {"loop_loop": [{"name": "Radio 1", "id": "f.1", "hasitems": 0}]}
        return {}

    def commands(self):
        return [c for c in self.sent if c[1][0] not in ("serverstatus", "status", "playlists", "favorites")]


class LyrionPluginTests(unittest.TestCase):
    def setUp(self):
        fake_domoticz.devices = {}
        fake_domoticz.config = {}
        fake_domoticz.messages = []
        self.devices = fake_domoticz.devices
        self.plugin = plugin.LMSPlugin()
        self.lms = FakeLMS(self.plugin)
        self.plugin.lms_query_raw = self.lms.query
        patches = [
            mock.patch.object(plugin, "Devices", self.devices, create=True),
            mock.patch.object(plugin, "Parameters", PARAMETERS, create=True),
            mock.patch.object(plugin, "Images", {"LyrionMusicServer": types.SimpleNamespace(ID=5)}, create=True),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_old_devices(self, mac=MAC, name="Living", first_unit=1):
        """Devices as made by versions before 2.4.0 (no stored mapping)."""
        for offset, suffix in enumerate(OLD_DEVICE_NAMES):
            unit = first_unit + offset
            fake_domoticz.Device(Name=f"{name} {suffix}", Unit=unit, Description=mac).Create()

    def poll(self):
        """One polling cycle, run synchronously."""
        self.plugin._fetchEverythingWorker()
        self.plugin._processEverything(self.plugin._result_queue.get_nowait())

    def unit_of(self, mac, kind):
        return self.plugin.find_player_devices(mac)[kind]

    # --- device mapping -------------------------------------------------
    def test_existing_devices_are_mapped_once_and_stored(self):
        self.add_old_devices()
        self.plugin.onStart()

        self.assertEqual(8, len(self.plugin.unit_map))
        self.assertEqual((MAC, "volume"), self.plugin.unit_map[2])
        self.assertEqual((MAC, "track"), self.plugin.unit_map[3])
        self.assertIn(plugin.UNIT_MAP_KEY, fake_domoticz.config)

        # A restart loads the stored mapping instead of migrating again
        restarted = plugin.LMSPlugin()
        restarted._load_unit_map()
        self.assertEqual(self.plugin.unit_map, restarted.unit_map)

    def test_new_player_gets_all_devices(self):
        self.plugin.onStart()
        self.poll()

        self.assertEqual(16, len(self.devices))
        for mac in (MAC, OTHER_MAC):
            units = self.plugin.find_player_devices(mac)
            self.assertTrue(all(units.values()), units)
        self.assertEqual("Living Control", self.devices[self.unit_of(MAC, "main")].Name)

    def test_rename_and_edited_description_keep_routing(self):
        self.add_old_devices()
        self.plugin.onStart()
        self.poll()
        created = len(self.devices)

        volume = self.devices[2]
        volume.Name = "Living sound"
        volume.Description = "my notes"
        self.lms.sent.clear()
        self.plugin.onCommand(2, "Set Level", 45, 0)
        self.poll()

        self.assertEqual([(MAC, ["mixer", "volume", "45"])], self.lms.commands())
        self.assertEqual(created, len(self.devices), "a rename must not create new devices")

    def test_missing_main_device_only_recreates_main(self):
        self.add_old_devices()
        del self.devices[1]
        self.plugin.onStart()
        self.poll()

        living = [u for u, (mac, _kind) in self.plugin.unit_map.items() if mac == MAC]
        self.assertEqual(8, len(living))
        self.assertIn(2, living)

    def test_removed_device_is_dropped_and_recreated(self):
        self.plugin.onStart()
        self.poll()
        shuffle = self.unit_of(MAC, "shuffle")

        del self.devices[shuffle]
        self.plugin.onDeviceRemoved(shuffle)
        self.assertNotIn(shuffle, self.plugin.unit_map)

        self.poll()
        self.assertIsNotNone(self.unit_of(MAC, "shuffle"))

    def test_command_on_unknown_device_is_ignored(self):
        self.plugin.onStart()
        fake_domoticz.Device(Name="Other", Unit=200).Create()

        self.plugin.onCommand(200, "On", 0, 0)

        self.assertEqual([], self.lms.commands())
        self.assertTrue(any("does not belong to a player" in m for m in fake_domoticz.errors()))

    # --- status ---------------------------------------------------------
    def test_status_updates_volume_track_and_lists(self):
        self.plugin.onStart()
        self.poll()

        self.assertEqual("30", self.devices[self.unit_of(MAC, "volume")].sValue)
        self.assertIn("Song", self.devices[self.unit_of(MAC, "track")].sValue)
        self.assertEqual("20", self.devices[self.unit_of(MAC, "main")].sValue)
        playlists = self.devices[self.unit_of(MAC, "playlists")].Options["LevelNames"]
        self.assertEqual("Select|Rock / 80s|Jazz", playlists)

    def test_playlists_are_fetched_once_for_all_players(self):
        self.plugin.onStart()
        self.poll()

        queries = [c for c in self.lms.sent if c[1][0] == "playlists"]
        self.assertEqual([("", ["playlists", 0, 5])], queries)

    def test_failed_status_leaves_devices_unchanged(self):
        self.plugin.onStart()
        self.poll()
        main = self.devices[self.unit_of(MAC, "main")]

        self.plugin._processEverything({
            "server": {"players_loop": self.lms.players},
            "players": self.lms.players,
            "status": {MAC: None, OTHER_MAC: None},
        })
        self.assertEqual("20", main.sValue)

    def test_offline_server_marks_devices_timed_out_and_recovers(self):
        self.plugin.onStart()
        self.poll()

        self.lms.online = False
        self.poll()
        self.assertTrue(all(d.TimedOut == 1 for d in self.devices.values()))

        self.lms.online = True
        self.poll()
        self.assertTrue(all(d.TimedOut == 0 for d in self.devices.values()))

    def test_unplugged_player_is_marked_timed_out(self):
        self.plugin.onStart()
        self.poll()

        self.lms.players = [p for p in self.lms.players if p["playerid"] != OTHER_MAC]
        self.poll()

        self.assertEqual(1, self.devices[self.unit_of(OTHER_MAC, "main")].TimedOut)
        self.assertEqual(0, self.devices[self.unit_of(MAC, "main")].TimedOut)

    def test_short_hiccup_does_not_mark_devices(self):
        self.plugin.onStart()
        self.poll()

        self.plugin.server_was_online = True  # still inside the offline grace
        self.plugin._processEverything({"status": {}})
        self.assertTrue(all(d.TimedOut == 0 for d in self.devices.values()))

    # --- commands -------------------------------------------------------
    def test_playlist_and_favorite_commands_use_cached_lists(self):
        self.plugin.onStart()
        self.poll()
        self.lms.sent.clear()

        self.plugin.onCommand(self.unit_of(MAC, "playlists"), "Set Level", 20, 0)
        self.plugin.onCommand(self.unit_of(MAC, "favorites"), "Set Level", 10, 0)

        self.assertEqual([
            (MAC, ["playlistcontrol", "cmd:load", "playlist_id:12"]),
            (MAC, ["favorites", "playlist", "play", "item_id:f.1"]),
        ], self.lms.sent)

    def test_favorites_selector_resets_when_player_stops(self):
        self.plugin.onStart()
        self.poll()
        favorites = self.devices[self.unit_of(MAC, "favorites")]
        self.plugin.onCommand(favorites.Unit, "Set Level", 10, 0)
        self.assertEqual("10", favorites.sValue)

        self.lms.status["mode"] = "stop"
        self.poll()
        self.assertEqual("0", favorites.sValue)

    def test_sync_uses_last_poll_without_serverstatus(self):
        self.plugin.onStart()
        self.poll()
        self.lms.sent.clear()

        self.plugin.onCommand(self.unit_of(MAC, "actions"), "Set Level", 20, 0)

        self.assertEqual([(OTHER_MAC, ["sync", MAC])], self.lms.sent)

    def test_main_selector_and_volume_commands(self):
        self.plugin.onStart()
        self.poll()
        self.lms.sent.clear()

        main = self.unit_of(MAC, "main")
        self.plugin.onCommand(main, "Set Level", 10, 0)
        self.plugin.onCommand(main, "Off", 0, 0)
        self.plugin.onCommand(self.unit_of(MAC, "shuffle"), "Set Level", 20, 0)
        self.plugin.onCommand(self.unit_of(MAC, "repeat"), "Set Level", 10, 0)

        self.assertEqual([
            (MAC, ["pause", "1"]),
            (MAC, ["power", "0"]),
            (MAC, ["playlist", "shuffle", "2"]),
            (MAC, ["playlist", "repeat", "2"]),
        ], self.lms.sent)

    def test_command_is_not_retried_while_server_is_offline(self):
        self.plugin.onStart()
        self.poll()
        calls = []

        def offline(player, cmd):
            calls.append(cmd)
            self.plugin.server_was_online = False
            return None

        self.plugin.lms_query_raw = offline
        self.plugin.server_was_online = False
        self.assertIsNone(self.plugin.send_playercmd(MAC, ["play"]))
        self.assertEqual(1, len(calls))

    def test_command_is_retried_once_while_server_is_online(self):
        calls = []

        def flaky(player, cmd):
            calls.append(cmd)
            # First attempt: dropped connection
            self.plugin._tls.connect_failed = len(calls) == 1
            return None if len(calls) == 1 else {}

        self.plugin.lms_query_raw = flaky
        self.plugin.server_was_online = True
        with mock.patch.object(plugin.time, "sleep"):
            self.assertEqual({}, self.plugin.send_playercmd(MAC, ["play"]))
        self.assertEqual(2, len(calls))

    def test_command_is_not_retried_after_a_read_timeout(self):
        plugin_instance = plugin.LMSPlugin()
        plugin_instance.url = "http://127.0.0.1:9000/jsonrpc.js"
        plugin_instance.server_was_online = True
        plugin_instance.last_success = plugin.time.time()
        plugin_instance.http = mock.Mock()
        plugin_instance.http.post.side_effect = plugin.requests.exceptions.ReadTimeout("read timed out")

        self.assertIsNone(plugin_instance.send_playercmd(MAC, ["playlistcontrol", "cmd:load", "playlist_id:1"]))
        self.assertEqual(1, plugin_instance.http.post.call_count)

    def test_command_is_retried_after_a_dropped_connection(self):
        plugin_instance = plugin.LMSPlugin()
        plugin_instance.url = "http://127.0.0.1:9000/jsonrpc.js"
        plugin_instance.server_was_online = True
        plugin_instance.last_success = plugin.time.time()
        answer = mock.Mock()
        answer.json.return_value = {"result": {}}
        plugin_instance.http = mock.Mock()
        plugin_instance.http.post.side_effect = [plugin.requests.exceptions.ConnectionError("reset"), answer]

        with mock.patch.object(plugin.time, "sleep"):
            self.assertEqual({}, plugin_instance.send_playercmd(MAC, ["play"]))
        self.assertEqual(2, plugin_instance.http.post.call_count)

    def test_volume_switch_mutes_and_unmutes(self):
        self.plugin.onStart()
        self.poll()
        self.lms.sent.clear()
        volume = self.devices[self.unit_of(MAC, "volume")]

        self.plugin.onCommand(volume.Unit, "Off", 0, 0)
        self.assertEqual("0", volume.sValue)
        self.plugin.onCommand(volume.Unit, "On", 0, 0)

        self.assertEqual([(MAC, ["mixer", "muting", "1"]), (MAC, ["mixer", "muting", "0"])], self.lms.commands())

    def test_offline_server_is_polled_again_soon(self):
        self.plugin.onStart()
        self.plugin.server_was_online = False
        self.plugin.any_active = False
        self.plugin.nextPoll = 0
        with mock.patch.object(self.plugin, "_triggerFetchEverything"):
            self.plugin.onHeartbeat()
        self.assertLessEqual(self.plugin.nextPoll - plugin.time.time(), plugin.OFFLINE_RETRY_POLL + 1)

    def test_worker_thread_logs_through_the_main_thread(self):
        self.plugin.onStart()
        fake_domoticz.messages = []

        worker = plugin.threading.Thread(target=self.plugin.log, args=("from worker",))
        self.plugin._worker = worker
        worker.start()
        worker.join()
        self.assertEqual([], fake_domoticz.messages)

        self.plugin._flush_worker_log()
        self.assertEqual([("log", "from worker")], fake_domoticz.messages)

    def test_selected_playlist_is_the_one_shown_in_the_selector(self):
        self.plugin.onStart()
        self.poll()
        # The cache is refreshed after the selector was drawn
        self.plugin.playlist_cache = {"ts": 1, "data": [{"id": 99, "name": "New"}]}
        self.lms.sent.clear()

        self.plugin.onCommand(self.unit_of(MAC, "playlists"), "Set Level", 20, 0)
        self.assertEqual([(MAC, ["playlistcontrol", "cmd:load", "playlist_id:12"])], self.lms.sent)

    def test_status_query_asks_only_for_the_artist_tag(self):
        self.plugin.onStart()
        self.poll()

        status_queries = {tuple(c[1]) for c in self.lms.sent if c[1][0] == "status"}
        self.assertEqual({("status", "-", 1, "tags:a")}, status_queries)

    def test_track_device_gets_no_custom_icon(self):
        self.plugin.onStart()
        self.poll()

        self.assertEqual(0, self.devices[self.unit_of(MAC, "track")].Image)
        self.assertEqual(5, self.devices[self.unit_of(MAC, "volume")].Image)

    def test_shuffle_and_repeat_off_and_main_level_zero(self):
        self.plugin.onStart()
        self.poll()
        self.lms.sent.clear()

        self.plugin.onCommand(self.unit_of(MAC, "shuffle"), "Off", 0, 0)
        self.plugin.onCommand(self.unit_of(MAC, "repeat"), "Set Level", 20, 0)
        self.plugin.onCommand(self.unit_of(MAC, "main"), "Set Level", 0, 0)

        self.assertEqual([
            (MAC, ["playlist", "shuffle", "0"]),
            (MAC, ["playlist", "repeat", "1"]),
            (MAC, ["power", "0"]),
        ], self.lms.sent)
        self.assertEqual("20", self.devices[self.unit_of(MAC, "repeat")].sValue)
        self.assertEqual("0", self.devices[self.unit_of(MAC, "main")].sValue)

    def test_track_text_is_escaped(self):
        self.plugin.onStart()
        self.lms.status["playlist_loop"] = [{"title": "<b>x</b> & y", "artist": "A"}]
        self.poll()

        text = self.devices[self.unit_of(MAC, "track")].sValue
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; y", text)


if __name__ == "__main__":
    unittest.main()
