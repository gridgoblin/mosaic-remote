# mosaic-remote: design

Watch mosaic on an iPhone. The computer plays the grid with no window and streams it to the phone over home Wi-Fi. The phone controls playback, picks videos and adds markers.

This file records what was decided and why. The messages themselves are in [PROTOCOL.md](PROTOCOL.md).

## Decisions

| Question | Choice |
| --- | --- |
| Where | Home Wi-Fi only. Nothing goes through the internet |
| Viewers | One phone at a time |
| Computer | Headless: no mosaic window, the computer only serves the phone |
| Grid | 1x1 up to 3x3 (a phone screen is too small for more) |
| Orientation | Landscape only |
| Client | A native iOS app, "Mosaic", in Swift, built unsigned by GitHub Actions and installed with SideStore |
| Engine | GStreamer: decoding on the NVIDIA GPU, the grid composed and encoded live (no restart to seek) |
| Transport | H.264 frames and AAC sound over one TLS connection, decoded by Apple's hardware decoder |
| Tiles on the wire | One video, with the tiles packed in it like a sheet of stamps. The phone cuts it into separate tile views (see "One video, separate tiles") |
| Quality | 1920x1080, 30 fps, about 10 Mbit/s |
| Start | A command: `mosaic-remote serve` |
| Access | QR pairing: the phone keeps its own secret. The computer has a fixed address, set in the router |
| Picking videos | A simple list (folders, then videos with their duration and marker count), only inside folders chosen in the settings |
| Sound | Like the desktop: the grid is silent, the enlarged tile plays its sound |
| Disconnect, locked screen | Pause and stop encoding; reconnecting resumes at the same point |
| Markers | Through mosaic-tagger's store and its lock: the server refuses to start while mosaic is open ("Close mosaic first"), and mosaic shows the markers read-only while the server runs |
| Scope | Everything in the first version: watching, controls, picker, tagging, all gestures |

## One video, separate tiles

Sending 9 separate streams was considered once the grid was capped at 3x3, and rejected:

- **Decoders:** the phone would need 9 hardware decoders at once, and iOS's limit on that is undocumented.
- **Keeping in step:** the tiles would have to be kept in step on the phone, across 9 streams that each arrive with their own delays.
- **The computer:** it would make 9 encodes instead of 1. The GPU allows that (10 at once were tested), but the costliest step, shrinking each tile, is needed either way.

Separate tiles only matter on the phone, for animations, spacing and layout. So:

- **On the computer:** it sends **one** video, with the tiles packed in a rows × columns layout across the 1920x1080 frame. Every frame says, for each tile, where it sits in the frame and which video time it shows (see PROTOCOL.md).
- **On the phone:** the app cuts every decoded frame into separate tile views: one layer per tile, all showing the same decoded image, each cropped to its tile. No copies are made, and the phone still decodes a single video. The tiles are then laid out natively: spacing, rounded corners, touch targets, and a layout that suits the screen rather than a fixed 16:9 picture.
- **Enlarging feels instant:** a tapped tile grows smoothly at once from its low-resolution picture, and the full-resolution picture replaces it about 0.3 s later, when the computer has switched. Going back to the grid works the same way in reverse.

## Behaviour on the phone

It works like the desktop app wherever that fits a phone:

- **Tap a tile:** it's enlarged with its sound, and the other parts pause. Tap again to go back to the grid, which continues from where it paused.
- **Swipe left or right** on the enlarged tile: the next or previous part, from its start. When the part ends, the next part is enlarged, as on the desktop.
- **Time bar:**
  - In the grid, it moves every tile at once within its part.
  - With a tile enlarged, it moves that tile within its part.
  - Pinch to zoom it, for precise seeking.
  - Markers are shown on it.
- **Double-tap** the left or right side of the picture to jump back or forward 10 s.
- **Side controls:** an iPhone screen is wider than 16:9, so the bands left and right of the picture hold play/pause, volume, mute, the grid size, next and previous video, the playlist, the picker and Start.
- **Picker:** the folders chosen on the computer, then their videos, each with its duration and marker count. Choosing a video plays it. The playlist is the videos of that folder, as when mosaic opens a folder.

### Precise markers

A long press isn't used: it fires about half a second after the finger lands, too late for a precise start. Instead:

1. **Start**, a button in the enlarged view, takes the time of the frame on the screen **at the moment the finger touches it**. Every frame carries each tile's video time (see PROTOCOL.md), so network delay doesn't matter, only reaction time.
2. The video pauses on that frame, and the **marker editor** opens:
   - a jog strip: drag it to step frame by frame, flick it to go faster;
   - ±1 frame buttons;
   - the zoomable time bar.

   Each step asks the computer for that exact frame, which arrives in about 50 ms. **Set start** confirms it.
3. Playback continues. **End** works the same way, with the same fine-tuning.
4. **Tags** are picked as chips: recent tags first, then all tags, with search. A new tag can be typed. **Save.**

Existing markers can be opened from the time bar to edit their times and tags, or to delete them.

## The computer: `mosaic-remote serve`

A Python package that depends on mosaic and mosaic-tagger. It uses mosaic only through `mosaic.plugins`, and the tagger only through its public store API (see "What the other repositories need").

### Starting

1. It reads its settings: the folders, the address and the port.
2. It opens the markers through mosaic-tagger's store, which takes the markers lock (`markers.json.lock`). If mosaic is open, the lock is held, and it stops with "Close mosaic first: it is using the markers." Each change from the phone is saved at once, by the store.
3. It listens on the computer's fixed address, set in the settings, and on port 47321 by default, on TLS with its own certificate. The certificate is made on first start and kept in `~/.config/mosaic/remote/`.
4. `mosaic-remote serve --pair` also prints a QR code in the terminal for pairing a phone. The pairing token is valid for 5 minutes and for one use.

### Settings

mosaic-remote also registers a small mosaic plugin. It does nothing but add a **Remote** page to mosaic's Configuration, with the folders to browse, the address and the port. The values are kept in its `context.settings("remote")` group, which the server reads. Paired phones are listed in `~/.config/mosaic/remote/devices.json` (names and secret hashes), and a phone can be removed there.

### The pipeline

Measured on a desktop computer with an NVIDIA GPU, with a made-up 1080p H.264 video. A 3x3 grid decoded on the GPU (`nvh264dec`), scaled and composed on the processor (`compositor`), and encoded on the GPU (`nvh264enc`) ran at **about 2.5 times real time**, using about 4 processor cores. At real time that is about 1.5 cores. This path works without a display.

Paths that don't work, or aren't available yet:

- **`glvideomixer`:** keeping everything on the GPU through OpenGL fails, because `nvh264dec` can't hand its frames to OpenGL here, even without a display (EGL surfaceless).
- **`cudaconvertscale` and `cudacompositor`:** these are the all-GPU path, but they're missing. GStreamer only registers them when NVIDIA's runtime compiler, `libnvrtc` (part of CUDA), is installed, and most Linux distributions don't package it. With it, the processor would only move small amounts of data. This is an optional improvement, not needed to start, and not planned for now.
- **AV1 videos:** older NVIDIA GPUs can't decode AV1, so there AV1 videos decode on the processor (dav1d). Nine at once may be too slow, so the grid may need to be smaller for those.

#### Grid

```
per tile (×N):  source → demux → parse → nvh264dec / nvh265dec / … → scale to the tile's size ─┐
                                                                                                ├→ compositor → nvh264enc → (to the phone)
```

All the tiles play in step at the same point t within their parts. To get that from one pipeline:

- each tile's branch is seeked on its own to `offset[n] + t`;
- the compositor's input for tile n gets a pad offset that lines the branches up.

**This is the main technical risk, so it's prototyped first.** The fallback is one small pipeline per tile on a shared clock, feeding the composing pipeline through `appsrc`.

#### Enlarged tile

A second pipeline plays only that tile, at 1920x1080 and with its sound. It is built as a grid of one tile, playing that tile's part (the engine's `Grid` takes each tile's offset and the part's length). The grid's pipelines stay open meanwhile, paused, so going back is quick; the stream keeps at most these two open.

The sound is decoded with the picture, converted to 48 kHz stereo, and taken frame by frame with the picture it goes with: each tick takes the sound up to the next picture's time, and gives it the picture's clock. An encoder of its own (`fdkaacenc`, else `avenc_aac`) makes AAC-LC frames of it. The caps need the channel mask, or the encoder refuses them.

- Enlarging switches to it; going back to the grid switches back and resumes the grid where it was. Expect about 0.3 s each way.
- Paused frame steps:
  - forward, with GStreamer's step event;
  - backward, with an accurate seek to the exact frame time.

  Each step sends one encoded keyframe.

#### Encoding for low delay

- No B-frames and a short GOP, with low-latency NVENC settings at a constant bitrate of about 10 Mbit/s.
- A keyframe is sent after each seek and when the phone connects.
- When paused or disconnected, the pipeline stops, so the GPU sits idle.
- NVENC moves its timestamps an hour on (so that decoding times never go below zero), and the compositor puts its frames on its own grid of times, a nanosecond or so from the ones given. So each encoded frame is matched to the tiles' times by its frame number, from its running time.
- Whichever pipeline made a frame, it goes out on one clock of the stream's own, going up one frame at a time, and the first frame after a switch is a keyframe.

#### Measured

The engine on a 3x3 grid of a 720p H.264 video, 30 fps: about 6 times real time flat out; at real time about 1.2 processor cores; the first frame 1 s after opening; every tile in step to within one source frame; a seek lands on all 9 tiles in 40–180 ms (median 110 ms).

### Python environment

The server runs in mosaic's virtualenv, since it needs mosaic, mosaic-tagger and PySide6, for the settings. It also needs GStreamer's Python bindings, PyGObject, installed in that virtualenv with pip. pip builds them from source, which needs the development packages of Python, GObject introspection and cairo (on Fedora: `python3-devel`, `gobject-introspection-devel`, `cairo-gobject-devel`). The README lists what to install and how to run it.

## The phone: the "Mosaic" app

| Part | How |
| --- | --- |
| Language, UI | Swift, SwiftUI; landscape only |
| Minimum iOS | iOS 26 |
| Connection | Network.framework, TLS that accepts only the certificate whose fingerprint was in the QR code |
| Video | H.264 decoded by VideoToolbox (`VTDecompressionSession`, hardware). Each decoded image is shown by one Core Animation layer per tile, all sharing that image, each cropped with `contentsRect` to its tile from the frame's header |
| Sound | AAC into `AVSampleBufferAudioRenderer`, kept in step with the picture by `AVSampleBufferRenderSynchronizer` |
| Pairing | The camera reads the QR code; the secret goes in the Keychain |
| Screens | Pairing, Picker, Player (full screen), Marker editor (sheet) |
| Losing the connection | Keeps the last frame, says "Reconnecting…", and retries; the computer resumes the same state |

### Building and installing without a Mac

- **No project file in the repo:** the Xcode project is generated on GitHub Actions from `ios/project.yml` (XcodeGen). Nothing Xcode-generated is committed, so no "Created by" headers and no Team ID.
- **The build:** a macOS runner builds it unsigned (`CODE_SIGNING_ALLOWED=NO`), packs it as an `.ipa`, and attaches it to a GitHub Release. The repository is public, so the macOS runners are free.
- **Installing:** SideStore installs the `.ipa` and signs it with your Apple ID, on the phone. It renews the signature every 7 days, on the phone too. A `sidestore.json` source in the repository lets SideStore show updates. The first SideStore setup needs a computer; from Linux it uses unofficial tools.
- **Free Apple ID limits:** 3 sideloaded apps at once, and 10 new app IDs per week.
- **Bundle id:** `io.github.gridgoblin.mosaic`. SideStore adds its own suffix.

## What the other repositories need

They stay generic: neither mentions mosaic-remote.

- **mosaic-tagger:**
  - **A public store API:** open the markers, list the markers of a video by path or oshash, add, edit and delete a marker, list tags, and count markers per video. The tagger's window code would use it too.
  - **A lock:** whoever opens the store for writing holds `markers.json.lock`. A second program gets an error saying who holds it. Inside mosaic, that means the tagger shows the markers read-only with a warning, instead of overwriting another program's changes.
- **mosaic:** export `expand` (videos of files and folders, in name order), `is_video` and `natural_key` in `mosaic.plugins`, next to `oshash` and `clock`. They only add to the API and break no plugin, so `API_VERSION` stays 1 (it goes up only for changes that break plugins). Done.

## Build order

Everything ships in one version. This is only the order of the work:

1. **Prototype the grid pipeline:** 3x3, seeking in step, enlarging, frame steps. Watch it with `ffplay` on the computer and measure the delay.
2. **The other repositories:** the tagger's store API and lock, and mosaic's `expand` export.
3. **The server:** the protocol, pairing, TLS, the picker, markers, pausing when the phone goes away. Tested with a small Python client in its tests.
4. **The app:** player, pairing, picker, gestures, marker editor.
5. **GitHub Actions and the SideStore source,** then a first install on the phone.

### Where the work stands

1. **Done.** The engine streams the grid; in-step and seek times are measured above.
2. **Done.** mosaic exports `expand`; the tagger's store has permanent marker ids, `index()`, and the lock (`MarkerStore(path, lock="name")`, or `read_only=True` to only show them).
3. **Done.** TLS, pairing, the picker, the state, every playback command, the marker commands, the enlarged tile's sound, pinging, pausing when the phone goes away and resuming when it comes back. Tested over the network with a Python phone, with a fake stream, and end to end with the real engine (picture and sound decoded by ffmpeg). The Remote page of mosaic's Configuration sets the folders, address and port.
4. **Written, not yet tried on a phone.** The app (`ios/`): pairing by QR code, the picker, the tiles (VideoToolbox, one layer per tile), the gestures, the time bar with the markers, the sound, the marker editor. GitHub builds it and publishes it for SideStore.

## Settled

- **GStreamer from Python:** PyGObject goes in mosaic's virtualenv; no virtualenv of its own.
- **Composing the grid:** on the processor. The all-GPU path waits until it's needed.
- **iOS:** 26 or later. The phone runs the latest.
- **Port:** 47321 by default, changeable in the settings. The address is only in the settings, never in this repository.
