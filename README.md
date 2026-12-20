beam - play a local audio file on the Sonos Beam
===============================================

From Spencer
------------

The Sonos Beam isn't able to play anything arbitrarily, I would really have loved to use it as a speaker for my computer
without having to plug it in, but nooo, it's so useless. You have to upgrade to the Sonos Arc Ultra.

We have some consolation that https://github.com/SoCo/SoCo figured out how to control Sonos speakers, so we're using that.
We can at least send local audio files over the network. This is still an audio-only use case, as real-time audio over the network
seems to have poor latency. That'll be something we can try to work on over time.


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

TODO
----
- [ ] Tray icon: show Beam state (playing/paused/volume) in the system tray,
      with pause/play and stop actions.
- [ ] Queue management: add files to the queue and clear it, so
      next/prev work with more than one track.
- [ ] Play a directory of files as a playlist.
- [ ] Detach mode: keep the HTTP server alive after the terminal closes.
- [ ] Revisit live system-audio streaming with lower buffering.
- [ ] Spotify support: play tracks/albums/playlists by link or ID
      (x-sonos-spotify URIs); search by name via the Spotify Web API.
- [ ] YouTube support: fetch audio (e.g. yt-dlp) and play it on the Beam.
