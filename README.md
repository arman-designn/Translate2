# Bilibili Auto-Dub (Chinese → English)

Fully local/offline pipeline — no API keys, no paid services.

Pipeline: `yt-dlp` (download) → `faster-whisper` (Chinese transcription with
timestamps) → `argos-translate` (offline zh→en translation) → Coqui `TTS`
(English speech synthesis) → `ffmpeg`/`pydub` (time-fit + mux back into the
video).

## 1. Install system dependency

You need **ffmpeg** installed and on your PATH.

- macOS: `brew install ffmpeg`
- Ubuntu/Debian: `sudo apt install ffmpeg`
- Windows: download from ffmpeg.org and add to PATH

## 2. Install Python dependencies

Use a virtual environment (recommended) with Python 3.10 or 3.11:

```bash
python3 -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

The first run of each tool (faster-whisper, argos-translate, Coqui TTS) will
download its model files automatically (a few hundred MB to ~1.5GB total).
After that, everything runs offline.

## 3. Run it

From a Bilibili URL:

```bash
python bilibili_dub.py --url "https://www.bilibili.com/video/BV1xxxxxxxx" --out dubbed.mp4
```

From a video you already downloaded:

```bash
python bilibili_dub.py --input source.mp4 --out dubbed.mp4
```

## Useful options

| Flag | Default | Notes |
|---|---|---|
| `--whisper-model` | `medium` | `tiny`/`base`/`small`/`medium`/`large-v3`. Bigger = more accurate, slower. `small` is a good speed/quality tradeoff on CPU. |
| `--device` | `cpu` | Set to `cuda` if you have an NVIDIA GPU + CUDA installed. |
| `--compute-type` | `int8` | Use `float16` with `--device cuda` for a GPU speed boost. |
| `--tts-model` | `tts_models/en/ljspeech/tacotron2-DDC` | Run `tts --list_models` (installed with the TTS package) to see other English voices. |
| `--keep-temp` | off | Keeps the working directory (downloaded video, per-segment audio, transcript) for debugging. |

## How the dubbing works

1. **Transcribe**: Chinese audio is transcribed with timestamped segments.
2. **Translate**: each segment's Chinese text is translated to English offline.
3. **Synthesize**: each English segment is spoken by the TTS model.
4. **Time-fit**: if a synthesized clip runs longer or shorter than its
   original segment's time slot, it's sped up or slowed down (within a
   natural-sounding 0.5x–2x range) so the dub stays roughly in sync.
5. **Mux**: the original audio is fully replaced by the assembled English
   track, then combined with the original video stream (video is copied,
   not re-encoded, so quality/speed is preserved).

## Known limitations

- Lip-sync is *not* attempted — only timing of segment starts is matched.
- Voice is a single fixed TTS voice (not the original speaker's voice or
  multiple speakers).
- Open-source MT (argos-translate) and a CPU-friendly Whisper model will be
  noticeably less accurate than commercial cloud APIs, especially for slang,
  jokes, or fast/overlapping speech. Bump `--whisper-model` to `large-v3` if
  your machine can handle it (much better Chinese transcription quality).
- Long videos take a while on CPU — transcription and TTS are the slow steps.
- Respect Bilibili's terms of service and copyright when downloading and
  redistributing dubbed content.
