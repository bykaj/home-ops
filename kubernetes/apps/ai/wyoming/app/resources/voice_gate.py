"""Lets only approved voices give voice commands.

Home Assistant talks to this server instead of to the speech recognition. It
compares each recording with the stored voiceprints. An approved voice is passed
on to the speech recognition. Any other voice gets REFUSED_TEXT back, a fixed
sentence that Home Assistant answers with a spoken refusal, or an empty text if
that isn't set. Whenever something is missing or fails, nobody gets through.

Recordings are never stored and spoken text is never logged. A voiceprint is a
row of numbers that describes a voice.

Approve a voice (that person then talks to Home Assistant until it is done):

    python3 voice_gate.py add <name>
    python3 voice_gate.py list
    python3 voice_gate.py remove <name>
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import time
import urllib.request
from functools import partial
from pathlib import Path

import numpy as np
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncClient
from wyoming.event import Event
from wyoming.info import Describe, Info
from wyoming.server import AsyncEventHandler, AsyncServer

log = logging.getLogger("voice-gate")

RATE = 16000
MAX_SECONDS = 60
# The model needs a moment of speech to work with
MIN_SPEECH_SECONDS = 0.5
MIN_ENROL_SECONDS = 1.5
ENROL_SAMPLES = 20
ENROL_MINUTES = 15
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


def unit(vector: np.ndarray) -> np.ndarray:
    vector = np.asarray(vector, dtype=np.float64)
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("Not a usable voiceprint")
    return vector / norm


def speech_only(samples: np.ndarray) -> np.ndarray:
    """Drop the silence before and after the speech."""
    frame = RATE // 50
    count = len(samples) // frame
    if not count:
        return samples[:0]
    level = np.sqrt((samples[: count * frame].reshape(count, frame) ** 2).mean(axis=1))
    # The 95th percentile, so one loud click doesn't decide what counts as speech
    loud = np.flatnonzero(level > max(0.1 * np.percentile(level, 95), 0.001))
    if not len(loud):
        return samples[:0]
    return samples[max(loud[0] - 5, 0) * frame : (loud[-1] + 6) * frame]


class Voices:
    """The voiceprints on disk, read again for every command."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.enrolling = folder / "enrolling"

    def approved(self) -> dict[str, np.ndarray]:
        voices = {}
        for file in sorted(self.folder.glob("*.json")):
            try:
                voices[file.stem] = unit(json.loads(file.read_text())["voiceprint"])
            except (OSError, ValueError, KeyError, TypeError):
                log.error("Ignoring the unreadable voiceprint of %s", file.stem)
        return voices

    def write(self, file: Path, content: dict) -> None:
        partial_file = file.with_name(file.name + ".tmp")
        partial_file.write_text(json.dumps(content))
        partial_file.replace(file)

    def current_enrolment(self) -> dict | None:
        try:
            state = json.loads(self.enrolling.read_text())
            expired = state["until"] < time.time()
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError):
            log.error("Adding a voice stopped, its file is unreadable")
            self.enrolling.unlink(missing_ok=True)
            return None
        if expired:
            log.warning("Adding %s took too long, stopped", state["name"])
            self.enrolling.unlink(missing_ok=True)
            return None
        return state

    def add_sample(self, state: dict, voiceprint: np.ndarray) -> None:
        state["samples"].append(voiceprint.tolist())
        done = len(state["samples"])
        log.info("Adding %s: sample %d of %d", state["name"], done, ENROL_SAMPLES)
        if done < ENROL_SAMPLES:
            self.write(self.enrolling, state)
            return
        samples = np.array(state["samples"])
        average = unit(samples.mean(axis=0))
        # A cough or someone else talking: leave out the samples that fit worst
        fit = samples @ average
        average = unit(samples[np.argsort(fit)[ENROL_SAMPLES // 5 :]].mean(axis=0))
        self.write(self.folder / f"{state['name']}.json", {"voiceprint": average.tolist()})
        self.enrolling.unlink(missing_ok=True)
        log.info("%s is approved", state["name"])


class Model:
    def __init__(self, path: Path, threads: int) -> None:
        import sherpa_onnx

        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(path), num_threads=threads
        )
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)

    def __call__(self, samples: np.ndarray) -> np.ndarray:
        stream = self.extractor.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        return unit(self.extractor.compute(stream))


class Gate(AsyncEventHandler):
    def __init__(
        self, model, voices, backend, threshold, refused_text, lock, *args, **kwargs
    ) -> None:
        super().__init__(*args, **kwargs)
        self.model = model
        self.voices = voices
        self.backend = backend
        self.threshold = threshold
        self.refused_text = refused_text
        self.lock = lock
        self.request = Transcribe()
        self.reset()

    def reset(self) -> None:
        self.audio = bytearray()
        self.supported = True

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.describe()
        elif Transcribe.is_type(event.type):
            self.request = Transcribe.from_event(event)
        elif AudioStart.is_type(event.type):
            self.reset()
        elif AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            # What Home Assistant sends: 16 kHz, 16 bit, mono
            if (chunk.rate, chunk.width, chunk.channels) != (RATE, 2, 1):
                self.supported = False
            if len(self.audio) < MAX_SECONDS * RATE * 2:
                self.audio += chunk.audio
        elif AudioStop.is_type(event.type):
            audio = bytes(self.audio)
            supported = self.supported
            self.reset()
            text = ""
            try:
                if not supported:
                    log.error("Refused: not 16 kHz, 16 bit, mono audio")
                elif (refusal := await self.refusal(audio)) is None:
                    text = await self.transcribe(audio)
                else:
                    text = refusal
            except Exception:
                log.exception("Refused: something went wrong")
            await self.write_event(Transcript(text=text).event())
        return True

    async def refusal(self, audio: bytes) -> str | None:
        """The text for a refused recording, or None if the voice is approved.

        Only an unknown voice gets a spoken refusal. Noise and samples of a voice
        that is being added stay silent.
        """
        samples = np.frombuffer(audio[: len(audio) // 2 * 2], dtype=np.int16)
        samples = speech_only(samples.astype(np.float32) / 32768)
        seconds = len(samples) / RATE
        # One at a time, so that two satellites can't mix up an enrolment
        async with self.lock:
            enrolment = self.voices.current_enrolment()
            if seconds < (MIN_ENROL_SECONDS if enrolment else MIN_SPEECH_SECONDS):
                log.info("Refused: %.1f s of speech is too short", seconds)
                return ""
            voiceprint = await asyncio.to_thread(self.model, samples)
            if enrolment:
                # Nothing is carried out while a voice is being added
                self.voices.add_sample(enrolment, voiceprint)
                return ""
            approved = self.voices.approved()
        if not approved:
            log.warning("Refused: no voice has been approved yet")
            return ""
        scores = {name: float(voiceprint @ known) for name, known in approved.items()}
        name = max(scores, key=scores.get)
        match = scores[name] >= self.threshold
        log.info(
            "%s: closest to %s, %.2f of %.2f needed, %.1f s of speech",
            "Allowed" if match else "Refused",
            name,
            scores[name],
            self.threshold,
            seconds,
        )
        return None if match else self.refused_text

    async def describe(self) -> None:
        async with AsyncClient.from_uri(self.backend) as client:
            await client.write_event(Describe().event())
            while event := await asyncio.wait_for(client.read_event(), 10):
                if Info.is_type(event.type):
                    await self.write_event(event)
                    return
        raise ConnectionError("The speech recognition did not describe itself")

    async def transcribe(self, audio: bytes) -> str:
        async with AsyncClient.from_uri(self.backend) as client:
            await client.write_event(self.request.event())
            await client.write_event(AudioStart(RATE, 2, 1).event())
            for start in range(0, len(audio), RATE):
                chunk = AudioChunk(RATE, 2, 1, audio[start : start + RATE])
                await client.write_event(chunk.event())
            await client.write_event(AudioStop().event())
            while event := await asyncio.wait_for(client.read_event(), 60):
                if Transcript.is_type(event.type):
                    return Transcript.from_event(event).text
        raise ConnectionError("The speech recognition gave no answer")


def fetch_model(folder: Path) -> Path:
    """Download the model once, and refuse a file that isn't the expected one."""
    url, expected = os.environ["SPEAKER_MODEL_URL"], os.environ["SPEAKER_MODEL_SHA256"]
    path = folder / f"{expected[:16]}.onnx"
    if not path.exists():
        log.info("Downloading the speaker model")
        folder.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != expected:
            raise SystemExit("The speaker model isn't the expected file")
        partial_file = path.with_suffix(".tmp")
        partial_file.write_bytes(content)
        partial_file.replace(path)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        path.unlink()
        raise SystemExit("The speaker model was damaged, downloading it again")
    return path


async def serve(voices: Voices) -> None:
    voices.folder.mkdir(parents=True, exist_ok=True)
    threshold = float(os.environ["VOICE_THRESHOLD"])
    if not 0 < threshold < 1:
        raise SystemExit("VOICE_THRESHOLD must be between 0 and 1")
    model = Model(
        fetch_model(Path(os.environ["MODEL_DIR"])), int(os.environ.get("THREADS", "2"))
    )
    server = AsyncServer.from_uri(os.environ["LISTEN_URI"])
    log.info("Ready, approved voices: %s", ", ".join(voices.approved()) or "none")
    await server.run(
        partial(
            Gate,
            model,
            voices,
            os.environ["STT_URI"],
            threshold,
            os.environ.get("REFUSED_TEXT", ""),
            asyncio.Lock(),
        )
    )


def add(voices: Voices, name: str) -> None:
    if not NAME.fullmatch(name):
        raise SystemExit("Use a short name in small letters, without spaces")
    result = voices.folder / f"{name}.json"
    before = result.stat().st_mtime_ns if result.exists() else None
    state = {"name": name, "samples": [], "until": time.time() + ENROL_MINUTES * 60}
    voices.write(voices.enrolling, state)
    print(
        f"Only {name} should talk now: give {ENROL_SAMPLES} commands of a full sentence\n"
        "to Home Assistant, from the places where you normally talk to it. Nothing is\n"
        f"carried out until this is done. It stops by itself after {ENROL_MINUTES} minutes."
    )
    shown = -1
    try:
        while (current := voices.current_enrolment()) and current["name"] == name:
            if (count := len(current["samples"])) != shown:
                shown = count
                print(f"{count} of {ENROL_SAMPLES}", flush=True)
            time.sleep(1)
    except KeyboardInterrupt:
        voices.enrolling.unlink(missing_ok=True)
        raise SystemExit("Stopped, nothing was changed")
    if not result.exists() or result.stat().st_mtime_ns == before:
        raise SystemExit("Stopped, nothing was changed")
    print(f"{name} is approved")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S %z",
    )
    parser = argparse.ArgumentParser(description="Only approved voices may give commands")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    commands.add_parser("list")
    commands.add_parser("add").add_argument("name")
    commands.add_parser("remove").add_argument("name")
    args = parser.parse_args()
    voices = Voices(Path(os.environ.get("VOICES_DIR", "/voices")))
    if args.command == "serve":
        asyncio.run(serve(voices))
    elif args.command == "list":
        print("\n".join(voices.approved()) or "No voice has been approved yet")
    elif args.command == "add":
        add(voices, args.name)
    elif NAME.fullmatch(args.name) and (file := voices.folder / f"{args.name}.json").exists():
        file.unlink()
        print(f"{args.name} is no longer approved")
    else:
        raise SystemExit(f"{args.name} was not approved")


if __name__ == "__main__":
    main()
