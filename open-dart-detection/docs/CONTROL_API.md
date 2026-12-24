# Open Board API — control (v1)

How an outside app finds a board, is allowed to control it, and lets go. This is phase 1 of the
control API: discovery, link and consent. Sessions, darts out and the turn in come in later phases,
under the same prefix.

The board names no platform. A controller is whatever it says it is at link time (`controller_name`),
stored and shown as data.

Events (read-only, SSE) are the other half: [`EVENTS_API.md`](EVENTS_API.md).
Code is truth: `trainer/control/link.py` (the link store), `trainer/routes/control.py` (the routes),
`trainer/control/announce.py` (mDNS).

## Finding a board

- **mDNS:** service type **`_opendarts._tcp`**, port 8788, TXT `api=1`, announced while the trainer
  runs (`avahi-publish-service`; without avahi it announces nothing).
- **Fallback:** probe the /24 for `GET :8788/api/control/v1/hello`. avahi is not on every OS.
- The API lives in the **trainer**. A board in autodarts mode (or off) does not answer; its mode
  switch on `:8090` does. Tell the player to switch the board to Trainer; never switch it yourself.

## Routes

All under **`/api/control/v1`**. JSON. Plain HTTP on the LAN.

Every POST, PUT, PATCH and DELETE to the board must send Content-Type: application/json, also when there is no body (send {}). The board refuses other requests with 415. This stops a web page on the same network from pressing the board's buttons.

| Route | Auth | Answer |
|---|---|---|
| `GET /hello` | none | `{board_name, rig_id, ocd_version, api: 1, linked, controller_name, linked_since, guest_nonce}` — never a token. `guest_nonce` is the nonce of the pass challenge waiting for an answer, else `null` (docs/SIGNER_CONTRACT.md §3.2) |
| `POST /link` `{controller_name, controller_kind}` | none on an unlinked board; the current controller's token for a hand-over | `{token}`, or `409 {"detail": "linked"}` |
| `POST /unlink` | `Authorization: Bearer <token>`, or none (see consent) | `{unlinked, linked, controller_name, …}` |
| `GET /whoami` | `Authorization: Bearer <token>` | the link state, or `401` |

## Consent

1. **An unlinked board links freely.** Any app on the LAN, no tap at the board. Two links at the
   same moment: one lock, the first to commit gets the token, the other `409 linked`.
2. **A linked board changes controller only through its controller** (a `link` carrying its token
   hands it over) **or after an Unlink at the board.**
3. **Unlink at the board** is the trainer's own Settings action ("Controlled by: … · Unlink"): a
   `POST /unlink` without a token, **accepted from the LAN on an open board** and **gated by an
   admin's PIN on a PIN-protected board** (`409 admin_pin` until a live `X-OCD-Admin` token is
   presented; `403 at_board` from the hosted page). A linked controller presenting its own bearer
   token can still unlink itself without a PIN.
4. The board shows which controller it is linked to, and since when.

## Tokens

- One controller per board in v1. The token is returned **once**, by `link`; the board keeps only its
  SHA-256 (`control_link.json` in the trainer's data directory, mode 0600).
- A token is never on `/hello`, `/status` or `/events`.
- An unlink invalidates it. Every link, refusal and unlink goes to the decision log
  (`control_link`, `control_link_refused`, `control_unlink`).

## Versioning

`v1` only grows. Inside v1 no route, field or meaning is removed or changed; new fields may appear,
so ignore what you do not know. A breaking change is `v2`, served beside v1.

## Example

```bash
curl -s http://<board>:8788/api/control/v1/hello
curl -s -X POST http://<board>:8788/api/control/v1/link \
     -H 'Content-Type: application/json' -d '{"controller_name":"My club app","controller_kind":"club"}'
curl -s -H "Authorization: Bearer $TOKEN" http://<board>:8788/api/control/v1/whoami
curl -s -X POST http://<board>:8788/api/control/v1/unlink \
     -H 'Content-Type: application/json' -H "Authorization: Bearer $TOKEN" -d '{}'
```

## One controller among others

The board names no platform. An add-on may link, and the board shows the name the add-on sends
(`controller_name`). Unlink at the board ends that link. Routes the add-on mounts for its own
onboarding are that add-on's contract, not this API.
