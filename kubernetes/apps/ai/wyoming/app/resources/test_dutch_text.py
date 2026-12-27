"""Run with: python3 -m unittest test_dutch_text.py"""

import asyncio
import json
import unittest

from dutch_text import client_to_backend, normalize, ordinal, read_event, words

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


if __name__ == "__main__":
    unittest.main()
