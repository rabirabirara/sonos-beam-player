#!/usr/bin/env python3
"""beam - play a local audio file on the Sonos Beam over the LAN.

Usage:
    beam <file> [--ip IP] [--volume N] [--config PATH]
    beam --status
    beam --stop
    beam --init

The Beam is found in this order: --ip flag, BEAM_IP env var, config file,
then SSDP discovery (matched by stored RINCON UID when available).
After a successful connection the resolved IP and UID are written back
to the config file, so later runs work unprompted even if the IP changes.

The file is served over HTTP from this machine for the duration of
playback only. Nothing is copied to the speaker.
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from soco import SoCo
except ImportError:
    sys.exit("soco is not installed. Run: python -m pip install -r requirements.txt")

SUPPORTED = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aiff", ".aif", ".wma"}
MIME = {
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac",
    ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".aiff": "audio/aiff",
    ".aif": "audio/aiff", ".wma": "audio/x-ms-wma",
}


def default_config_path():
    appdata = os.environ.get("APPDATA")
    base = appdata if appdata else os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "sonos-beam-player", "config.json")


def load_config(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(path, cfg):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")


def discover_speakers(timeout=8.0):
    """SSDP M-SEARCH for ZonePlayers. Returns list of dicts with ip, uid, model."""
    msg = (
        "M-SEARCH * HTTP/1.1\r\n"
        "HOST: 239.255.255.250:1900\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 3\r\n"
        "ST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n"
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    # Bind to the interface that reaches the multicast group; an unbound
    # socket may send from the wrong interface and never hear a reply.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("239.255.255.250", 1900))
        sock.bind((probe.getsockname()[0], 0))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
    sock.sendto(msg.encode(), ("239.255.255.250", 1900))
    sock.settimeout(timeout)
    found = {}
    while True:
        try:
            data, _addr = sock.recvfrom(4096)
        except socket.timeout:
            break
        text = data.decode("utf-8", "ignore")
        for line in text.splitlines():
            if line.lower().startswith("location:"):
                url = line.split(":", 1)[1].strip()
                if url in found:
                    continue
                try:
                    with urllib.request.urlopen(url, timeout=5) as resp:
                        root = ET.fromstring(resp.read())
                    dev = root.find("{*}device")  # default namespace in the doc
                    if dev is None:
                        continue
                    ip = url.split("/")[2].split(":")[0]
                    found[url] = {
                        "ip": ip,
                        "uid": (dev.findtext("{*}UDN") or "").replace("uuid:", ""),
                        "model": dev.findtext("{*}modelName") or "?",
                        "name": dev.findtext("{*}friendlyName") or "?",
                    }
                except Exception:
                    pass
    sock.close()
    return list(found.values())


def resolve_speaker(args, cfg):
    """Return (ip, uid_or_None). Raises SystemExit on failure."""
    candidates = []
    if args.ip:
        candidates.append(("flag", args.ip))
    if os.environ.get("BEAM_IP"):
        candidates.append(("env BEAM_IP", os.environ["BEAM_IP"]))
    if cfg.get("ip"):
        candidates.append(("config", cfg["ip"]))

    for source, ip in candidates:
        try:
            speaker = SoCo(ip)
            _ = speaker.player_name  # verify it answers
            print(f"Beam found via {source}: {ip} ({speaker.player_name})")
            return ip, speaker.uid
        except Exception as exc:
            print(f"{source} {ip} did not answer: {exc}", file=sys.stderr)

    print("Trying SSDP discovery...")
    speakers = discover_speakers()
    if not speakers:
        sys.exit("No Sonos speaker found on the LAN.")
    if cfg.get("uid"):
        for sp in speakers:
            if sp["uid"] == cfg["uid"]:
                print(f"Beam found by UID {sp['uid']}: {sp['ip']} ({sp['name']})")
                return sp["ip"], sp["uid"]
        print(f"Configured UID {cfg['uid']} not seen; using first speaker found.", file=sys.stderr)
    sp = speakers[0]
    print(f"Beam found by SSDP: {sp['ip']} ({sp['model']})")
    return sp["ip"], sp["uid"]


def local_ip_for(target_ip):
    """Local address used to reach target_ip (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((target_ip, 1400))
        return s.getsockname()[0]


class FileHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    file_path = None  # set on server instance
    serve_name = None

    def log_message(self, *a):
        pass

    def do_GET(self):
        if urllib.parse.unquote(self.path) != "/" + self.serve_name:
            self.send_response(404)
            self.end_headers()
            return
        size = os.path.getsize(self.file_path)
        start, end = 0, size - 1
        status = 200
        range_header = self.headers.get("Range", "")
        if range_header.startswith("bytes="):
            try:
                parts = range_header[6:].split("-", 1)
                start = int(parts[0]) if parts[0] else 0
                end = int(parts[1]) if len(parts) > 1 and parts[1] else size - 1
                status = 206
            except ValueError:
                pass
        end = max(start, min(end, size - 1))
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", MIME.get(os.path.splitext(self.file_path)[1].lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(self.file_path, "rb") as fh:
            fh.seek(start)
            remaining = length
            try:
                while remaining > 0:
                    data = fh.read(min(65536, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
            except (BrokenPipeError, ConnectionResetError):
                pass  # speaker closed early (finished / seeked away)


def play_file(args, cfg, config_path, speaker_ip, uid):
    path = os.path.abspath(args.file)
    if not os.path.isfile(path):
        sys.exit(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED:
        sys.exit(f"Unsupported format {ext}. Supported: {', '.join(sorted(SUPPORTED))}")

    if uid and cfg.get("uid") != uid:
        cfg["uid"] = uid
    if cfg.get("ip") != speaker_ip:
        cfg["ip"] = speaker_ip
    save_config(config_path, cfg)

    server = ThreadingHTTPServer(("0.0.0.0", 0), FileHandler)
    server.file_path = path
    server.serve_name = os.path.basename(path)
    FileHandler.file_path = path
    FileHandler.serve_name = os.path.basename(path)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        speaker = SoCo(speaker_ip)
        url = f"http://{local_ip_for(speaker_ip)}:{port}/{urllib.parse.quote(os.path.basename(path))}"
        volume = args.volume if args.volume is not None else cfg.get("volume")
        if volume is not None:
            speaker.volume = int(volume)
        print(f"Playing {path} on {speaker.player_name} (volume {speaker.volume})")
        speaker.play_uri(url)
        started = time.time()
        last_report = 0.0
        while True:
            time.sleep(1.0)
            info = speaker.get_current_transport_info()
            if info["current_transport_state"] == "STOPPED" and time.time() - started > 3:
                print("Playback finished.")
                break
            if time.time() - last_report >= 10:
                last_report = time.time()
                track = speaker.get_current_track_info()
                print(f"  {track.get('position', '?')} / {track.get('duration', '?')}")
    except KeyboardInterrupt:
        print("\nServer stopped (playback may continue briefly from the speaker buffer).")
    finally:
        server.shutdown()


def parse_seek_position(text):
    """Accept seconds ('90') or H:MM:SS / M:SS. Return SoCo 'H:MM:SS' string."""
    try:
        if ":" in text:
            parts = [int(p) for p in text.split(":")]
        else:
            parts = [int(text)]
    except ValueError:
        sys.exit(f"Bad seek position: {text!r} (use seconds or M:SS)")
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3], parts[-2], parts[-1]
    return f"{h}:{m:02d}:{s:02d}"


CONTROL_COMMANDS = {
    "play", "pause", "resume", "stop", "next", "prev", "previous",
    "volume", "seek", "shuffle", "repeat", "mute", "unmute",
    "status", "init",
}


def handle_control(argv, config_path, cfg):
    """Playback controls. Returns True if argv was a control command."""
    if not argv or argv[0] not in CONTROL_COMMANDS:
        return False
    cmd, rest = argv[0], argv[1:]

    if cmd == "init":
        ip, uid = resolve_speaker(argparse.Namespace(ip=None), cfg)
        cfg.update({"ip": ip, "uid": uid})
        save_config(config_path, cfg)
        print(f"Wrote {config_path}: ip={ip} uid={uid}")
        return True

    ip, uid = resolve_speaker(argparse.Namespace(ip=None), cfg)
    if uid and cfg.get("uid") != uid:
        cfg["uid"] = uid
    if cfg.get("ip") != ip:
        cfg["ip"] = ip
    save_config(config_path, cfg)
    speaker = SoCo(ip)

    try:
        if cmd == "play" and rest:
            # `beam play <file>` reuses the file path, keeping the
            # server alive until playback ends.
            ns = argparse.Namespace(file=rest[0], volume=None, ip=None)
            play_file(ns, cfg, config_path, ip, uid)
        elif cmd in ("play", "resume"):
            speaker.play()
            print("Playing.")
        elif cmd == "pause":
            speaker.pause()
            print("Paused.")
        elif cmd == "stop":
            speaker.stop()
            print("Stopped.")
        elif cmd == "next":
            speaker.next()
            print("Next track.")
        elif cmd in ("prev", "previous"):
            speaker.previous()
            print("Previous track.")
        elif cmd == "volume":
            if not rest:
                print(f"Volume: {speaker.volume} (mute={speaker.mute})")
            elif rest[0] in ("up", "down"):
                delta = int(rest[1]) if len(rest) > 1 else 5
                speaker.volume = max(0, min(100, speaker.volume + delta if rest[0] == "up" else speaker.volume - delta))
                print(f"Volume: {speaker.volume}")
            elif rest[0].startswith(("+", "-")):
                speaker.volume = max(0, min(100, speaker.volume + int(rest[0])))
                print(f"Volume: {speaker.volume}")
            else:
                speaker.volume = int(rest[0])
                print(f"Volume: {speaker.volume}")
        elif cmd == "seek":
            if not rest:
                sys.exit("Usage: beam seek <seconds|M:SS>")
            speaker.seek(parse_seek_position(rest[0]))
            print(f"Seeked to {rest[0]}.")
        elif cmd == "shuffle":
            if not rest or rest[0].lower() in ("on", "true", "1"):
                speaker.shuffle = True
            elif rest[0].lower() in ("off", "false", "0"):
                speaker.shuffle = False
            else:
                sys.exit("Usage: beam shuffle on|off")
            print(f"Shuffle: {speaker.shuffle}")
        elif cmd == "repeat":
            mode = (rest[0].lower() if rest else "off")
            speaker.repeat = {"all": True, "one": "ONE", "off": False}[mode] if mode in ("all", "one", "off") else sys.exit("Usage: beam repeat all|one|off")
            print(f"Repeat: {speaker.repeat}")
        elif cmd == "mute":
            speaker.mute = True
            print("Muted.")
        elif cmd == "unmute":
            speaker.mute = False
            print("Unmuted.")
        elif cmd == "status":
            print(f"{speaker.player_name} ({ip}) volume={speaker.volume} mute={speaker.mute}")
            print(f"shuffle={speaker.shuffle} repeat={speaker.repeat} play_mode={speaker.play_mode}")
            print(speaker.get_current_transport_info())
            print(speaker.get_current_track_info())
    except SystemExit:
        raise
    except Exception as exc:
        sys.exit(f"{cmd} failed: {exc}")
    return True


def main():
    argv = sys.argv[1:]
    config_path = os.environ.get("BEAM_CONFIG") or default_config_path()
    cfg = load_config(config_path)
    if handle_control(argv, config_path, cfg):
        return

    parser = argparse.ArgumentParser(description="Play a local audio file on the Sonos Beam.")
    parser.add_argument("file", nargs="?", help="Local audio file to play")
    parser.add_argument("--ip", help="Beam IP address (overrides env/config)")
    parser.add_argument("--volume", type=int, help="Volume 0-100 (overrides config)")
    parser.add_argument("--config", help="Config file path (default: APPDATA/sonos-beam-player/config.json)")
    parser.add_argument("--status", action="store_true", help="Show speaker name, volume, and current state")
    parser.add_argument("--stop", action="store_true", help="Stop playback")
    parser.add_argument("--init", action="store_true", help="Discover the Beam and write the config file")
    args = parser.parse_args()

    config_path = args.config or os.environ.get("BEAM_CONFIG") or default_config_path()
    cfg = load_config(config_path)

    if args.init:
        ip, uid = resolve_speaker(args, cfg)
        cfg.update({"ip": ip, "uid": uid})
        save_config(config_path, cfg)
        print(f"Wrote {config_path}: ip={ip} uid={uid}")
        return

    if not args.file and not args.status and not args.stop:
        parser.print_help()
        sys.exit(2)

    ip, uid = resolve_speaker(args, cfg)
    if uid and cfg.get("uid") != uid:
        cfg["uid"] = uid
    if cfg.get("ip") != ip:
        cfg["ip"] = ip
    save_config(config_path, cfg)

    speaker = SoCo(ip)
    if args.status:
        print(f"{speaker.player_name} ({ip}) volume={speaker.volume}")
        print(speaker.get_current_transport_info())
        print(speaker.get_current_track_info())
        return
    if args.stop:
        speaker.stop()
        print("Stopped.")
        return
    play_file(args, cfg, config_path, ip, uid)


if __name__ == "__main__":
    main()
