# mosaic-remote

Watch [mosaic](../mosaic) on an iPhone: the computer plays the grid, without a window, and streams it to the phone over home Wi-Fi; the phone controls it, picks videos and adds markers.

**Status: the server runs; the iPhone app isn't written yet.** The server streams the grid and the enlarged tile, pairs phones, lets them browse and control playback; marker editing and the enlarged tile's sound are still to come. See "Where the work stands" in DESIGN.md.

## The server

It runs in mosaic's virtualenv, next to mosaic and mosaic-tagger, and needs GStreamer with its NVIDIA plugins (`nvh264dec`, `nvh264enc`), PyGObject in the virtualenv (see DESIGN.md, "Python environment"), `ffprobe` and `openssl`.

```sh
cd ../mosaic
.venv/bin/pip install -e ../mosaic-remote/server
.venv/bin/pip install segno                              # optional: the pairing QR code in the terminal
.venv/bin/mosaic-remote serve --pair --folder ~/Videos   # pair a phone (the code works 5 minutes, once)
.venv/bin/mosaic-remote serve --folder ~/Videos          # then just serve it
```

The folders, the address and the port can also be set in mosaic's settings (group `plugins/remote`: `folders`, `address`, `port`). Without an address, the server listens on the computer's address on the local network, port 47321. Its certificate and the paired phones are in `~/.config/mosaic/remote/` (remove a phone from `devices.json` to unpair it). Stop it with Ctrl+C.

### Tests

```sh
cd server && ../../mosaic/.venv/bin/pytest
```

They use temporary folders, never your settings, phones or markers. The test of the whole server with the real engine runs only where NVIDIA's GStreamer elements are installed. `tools/measure.py` measures the engine on a video of your own.

- [DESIGN.md](DESIGN.md): what it does, how, and why
- [PROTOCOL.md](PROTOCOL.md): the messages between the computer and the phone

## License

MIT: see [LICENSE](LICENSE).
