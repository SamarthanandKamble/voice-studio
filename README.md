# Voice Studio

Speak in another member's voice, live. Members agree once, the app learns their voice while they
use it, and each owner chooses who may speak with it. Everything runs on the member's own computer.

**Status:** the engine and the web page work, and are tested with recorded speech in Chromium on
Linux. They have not yet been run on macOS or Windows, or with a real microphone.

## Run it

Needs Python 3.12, Node.js 22, Git and about 4 GB of disk. A GPU is needed to convert at 160 ms blocks: Apple
silicon or NVIDIA. Without one, set `BLOCK_MS=500` and expect about a second of delay.

```bash
cd engine
python3.12 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
python -m scripts.setup     # downloads RVC and its models (about 420 MB), checksums verified
(cd ../web && npm ci && npm run build)
python -m studio            # then open http://127.0.0.1:8765
```

Build the page before starting the engine, which serves it. Wear headphones when you speak.

On Windows with an NVIDIA card, install PyTorch 2.7.1 for CUDA first, from
https://pytorch.org/get-started/previous-versions/. AMD and Intel cards are not supported yet.

On macOS, run `python -m scripts.setup` again if you reinstall PyTorch, FAISS or scikit-learn: it also
makes them share one OpenMP library, because separate copies crash.

Settings are in [engine/.env.example](engine/.env.example). Data is in SQLite unless `DATABASE_URL`
points to PostgreSQL (`pip install -e ".[postgres]"`), which spares every member from having to
install a database server.

## How it works

| Part | File |
|---|---|
| Converts one stream, block by block, with a crossfade | `studio/voice/converter.py` |
| Loads RVC and voices | `studio/voice/rvc.py` |
| Keeps the member's own speech, drops everyone else's | `studio/voice/learner.py` |
| Trains in the background, stoppable at any moment | `studio/voice/trainer.py`, `studio/training.py` |
| Live sessions, reconnecting, metrics | `studio/live.py` |
| Consent, sharing and deletion rules | `studio/profiles.py` |
| HTTP and WebSocket interface | `studio/api/` |
| The page: microphone, connection and playback | `web/src/audio/` |
| The page: screens | `web/src/components/` |

Paths starting with `studio/` are in `engine/`.

Audio travels over one WebSocket, `/api/live`. The messages are described in `studio/api/live.py`
and the binary frames in `studio/voice/chunks.py`.

**Learning.** While the microphone is on and the member has agreed, the first 10 seconds of
consistent speech set what they sound like. After that, stretches that do not match are dropped
unsaved. At 10 minutes the voice is trained, only while the computer is charging and nobody is
live. The recordings are deleted once the voice is ready.

**Privacy.** Recordings and voices are encrypted (AES-256-GCM) with a key from the system keychain.
While a voice trains, unencrypted working copies exist in `engine/vendor/rvc/logs`, readable only by
the signed-in user of the computer, and are deleted when training ends. Speaker matching is not
perfect: someone who sounds very much like the member could be let through.

## Tests

```bash
pip install --group dev && pytest          # add -m "not models" to skip the ones that need models
python -m scripts.try_live tests/clips/hi_male.flac tests/clips/hi_female.flac out.wav
```

`try_live` runs the whole path against a running engine: consent, learning, training, sharing and
live conversion. Start that engine with `TRAINING_SPEECH_S=14 TRAIN_EPOCHS=2`.

For the page, in `web/`: `npm test`, `npm run lint` and `npm run build`. `node e2e/try_page.mjs`
goes through the whole page in Chromium, with recorded speech as the microphone, against an engine
started as above. `npm run dev` serves the page with live reload while the engine runs.

## Licences

RVC, its pretrained models and AstraF0 are MIT. The test clips are Google FLEURS, CC-BY-4.0. The
Figtree font is under the SIL Open Font License 1.1.
