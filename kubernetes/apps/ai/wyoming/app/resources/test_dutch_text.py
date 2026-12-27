"""Run with: python3 -m unittest test_dutch_text.py"""

import array
import asyncio
import http.client
import json
import logging
import os
import re
import unittest
from functools import partial
from unittest import mock

import dutch_text
from dutch_text import (
    ElevenLabs, client_to_backend, cloud_text, handle, normalize, ordinal, read_event, words, write_event,
)

CASES = {
    "Het is 21,2 °C in de woonkamer.": "Het is een en twintig komma twee graden in de woonkamer.",
    "Het is 21.6 graden.": "Het is een en twintig komma zes graden.",
    "Het is 21,5 °C in de woonkamer.": "Het is een en twintig en een halve graad in de woonkamer.",
    "Het is 21.5°C.": "Het is een en twintig en een halve graad.",
    "Het is 19,50 graden.": "Het is negentien en een halve graad.",
    "Het is 21,55 °C.": "Het is een en twintig komma vijf en vijftig graden.",
    "Buiten is het -2,5 °C.": "Buiten is het min twee en een halve graad.",
    "Hij is 1,5 °C gestegen en 0,5 graden gedaald.": "Hij is anderhalve graad gestegen en een halve graad gedaald.",
    "Tussen 19,5-21,5 °C.": "Tussen negentien en een half tot een en twintig en een halve graad.",
    "Het is 70,5 °F.": "Het is zeventig en een halve graad Fahrenheit.",
    "Dat duurt 2,5 uur.": "Dat duurt tweeënhalf uur.",
    "Over 1.5 h is de was klaar.": "Over anderhalf uur is de was klaar.",
    "Nog 0,5 uur.": "Nog een half uur.",
    "Nog 5,5 uur of 2,2 uur.": "Nog vijf en een half uur of twee komma twee uur.",
    "Nog 1,5 minuten en 3,5 s.": "Nog anderhalve minuut en drieënhalve seconde.",
    "Het is 2,5 min. lopen.": "Het is tweeënhalve minuut lopen.",
    "Dat duurt 1,5-2,5 uur.": "Dat duurt anderhalf tot tweeënhalf uur.",
    "Over 4,5 dagen, 2,5 weken of 1,5 jaar.": "Over vier en een halve dag, tweeënhalve week of anderhalf jaar.",
    "Om 21.50 uur en om 9.30 uur.": "Om een en twintig uur vijftig en om negen uur dertig.",
    "Dat is 2,5 liter bij 1,5 m/s.": "Dat is twee komma vijf liter bij één komma vijf meter per seconde.",
    "Buiten is het -3 °C.": "Buiten is het min drie graden.",
    "Het is 1 °C.": "Het is één graad.",
    "Zet hem op 18-21 °C.": "Zet hem op achttien tot een en twintig graden.",
    "Het is 17:45.": "Het is zeventien uur vijf en veertig.",
    "Om 08:00 uur gaat de wekker.": "Om acht uur gaat de wekker.",
    "Het is 0:05.": "Het is nul uur vijf.",
    "De stand is 3:99.": "De stand is 3:99.",
    "De panelen leveren 1.250 watt.": "De panelen leveren twaalfhonderd vijftig watt.",
    "Nu 1.250 W en vandaag 12,75 kWh.": "Nu twaalfhonderd vijftig watt en vandaag twaalf komma vijf en zeventig kilowattuur.",
    "De batterij is 80% vol.": "De batterij is tachtig procent vol.",
    "Dat kost € 3,50.": "Dat kost drie euro vijftig.",
    "Dat kost €12,-.": "Dat kost twaalf euro.",
    "Dat is 1.299,95 euro.": "Dat is twaalfhonderd negen en negentig euro vijf en negentig.",
    "Dat is 0,05 euro.": "Dat is nul euro vijf.",
    "Stroom kost 0,284 euro.": "Stroom kost nul komma twee acht vier euro.",
    "Op 27-12-2026.": "Op zeven en twintig december tweeduizend zes en twintig.",
    "Op 2026-12-27 om 9:30.": "Op zeven en twintig december tweeduizend zes en twintig om negen uur dertig.",
    "Op 3 jan. is het feest.": "Op drie januari is het feest.",
    "Dit is de 1e keer, niet de 8ste.": "Dit is de eerste keer, niet de achtste.",
    "Over 1 min en 10 s.": "Over één minuut en tien seconden.",
    "Wind 32 km/h, luchtdruk 1.013 hPa.": "Wind twee en dertig kilometer per uur, luchtdruk duizend dertien hectopascal.",
    "Er staan 3 lampen aan.": "Er staan drie lampen aan.",
    "Bel 0612345678.": "Bel nul zes één twee drie vier vijf zes zeven acht.",
    "Het adres is 192.168.1.10.": "Het adres is honderd twee en negentig punt honderd acht en zestig punt één punt tien.",
    "**Klaar!** De was is `af` 🎉": "Klaar! De was is af ",
    "Zigbee2MQTT en de Hue E27 doen het.": "Zigbee2MQTT en de Hue E27 doen het.",
    "De lamp in kamer-2 is uit.": "De lamp in kamer-twee is uit.",
    "Goedemorgen! De was is klaar.": "Goedemorgen! De was is klaar.",
    "De thermostaat staat op 19.0 °C.": "De thermostaat staat op negentien graden.",
    "Het is 5 min. lopen.": "Het is vijf minuten lopen.",
    "": "",
}


class Rules(unittest.TestCase):
    maxDiff = None

    def test_cases(self):
        for written, spoken in CASES.items():
            with self.subTest(written):
                self.assertEqual(normalize(written), spoken)

    def test_rules_are_stable(self):
        """Home Assistant can send a text twice, so a second pass may not change it."""
        for spoken in CASES.values():
            with self.subTest(spoken):
                self.assertEqual(normalize(spoken), spoken)

    def test_numbers(self):
        for value, spoken in {
            0: "nul", 21: "een en twintig", 33: "drie en dertig", 101: "honderd één",
            100: "honderd", 1000: "duizend", 1100: "elfhonderd",
            2345: "tweeduizend driehonderd vijf en veertig", 2_000_000: "twee miljoen",
        }.items():
            self.assertEqual(words(value), spoken)

    def test_ordinals(self):
        for value, spoken in {
            1: "eerste", 2: "tweede", 3: "derde", 8: "achtste", 12: "twaalfde",
            20: "twintigste", 21: "een en twintigste", 101: "honderd eerste",
        }.items():
            self.assertEqual(ordinal(value), spoken)


class Writer:
    """Keeps what the proxy sends to the voice server."""

    def __init__(self):
        self.reader = asyncio.StreamReader()

    def write(self, data):
        self.reader.feed_data(data)

    async def drain(self):
        pass


async def through_proxy(*events):
    client, server = asyncio.StreamReader(), Writer()
    for kind, data in events:
        client.feed_data(json.dumps({"type": kind, "data": data}).encode() + b"\n")
    client.feed_eof()
    await client_to_backend(client, server)
    server.reader.feed_eof()
    received = []
    while event := await read_event(server.reader):
        received.append((event[0]["type"], event[0]["data"].get("text")))
    return received


class Stream(unittest.TestCase):
    """Home Assistant sends the text in pieces, then the whole text, then stop."""

    def stream(self, *pieces):
        return asyncio.run(through_proxy(
            ("synthesize-start", {}),
            *(("synthesize-chunk", {"text": piece}) for piece in pieces),
            ("synthesize", {"text": "".join(pieces)}),
            ("synthesize-stop", {}),
        ))

    def test_whole_text_equals_pieces(self):
        """Supertonic refuses the request otherwise."""
        for pieces, spoken in {
            ("Het is 20:07",): "Het is twintig uur zeven",
            ("Het is 21,5 °C. De wekker gaat om 7:30 uur.",):
                "Het is een en twintig en een halve graad. De wekker gaat om zeven uur dertig.",
            ("Het is 2", "1,", "5 °C", ". Tot", " zo!"):
                "Het is een en twintig en een halve graad. Tot zo!",
            ("Klaar!  ", "**De was** is af. "): "Klaar! De was is af. ",
        }.items():
            with self.subTest(pieces):
                events = self.stream(*pieces)
                kinds = [kind for kind, _ in events]
                sent = "".join(text for kind, text in events if kind == "synthesize-chunk")
                self.assertEqual(sent, spoken)
                self.assertEqual(events[-2:], [("synthesize", spoken), ("synthesize-stop", None)])
                self.assertEqual(kinds[0], "synthesize-start")

    def test_pieces_without_whole_text(self):
        events = asyncio.run(through_proxy(
            ("synthesize-start", {}),
            ("synthesize-chunk", {"text": "Het is 5 °C."}),
            ("synthesize-stop", {}),
        ))
        self.assertEqual(events[1:], [("synthesize-chunk", "Het is vijf graden."), ("synthesize-stop", None)])

    def test_whole_text_only(self):
        events = asyncio.run(through_proxy(("synthesize", {"text": "Het is 5 °C."})))
        self.assertEqual(events, [("synthesize", "Het is vijf graden.")])


class Cloud(ElevenLabs):
    """ElevenLabs, but on this computer."""

    def __init__(self, port):
        with mock.patch.dict(os.environ, {
            "ELEVENLABS_API_KEY": "key", "ELEVENLABS_MODEL": "eleven_v4", "ELEVENLABS_TIMEOUT": "0.3",
            "ELEVENLABS_VOICE_ID": "id", "ELEVENLABS_VOICE_NAME": "Ruth",
        }):
            super().__init__()
        self.port = port

    def connect(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)


class ElevenLabsVoice(unittest.TestCase):
    """Ruth is spoken by ElevenLabs, or by the server behind the proxy if that fails."""

    RUTH, SPARE = 1000, 2000

    async def cloud_server(self, reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        body = json.loads(await reader.readexactly(int(re.search(r"Content-Length: (\d+)", head)[1])))
        self.cloud_requests.append((head.split("\r\n")[0], body))
        answer = self.answers.pop(0) if self.answers else "ok"
        if answer == "slow":
            await asyncio.sleep(1)
        elif answer == "no credits":
            error = json.dumps({"detail": {"code": "insufficient_credits", "message": "secret"}}).encode()
            writer.write(b"HTTP/1.1 402 Payment Required\r\nContent-Length: %d\r\n\r\n" % len(error) + error)
        else:
            sound = array.array("h", [self.RUTH] * 3000).tobytes()
            writer.write(b"HTTP/1.1 200 OK\r\nrequest-id: r%d\r\nTransfer-Encoding: chunked\r\n\r\n" % len(self.cloud_requests))
            # An odd number of bytes, so a sample is split over two chunks
            for block in (sound[:2001], sound[2001:]):
                writer.write(b"%x\r\n" % len(block) + block + b"\r\n")
            if answer != "cut off":
                writer.write(b"0\r\n\r\n")
        await writer.drain()
        writer.close()

    async def spare_server(self, reader, writer):
        while event := await read_event(reader):
            header, _ = event
            self.spare_requests.append((header["type"], header["data"]))
            if header["type"] == "describe":
                write_event(writer, {"type": "info", "data": {"tts": [{"name": "x", "voices": [{"name": "F2"}]}]}})
            elif header["type"] == "synthesize":
                form = {"rate": 44100, "width": 2, "channels": 1}
                write_event(writer, {"type": "audio-start", "data": form})
                sound = array.array("h", [self.SPARE] * 4410).tobytes()
                write_event(writer, {"type": "audio-chunk", "data": form}, sound)
                write_event(writer, {"type": "audio-stop"})
            await writer.drain()
        writer.close()

    def run_proxy(self, *requests, answers=(), key=True):
        self.answers, self.cloud_requests, self.spare_requests = list(answers), [], []

        async def go():
            cloud_server = await asyncio.start_server(self.cloud_server, "127.0.0.1", 0)
            spare_server = await asyncio.start_server(self.spare_server, "127.0.0.1", 0)
            port = lambda server: server.sockets[0].getsockname()[1]
            cloud = Cloud(port(cloud_server))
            if not key:
                cloud.key = ""
            proxy = await asyncio.start_server(partial(handle, cloud), "127.0.0.1", 0)
            results = []
            with mock.patch.dict(os.environ, {"TTS_BACKEND": f"127.0.0.1:{port(spare_server)}"}):
                for events, last in requests:
                    reader, writer = await asyncio.open_connection("127.0.0.1", port(proxy))
                    for kind, data in events:
                        if kind == "wait":
                            await asyncio.sleep(data)
                        else:
                            write_event(writer, {"type": kind, "data": data})
                    received = []
                    while event := await asyncio.wait_for(read_event(reader), 5):
                        received.append(event)
                        if event[0]["type"] == last:
                            break
                    results.append(received)
                    writer.close()
            for server in (proxy, cloud_server, spare_server):
                server.close()
            return results

        with self.assertLogs("dutch-text") as logs:
            logging.getLogger("dutch-text").warning("start")
            results = asyncio.run(go())
        self.logs = "\n".join(logs.output)
        return results

    def answer(self, *pieces, voice="Ruth"):
        voice = {"voice": {"name": voice}}
        return ([
            ("synthesize-start", voice),
            *(("synthesize-chunk", {"text": piece}) for piece in pieces),
            ("synthesize", {"text": "".join(pieces), **voice}),
            ("synthesize-stop", {}),
        ], "synthesize-stopped")

    def sound(self, events):
        kinds = [header["type"] for header, _ in events]
        self.assertEqual((kinds[0], kinds[-2:]), ("audio-start", ["audio-stop", "synthesize-stopped"]))
        self.assertEqual(kinds.count("audio-start"), 1)
        for header, _ in events[:-2]:
            self.assertEqual(header["data"], {"rate": 24000, "width": 2, "channels": 1})
        return array.array("h", b"".join(payload for _, payload in events))

    def test_ruth(self):
        [events] = self.run_proxy(self.answer("Het is 21,5 °C. ", "Tot [zo]!"))
        self.assertEqual(set(self.sound(events)), {self.RUTH})
        self.assertEqual(
            "".join(body["text"] for _, body in self.cloud_requests),
            "Het is eenentwintig en een halve graad. Tot zo!",
        )
        line, body = self.cloud_requests[0]
        self.assertEqual(line, "POST /v1/text-to-speech/id/stream?output_format=pcm_24000 HTTP/1.1")
        self.assertEqual((body["model_id"], body["language_code"]), ("eleven_v4", "nl"))
        self.assertEqual(self.spare_requests, [])

    def test_whole_text_only(self):
        [events] = self.run_proxy(([("synthesize", {"text": "Hallo.", "voice": {"name": "Ruth"}})], "audio-stop"))
        self.assertEqual(sum(len(payload) for _, payload in events), 6000)

    def stream(self, *steps):
        """Pieces of text, with numbers for the seconds between them."""
        voice = {"voice": {"name": "Ruth"}}
        return ([
            ("synthesize-start", voice),
            *(("synthesize-chunk", {"text": step}) if isinstance(step, str) else ("wait", step) for step in steps),
            ("synthesize-stop", {}),
        ], "synthesize-stopped")

    def spoken(self):
        return [body["text"] for _, body in self.cloud_requests]

    def test_short_answer_is_one_request(self):
        self.run_proxy(self.stream("Eén. ", 0.1, "Twee. ", 0.1, "Drie."))
        self.assertEqual(self.spoken(), ["Eén. Twee. Drie."])

    def test_slow_answer_continues_the_tone(self):
        # A piece of sound takes 0.125 s
        with mock.patch.multiple(dutch_text, GATHER_SECONDS=0.1, SOUND_LEFT_SECONDS=0):
            [events] = self.run_proxy(self.stream(
                "Eén. ", 0.4, "Twee. ", "Drie. ", 0.4, "Vier. ", 0.4, "Vijf. ", 0.4, "Zes."
            ))
        self.assertEqual(self.spoken(), ["Eén. ", "Twee. Drie. ", "Vier. ", "Vijf. ", "Zes."])
        self.assertEqual(
            [body.get("previous_request_ids") for _, body in self.cloud_requests],
            [None, ["r1"], ["r1", "r2"], ["r1", "r2", "r3"], ["r2", "r3", "r4"]],
        )
        self.assertEqual(len(self.sound(events)), 5 * 3000)

    def test_gathers_while_sound_plays(self):
        with mock.patch.multiple(dutch_text, GATHER_SECONDS=0.01, SOUND_LEFT_SECONDS=-0.6):
            self.run_proxy(self.stream("Eén. ", 0.1, "Twee. ", 0.1, "Drie. ", 0.1, "Vier."))
        self.assertEqual(self.spoken(), ["Eén. ", "Twee. Drie. Vier."])

    def test_no_credits(self):
        [events] = self.run_proxy(self.answer("Het is 21 graden."), answers=["no credits"])
        self.assertEqual(list(self.sound(events)), [self.SPARE] * 2400)
        self.assertEqual(self.spare_requests, [("synthesize", {"text": "Het is een en twintig graden."})])
        self.assertIn("402, insufficient_credits", self.logs)
        self.assertNotIn("secret", self.logs)

    def test_slow(self):
        """Only the first answer waits; the next one is the spare voice at once."""
        results = self.run_proxy(self.answer("Eén."), self.answer("Twee."), answers=["slow"])
        for events in results:
            self.assertEqual(set(self.sound(events)), {self.SPARE})
        self.assertEqual(len(self.cloud_requests), 1)

    def test_cut_off(self):
        [events] = self.run_proxy(self.answer("Klaar."), answers=["cut off"])
        self.assertEqual(self.sound(events)[-2400:], array.array("h", [self.SPARE] * 2400))

    def test_other_voice(self):
        self.run_proxy(([("synthesize", {"text": "Het is 5 °C.", "voice": {"name": "F2"}})], "audio-stop"))
        self.assertEqual(self.cloud_requests, [])
        self.assertEqual(self.spare_requests[0][1], {"text": "Het is vijf graden.", "voice": {"name": "F2"}})

    def test_voices(self):
        names = lambda events: [voice["name"] for voice in events[-1][0]["data"]["tts"][0]["voices"]]
        ask = ([("describe", {})], "info")
        self.assertEqual(names(self.run_proxy(ask)[0]), ["F2", "Ruth"])
        self.assertEqual(names(self.run_proxy(ask, key=False)[0]), ["F2"])

    def test_no_key(self):
        [events] = self.run_proxy(self.answer("Hallo."), key=False)
        self.assertEqual(set(self.sound(events)), {self.SPARE})
        self.assertEqual(self.cloud_requests, [])

    def test_spelling(self):
        for written, spoken in {
            "Het is 22 graden.": "Het is tweeëntwintig graden.",
            "Het is 38%.": "Het is achtendertig procent.",
            "Twee en een half": "Twee en een half",
        }.items():
            self.assertEqual(cloud_text(written), spoken)


if __name__ == "__main__":
    unittest.main()
