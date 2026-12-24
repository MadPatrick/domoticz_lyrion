# 🎵 Lyrion Music Server Plugin (Extended)
![Status](https://img.shields.io/badge/Status-Stable-brightgreen)
![Domoticz](https://img.shields.io/badge/Domoticz-2024%2B-blue)
![Python](https://img.shields.io/badge/Python-3.x-yellow)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

This plugin provides full integration between **Lyrion Music Server (LMS)** and **Domoticz**.  
The plugin has been fully rewritten, extended, tested, and is stable on Domoticz 2024+.

---
### 🎛️ **LMS Remote Control**
- Power On/Off
- Play / Pause / Stop
- Volume control (dimmer); the dimmer's on/off switch mutes and unmutes the player
- Shuffle (Off / Songs / Albums) and Repeat (Off / Playlist / Track)
- Sync all players to this player / Unsync
- Send a configurable text to the player display

### 📡 **Automatic Player Detection**
- Detects all connected LMS players automatically
- Creates a set of Domoticz devices for each player:
  Control, Volume, Track, Actions, Shuffle, Repeat, Playlists and Favorites
- You can rename the devices and change their description in Domoticz: the plugin remembers which device belongs to which player (since 2.4.0)
- When LMS is offline, or a player is unplugged, its devices are shown as timed out (red) until it is back. While LMS is offline the plugin checks every minute, so the devices recover quickly
- Don't need some of the devices (e.g. Shuffle for a radio player)? Set them to **not used** in Domoticz instead of deleting them: a deleted device is created again on the next poll

### 📊 **Player Information**
- Playback status
- Volume
- Current station, artist and title (Track text device)
- Notification when an LMS update is available

### 🎶 **Playlists and Favorites**
- Start one of the saved LMS playlists from a selector
- Start one of the (global) LMS favorites from a selector
- Playlists and favorites are the same for every player (they are stored on LMS); each player's selector starts them on that player
- Favorites: only the top level is shown (favorites inside a folder are skipped), at most 50, and the selector shows as many as fit in about 150 characters

### 🧠 **JSON-RPC Communication**
- Uses the LMS `jsonrpc.js` interface
- Optional HTTPS: enter a full URL (e.g. `https://lms.example.com:9443`) as Server IP
- Note: over plain HTTP the username and password are sent unencrypted (Basic Auth). Use HTTPS through a reverse proxy if that matters on your network.

---

## 🛠️ Technical Improvements

- New plugin structure following Domoticz 2024+ standards
- Heartbeat fix (no crashes for missing functions)
- Faster player status parsing
- Reduced API requests → more efficient CPU usage
- Improved error handling + debug logging

---

## ⬆️ Upgrading to 2.4.0

On its first start, 2.4.0 links the existing devices to their players by their current name and description, and remembers that link from then on. So rename devices only **after** this update: a device that was renamed before (for example "Living Volume" renamed to "Living sound") is not recognised, and the plugin creates a new device for it. You can then delete the old one.

---

## 📦 Installation

### Prerequisites

1. Domoticz 2024+ with Python plugin support enabled.
2. Python 3 with the matching Python development package for your system.
3. Install the required Python library:

```bash
sudo apt-get update
sudo apt-get install python3 python3-dev python3-requests
```

Or install the Python dependency with pip:

```bash
python3 -m pip install -r requirements.txt
```

`Domoticz` is provided by Domoticz and is not a pip dependency.

Clone the plugin into the Domoticz plugin folder:

```bash
cd /home/<user>/domoticz/plugins
git clone https://github.com/MadPatrick/domoticz_lyrion.git lyrion
sudo systemctl restart domoticz

```

## 🧪 Tests

The tests use a fake Domoticz module and a fake LMS, so they run without either:

```bash
python3 -m pip install pytest
python3 -m pytest -q tests
```
