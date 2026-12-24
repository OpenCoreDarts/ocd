"""Damaged admins.json shapes. The trainer and ocd-dartswitch both read this list,
so a shape one service treats as damaged cannot be open on the other.

A missing file is not in the list: that is an open board that has never been settled.
The trainer has always written `admins` as a list, so a missing or non-list `admins`
is damaged too.
"""

# (label, file text). Unreadable paths (a directory where the file should be) are
# added by each test, because they are not file contents.
# A pin field that is present and not null but is not a verifier this board can
# check is damage: dropping it would open a board whose only PIN is unreadable.
_PIN_ROW = (
    '{"v": 1, "owner": null, "admins": [{"npub": "npub1aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",'
    ' "name": "ann", "since": 1, "by": null, "pin": %s}]}'
)
DAMAGED_TEXT = (
    ("not-json", "{not json"),
    ("not-object", "[]"),
    ("admins-missing", '{"v": 1, "owner": null}'),
    ("admins-not-list", '{"v": 1, "admins": "nope"}'),
    ("pin-truncated-hash", _PIN_ROW % '{"alg": "scrypt", "n": 16384, "r": 8, "p": 1, "salt": "YQ==", "hash": "YQ=="}'),
    ("pin-bad-alg", _PIN_ROW % '{"alg": "md5", "n": 16384, "r": 8, "p": 1, "salt": "YQ==", "hash": "YQ=="}'),
    ("pin-bad-n", _PIN_ROW % '{"alg": "scrypt", "n": 1025, "r": 8, "p": 1, "salt": "AAAAAAAAAAAAAAAAAAAAAA==", "hash": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}'),
    ("pin-not-object", _PIN_ROW % '"2580"'),
    ("row-bad-npub", '{"v": 1, "owner": null, "admins": [{"npub": "broken", "pin": null}]}'),
    ("row-not-object", '{"v": 1, "owner": null, "admins": ["garbage"]}'),
    ("owner-malformed", '{"v": 1, "owner": {"npub": "broken"}, "admins": []}'),
)
