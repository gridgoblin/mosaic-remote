# mosaic-remote

- Keep DESIGN.md and PROTOCOL.md up to date with every decision and change; the server and the app follow PROTOCOL.md, and a change to it changes both in the same commit.
- Dependencies go one way: mosaic-remote may use mosaic (only through `mosaic.plugins`) and mosaic-tagger (only through its public store API). Neither ever mentions mosaic-remote.
- Never lose marker data: the markers are the user's work (`~/.local/share/mosaic/markers.json`). Tests use a temporary XDG_DATA_HOME; back the file up before anything that could touch it.
- Tests run hidden and silent, never on the user's screen or files.
- The repository is public and its author anonymous. Commit with this repository's own identity (Anonymous), never the global one, and in UTC (`TZ=UTC git commit`). Never commit a name, an email, an Apple ID or Team ID, a provisioning profile, a certificate or a pairing secret, nor Xcode's "Created by" headers.
