# Running without ocdarts.com

A board does not need `ocdarts.com` to work. This page says what runs without it, what does not,
and how to keep installing and updating boards from your own copy of the packages.

## What a board does by itself

A fresh install is offline. Leave `DT_CENTRAL_URL` and `DT_HUB_URL` commented out in
`/etc/ocd-core/config.env` and nothing leaves the board.

| Works without any server | Needs a server |
|---|---|
| Detection, scoring, calibration, corrections | Global and group leaderboards |
| Every game mode and local tournaments | Ranked matches and their ladder |
| Players, Player IDs, guests from a phone | Online matches between two boards |
| Statistics, this board's leaderboard, 180s | New models over the air |
| Backups, and the encrypted archive of your results | Sending Feedback from the board |

Your results stay yours. The board signs finished games itself, and a player's archive file brings them
back on another board.

| Page | What it is for |
|---|---|
| [`ARCHIVE_FORMAT.md`](ARCHIVE_FORMAT.md) | the archive file of one player |
| [`RESULT_FORMAT.md`](RESULT_FORMAT.md) | one signed result, field by field, and how to check it |
| [`INDEX_FORMAT.md`](INDEX_FORMAT.md) | how a club builds its own leaderboards and averages from signed results (draft) |

`trainer/ocd_verify.py` checks a signed result and replays its darts. It needs no server, only the game
rules in this repository and the Python package `coincurve` for the signatures.

## Installing from your own copy

The package repository is a plain folder of files, signed with one key. Copy it once, then install every
board from your copy. The next section shows how to make the copy.

**From a web server:**

```bash
sudo bash install.sh --mirror https://darts.example.org/apt
```

**From a computer in your network:**

```bash
sudo bash install.sh --mirror http://192.168.0.10:8080
```

**From a USB stick:** copy the folder to the board first, then take the stick out again. The package tool
often cannot open a stick, and it would miss the stick at every later update.

```bash
sudo mkdir -p /srv/ocd-apt
sudo cp -r /media/usb/apt/. /srv/ocd-apt/
sudo chmod -R a+rX /srv/ocd-apt
sudo bash install.sh --mirror file:///srv/ocd-apt
```

To bring such a board up to date, copy the newer folder over it.

### What the script does with your address

- It checks the key against the fingerprint written in the script. A copy can be out of date, but it
  cannot change a package.
- It tries the address first. When that fails, the board keeps the address it had.
- From then on the board takes its updates from your copy, so the copy has to stay where it is. When it
  is gone, updates stop until you give the board another address.

To go back to the project's own address, run the script once more:

```bash
sudo bash install.sh --mirror https://ocdarts.com/apt
```

## Making the copy

The tool for it is `apt-mirror`, which Debian and Ubuntu carry. It copies one release for one kind of
computer.

| Your board | Write |
|---|---|
| Raspberry Pi | `arm64` |
| PC | `amd64` |
| Debian 12, Raspberry Pi OS Bookworm | `bookworm` |
| Debian 13, Raspberry Pi OS Trixie | `trixie` |
| Ubuntu 24.04 | `noble` |

1. Install the tool and make the folders.

   ```bash
   sudo apt install apt-mirror
   sudo mkdir -p /srv/ocd-mirror/mirror /srv/ocd-mirror/skel /srv/ocd-mirror/var
   ```

2. Save this as `ocd-mirror.list`. The last line is for a Raspberry Pi with Trixie: change the two words
   to match your board. If your boards take test versions, end it with `main beta`.

   ```text
   set base_path    /srv/ocd-mirror
   set nthreads     4
   set _tilde       0
   set run_postmirror 0
   deb [arch=arm64] https://ocdarts.com/apt trixie main
   ```

3. Copy the packages. Run the same command again later to bring the copy up to date; the boards take the
   new packages with their next update.

   ```bash
   sudo apt-mirror ocd-mirror.list
   ```

4. Add the key, which the tool leaves out.

   ```bash
   sudo curl -fsSL https://ocdarts.com/apt/gpg.key -o /srv/ocd-mirror/mirror/ocdarts.com/apt/gpg.key
   ```

5. Serve this folder with your web server, or copy it to the stick:

   ```text
   /srv/ocd-mirror/mirror/ocdarts.com/apt
   ```

   For a quick try in your own network this is enough. Your boards then use port 8080 of this computer:

   ```bash
   cd /srv/ocd-mirror/mirror/ocdarts.com/apt
   python3 -m http.server 8080
   ```

Two things to know:

- The repository also carries the optional online add-on, which is not open source. Keep a copy that has
  it to your own boards.
- A board also needs some packages from Debian or Ubuntu itself, such as OpenCV. Without internet those
  have to come from a mirror of the distribution.

## The models

The packages carry the detection models, so a board installed from a copy scores by itself. For a
build from source, copy the files from `https://ocdarts.com/ocd/models/` once; their checksums are
in `SHA256SUMS` beside them ([`../INSTALL.md`](../INSTALL.md#the-models)).

`DT_MODEL_PIN=1` keeps the installed model even when a server offers a newer one.

## Another server

`DT_CENTRAL_URL` takes any address. Everything a board asks of it is in three files:
`trainer/central_client.py`, `trainer/model_sync.py` and `trainer/fieldab_client.py`. The service
behind `ocdarts.com` is not part of this repository.
