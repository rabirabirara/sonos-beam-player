beam - play a local audio file on the Sonos Beam
===============================================

Usage
-----
    beam <file> [--ip IP] [--volume N] [--config PATH]
    beam play <file>        (same as above)
    beam play | resume      beam pause        beam stop
    beam next | prev
    beam volume [N]         beam volume up|down [N]    beam volume +5
    beam seek <seconds|M:SS>
    beam shuffle on|off     beam repeat all|one|off
    beam mute | unmute
    beam status | init

Notes: next/prev only do something when there is more than one track
in the queue (a single file has no next track, and the Beam errors).
Seek works on files; it does not apply to live radio streams.

Supported formats: MP3, WAV, FLAC, OGG, M4A, AIFF, WMA.
The file is served over HTTP from this machine for the duration of
playback only; nothing is copied to the speaker.

Finding the Beam (first match wins)
-----------------------------------
1. --ip flag
2. BEAM_IP environment variable
3. Config file: %APPDATA%\sonos-beam-player\config.json
   (override with --config or BEAM_CONFIG)
4. SSDP discovery on the LAN, matched by the stored RINCON UID when
   one is known, so a DHCP address change does not break it.

After a successful connection, the resolved IP and UID are written
back to the config file. Run "beam --init" once to discover and save.

Setup
-----
    python -m pip install -r requirements.txt

To run "beam" from anywhere, add this folder to your PATH
(System Properties > Environment Variables, or a user PATH edit).
Otherwise run beam.cmd directly from this folder.
