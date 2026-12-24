# Licensing

## The code

The board software in this repository is dual-licensed **MIT OR Apache-2.0**, at your option:
[`LICENSE-MIT`](LICENSE-MIT) and [`LICENSE-APACHE`](LICENSE-APACHE). Copies of both sit under
`open-dart-detection/` too. Every contribution submitted to this repository (including via GitHub
pull request) is licensed under the same dual terms (**MIT OR Apache-2.0**), and must include a
Developer Certificate of Origin (`Signed-off-by:`) sign-off as described in
[`CONTRIBUTING.md`](CONTRIBUTING.md).

Three things are different instruments. The sound files under
`open-dart-detection/ocd-sfx/ocd_sfx/vendor/sfx-kit/` are
CC0 (see [`NOTICE`](NOTICE)). The two typefaces of the board's screens, Bungee and Atkinson
Hyperlegible, are under the SIL Open Font License 1.1: the font files under
`open-dart-detection/trainer/ui/styles/fonts/` and `open-dart-detection/trainer/static/fonts/`,
and the copies of them inside the built pages. Their licence texts sit beside the font files.
The trained model weights are not in git; they are published under
[`MODEL_LICENSE.md`](MODEL_LICENSE.md), which is not the MIT licence and not Apache-2.0.

The dual licence covers the board software and everything it is built from: detection and calibration, the
Trainer, Play and Tournaments, the game rules, the events and control APIs, the tablet UI, the
OCD Board Android app, the packaging, and the documentation.

Third-party libraries and tools used to build or run OCD keep their own licences (see [`NOTICE`](NOTICE)).

## Model weights

The trained model files (`.onnx`) are not part of this repository. The official packages ship
the latest flagship models, and the same files are published under
`https://ocdarts.com/ocd/models/` (the list: [`MODEL.json`](https://ocdarts.com/ocd/models/MODEL.json)),
under [`MODEL_LICENSE.md`](MODEL_LICENSE.md). Household DIY, contributors building from source,
and research are free. An amateur club or a free-play venue may run them on up to two boards, with
no fee for automated scoring. A commercial venue with three or more boards, a kit preinstall, or
pay-to-play needs a written agreement. The complete runtime inference
engine in this repository is dual-licensed MIT OR Apache-2.0 and accepts any compatible `.onnx`
weights; the training dataset and training scripts remain private.

## Names and marks

The licences cover the code, not names. As Apache-2.0 §6 says, they grant no permission to use the
trade names, trademarks or service marks of the project — **Open Core Darts**, **OCDarts** and its wordmark,
**OCD**, **OCD Board**, and **ocdarts.com** included — except as needed to describe where the code comes from.

You are welcome to fork, modify and ship the code, including commercially. Please give your fork or
product its own name, so nobody mistakes it for the official one.

Third-party product names mentioned strictly for hardware or service interoperability (such as
Autodarts) are trademarks of their respective owners; Open Core Darts is an independent project with
no affiliation or endorsement.

## What is not here

**ocdarts.com** — Virtual Pub Rooms, online matches between boards,
live voice, stream overlays, and the private training dataset/pipeline — is a separate,
proprietary service, and so is the plugin that connects a board to it. Neither is in this
repository or covered by its licences. The board software never depends on them: everything here
builds, tests and plays locally without them.
