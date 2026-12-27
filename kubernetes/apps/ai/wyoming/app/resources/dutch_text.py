#!/usr/bin/env python3
"""Wyoming proxy that rewrites Dutch text so a local voice reads it correctly.

Home Assistant connects to this proxy, and the proxy passes everything on to the
real text-to-speech server. Only the text to speak changes: "21,5 °C" becomes
"een en twintig komma vijf graden". Standard library only.

With an ElevenLabs key it offers one more voice, which ElevenLabs speaks. If that
fails (no credits, no internet, too slow), the server behind this proxy speaks
the answer instead.

Environment:
    TTS_BACKEND            host:port of the Wyoming text-to-speech server
    LISTEN_PORT            port to listen on (default 10200)
    ELEVENLABS_API_KEY     without it the extra voice isn't offered
    ELEVENLABS_MODEL       model id
    ELEVENLABS_VOICE_ID    voice id
    ELEVENLABS_VOICE_NAME  name of the voice in Home Assistant
    ELEVENLABS_TIMEOUT     seconds to wait for sound (default 5)
"""

import array
import asyncio
import http.client
import json
import logging
import os
import re
import sys
import time
from functools import partial

log = logging.getLogger("dutch-text")

# --- Numbers -----------------------------------------------------------------

SMALL = (
    "nul één twee drie vier vijf zes zeven acht negen tien elf twaalf dertien "
    "veertien vijftien zestien zeventien achttien negentien"
).split()
TENS = "_ _ twintig dertig veertig vijftig zestig zeventig tachtig negentig".split()
MONTHS = (
    "januari februari maart april mei juni juli augustus september oktober "
    "november december"
).split()
MONTH_SHORT = {
    "jan": 1, "feb": 2, "mrt": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "okt": 10, "nov": 11, "dec": 12,
}
IRREGULAR_ORDINALS = {1: "eerste", 3: "derde", 8: "achtste"}


def below_hundred(n: int) -> str:
    if n < 20:
        return SMALL[n]
    tens, unit = divmod(n, 10)
    if not unit:
        return TENS[tens]
    # "een en twintig" instead of "eenentwintig": Supertonic often read the joined
    # word as another number
    return ("een" if unit == 1 else SMALL[unit]) + " en " + TENS[tens]


def below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    if not hundreds:
        return below_hundred(rest)
    head = ("" if hundreds == 1 else SMALL[hundreds]) + "honderd"
    return head + (" " + below_hundred(rest) if rest else "")


def words(n: int) -> str:
    """Spell out a whole number."""
    if n < 0:
        return "min " + words(-n)
    if n < 1000:
        return below_thousand(n)
    # "twaalfhonderd vijftig", as people say it, instead of "duizend tweehonderd vijftig"
    if 1100 <= n < 2000:
        return below_hundred(n // 100) + "honderd" + (" " + below_hundred(n % 100) if n % 100 else "")
    if n < 1_000_000:
        thousands, rest = divmod(n, 1000)
        head = ("" if thousands == 1 else below_thousand(thousands)) + "duizend"
        return head + (" " + below_thousand(rest) if rest else "")
    if n < 1_000_000_000:
        millions, rest = divmod(n, 1_000_000)
        return words(millions) + " miljoen" + (" " + words(rest) if rest else "")
    return digits(str(n))


def digits(text: str) -> str:
    return " ".join(SMALL[int(c)] for c in text)


def ordinal(n: int) -> str:
    last = n % 100
    if last in IRREGULAR_ORDINALS:
        head = words(n)[: -len(SMALL[last])]
        return head + IRREGULAR_ORDINALS[last]
    return words(n) + ("de" if 0 < last < 20 else "ste")


# 1.250 and 1.250.000 use dots for thousands; 21,5 and Home Assistant's own 21.5
# are decimals. 0.125 is a decimal too, because no thousands start with 0.
NUM = r"(?:[1-9]\d{0,2}(?:\.\d{3})+(?!\d)(?:,\d+)?|\d+(?:[.,]\d+)?)"
# A minus counts as a sign, unless it joins two words or numbers
SIGN = r"(?<![\w.,:/-])[-−]\s?(?=\d)"
SIGNED = rf"(?:{SIGN})?(?<![\w.,:/]){NUM}"


def parse(text: str) -> tuple[bool, str, str]:
    """Split a written number into its sign, whole part and decimals."""
    text = text.strip()
    negative = text[0] in "-−"
    text = text.lstrip("-− ")
    if re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)?", text):
        text = text.replace(".", "")
    whole, _, fraction = text.replace(",", ".").partition(".")
    return negative, whole, fraction


def number(text: str) -> str:
    negative, whole, fraction = parse(text)
    # Codes and phone numbers: 0612345678, 007
    if (len(whole) > 1 and whole[0] == "0") or len(whole) > 9:
        spoken = digits(whole)
    else:
        spoken = words(int(whole))
    if fraction.strip("0"):  # Home Assistant writes 19.0 for 19
        plain = len(fraction) < 3 and fraction[0] != "0"
        spoken += " komma " + (words(int(fraction)) if plain else digits(fraction))
    return ("min " if negative else "") + spoken


# --- Units -------------------------------------------------------------------

# written: (after 1, after anything else)
UNITS = {
    "°C": "graden", "° C": "graden", "ºC": "graden", "℃": "graden",
    "°F": "graden Fahrenheit", "°": "graden", "º": "graden",
    "%": "procent", "‰": "promille",
    "MWh": "megawattuur", "kWh": "kilowattuur", "Wh": "wattuur",
    "MW": "megawatt", "kW": "kilowatt", "W": "watt",
    "mV": "millivolt", "V": "volt", "mA": "milliampère", "A": "ampère",
    "km/h": "kilometer per uur", "km/u": "kilometer per uur",
    "m/s": "meter per seconde",
    "m³": "kubieke meter", "m3": "kubieke meter",
    "m²": "vierkante meter", "m2": "vierkante meter",
    "µg/m³": "microgram per kubieke meter", "μg/m³": "microgram per kubieke meter",
    "km": "kilometer", "cm": "centimeter", "mm": "millimeter", "m": "meter",
    "kg": "kilo", "g": "gram", "mg": "milligram",
    "L": "liter", "l": "liter", "ml": "milliliter", "mL": "milliliter",
    "hPa": "hectopascal", "mbar": "millibar", "bar": "bar",
    "lx": "lux", "lm": "lumen", "dB": "decibel", "ppm": "p p m", "Hz": "hertz",
    "Mbit/s": "megabit per seconde", "Gbit/s": "gigabit per seconde",
    "GB": "gigabyte", "MB": "megabyte", "TB": "terabyte",
    "s": ("seconde", "seconden"), "sec": ("seconde", "seconden"),
    "min": ("minuut", "minuten"), "h": "uur",
}
UNIT = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))


def unit(written: str, amount: str) -> str:
    spoken = UNITS[written]
    if isinstance(spoken, tuple):
        spoken = spoken[0 if amount.strip() == "1" else 1]
    if spoken.startswith("graden") and amount.strip().lstrip("-− ") == "1":
        spoken = "graad" + spoken[6:]
    return spoken


# --- Rules -------------------------------------------------------------------

DEGREES = r"(?:°\s?[CF]?|º\s?C?|℃|graden\b|graad\b)(?!\w)"
# 21,5 and 21.50
HALF = rf"((?:{SIGN})?(?<![\w.,:/])\d{{1,3}})[.,]50?"


def say_half(whole: str, half: str) -> str:
    """21,5 graden is "een en twintig en een halve graad"."""
    negative, whole, _ = parse(whole)
    if int(whole) == 0:
        spoken = f"een {half}"
    elif int(whole) == 1:
        spoken = f"ander{half}"
    else:
        spoken = f"{words(int(whole))} en een {half}"
    return ("min " if negative else "") + spoken


def say_half_degrees(m: re.Match) -> str:
    return say_half(m[1], "halve") + (" graad Fahrenheit" if "F" in m[2] else " graad")


# written: (form of "half", spoken). Always one: "tweeënhalve minuut"
DURATIONS = {
    r"uur|uren|h": ("half", "uur"),
    r"minuten|minuut|min": ("halve", "minuut"),
    r"seconden|seconde|sec|s": ("halve", "seconde"),
    r"dagen|dag": ("halve", "dag"),
    r"weken|week": ("halve", "week"),
    r"maanden|maand": ("halve", "maand"),
    r"jaren|jaar": ("half", "jaar"),
}


def say_half_duration(whole: str, half: str) -> str:
    # Only these two: Supertonic said longer ones, like "vijfenhalf", less clearly
    # than "vijf en een half"
    joined = {"2": "tweeën", "3": "drieën"}.get(whole)
    return joined + half if joined else say_half(whole, half)


def duration_rules() -> list:
    rules = []
    for written, (half, spoken) in DURATIONS.items():
        name = rf"(?:{written})(?![\w/])"
        # 1,5 tot 2,5 uur
        rules.append((
            re.compile(rf"{HALF}(?= tot {NUM}\s?{name})"),
            lambda m, half=half: say_half_duration(m[1], half),
        ))
        # "2,5 min. lopen" is one sentence, so the abbreviation loses its dot
        rules.append((
            re.compile(rf"{HALF}\s?{name}(?:(?<=min|sec)\.(?=\s[a-z]))?"),
            lambda m, half=half, spoken=spoken: f"{say_half_duration(m[1], half)} {spoken}",
        ))
    return rules




def date(day: str, month: int, year: str | None) -> str:
    spoken = f"{words(int(day))} {MONTHS[month - 1]}"
    return spoken + (f" {words(int(year))}" if year else "")


def valid_date(day: str, month: str) -> bool:
    return 1 <= int(day) <= 31 and 1 <= int(month) <= 12


def say_iso_date(m: re.Match) -> str:
    year, month, day = m.groups()
    return date(day, int(month), year) if valid_date(day, month) else m[0]


def say_date(m: re.Match) -> str:
    day, month, year = m[1], m[3], m[4]
    return date(day, int(month), year) if valid_date(day, month) else m[0]


def say_time(m: re.Match) -> str:
    hour, minute, second = int(m[1]), int(m[2]), m[3]
    if hour > 24 or minute > 59 or (second and int(second) > 59):
        return m[0]
    spoken = f"{words(hour)} uur"
    if second and int(second):
        return f"{spoken} {words(minute)} en {words(int(second))} seconden"
    return spoken + (f" {words(minute)}" if minute else "")


def say_money(amount: str) -> str:
    negative, whole, cents = parse(amount.rstrip("-,"))
    spoken = ("min " if negative else "") + words(int(whole)) + " euro"
    if len(cents) == 1:
        cents += "0"
    if len(cents) > 2:
        return number(amount) + " euro"
    return spoken + (f" {words(int(cents))}" if cents and int(cents) else "")


EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\U0001f1e6-\U0001f1ff]+"
)
RULES = [
    # Markdown, links and emoji that a language model may add
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),
    (re.compile(r"[*`#]+|(?<!\w)_+|_+(?!\w)"), ""),
    (EMOJI, " "),
    # Internet addresses and version numbers: leave the digits, say the dots
    (
        re.compile(r"(?<![\w.,])\d+(?:\.\d+){2,}(?![\w,])"),
        lambda m: m[0]
        if re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", m[0])
        else " punt ".join(words(int(p)) for p in m[0].split(".")),
    ),
    # Dates: 2026-12-27, 27-12-2026, 27/12/2026, 27 dec
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), say_iso_date),
    (re.compile(r"\b(\d{1,2})([-/])(\d{1,2})\2(\d{4})\b"), say_date),
    (
        re.compile(rf"\b(\d{{1,2}}) ({'|'.join(MONTH_SHORT)})\b\.?(?! \w*\.\w)"),
        lambda m: f"{words(int(m[1]))} {MONTHS[MONTH_SHORT[m[2]] - 1]}",
    ),
    # Times: 17:45, 17:45 uur, 07:05:30
    (re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d:])(?: uur\b)?"), say_time),
    # Times with a dot: 21.50 uur, 9.30 uur
    (re.compile(r"(?<![\w.,:])(\d{1,2})\.([0-5]\d)()(?: uur\b)"), say_time),
    # Money: € 3,50, €12,-, 3,50 euro
    (re.compile(rf"€\s?({SIGNED}(?:,-+)?)"), lambda m: say_money(m[1])),
    (re.compile(rf"({SIGNED})\s?(?:€|euro\b|EUR\b)"), lambda m: say_money(m[1])),
    # Ranges: 18-21 °C, 10 – 12
    (re.compile(rf"(?<![\w.,-])({NUM})\s?[-–]\s?(?={NUM}(?![\w-]|[.,]\d))"), r"\1 tot "),
    # Half degrees: 21,5 °C, 20,5 tot 21,5 graden
    (
        re.compile(rf"{HALF}(?= tot {SIGNED}\s?{DEGREES})"),
        lambda m: say_half(m[1], "half"),
    ),
    (re.compile(rf"{HALF}\s?({DEGREES})"), say_half_degrees),
    # Half hours, minutes and so on: 2,5 uur, 1.5 h
    *duration_rules(),
    # Ordinals: 1e, 2de, 8ste
    (re.compile(r"\b(\d{1,6})(?:e|de|ste)\b"), lambda m: ordinal(int(m[1]))),
    # Number and unit: 21,5 °C, 80%, 1.250 W
    (
        # "5 min. lopen" is one sentence, so the abbreviation loses its dot
        re.compile(rf"({SIGNED})\s?({UNIT})(?![\w/²³])(?:(?<=min|sec)\.(?=\s[a-z]))?"),
        lambda m: f"{number(m[1])} {unit(m[2], m[1])}",
    ),
    # Every other number that stands on its own
    (re.compile(rf"{SIGNED}(?![\w]|[.,:/]\d)"), lambda m: number(m[0])),
    (re.compile(r"\s&\s"), " en "),
    (re.compile(r"(?<=\w) \+ (?=\w)"), " plus "),
    (re.compile(r"[ \t]{2,}"), " "),
]


def normalize(text: str) -> str:
    """Write out numbers, times and units. Any error returns the text as it was."""
    try:
        spoken = text
        for pattern, replacement in RULES:
            spoken = pattern.sub(replacement, spoken)
        return spoken
    except Exception:
        log.exception("Rules failed, speaking the original text")
        return text


# --- Wyoming proxy -----------------------------------------------------------

# Where streamed text may be cut without splitting a number or a sentence
SENTENCE_END = re.compile(r"[.!?…][\"')\]]*\s+|\n+")


async def read_event(reader: asyncio.StreamReader) -> tuple[dict, bytes] | None:
    line = await reader.readline()
    if not line:
        return None
    header = json.loads(line)
    data = header.pop("data", None) or {}
    if length := header.pop("data_length", None):
        data.update(json.loads(await reader.readexactly(length)))
    length = header.pop("payload_length", None)
    payload = await reader.readexactly(length) if length else b""
    header["data"] = data
    return header, payload


def write_event(writer: asyncio.StreamWriter, header: dict, payload: bytes = b"") -> None:
    header = dict(header)
    data = json.dumps(header.pop("data", {}), ensure_ascii=False).encode()
    header["data_length"] = len(data)
    if payload:
        header["payload_length"] = len(payload)
    writer.write(json.dumps(header, ensure_ascii=False).encode() + b"\n" + data + payload)


async def client_to_backend(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, event: tuple[dict, bytes] | None = None
) -> None:
    # Text in pieces: None outside a stream, else what the server got so far
    sent, pending = None, ""

    def send_piece(text: str) -> None:
        nonlocal sent
        spoken = normalize(text)
        sent += spoken
        write_event(writer, {"type": "synthesize-chunk", "data": {"text": spoken}})

    # The first event may have been read already
    while event := event or await read_event(reader):
        (header, payload), event = event, None
        kind, data = header["type"], header["data"]
        if kind == "synthesize-start":
            sent, pending = "", ""
        elif kind == "synthesize-chunk" and sent is not None:
            # A language model sends its answer in pieces, so wait for whole sentences
            pending += data["text"]
            if ends := [m.end() for m in SENTENCE_END.finditer(pending)]:
                send_piece(pending[: ends[-1]])
                pending = pending[ends[-1] :]
                await writer.drain()
            continue
        elif kind in ("synthesize", "synthesize-stop") and sent is not None:
            if pending:
                send_piece(pending)
                pending = ""
            if kind == "synthesize-stop":
                sent = None
            else:
                # Home Assistant repeats the whole text at the end of a stream.
                # Supertonic refuses it unless it equals the pieces
                data["text"] = sent or normalize(data["text"])
        elif kind == "synthesize":
            data["text"] = normalize(data["text"])
        write_event(writer, header, payload)
        await writer.drain()


async def backend_to_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while block := await reader.read(65536):
        writer.write(block)
        await writer.drain()


# --- ElevenLabs --------------------------------------------------------------

# The highest quality without a header that the Starter plan may use
RATE = 24000
CHUNK = 4096
# After a failed connection the next answers don't wait for ElevenLabs again
RETRY_SECONDS = 60
# The more text in one request, the better the melody. So text is gathered for a
# moment before the first request, and later on while enough sound is still playing
GATHER_SECONDS = 0.7
SOUND_LEFT_SECONDS = 2.5
# ElevenLabs continues the tone of at most this many earlier requests
MAX_PREVIOUS = 3
JOINED_TENS = re.compile(
    r"\b(een|twee|drie|vier|vijf|zes|zeven|acht|negen) en "
    r"(?=(?:twintig|dertig|veertig|vijftig|zestig|zeventig|tachtig|negentig)(?:ste)?\b)"
)


class CloudError(Exception):
    """ElevenLabs didn't speak."""


def cloud_text(text: str) -> str:
    """Supertonic misreads "eenentwintig", ElevenLabs gets the normal spelling."""
    text = JOINED_TENS.sub(lambda m: m[1] + ("ën" if m[1].endswith("e") else "en"), normalize(text))
    # Eleven v4 takes words in square brackets as directions
    return text.replace("[", "").replace("]", "")


class ElevenLabs:
    def __init__(self) -> None:
        self.key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
        self.model = os.environ.get("ELEVENLABS_MODEL", "")
        self.voice = os.environ.get("ELEVENLABS_VOICE_ID", "")
        self.name = os.environ.get("ELEVENLABS_VOICE_NAME", "")
        self.timeout = float(os.environ.get("ELEVENLABS_TIMEOUT", "5"))
        self.retry_at = 0.0

    @property
    def offered(self) -> bool:
        return bool(self.key and self.model and self.voice and self.name)

    def connect(self) -> http.client.HTTPConnection:
        return http.client.HTTPSConnection("api.elevenlabs.io", timeout=self.timeout)

    def request(
        self, text: str, previous: list[str]
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse, bytes]:
        body = {"text": text, "model_id": self.model, "language_code": "nl"}
        if previous:
            body["previous_request_ids"] = previous[-MAX_PREVIOUS:]
        connection = self.connect()
        try:
            connection.request(
                "POST",
                f"/v1/text-to-speech/{self.voice}/stream?output_format=pcm_{RATE}",
                json.dumps(body).encode(),
                {"xi-api-key": self.key, "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            if response.status != 200:
                # Only the code, because the message can repeat the answer
                try:
                    detail = json.loads(response.read(10000))["detail"]
                    code = detail.get("code") or detail.get("status")
                except (ValueError, KeyError, TypeError, AttributeError):
                    code = "unknown"
                raise CloudError(f"HTTP {response.status}, {code}")
            if not (first := response.read1(CHUNK)):
                raise CloudError("no sound")
            return connection, response, first
        except BaseException:
            connection.close()
            raise

    async def speak(self, text: str, previous: list[str]):
        """Yields the sound in pieces of whole samples.

        previous has the ids of the earlier requests for this answer; this one is
        added at the end.
        """
        if not self.offered:
            raise CloudError("not set up")
        if time.monotonic() < self.retry_at:
            raise CloudError("failed less than a minute ago")
        try:
            # The connection has its own timeout, but not for looking up the name
            async with asyncio.timeout(self.timeout):
                connection, response, block = await asyncio.to_thread(self.request, text, previous)
            try:
                rest = b""
                while block:
                    block = rest + block
                    even = len(block) & ~1
                    block, rest = block[:even], block[even:]
                    if block:
                        yield block
                    block = await asyncio.to_thread(response.read1, CHUNK)
                if request_id := response.getheader("request-id"):
                    previous.append(request_id)
            finally:
                connection.close()
        except (OSError, http.client.HTTPException) as error:
            self.retry_at = time.monotonic() + RETRY_SECONDS
            raise CloudError(type(error).__name__) from error


def resample(samples: array.array, rate: int) -> array.array:
    """Averages the samples down to RATE; good enough for the spare voice."""
    if rate == RATE:
        return samples
    count = len(samples) * RATE // rate
    result = array.array("h", bytes(2 * count))
    for i in range(count):
        start = i * rate // RATE
        end = max(start + 1, (i + 1) * rate // RATE)
        result[i] = sum(samples[start:end]) // len(samples[start:end])
    return result


async def open_backend() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    host, port = os.environ["TTS_BACKEND"].rsplit(":", 1)
    return await asyncio.open_connection(host, int(port))


async def backend_speak(text: str):
    """The same text by the server behind this proxy, in its default voice."""
    reader, writer = await open_backend()
    try:
        write_event(writer, {"type": "synthesize", "data": {"text": normalize(text)}})
        await writer.drain()
        while event := await read_event(reader):
            header, payload = event
            if header["type"] == "audio-chunk":
                data = header["data"]
                if (data["width"], data["channels"]) != (2, 1):
                    raise ValueError("the spare voice isn't 16-bit mono")
                samples = array.array("h", payload)
                if sys.byteorder == "big":
                    samples.byteswap()
                samples = await asyncio.to_thread(resample, samples, data["rate"])
                if sys.byteorder == "big":
                    samples.byteswap()
                yield samples.tobytes()
            elif header["type"] == "audio-stop":
                return
            elif header["type"] == "error":
                raise ValueError("the spare voice failed too")
    finally:
        writer.close()


async def cloud_answer(
    cloud: ElevenLabs, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, event: tuple[dict, bytes]
) -> None:
    """Speaks one answer in as few requests as possible, without waiting for a slow end."""
    streaming = event[0]["type"] == "synthesize-start"
    texts: asyncio.Queue[str | None] = asyncio.Queue()

    async def collect() -> None:
        try:
            if not streaming:
                texts.put_nowait(event[0]["data"]["text"])
                return
            pending, chunks, whole = "", False, ""
            while part := await read_event(reader):
                kind, data = part[0]["type"], part[0]["data"]
                if kind == "synthesize-chunk":
                    chunks = True
                    pending += data["text"]
                    if ends := [m.end() for m in SENTENCE_END.finditer(pending)]:
                        texts.put_nowait(pending[: ends[-1]])
                        pending = pending[ends[-1] :]
                elif kind == "synthesize":
                    # The whole text again
                    whole = data["text"]
                elif kind == "synthesize-stop":
                    break
            texts.put_nowait(pending if chunks else whole)
        finally:
            texts.put_nowait(None)

    async def gather() -> tuple[str, bool]:
        """The next text to speak, and whether it is the last."""
        parts = [await texts.get()]
        until = sound_ends - SOUND_LEFT_SECONDS if sound_ends else time.monotonic() + GATHER_SECONDS
        while parts[-1] is not None:
            try:
                parts.append(texts.get_nowait())
            except asyncio.QueueEmpty:
                # The spare voice is slower, so it gets the text at once
                left = 0 if spare else until - time.monotonic()
                if left <= 0:
                    break
                try:
                    parts.append(await asyncio.wait_for(texts.get(), left))
                except TimeoutError:
                    break
        return "".join(part for part in parts if part), parts[-1] is None

    def send(kind: str, payload: bytes = b"") -> None:
        data = {"rate": RATE, "width": 2, "channels": 1} if kind != "audio-stop" else {}
        write_event(writer, {"type": kind, "data": data}, payload)

    async def play(sound) -> None:
        nonlocal sound_ends
        async for block in sound:
            sound_ends = max(sound_ends, time.monotonic()) + len(block) / 2 / RATE
            send("audio-chunk", block)
            await writer.drain()

    collecting = asyncio.create_task(collect())
    send("audio-start")
    # One voice for the rest of the answer once ElevenLabs has failed
    spare = done = False
    sound_ends = 0.0
    previous: list[str] = []
    try:
        while not done:
            text, done = await gather()
            if not re.search(r"\w", normalize(text)):
                continue
            if not spare:
                try:
                    await play(cloud.speak(cloud_text(text), previous))
                    continue
                except CloudError as error:
                    log.warning("ElevenLabs: %s; using the spare voice", error)
                    spare = True
            await play(backend_speak(text))
        await collecting
    finally:
        collecting.cancel()
    send("audio-stop")
    if streaming:
        write_event(writer, {"type": "synthesize-stopped"})
    await writer.drain()


async def describe(cloud: ElevenLabs, writer: asyncio.StreamWriter, event: tuple[dict, bytes]) -> None:
    """The server's own voices, plus the one of ElevenLabs."""
    backend_reader, backend_writer = await open_backend()
    try:
        write_event(backend_writer, *event)
        await backend_writer.drain()
        while answer := await read_event(backend_reader):
            header, payload = answer
            if header["type"] == "info":
                for program in header["data"].get("tts", [])[:1]:
                    program["voices"].append({
                        "name": cloud.name,
                        "description": f"{cloud.name} (ElevenLabs)",
                        "attribution": {"name": "ElevenLabs", "url": "https://elevenlabs.io"},
                        "installed": True,
                        "version": None,
                        "languages": ["nl"],
                        "speakers": None,
                    })
            write_event(writer, header, payload)
            await writer.drain()
            if header["type"] == "info":
                return
    finally:
        backend_writer.close()


# --- Server ------------------------------------------------------------------


async def pass_on(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, event: tuple[dict, bytes]
) -> None:
    backend_reader, backend_writer = await open_backend()
    try:
        tasks = [
            asyncio.create_task(client_to_backend(reader, backend_writer, event)),
            asyncio.create_task(backend_to_client(backend_reader, writer)),
        ]
        done, waiting = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in waiting:
            task.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)
        for task in done:
            task.result()
    finally:
        backend_writer.close()


async def handle(cloud: ElevenLabs, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while event := await read_event(reader):
            kind, data = event[0]["type"], event[0]["data"]
            voice = (data.get("voice") or {}).get("name")
            if kind == "describe" and cloud.offered:
                await describe(cloud, writer, event)
            elif kind in ("synthesize", "synthesize-start") and cloud.name and voice == cloud.name:
                await cloud_answer(cloud, reader, writer, event)
            else:
                # The rest of the connection is for the server itself
                await pass_on(reader, writer, event)
                return
    except (OSError, asyncio.IncompleteReadError) as error:
        log.warning("Connection ended: %s", error)
    except (ValueError, KeyError) as error:
        log.warning("Not a valid Wyoming event: %r", error)
    finally:
        writer.close()


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    port = int(os.environ.get("LISTEN_PORT", "10200"))
    cloud = ElevenLabs()
    server = await asyncio.start_server(partial(handle, cloud), None, port, limit=1 << 20)
    log.info("Listening on port %d, speaking through %s", port, os.environ["TTS_BACKEND"])
    log.info("ElevenLabs voice: %s", cloud.name if cloud.offered else "none")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
