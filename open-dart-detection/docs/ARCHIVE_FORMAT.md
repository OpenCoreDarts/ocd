# The `.ocd-archive` file — the open contract

This is the file a board writes when a player saves a personal archive, and the file a board
reads when that player restores it. It describes the code as built (`trainer/archive_envelope.py`,
`trainer/stats/export_events.py`, `trainer/stats/restore_events.py`). Where this page and the code
disagree, the code wins and this page is the bug.

The HTTP routes that send and receive the file are in [`BOARD_API.md`](BOARD_API.md) §6. Who may
save and restore, and the words on the screen, are the board's Player ID help.

## 1. What the file is

An `.ocd-archive` is one player's games, sealed. The plain text is NDJSON. `seal` gzip-compresses
that text and encrypts it with AES-GCM. The file key comes from the player's archive key, or from
a passphrase. One file is one player.

`export_archive` takes a holder public key of 64 lowercase hex characters
(`export_events._holder_pk`). A board writes one player per file.

The file carries no account and no server address. A board can restore it with no network. The
12 recovery words are not inside the file. The archive key is not inside the file. The passphrase
is not inside the file.

## 2. Envelope

All multi-byte integers are big-endian. `archive_envelope._header` builds the header.
`archive_envelope.seal` writes a file. `archive_envelope.open_archive` reads one.

| offset | size | field |
|---|---|---|
| 0 | 4 | magic `OCDA` |
| 4 | 1 | version, `1` |
| 5 | 1 | `kdf_mode`, `1` or `2` |
| 6 | 2 | flags |
| 8 | 4 | `meta_len` |
| 12 | `meta_len` | meta JSON, at most 4096 bytes |
| 12 + `meta_len` | 16 | file salt |
| 28 + `meta_len` | 12 | AES-GCM nonce |

The header is `40 + meta_len` bytes. The rest of the file is the AES-GCM ciphertext, and the
16-byte tag is the last 16 bytes of that ciphertext. The additional data is the whole header:
`blob[:header_len]` in `archive_envelope._authenticated_payload`.

`seal` sets flag bit 0 (`0x0001`). That bit means the ciphertext is gzip (zlib
`wbits=16+MAX_WBITS`). Bit 0 clear means the ciphertext is already NDJSON. Any other flag bit
raises `UnsupportedArchive`.

Meta JSON is exactly `{"created_ts": <int>, "v": 1}`, written by
`json.dumps(..., sort_keys=True, separators=(",", ":"))` (`archive_envelope._meta_bytes`). A bool
is not an int. An extra key, or `v` other than `1`, is refused (`archive_envelope._parse_meta`).

`open_archive` refuses a file shorter than 56 bytes (`40 + 16`), a file whose header plus tag
does not fit, a file over 32 MiB, and a plaintext over 64 MiB. Those caps are
`MAX_ARCHIVE_BYTES` and `MAX_PLAIN_BYTES`. Gzip output is produced in chunks. A line over 64 KiB
(`MAX_LINE_BYTES`), counting the newline, is refused.

`open_archive` returns an `OpenedArchive`. Iterating it yields kept NDJSON lines, newlines
included, and the payload can be read once. An empty line is skipped. The first non-empty line
must be a manifest. A later manifest is invalid. A record whose `type` is not `manifest`,
`event`, `mm`, or `legacy` increments `OpenedArchive.skipped_unknown` and is not yielded
(`archive_envelope.OpenedArchive._take`).

## 3. The three keys

### 3.1 Archive key from the Player ID key

`archive_sk_from_nsec` runs HKDF-SHA256 on a 32-byte secret. The salt is the literal bytes
`ocd-archive-salt-v1`. The info is the literal bytes `ocd/archive/v1`. The output is 32 bytes.
`archive_sk_from_mnemonic` turns 12 or 24 words into that secret with `identity.from_mnemonic`
and a bech32 decode of the `nsec`, then calls `archive_sk_from_nsec`. The function does not keep
the words.

### 3.2 The `ocdak1…` string

`encode_ocdak` bech32-encodes those 32 archive-key bytes with human-readable part `ocdak`.
`decode_ocdak` reverses it. A wrong part, a bad checksum, or a payload that is not 32 bytes
raises `InvalidKeyOrCorruptArchive`. The string is the archive key. It is a different value from
the per-file AES key below.

A player reads that string on their own board: Player ID → More → Personal archive → **Show my
archive key**. The board calls `encode_ocdak` on `archive_sk_from_nsec` of the key file it already
holds. It does not derive a second key. The same control shows a QR of the string. The string
opens a saved archive file on another board. It cannot be used to play as the player. A later app
may show the same string. The phone does not show it today.

### 3.3 Per-file key

`file_key` derives the AES key. The file salt in the header is the HKDF salt or the scrypt salt.

| `kdf_mode` | input | derivation |
|---|---|---|
| `1` | the 32-byte archive key | HKDF-SHA256, info `ocd/archive-file/v1`, length 32 |
| `2` | a passphrase string | `hashlib.scrypt` of the UTF-8 passphrase, `n=2**15`, `r=8`, `p=1`, `dklen=32`, `maxmem` 64 MiB |

A passphrase shorter than 8 characters raises `PassphraseTooShort` before scrypt runs
(`MIN_PASSPHRASE_CHARS`, `archive_envelope._scrypt_key`). Any other `kdf_mode` raises
`UnsupportedArchive`.

## 4. Plain text

`export_events._plain` writes the NDJSON a board produces. Order:

1. One manifest line.
2. Event lines.
3. `mm` lines.
4. Legacy lines.

The manifest is `json.dumps(..., sort_keys=True, separators=(",", ":"))` plus a newline. Its keys
are `counts`, `created_ts`, `holder_pk`, `source_rig`, `type`, and `v`. `type` is `manifest` and
`v` is `1`. `holder_pk` is 64 lowercase hex. `counts` has `events`, `legacy`, and `mm`.
`created_ts` is the same integer `seal` writes into the header when `export_archive` builds the
file. `source_rig` is the first non-empty `rig` string on an included event, or `""`
(`export_events._source_rig`).

`restore_events._manifest` accepts the same manifest, and also accepts `holder_pk: null`
(`restore_events._holder_ok`). `export_archive` does not write null.

An event line is the literal prefix `{"type":"event","event":`, then the stored event JSON bytes,
then `}\n`. The event object is not re-keyed. Events are sorted by kind, then `created_at`, then
`event_id`. The kind order is 1716, 1703, 1701, 1706 (`export_events._KIND_ORDER`).
[`RESULT_FORMAT.md`](RESULT_FORMAT.md) describes these events.

Which rows are included (`export_events._results`, `export_events._refs`):

- A 1701 or 1706 whose seats include the holder.
- A 1703 whose `e` tag hits a pass the holder played.
- A 1716 whose signer, or whose `p` tag, is an author of an included result.

An `mm` line is `{"type":"mm","gid":...,"throws":[...]}`. One line per game that has a winning
1701 or 1706 and at least one throw carrying a coordinate, an origin, a confidence, a miss mass,
a model, a calibration, or a bounce. Winners are ordered by `(created_at, event_id)`. A throw
object has `leg`, `visit`, `dart`, and whichever of these are present: `x_mm`, `y_mm`,
`proposed_x_mm`, `proposed_y_mm`, `dart_origin`, `confidence`, `miss_mass`, `model_version`,
`calibration_id`, and `bounce` (the integer `1`).

A legacy line is last. Games are ordered by `started_ts`, then `run_id`. The status is
`finished`, `abandoned`, or `legacy`. `export_events._legacy_take` writes the game only when the
folded local name's bindings are exactly the holder's `npub`. No binding increments
`legacy_unowned` and the game is left out. A binding that includes anyone else leaves the game
out and does not count it as unowned. A signed run is not also copied as legacy. Bindings come
from `bindings.json`, a non-guest `players.json` row, a `residents/` record, `player_npubs` on a
signed game of this holder, and a player key file (`export_events._name_bindings`). A legacy
row's own `player_npubs` is not a binding.

`restore_events._parse` is looser than the writer. After the manifest it accepts `event` and `mm`
until the first `legacy` line. From that line on, only `legacy` is accepted. Anything else in
that tail increments `skipped_invalid` (`restore_events._legacy_rows`).

## 5. How a restore merges

`restore_events.restore_archive` takes plain NDJSON bytes, or a line iterable such as an opened
archive. It calls the public verifier with `rig_id=None` and `receive_ts=None`. It does not call
`identity.verify_event`. The checks it uses are `check_event`, `verify_result`,
`verify_amendment`, `latest_version`, `effective_end`, `check_retirement`, `token_throw`, and
`base_run`. The leg walk lives in this module.

A `check_event` failure is not stored (`skipped_invalid`). An equivocated group is removed before
signed rows are built (`skipped_equivocation`). A verified event is `INSERT OR IGNORE` into
`signed_events` with `source="archive"`.

A game row can be skipped while its event is still stored:

| report field | meaning |
|---|---|
| `skipped_other_player` | the target public key is not in the seats |
| `skipped_replay_mismatch` | the replay disagrees |
| `retired_rig_key` | the rig key is retired |
| `refused` | verifier codes and their counts |
| `skipped_foreign_gid` | this import, or the board, already has this game under another signer |
| `skipped_existing` | the winning event is stored and a game row already cites the root 1701 |
| `skipped_mm_orphan` | an `mm` line whose 1701 or 1706 has not been seen |
| `unknown_types` | a record type other than `manifest`, `event`, `mm`, `legacy` |
| `legacy_inserted` / `legacy_skipped` | unsigned games written, or left as they were |
| `kept_live` / `kept_untracked` / `kept_zero` | rows the merge kept |
| `events_stored`, `games_written`, `throws_written`, `throws_voided` | rows this import wrote |

`unknown_types` counts lines `restore_archive` itself sees. `open_archive` already drops unknown
types, so a restore of an opened archive leaves `unknown_types` at 0 and the count sits on
`OpenedArchive.skipped_unknown`.

`restore_events._classify` decides an existing game. `tracked == 0` is `kept_untracked`. Any throw
with `backfilled == 0` is `kept_live`, and those throws stay. A stored winner whose game row cites
this root 1701 is `skipped_existing`. No rows is a fresh write. No throws, a status other than
`legacy`, and no `source_event_id` is `kept_zero`. Throws of source `event_restore`, or a row that
already has `source_event_id`, is an amend. Anything else that is already on the board is the
central path.

`restore_events._void_previous` voids with `UPDATE throws SET voided=1`. An amend voids only
`source='event_restore'` and `backfilled=1`. The central path voids `backfilled=1` throws whose
source is not `event_restore`. The merge never `DELETE`s a throw. `source_event_id` stays the root
1701 id.

`restore_events._conflicts` leaves existing rows in place and counts `skipped_foreign_gid` when
this import already claimed the game for another signer, when an existing row's source event was
signed by someone else, or when a prior 1701 or 1706 from another signer shares the base run.

A legacy game needs `local_player_name`. The route passes the player name. The row is skipped when
that run id already exists, or when the base run is already a signed game in the file or on the
board. A new row uses `normalize_player(local_player_name)`, throws of source `archive_legacy`,
`backfilled=1`, and `source_event_id` NULL.

Coordinates: a number with absolute value over 1000 (`restore_events._MM_ABS_MAX`) is stored as
empty and counted invalid. `confidence` and `miss_mass` must lie in `[0, 1]`. For one game, kept
coordinates cannot exceed the dart-token count in the events, and cannot exceed 16384
(`MAX_MM_PER_GID`). A duplicate key is ignored.

Running the same file again stores nothing new. Events hit `INSERT OR IGNORE`. A game that already
cites the root is `skipped_existing`. A legacy run that already exists is `legacy_skipped`.

## 6. Limits

| limit | value | where it is enforced |
|---|---|---|
| sealed file | 32 MiB | `MAX_ARCHIVE_BYTES`, and the import route before it reads past the cap |
| plaintext | 64 MiB | `MAX_PLAIN_BYTES` |
| one line | 64 KiB | `MAX_LINE_BYTES` |
| header meta | 4096 bytes | `MAX_META_BYTES` |
| coordinates per game | 16384, and no more than the event's dart tokens | `restore_events._take_mm` |
| one coordinate | absolute value at most 1000 | `restore_events._coord` |
| passphrase | at least 8 characters | `archive_envelope._scrypt_key` |

## 7. Refusal codes

`archive_envelope.ArchiveError` carries `code`. These are the library codes. The HTTP status each
one becomes is in [`BOARD_API.md`](BOARD_API.md) §6. The route maps `unsupported_archive` and
`passphrase_too_short` to HTTP `invalid_archive`.

| code | when |
|---|---|
| `invalid_archive` | truncated file, bad header, bad manifest, bad JSON line, line too long |
| `unsupported_archive` | wrong magic, version other than 1, unknown `kdf_mode`, a flag bit other than bit 0, meta `v` other than 1 |
| `invalid_key_or_corrupt_archive` | AES-GCM tag failure, a bad `ocdak1…` string, a secret that is not 32 bytes |
| `archive_too_large` | sealed file over 32 MiB, or plaintext over 64 MiB |
| `passphrase_too_short` | mode 2 and the passphrase is shorter than 8 characters |

Messages name the failure. They do not include key material. `restore_events.ArchiveError` uses
`invalid_archive` for a plain-text file that is not an archive. A successful import can still
report skips. Those counts are not refusal codes.

## 8. What another app writes

To write a file a board accepts:

1. Build the NDJSON in §4. Start with one manifest, `v` equal to `1`, and a `holder_pk` of 64
   lowercase hex (or null, which `restore_archive` accepts and `export_archive` does not emit).
   Put every `legacy` line after every `event` and `mm` line.
2. Seal it with `kdf_mode` 1 or 2, version 1, and flag bit 0 set. Use the key path in §3. Put the
   file salt and nonce in the header, and cover that whole header as AES-GCM additional data.
3. Stay inside the caps in §6.
4. Give the player the matching secret out of band: the `ocdak1…` string for mode 1, or the
   passphrase for mode 2. Do not put that secret in the file. On this board the player reads the
   mode-1 string from Personal archive → **Show my archive key** (§3.2), not from a phone.

The board checks every event with the public verifier. An event that fails `check_event` is
counted and not stored. An `mm` line for a game with no 1701 or 1706 yet is an orphan and is not
stored.

## 9. Test vectors

`trainer/tests/data/archive_vectors.json` holds the vectors. `trainer/tests/test_archive_vectors.py`
rebuilds each one with `archive_sk_from_mnemonic`, `encode_ocdak`, and `seal`, and asserts the
archive key, the `ocdak1…` string, and the sealed bytes. It then checks that `open_archive`
returns the plaintext.

The vector `test-mnemonic-empty-manifest` uses the BIP-39 test mnemonic (`abandon` eleven times,
then `about`), `kdf_mode` 1, `created_ts` `1790002000`, salt
`00112233445566778899aabbccddeeff`, and nonce `a1b2c3d4e5f60718293a4b5c`. Its plaintext is one
manifest line: empty `source_rig`, and `counts` of zero events, zero legacy, and zero `mm`. The
`archive_sk`, `ocdak`, `holder_pk`, and `sealed_b64` fields in the JSON are the expected bytes.

An app reproduces the vector by deriving the archive key from those words (§3.1), encoding it
(§3.2), and sealing that plaintext with the salt, nonce, and `created_ts` above (§2, mode 1).
The sealed bytes match `sealed_b64`. Opening them with the archive key returns the plaintext.
