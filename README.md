# Voice Studio

**Speak in a friend's voice, live, with their permission.** Your words, accent and timing stay
yours. Everything runs on your own computer.

![Ravi speaks, and Asha's AI-converted voice comes out](docs/screens/4-speak.png)

## How to use it

### 1. Agree once

![The consent page](docs/screens/1-agree.png)

### 2. Just talk. The app learns your voice

![Learning progress, with a pause button](docs/screens/2-learn.png)

### 3. Choose who may use it, and stop any time

![Asha allows Ravi and nobody else](docs/screens/3-share.png)

### 4. Pick a voice and speak

That is the picture at the top. Wear headphones.

### 5. A friend is far away? Learn their voice in your meetings

They open your private link once, agree and say a few words. Then turn learning on in a meeting: the
app keeps only the speech of friends who agreed. Everyone else is ignored and never saved.
[How to set it up](docs/friends.md)

| Your friend's phone | Your computer, during the meeting |
|---|---|
| <img src="docs/screens/6-friend.png" width="240" alt="The friend reads a short text aloud"> | ![Learning from a meeting, with minutes per friend](docs/screens/7-meeting.png) |

### 6. Use it in a call

Works with any meeting app. The others always hear a notice that the voice is changed by AI.
[How to set it up](docs/calls.md)

### 7. Compare the result

![Play yourself, the converted voice and the real person](docs/screens/5-compare.png)

## Install

Needs Python 3.12, Node.js 22, Git, 4 GB of disk, and an Apple silicon Mac or an NVIDIA card.

```bash
cd engine
python3.12 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
python -m scripts.setup     # downloads RVC and its models (about 420 MB), checksums verified
(cd ../web && npm ci && npm run build)
python -m studio            # then open http://127.0.0.1:8765
```

## What is tested

| | |
|---|---|
| Whole app in a browser, with recorded speech, on Linux | ✅ |
| Engine on a MacBook Air M5, with recorded speech: about ⅓ second of delay before headphones | ✅ |
| Private link and learning from a made-up meeting, in a browser on Linux | ✅ |
| Real calls, a private link over the internet, real microphone, full-length training in the app, Windows | Not yet |

More: [how it works, setup notes and tests](docs/how-it-works.md)

## Licences

RVC, its pretrained models, AstraF0 and the pyannote segmentation model are MIT. The test clips are Google FLEURS, CC-BY-4.0. The
Figtree font is under the SIL Open Font License 1.1.

The people in the pictures are made up. Their voices come from those clips.
