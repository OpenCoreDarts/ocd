"""The delegation vectors of pass_vectors.json are frozen: a row may be added, never edited or removed.

Same rule as rules_vectors.json (test_rules_vectors.py): each row's sha256 over its canonical JSON is
pinned here, per section and row name. Adding a row means adding its digest here in the same change, so
every addition is deliberate and visible in review. A protocol change does not edit a frozen row: it adds
new rows (and, for a rules change, bumps the rules id). The five sections that predate the later freeze (`passes`,
`digits` and the `_about` notes) are pinned by their own tests and the app's copy, not here.

Never edit a digest to make a row pass.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "pass_vectors.json"

# sha256 of json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False), per section and
# row name. Never edit a digest to make a row pass: a frozen row may never be edited.
FROZEN: dict[str, dict[str, str]] = {
    "consent_passes": {
        "A embedded": "937667d18df56f1fbc4253376a3a0667192a9840bf83cdaf0808b94674d30959",
        "A lan": "233d333eb5be029087b786fedf8c358499cffd3b4dc450a8bcef2836e91a8dcf",
        "A released board": "d7f894e2a34d9ef3d37d688c9d85088f31cb0f872ec23f21f7016b4cc638feaa",
        "B home": "6e328ebdb217ea57c95c398aa574a634d4da88bd7bcf93659bbbfdacba446eff",
        "C board resident": "0244fa309ac5914c2077bd6db13e4d570baf52e3647bdb9ed50f3508b38837ad",
        "C lan": "801517e5c91a73c5c80cdcf4b665a63e390e7a9d015e94204ffdd64062d004d8",
        "wrong K": "289d63f339833a241f1e40f3dfe02cc35f32f96288f12a58d04612396cd91625",
        "pubkey is K": "9ce80429458881e4433b5c89c89ec6368fcd7484bb98a004cc9a6fb408d7e002",
        "consent trailing extra": "3b5a67866a2fa0b03a4f6f1c08f7cf3eee5c388415bbb03385b599ee2246cbb2",
        "guest expiry past 86700": "f5280adc36dcb6763ffb977b64b78bda8820c5398ba224a358c3e134ca3171fc",
        "answer QR with c": "d4caf6d15e6326eda91fbcde85856560974af00f60ab3bcc58a165d3f5edcb53",
        "answer QR without c": "323977971fa17c625c564d643dcfc224d0362cadb67d70304c7863f55776f852",
        "embedded no consent": "f9f02f0a2207a22fa0bc53728e8ed4faee3f30b88e3643eec93ee352160efe97",
        "embedded wrong venue": "b9e8518d40eb40fb843446f4149b664f35aa1f4203692da9810720407890f091",
        "lan empty signed by K": "dcda9a2e37ada9848ff17cbd76c2403a7ccb6d73aad479da9b59108d15da42a3",
        "board resident signed by K": "c15f59eae3bb9fbec45591903db9d7df44bbad49ce4b2e6d105754586a5b2f3e",
        "embedded signed by K": "55d849f17ceb2a6d3e5be2b97133166fffe7bbe97559840b59bccb62d1544a82",
        "wrong nonce": "fe2ebd2866a12c54e45cb6f09667cedaa9174e4f53d25aa27c0e0ec86f656221",
        "home created too early": "78cd062025a4d341034a1816f3e54bc76d1d58c85303d89dcacf65dee05519a8",
        "guest created ahead of the clock": "d0bccf6e7c4a0c193d198c9f1bac716284624abd794ed29f2bcadc10ea10d553",
        "A on the resident path": "4ac7ba2592d1f591173231f576c0d647546cf6cbcd956839f437949c88586910",
        "blank name": "246b9c4529cc3a9970356e83407893a93130465e16a160fe0f36c3e65bf93ed7",
        "length is not permanent": "fc284cf947a08077ac053563d9d70b70d65dbaadf71c3567ba7958a05ec08b58",
        "expiration is not a uint": "13315edd105a1ee32ef1553a4bc7870679a7b6bd58e52b7e6635b2f1e25cc11d",
        "embedded home tag is the rig key": "0cedb6d2aa792a7d1a8edd27c2a470546527b843a275dcb3b9f5c7f437780e1c",
        "embedded resident expiry past 400 days": "9396398ec3a4dd0425840eda5af9e5cf0865f7780cb4731ee30691499ace91d5",
        "embedded guest expiry past 86700": "cfff5e39e006a94caaf16241fd17391e435f4c41983c235bec2c44709ec76381",
    },
    "check_digits_v2": {
        "appendix A": "43490d7aba456c5eda30093551144142a13fe890c51d9031b166e0b0ce1b48e5",
        "digits vector 0 plus K": "d5b29c7ae3a1ca1bd1b42e0fa1374d3d3bb6b74d7a605fcae8b62a8302a3a7b6",
        "upper-case hex of digits vector 1": "e731389d7651106af34dcdb4d4bebea408668c92375fc90e7271a3a62f95c614",
    },
    "results_1701": {
        "D solo": "9fff0d0f49925a89e4fc76be58fa32dc2a6671e582479d91e6a951f676466b9c",
        "H ranked": "a19225fb0a6b8db3ec7b4f660726302b0a0a6a2a5b375ec186759e48c346d679",
        "I time unknown": "dc521af54f2f1af6b59952f70826a94d22bf8c1ea1106cf669e2986915cab4b0",
        "finish 25 then 50": "ff34b96dde9f41559b79f6ababd0175f9538214512823c64aa609f34a2ac3c14",
        "straight 25": "899b35c1d94799dd0c16ead7d67b35d155d18be238eed35d8dc87d117bb03506",
        "bust visit": "b76c3b0de3a89d494a1337fe812fa0f35cb5e58fed8728057d856d61837eb8d1",
        "cricket score": "33cff22feb1c2f4e4b8f839c285b398314c027e712bfd4974008dec97522061e",
        "cricket noscore": "ffd787d556559289913bdd360a5096ae76f856dee0f73b887f39774b3e3ad05e",
        "cricket cutthroat": "4843e8e5c47cb415828b34807b41ccccd03550e3f85e7fd4c74920db159a4099",
        "catch up": "3a239ea46756b6cf61afdf7f223bc927ece2e0d265d24097f4aaf1dcf00fcab6",
        "unpinned killer": "1070d9d8cad60c1f152c2931c9f2c15a766493b5cea6c586432031d11ca4a0f6",
        "abandoned": "c1d363f7cb03e831c8b23c59a9e6b0bd9a7689beed1210869f4c1e9f9663a264",
        "bad tags order": "4f190fea544abb62c127499a21df43b7e0ca3bd40c44aadfb2ff3b89db13195c",
        "bad tags tu": "570964f480c353cbb96c75fd17156fc160029c8b47febb4c47db19c2867134e5",
        "bad tags seats": "4091c870894c27e4ebca9f9a400eae47efc742084a6258afbc35c1a93b5f7ecb",
        "order tu before cor": "0dcd4a57d5b77587a9d765e61e1dde62ef1babdb7ebae08be61f96e11dd7d8fe",
        "not canonical joen": "7600a6583872677d9899fc79183bae37a48f498de26fcfbb3ac4fd23f7e49255",
        "bad event dur": "915401cade5171d8107f8343e1168d283099f872ed6cf3a742ca79c917100a3a",
        "bad legs token": "532d530b8b3b4dd574d3dd410fe5fcf82350631eba70142b60cdd0dda389a7db",
        "bad legs cor": "79918d04bcbdd34be7152a6bed95ab9c6c3313393611594c3c7b509212045f81",
        "bad mp": "0e3941572202b46a44a35f033a5f8cc1c8197c77ad69f271317a510361d95e72",
        "seat mismatch": "87be5984d82b6cf180cfbe3ef194a9a72102e485b443e4dd510a0ed18ae6ba9e",
        "replay wrong win": "a09b9027dd678080496cc17663dfb2a0e4073f4981cc0a066219e4c7c0cd2b76",
        "replay win null": "81f7ec9e3fce945d3619575112b65a6c0c3a64804a42d79cd677dda010022a25",
        "replay after end": "4ee67b0e1864e2ead7628491e73cffa07e6153d61da92c3693d9807509cf092a",
        "npub name": "3ba66e29f520191a5cff0bb7f0ac65e1a46aadd7693f9d8db1b1dcd64f0a5b94",
        "name reserved": "a8679d73a34b3e27be5ee8366df2942c6ade96a256a89f7c09273dbcfb2349f2",
        "rig key as player": "309c2dcce149fbe086471e1804ae85c5d113e746a6e611dc333db39f3903cc84",
        "no consent": "b7a18c70339a7203b43e9ac52ffc2de056a4ba0b0b3d2ffd7ba9d62d5de4b7cf",
        "wrong venue": "228e576d107d289ece8400abd926f330210a82ff5f3903a8a3ace824ae797b73",
        "wrong rig": "78ecc8a14c62795546dec30f5f8a1aca13c898a8a63e03c5cb743a9b53f92151",
        "outside window": "21184de5351bb0d2856680e13a6ca68d8b07ff749c9e519a36abede89b47b6e7",
        "ended": "59cdba18c70abde7e48c1b1d5acade10899c69acbc40744138a52b73a307f7e9",
        "too late": "b6c3b05771318508c399eb18e43cc5735908df9b8c61d52edfda7a4ce6281656",
        "known bytes": "97ddacfaab9b9f35859800599ba0f612f1f8ccf26184848a0d3819007d7f5e87",
        "played after expiry": "30edfe40f445ae4a51ee643c926a1b4e42c25d6704cb3df37237a0778c620355",
        "played after ended": "cc1506dca0fa05f4d7895e6d51793d5d7dd0c3afe69792a151d6a471b61e72c1",
        "ended after created": "145b3e2f5bef1032a65e0446c3cd685f51efcc9910a5df6c03d282bbe5d2ef78",
        "created after receive": "5a0769c63a83fbeca7433bcf1aae25033d4dfcf063ab35a498125edd95621c47",
        "1703 is the wrong kind": "866531c248950e683e2e83d099964b249c417fdf8806f218eab6dfd5da5b541a",
        "abandoned with a winner": "8e23bab5bd1199c6b5432ccbca2d3048ccdded04b29b7c55732214dd314dba16",
        "x01 missing start": "012e8e3e648ede2cfa00f1aac51128923dc4b8bb37d16b34f44cfd39fe80c89c",
    },
    "metrics": {
        "x01 nine": "5dfb90d249ebd3e7af13081519ac9a18cf67c3741c5b76ee054f1ccb9d18875b",
        "x01 nine off": "aca7e379d14980ad54c253920759a54e5213d82cb522fe8f144ea4c4f272b351",
        "x01 75": "9ec3b2d6fbd366c49289b4847f0aac5df906e642948a659d35c135438e057741",
        "x01 75 off": "c4a3b51bf27bcc17b51b90710340938ee39f4b42325e1d2d51e1ee4d91d58c8d",
        "x01 25 straight": "509c713a7a3e9162cc30c8f4cb996cf32d6b653abffd29d850caa2834271f080",
        "x01 25 straight off": "b195883fdfdab66d9506b9aaafa33353acd3f38716fc3277967e348c5e627bf1",
        "x01 101 bust": "e8c08b939bbf0e4496764718aca4a496f90d96f8f46e9d126826be6675942d73",
        "x01 finish nine": "8c3277389e27af0c9330a5ae184621cc56fcf50c866fedc9beffcb62242d4727",
        "x01 finish nine off": "9ce004fae47cde49c17595cf0b0ccae55422b611d265240c4597239b28ca952a",
        "x01 finish seat": "608bbaf62bae05999df7290cfd7a9b6294b4c9033574cc27c29884aaf6951bee",
        "x01 finish leg": "9b1ffb153ebf764513d0c69fa9a98b0e6e3905fedd4baf94827f8091d2995c5f",
        "x01 finish leg 2": "53a340b738233464aa8e69de2a089fc1748bc13127b71584395ea00e7bee2a02",
        "x01 finish leg off": "a73736d7347ef3566851c4faeb0452ee8df5d2b5b88c5ad0d4ec5ef5c0d5fedd",
        "match leg": "eda7a83dfc5973415140d84f6f803079dabf30ce768de11381b9b06b680d5310",
        "match leg off": "31c0ee7d2418b749634f9695b352cdf5912a7c7788bfe3fe49de6f11ca98bb36",
        "match leg 2": "5a84ac7a31e9c18450ce96ce3a4bbfe07e7285f6433e17b4ab60129fc22b3ec0",
        "cricket score seat": "6a8708b2dd65ada9ff4f1534b905105b4e8671397fce66575676a2aa66e3200a",
        "cricket score off": "ad62e90cee1401d9f49d0d1e6dbd0d0112316b71911788766c5a790609087025",
        "cricket score other": "a8710a6f582ceeffc9d7d782d618c0d530f337b07ac159d9e8542884901b2e1b",
        "cricket noscore closed": "cb7201752c3f3ad9f0680f0b810a0820b120c93b8cc15ba972f92ebab6b3f049",
        "cricket noscore open": "477910229c7e53ec8274451b944a135c6d1f8727084d6ddeb24ea907c8ffa02e",
        "cricket cutthroat winner": "1d03c34d502b7b5c1721cc3e2044617b495ddeddef78e74d5153c2ed6cbc02a9",
        "cricket cutthroat loser": "31bbf3cc89810ac545138c50eead27a961a7a848eb59c8b77c513d7709cf756b",
        "straight has no finish": "c65956afd223ceb330ea2d0435f0207d0f4ebd9be15c74a6cfa5cd2c6182fe15",
        "solo is not a seat row": "f9b4f2c8c4cfd9982a002c8fb35fc9d95487f34603f757d162f251256fb9f206",
        "multi is not a bare row": "29c01b14b122ded9339520ed79411107702fc49112356ba1dd43daa5090b1c98",
        "match is not a game row": "7f3c56dfbec2ff68b6aaf208d4048529b3578ba56bc329891ad5e461cd3e224c",
        "catch up seat": "926889eb2b5353a1a204048e6edde73f563c04163f0cd9b55f74c60c16dbf39c",
        "unpinned posts nothing": "b7825bc612929c2ff5c67ca90d0cc4343ba99966c16f6106f6dc016ba2339963",
        "abandoned posts nothing": "a752588c04d780368875d453e7703a07d583060b3930069b12f250f3e28fc097",
    },
    "ends_1703": {
        "F player end": "f5d8706f78e6a18cd97c4a67c48979dcf37a2479c475064d8c94ed81c36eaaf1",
        "board end of A": "39c0f6150905543a9df74393e7a78a630cf8a6818dee83c4b1f798b6e843483a",
        "backdated remote player end": "ffab8fe7731132ffd1c931384c7875bae34c64ba612f51bfecbe8250608be6cf",
        "board end before last result": "01be64de1107710dae307a03568a036dac06bc971fc391a5a8ff702325601d97",
        "future-dated end": "d0c4ba93a0fd27d47d248a725efe349b33176317453161e167ae53155079cc34",
        "unknown signer": "8a0b1a14130113bff81cf3dc95cf2ab5b280b2822a01c07ffce6a5fd1f457a19",
        "venue mismatch": "bb452320ec370d7af1474efaa9c8eeaa82586e04b5139a80ac9ad57aabccf210",
        "end before pass": "31d00914a25bef79f7b7b8c9284de4972426814d82ac42a88dcb7edb4863bb90",
        "play-only ended by K": "f08b29799cc23b9b0e631e2370c391026b89735efc9f9e26e9b5f902a79614ea",
        "purge tag ignored": "2f1232685412353bfece120534e072c8271781f8befc834930ec64eca4f46e42",
        "purge not 1": "a72544279ab166812a091926ffe84c45dea2422b09cb419abeddeab910323b8d",
        "content not empty": "926ba2712abd3351881fdace8406b367ff038f398fe3bf9b69ae383a1cc66fe5",
    },
    "retirements_1716": {
        "G retirement": "5d768ab1a18f22ee8a23e76dd460f767b4cf886d0e741f95d25b7689c231bf16",
        "names itself": "90218115cf85191062ca28b8568b31cdbc43a19b405a30724f8445ae3f8c12da",
        "older than newest result": "94f200613046ef67da26e99216ade62ccb8ce9d636e3f65ed145fd6e76c9330a",
        "result before retirement": "938a9f537c838630770774899d697b34971023fd39f99c08f431ae3482d97936",
        "result at retirement": "b805fd3043d8c3d6685fce995750a91693b42ae0398202c75bf62441765518b9",
        "result after retirement": "d9eb5c21fa14a4bc03f5ef0278ee12c5249f35b4a16db7b564e7b7aaec1923ff",
    },
    "amendments_1706": {
        "E ok": "a01c5ef405951397b152783de59cd48d8d81653a2b16b4e26b8bf3ae995a3693",
        "H winner": "7c00402c2899e229308614c5153ddd9869b74a15bbb5fe12d060e72e471f6b52",
        "window bound": "a6b56b616e2a27b84ca84d357d0e36bbc8ee51b74bc97a0ac5ddd3227fc36f30",
        "played_ts changed": "7ecb37301abce6cef1e099a465109770bd5e59e2928c3654033373b43620b2e9",
        "pl name changed": "1cb1dc943e003f1f695eb25ea821ebf083e50171e3413fbae8b77cb054844746",
        "gid changed": "4731d9f26e0c324fe2fb3eecefe536ba857c30a29f5a471a8da3ca296f006a0c",
        "wrong corrects": "a192d445a14f41f6a22c0de103d31c1c5d7379c1ede5171cee397ba5c5fe3d25",
        "different author": "493ef415d002e9096d36ede2746a5bb3c5fecb6e0b9ceeb4dea21df32beceebe",
        "outside 24h": "1c143d7b3897d4405002d1406b325c72dd7e807176e021d91982d09e61cdd137",
        "tu receipt inside": "58479319ac8529d0799bc79dd05d9abb2a1452706f1a03b0cf9819ee177f52be",
        "tu receipt outside": "ba2b06b6640f8080fab713223fbae64cf3cac37b37e4660b3b230de4c9ffb4a3",
        "tu offline": "43c6035dc01ee28fd591b2d485e4a1f0ba9562ef8737dbd69d0ce325a18fe305",
        "replay mismatch": "d85a274e0384cb91001d0a526f7fe1393e3c3d6ce007acbec430eaaee98f106b",
        "amend later": "f50f600b23e0712d17e33f928fe61e530c699e7ea6bca073b23fab2ffa62208a",
        "tie a": "7f1447726fe761e39e9ced96e2fad8a91983e6ac9026cabcaf27cd7e199c7d12",
        "tie b": "443c23c37008769374760640a07cbbdde829ee2feddecec7e3fcd1efbc43e73e",
        "tu added to a timed result": "330e1f611d5c8eed9a7465fbd41b0a679a3910ecff51076f6eb45a1696f590f1",
    },
    "equivocations": {
        "two roots": "7cab83ca3366fc2ebd325b967d196d64c78452288af29748b945317e7ebb11b9",
        "root plus amendment": "69f5ff58dfccae0f64bebdcc8e86690e76c69af155cffc097d0e7d0211d623e1",
        "same root twice": "8b0059687421357115cdbfe11e60106fb4b5978396ba312391d26ea932dd1d2f",
        "bad signature": "9a0f121778e9fa2db1e233b2d56aff57e714e2744070b8a848ca8cf3ef10c49e",
    },
}

def _digest(row: dict) -> str:
    blob = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _doc() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("section", sorted(FROZEN))
def test_frozen_rows_are_present_and_unchanged(section: str) -> None:
    rows = _doc()[section]
    assert isinstance(rows, list) and rows, section
    names = [row["name"] for row in rows]
    assert len(names) == len(set(names)), "row names must be unique in %s" % section
    by_name = {row["name"]: row for row in rows}
    for name, digest in FROZEN[section].items():
        assert name in by_name, (
            "frozen row %r is missing from %s; a frozen row may never be removed" % (name, section))
        assert _digest(by_name[name]) == digest, (
            "frozen row %r of %s was edited; a frozen row may never be edited — add a new row "
            "instead" % (name, section))
    for name in names:
        assert name in FROZEN[section], (
            "row %r of %s has no frozen digest; add its sha256 to FROZEN so the addition is "
            "deliberate and visible in review" % (name, section))


def test_every_delegation_section_is_frozen() -> None:
    from trainer.ocd_verify import VECTOR_SECTIONS
    assert set(VECTOR_SECTIONS) == set(FROZEN)
