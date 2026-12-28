import asyncio
import json
import logging
import tempfile
import time
import unittest
from functools import partial
from pathlib import Path

import numpy as np
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncClient
from wyoming.server import AsyncEventHandler, AsyncServer

import voice_gate as gate

logging.disable(logging.CRITICAL)


def model(samples: np.ndarray) -> np.ndarray:
    """Stands in for the real model: the loudness decides who is talking."""
    loud = np.abs(samples).max() > 0.5
    return np.array([1.0, 0.1] if loud else [0.1, 1.0]) / np.sqrt(1.01)


def voice(level: float, seconds: float = 2) -> bytes:
    wave = level * np.sin(np.arange(int(seconds * gate.RATE)) * 0.1)
    return (wave * 32767).astype(np.int16).tobytes()


OWNER, STRANGER = 0.9, 0.2
REFUSED = "onbekende stem"


class Recognition(AsyncEventHandler):
    calls = 0

    async def handle_event(self, event) -> bool:
        if AudioStop.is_type(event.type):
            Recognition.calls += 1
            await self.write_event(Transcript(text="doe de lamp aan").event())
        return True


class GateTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.voices = gate.Voices(Path(folder.name))
        self.uri = f"unix://{folder.name}/gate.sock"
        backend = f"unix://{folder.name}/stt.sock"
        Recognition.calls = 0
        self.stt = AsyncServer.from_uri(backend)
        await self.stt.start(Recognition)
        self.server = AsyncServer.from_uri(self.uri)
        await self.server.start(
            partial(gate.Gate, model, self.voices, backend, 0.5, REFUSED, asyncio.Lock())
        )

    async def asyncTearDown(self) -> None:
        await self.server.stop()
        await self.stt.stop()

    async def say(self, audio: bytes, rate: int = gate.RATE) -> str:
        async with AsyncClient.from_uri(self.uri) as client:
            await client.write_event(Transcribe(language="nl").event())
            await client.write_event(AudioStart(rate, 2, 1).event())
            await client.write_event(AudioChunk(rate, 2, 1, audio).event())
            await client.write_event(AudioStop().event())
            event = await asyncio.wait_for(client.read_event(), 5)
            return Transcript.from_event(event).text

    def approve(self) -> None:
        self.voices.write(self.voices.folder / "alex.json", {"voiceprint": [1.0, 0.1]})

    async def refused(self, *args, text: str = "") -> None:
        self.assertEqual(await self.say(*args), text)
        self.assertEqual(Recognition.calls, 0)

    async def test_approved_voice_gets_through(self) -> None:
        self.approve()
        self.assertEqual(await self.say(voice(OWNER)), "doe de lamp aan")

    async def test_other_voice_is_refused(self) -> None:
        self.approve()
        await self.refused(voice(STRANGER), text=REFUSED)

    async def test_nobody_approved(self) -> None:
        await self.refused(voice(OWNER))

    async def test_unusable_audio(self) -> None:
        self.approve()
        await self.refused(b"")
        await self.refused(voice(0))
        await self.refused(voice(OWNER, 0.2))
        await self.refused(voice(OWNER), 44100)

    async def test_damaged_voiceprint(self) -> None:
        for content in ("", "[]", '{"voiceprint": [0, 0]}', '{"voiceprint": [NaN, 1]}'):
            (self.voices.folder / "alex.json").write_text(content)
            await self.refused(voice(OWNER))

    async def test_speech_recognition_down(self) -> None:
        self.approve()
        await self.stt.stop()
        (self.voices.folder / "stt.sock").unlink(missing_ok=True)
        await self.refused(voice(OWNER))

    async def enrol(self, until: float) -> None:
        state = {"name": "alex", "samples": [], "until": until}
        self.voices.write(self.voices.enrolling, state)

    async def test_adding_a_voice(self) -> None:
        await self.enrol(time.time() + 60)
        for _ in range(gate.ENROL_SAMPLES):
            await self.refused(voice(OWNER))
        self.assertFalse(self.voices.enrolling.exists())
        self.assertEqual(await self.say(voice(OWNER)), "doe de lamp aan")
        self.assertEqual(await self.say(voice(STRANGER)), REFUSED)
        self.assertEqual(
            list(json.loads((self.voices.folder / "alex.json").read_text())), ["voiceprint"]
        )

    async def test_adding_a_voice_expires(self) -> None:
        self.approve()
        await self.enrol(time.time() - 1)
        self.assertEqual(await self.say(voice(OWNER)), "doe de lamp aan")
        self.assertFalse(self.voices.enrolling.exists())


if __name__ == "__main__":
    unittest.main()
