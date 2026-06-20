#!/usr/bin/env python3
"""
bilibili_dub.py

Auto-dub a Bilibili video from Chinese to English using fully local,
open-source tools — no API keys, no paid services:

  - yt-dlp           : download the source video
  - faster-whisper    : speech-to-text (Chinese) with timestamps
  - argos-translate    : offline machine translation (zh -> en)
  - Coqui TTS          : English text-to-speech
  - ffmpeg / pydub     : audio assembly & muxing

Models are downloaded once by each library on first use, then run
entirely on your machine.

Usage:
    python bilibili_dub.py --url "https://www.bilibili.com/video/BVxxxxxx" --out dubbed.mp4
    python bilibili_dub.py --input source.mp4 --out dubbed.mp4

Requires ffmpeg/ffprobe to be installed and on PATH.
"""
import argparse
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Segment:
    start: float
    end: float
    zh_text: str
    en_text: str = ""
    tts_path: str = ""
    tts_duration: float = 0.0


def run(cmd, **kwargs):
    print(f"$ {' '.join(str(c) for c in cmd)}")
    subprocess.run(cmd, check=True, **kwargs)


def download_video(url: str, workdir: Path) -> Path:
    out_tpl = str(workdir / "source.%(ext)s")
    run(["yt-dlp", "-f", "bv*+ba/b", "--merge-output-format", "mp4",
         "-o", out_tpl, url])
    candidates = [p for p in workdir.glob("source.*") if p.suffix != ".part"]
    if not candidates:
        raise RuntimeError("Download failed: no output file found")
    return candidates[0]


def extract_audio(video_path: Path, workdir: Path) -> Path:
    audio_path = workdir / "source_audio.wav"
    run(["ffmpeg", "-y", "-i", str(video_path),
         "-ac", "1", "-ar", "16000", "-vn", str(audio_path)])
    return audio_path


def transcribe(audio_path: Path, model_size: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel
    print(f"Loading Whisper model '{model_size}' (device={device}, compute_type={compute_type}) ...")
    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    segments_iter, _info = model.transcribe(str(audio_path), language="zh", vad_filter=True)
    result = []
    for seg in segments_iter:
        text = seg.text.strip()
        if text:
            result.append(Segment(start=seg.start, end=seg.end, zh_text=text))
            print(f"  [{seg.start:6.1f}-{seg.end:6.1f}] {text}")
    return result


def ensure_argos_zh_en():
    import argostranslate.package as package
    import argostranslate.translate as translate
    installed = translate.get_installed_languages()
    have_pair = any(l.code == "zh" for l in installed) and any(l.code == "en" for l in installed)
    if have_pair:
        return
    print("Downloading Argos Translate zh->en language package (one-time) ...")
    package.update_package_index()
    available = package.get_available_packages()
    pkg = next(p for p in available if p.from_code == "zh" and p.to_code == "en")
    path = pkg.download()
    package.install_from_path(path)


def translate_segments(segments):
    import argostranslate.translate as translate
    ensure_argos_zh_en()
    installed = translate.get_installed_languages()
    zh = next(l for l in installed if l.code == "zh")
    en = next(l for l in installed if l.code == "en")
    translation = zh.get_translation(en)
    for seg in segments:
        seg.en_text = translation.translate(seg.zh_text)
        print(f"  ZH: {seg.zh_text}")
        print(f"  EN: {seg.en_text}")
    return segments


def get_audio_duration(path: Path) -> float:
    from pydub import AudioSegment
    return len(AudioSegment.from_file(path)) / 1000.0


def synth_segments(segments, workdir: Path, tts_model: str):
    from TTS.api import TTS
    print(f"Loading TTS model '{tts_model}' ...")
    tts = TTS(tts_model, progress_bar=False)
    tts_dir = workdir / "tts"
    tts_dir.mkdir(exist_ok=True)
    for i, seg in enumerate(segments):
        out_path = tts_dir / f"seg_{i:04d}.wav"
        tts.tts_to_file(text=seg.en_text or ".", file_path=str(out_path))
        seg.tts_path = str(out_path)
        seg.tts_duration = get_audio_duration(out_path)
    return segments


def fit_segment_to_slot(seg: Segment, slot_duration: float, workdir: Path, idx: int) -> Path:
    """Time-stretch the TTS clip so it roughly fits its original time slot."""
    if slot_duration <= 0.05 or seg.tts_duration <= 0.05:
        return Path(seg.tts_path)
    speed = seg.tts_duration / slot_duration
    speed = max(0.5, min(speed, 2.0))  # ffmpeg atempo's natural-sounding range
    if abs(speed - 1.0) < 0.05:
        return Path(seg.tts_path)
    out_path = workdir / "tts" / f"seg_{idx:04d}_fit.wav"
    run(["ffmpeg", "-y", "-i", seg.tts_path, "-filter:a", f"atempo={speed:.3f}", str(out_path)])
    return out_path


def assemble_audio(segments, total_duration: float, workdir: Path) -> Path:
    from pydub import AudioSegment
    track = AudioSegment.silent(duration=int(total_duration * 1000) + 500)
    for i, seg in enumerate(segments):
        slot = seg.end - seg.start
        fitted_path = fit_segment_to_slot(seg, slot, workdir, i)
        clip = AudioSegment.from_file(fitted_path)
        track = track.overlay(clip, position=int(seg.start * 1000))
    out_path = workdir / "dubbed_audio.wav"
    track.export(out_path, format="wav")
    return out_path


def mux(video_path: Path, audio_path: Path, output_path: Path):
    run(["ffmpeg", "-y", "-i", str(video_path), "-i", str(audio_path),
         "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-shortest", str(output_path)])


def get_video_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return float(json.loads(out.stdout)["format"]["duration"])


def main():
    ap = argparse.ArgumentParser(
        description="Auto-dub a Bilibili (or local) video from Chinese to English, fully offline.")
    ap.add_argument("--url", help="Bilibili video URL to download")
    ap.add_argument("--input", help="Path to a local source video instead of a URL")
    ap.add_argument("--out", default="dubbed.mp4", help="Output video path")
    ap.add_argument("--whisper-model", default="medium",
                     help="faster-whisper model size: tiny/base/small/medium/large-v3")
    ap.add_argument("--device", default="cpu", help="cpu or cuda (for whisper)")
    ap.add_argument("--compute-type", default="int8",
                     help="int8 (cpu, default) / float16 (gpu) / float32")
    ap.add_argument("--tts-model", default="tts_models/en/ljspeech/tacotron2-DDC",
                     help="Coqui TTS model name (run `tts --list_models` to see options)")
    ap.add_argument("--keep-temp", action="store_true", help="Keep the working directory for debugging")
    args = ap.parse_args()

    if not args.url and not args.input:
        ap.error("Provide either --url or --input")

    workdir = Path(tempfile.mkdtemp(prefix="bilibili_dub_"))
    print(f"Working directory: {workdir}")
    try:
        video_path = Path(args.input) if args.input else download_video(args.url, workdir)
        print(f"Source video: {video_path}")

        audio_path = extract_audio(video_path, workdir)

        print("\n=== Transcribing Chinese audio ===")
        segments = transcribe(audio_path, args.whisper_model, args.device, args.compute_type)
        if not segments:
            raise RuntimeError("No speech detected in the video.")

        print("\n=== Translating to English ===")
        segments = translate_segments(segments)

        print("\n=== Synthesizing English speech ===")
        segments = synth_segments(segments, workdir, args.tts_model)

        total_duration = get_video_duration(video_path)
        print("\n=== Assembling dubbed audio track ===")
        dubbed_audio = assemble_audio(segments, total_duration, workdir)

        print("\n=== Muxing final video ===")
        mux(video_path, dubbed_audio, Path(args.out))
        print(f"\nDone. Output: {args.out}")
    finally:
        if not args.keep_temp:
            shutil.rmtree(workdir, ignore_errors=True)
        else:
            print(f"Temp files kept at: {workdir}")


if __name__ == "__main__":
    main()
