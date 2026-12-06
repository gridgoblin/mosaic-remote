# mosaic-remote

Watch [mosaic](../mosaic) on an iPhone: the computer plays the grid, without a window, and streams it to the phone over home Wi-Fi; the phone controls it, picks videos and adds markers.

**Status: the server is complete; the iPhone app is written but not yet tried on a phone.** The server streams the grid and the enlarged tile with its sound, pairs phones, lets them browse, control playback and edit markers. See "Where the work stands" in DESIGN.md.

## The server

It runs in mosaic's virtualenv, next to mosaic and mosaic-tagger, and needs GStreamer with its NVIDIA plugins (`nvh264dec`, `nvh264enc`), PyGObject in the virtualenv (see DESIGN.md, "Python environment"), `ffprobe` and `openssl`.

```sh
cd ../mosaic
.venv/bin/pip install -e ../mosaic-remote/server
.venv/bin/pip install segno                              # optional: the pairing QR code in the terminal
.venv/bin/mosaic-remote serve --pair --folder ~/Videos   # pair a phone (the code works 5 minutes, once)
.venv/bin/mosaic-remote serve --folder ~/Videos          # then just serve it
```

The folders, the address and the port can also be set in mosaic's Configuration, on the Remote page, which also lists the paired phones. While the server runs, it holds the markers: mosaic, if opened, shows them read-only. Without an address, the server listens on the computer's address on the local network, port 47321. Its certificate and the paired phones are in `~/.config/mosaic/remote/` (remove a phone from `devices.json` to unpair it). Stop it with Ctrl+C.

### Tests

```sh
cd server && ../../mosaic/.venv/bin/pytest
```

They use temporary folders, never your settings, phones or markers. The test of the whole server with the real engine runs only where NVIDIA's GStreamer elements are installed. `tools/measure.py` measures the engine on a video of your own.

## The iPhone app

The app is in `ios/`: SwiftUI, with the protocol code in a Swift package (`ios/MosaicKit`, tested with `swift test`). GitHub builds it, unsigned, at every change in `ios/` and publishes `Mosaic.ipa` in the **app-latest** release, with a SideStore source:

```
https://github.com/gridgoblin/mosaic-remote/releases/download/app-latest/sidestore.json
```

Install SideStore on the phone once (see SideStore's own documentation; from Linux, its installer runs with the phone plugged in by USB), then add that source in SideStore and install Mosaic from it. SideStore signs the app with your own Apple account on the phone: nothing personal is in this repository or in the build.

Using it:

1. On the computer, with mosaic closed: `mosaic-remote serve --pair --folder ~/Videos`.
2. In the app, scan the QR code (or copy the link and touch "Paste the link").
3. Choose a video. Tap a tile to enlarge it (with its sound), tap again for the grid; swipe on it for the next or previous part; double-tap the left or right half for -10 s or +10 s. Drag the time bar to seek, pinch it to zoom.
4. Markers: on an enlarged tile, touch **Start** at the right moment (the frame on screen is taken, and the video pauses), fine-tune it frame by frame, choose tags, then **End** the same way, and Save. The bookmark button lists the video's markers to edit them.

To build it on a Mac instead: `brew install xcodegen`, then `cd ios && xcodegen generate` and open `Mosaic.xcodeproj`.

- [DESIGN.md](DESIGN.md): what it does, how, and why
- [PROTOCOL.md](PROTOCOL.md): the messages between the computer and the phone

## License

MIT: see [LICENSE](LICENSE).
