# mosaic-remote protocol

Version 1, a draft: it changes freely until the first release. The server (`server/`) and the app (`ios/`) follow this file. A change to it changes both, in the same commit.

## Connection

- **TCP with TLS 1.3**, to the computer's fixed address and port (47321 by default). There is one connection, and one phone at a time: a new phone that proves it's allowed replaces the old one.
- **The server's certificate** is self-signed. The app accepts it only if its SHA-256 fingerprint matches the one from the QR code. No certificate authority is involved.
- **Everything travels in frames:**

  ```
  type    u8
  length  u32, big-endian: the payload's size
  payload length bytes
  ```

  Times are in microseconds (`i64`, big-endian), and JSON is UTF-8.

## Pairing

The QR code that `mosaic-remote serve --pair` prints holds:

```
mosaic-remote://<address>:<port>?token=<pairing token>&fp=<certificate SHA-256, hex>
```

1. The app connects, checks the fingerprint, and sends `hello` with the `token`.
2. The server replies `welcome` with a new `secret` for this phone. It keeps only a hash of it, in `devices.json`.
3. The app keeps the address, port, fingerprint and secret in the Keychain. Later connections send `secret` instead of `token`.

## Frame types

| Type | Name | From | Payload |
| --- | --- | --- | --- |
| 0x01 | hello | phone | JSON: `{"protocol": 1, "app": "1.0", "device": "<uuid>", "name": "iPhone", "token" or "secret": "…"}` |
| 0x02 | welcome | server | JSON: `{"protocol": 1, "server": "0.1.0", "secret": "…" (on pairing only)}`; or `{"error": "…"}`, then the connection closes |
| 0x10 | command | phone | JSON: `{"id": 7, "cmd": "…", …}`, see "Commands" |
| 0x11 | reply | server | JSON: `{"id": 7, "ok": true, "result": …}` or `{"id": 7, "ok": false, "error": "…"}` |
| 0x20 | state | server | JSON: the whole state after `welcome`, then only what changed (same shape, fields left out are unchanged) |
| 0x30 | video | server | Binary: see "Video" |
| 0x31 | audio | server | Binary: see "Sound" |
| 0x40 | ping | both | 8 bytes: the sender's clock; the other side sends them back as `pong` |
| 0x41 | pong | both | The 8 bytes of the ping |

## Video

```
flags         u8: bit 0 = keyframe, bit 1 = a still frame (paused step or seek)
pts           i64: when to show it, on the stream's clock
tiles         u8: N, the number of tiles in this frame (1 when enlarged)
per tile      N × 16 bytes:
                time    i64: the video time this tile shows in this frame
                x, y    u16 each: the tile's top-left corner in the frame, in pixels
                w, h    u16 each: its size, in pixels
access unit   the rest: H.264, Annex B (start codes); SPS and PPS before every keyframe
```

The tiles are packed in the frame in rows, left to right, in tile order (tile 0 is the first part). The app cuts the decoded frame into one view per tile using these rectangles; it never relies on the layout itself, so the computer may change how it packs them.

The tile times make markers precise: when a finger touches **Start**, the app takes the time of the tile shown at that moment.

## Sound

Only the enlarged tile has sound.

```
pts           i64: on the stream's clock, like the video
data          the rest: one raw AAC-LC frame (no ADTS header)
```

The sound is always AAC-LC, 48 kHz, stereo, whatever the file has: the state's `audio` says so, with its AudioSpecificConfig (base64, `EZA=`). Each frame is 1024 samples. Its `pts` is on the same clock as the pictures, so the app plays them together. The grid, and a file without sound, send no `audio` frames.

The volume and mute in the state are applied by the app, to the sound it plays.

## State

```json
{
  "folders": ["Videos", "Series"],
  "playlist": {"folder": "0/Series/S1", "videos": ["…"], "index": 2},
  "video": {"id": "0/Series/S1/Episode 3.mkv", "name": "Episode 3.mkv", "duration": 2700.0, "fps": 23.976},
  "grid": {"rows": 3, "cols": 3},
  "part": 300.0,
  "position": 41.2,
  "enlarged": null,
  "playing": true,
  "volume": 80,
  "muted": false,
  "audio": {"codec": "aac", "config": "EZA=", "rate": 48000, "channels": 2},
  "markers": [{"id": "…", "start": 12.0, "end": 30.5, "tags": ["intro"]}],
  "tags": ["intro", "credits"]
}
```

- **`part`:** the length of one part, as duration / N.
- **`position`:** the point within the parts that the grid's time bar shows. With a tile enlarged, it is that tile's point within its part.
- **`enlarged`:** the enlarged tile's number, or `null` for the grid.
- **`markers`:** those of the current video.

Videos and folders are named by **ids**, never by paths: `<folder number>/<path inside that chosen folder>`. The server refuses any id that leads outside the chosen folders.

## Commands

| cmd | Fields | Does |
| --- | --- | --- |
| `browse` | `folder` (id, or none for the chosen folders) | Result: `{"folders": [ids], "videos": [{"id", "name", "duration", "markers"}]}` |
| `open` | `video` (id) | Plays it; the playlist becomes the videos of its folder |
| `next`, `previous` | | The next or previous video of the playlist |
| `play`, `pause` | | Play or pause, like the desktop: only the enlarged tile when one is enlarged |
| `seek` | `position` (s), `exact` (bool) | The grid's time bar or the enlarged tile's (see `position`) |
| `skip` | `seconds` (±) | Double-tap: ±10 |
| `grid` | `rows`, `cols` (1–3) | Changes the grid and keeps the same point in the parts |
| `enlarge` | `tile` | Enlarges that tile, with its sound |
| `shrink` | | Back to the grid |
| `part` | `step` (+1 / −1) | Swipe: the next or previous part, enlarged, from its start |
| `volume` | `level` (0–100) | |
| `mute` | `muted` (bool) | |
| `frame` | `time` (s, video time) | Paused: shows that exact frame (Start's touch time, then jog steps) |
| `step` | `frames` (±n) | Paused: moves by n frames from the frame shown (the jog strip, ±1 buttons) |
| `marker_add` | `start`, `end`, `tags` | Result: the marker with its `id` |
| `marker_edit` | `marker` (its id), and any of `start`, `end` (or `null`), `tags` | Result: the marker as saved |
| `marker_delete` | `marker` (its id) | |

A marker's `id` never changes, even when the marker is edited. Its `tags` are cleaned up as in the tagger (spaces trimmed, a tag given twice kept once, whatever its case); it needs at least one, and `end`, when given, comes after `start`. Every change is saved at once, and the state's `markers` and `tags` follow.

A command that can't be done answers `ok: false` with a sentence to show (an id outside the chosen folders, a number out of range, `part` with no tile enlarged…). `grid` with no video open sets the grid for the next one. `frame` and `step` pause first.

## When the phone goes away

The server pauses and stops encoding when one of these happens:

- the connection closes;
- no `ping` arrives for 5 seconds;
- the app goes to the background.

The app sends a `pause` before it goes, when it can. After 5 seconds without a ping, the server closes the connection. When the phone reconnects, the server sends the whole state and a keyframe, and stays paused until it receives `play`.

If the phone can't take the frames as fast as they come (more than 1.5 s of them waiting), the server drops frames up to the next keyframe, which it asks for at once: the phone never gets a picture with pieces missing.
