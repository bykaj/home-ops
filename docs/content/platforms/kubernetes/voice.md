---
description: How a spoken command travels from the voice device through Home Assistant and the cluster, and back as a spoken answer
---

# Voice

Home Assistant is controlled by voice, in Dutch. The voice assistant is called
**Athena**. Home Assistant itself runs outside the cluster, on a Home Assistant
Yellow. The cluster turns speech into text and text into speech with the
[`wyoming`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/ai/wyoming)
app, and [LiteLLM](ai.md) passes on the sentences that Home Assistant doesn't
understand by itself. This page describes the whole chain. Settings and gotchas
of the `wyoming` app are in [App Notes](app-notes.md#wyoming).

Athena is the name of the assistant as a whole, not of one of its parts:

| Part | Name |
| --- | --- |
| Assistant | Athena |
| Wake word that starts it | Okay Nabu |
| Language model that understands and answers | Qwen3.5 397B |
| Voice that it speaks with | Ruth, or F2 as a fallback |

!!! note "Athena is not the wake word yet"

    The voice device doesn't respond to "Athena". For now, every command starts
    with "Okay Nabu". New hardware will make it possible to use "Athena" as the
    wake word in the future.

## From command to answer

```mermaid
graph TD
    start(Say Okay Nabu<br/>and a command) --> pe[Voice device]
    pe -->|recording| ha1[Home Assistant]
    ha1 -->|speech.bykaj.io:10300| gate{voice-gate:<br/>approved voice?}
    gate -->|no| refused[Home Assistant writes<br/>a refusal]
    gate -->|yes| whisper[whisper:<br/>speech to text]
    whisper -->|text| known{Home Assistant:<br/>known sentence?}
    known -->|yes| act[Home Assistant acts<br/>and writes the answer]
    known -->|no| litellm[LiteLLM]
    litellm --> qwen[(Qwen3.5 397B<br/>at Scaleway)]
    qwen -->|actions and answer| act
    refused -->|speech.bykaj.io:10200| dutch
    act -->|speech.bykaj.io:10200| dutch[dutch-text:<br/>writes out numbers]
    dutch --> ruth[(Ruth<br/>at ElevenLabs)]
    dutch -.->|if ElevenLabs fails| f2[supertonic:<br/>voice F2]
    ruth --> spoken(The voice device<br/>speaks the answer)
    f2 -.-> spoken
```

Rounded shapes are what you say and hear, cylinders are services on the internet,
and everything else runs at home.

1. **Wake word**: the voice device, a Home Assistant Voice Preview Edition,
   listens for "Okay Nabu" and then sends the recording to Home Assistant.
2. **Voice check**: `voice-gate` compares the recording with the voiceprints of
   approved people. For any other voice it passes on a fixed text instead of the
   command, and the device says that it doesn't know the voice.
3. **Speech to text**: `whisper` writes out the command.
4. **Understanding**: Home Assistant first tries its own sentences. Only a
   sentence that it doesn't recognize goes to Qwen, which can control the
   devices that are exposed to voice control and answers in Dutch. Its
   instructions give it the name Athena and describe the house: they are a
   template that Home Assistant fills in for every question with the floors, the
   rooms and their current state, so it can compare rooms and floors.
5. **Text to speech**: `dutch-text` writes out times, temperatures and amounts
   the way people say them, and has ElevenLabs speak the answer with the voice
   Ruth. When that fails, the local voice F2 takes over.

`voice-gate`, `whisper`, `dutch-text` and `supertonic` are the four containers
of the `wyoming` pod.

## What leaves the house

| Goes to | What | When |
| --- | --- | --- |
| Nobody | Recordings and voiceprints | They stay in Home Assistant and the cluster. Voiceprints are in the [backups](../../infrastructure/storage/backups.md), so also in the encrypted off-site copy |
| Scaleway | The text of the command, earlier sentences of the same conversation, the names and states of exposed devices, and the overview of the house: rooms, temperatures, heating, lights and windows | Only for sentences that Home Assistant doesn't recognize; see [Personal data](ai.md#personal-data) |
| ElevenLabs | The text of the answer | Every answer spoken by Ruth, except a repeated one that Home Assistant still has in its cache |

This applies to **Athena**, the assistant that the voice device uses. The second
assistant, **Home Assistant Link**, uses Home Assistant Cloud for speech to text.
Recordings then go to the cloud, and the voice check is skipped. It shares
Athena's model and instructions, so it also says that it is called Athena.

## When something is down

| Down | Effect |
| --- | --- |
| ElevenLabs, or its credits are used up | F2 speaks the answers |
| Scaleway or LiteLLM | Sentences that Home Assistant knows still work, all others fail |
| `wyoming` | No voice commands. Home Assistant Link still understands commands, but its spoken answers also come from `wyoming` |
| Home Assistant | No voice control |

## Where the settings are

| Setting | Place |
| --- | --- |
| Models, voices, strictness of the voice check, network access | [`kubernetes/apps/ai/wyoming`](https://github.com/bykaj/home-ops/tree/main/kubernetes/apps/ai/wyoming) |
| Rules for speaking Dutch numbers, times and units | [`dutch_text.py`](https://github.com/bykaj/home-ops/blob/main/kubernetes/apps/ai/wyoming/app/resources/dutch_text.py) |
| Home Assistant's LiteLLM key: allowed models and monthly budget | [`keys/home-assistant.yaml`](https://github.com/bykaj/home-ops/blob/main/kubernetes/apps/ai/litellm/app/keys/home-assistant.yaml), see [Keys and teams](ai.md#keys-and-teams) |
| ElevenLabs key | 1Password item `wyoming`, field `ELEVENLABS_API_KEY` |
| Own sentences and the scripts behind them | `packages/` in the private Home Assistant config repository |
| Which speech to text, language model and voice an assistant uses | Home Assistant: **Settings > Voice assistants** |
| Which devices voice control may use | Home Assistant: **Settings > Voice assistants > Expose** |
| Athena's instructions, with its name and the description of the house | Home Assistant: **Settings > Devices & services > LiteLLM** |
| Other names for floors and rooms | Home Assistant: **Settings > Areas, labels & zones** |

The settings made in Home Assistant itself aren't in Git, only in Home
Assistant's own backups.

New devices aren't exposed to voice control automatically. Keep doors, the alarm
and anything else that can do harm hidden, because the voice check is
[no lock](app-notes.md#wyoming).

## Setting it up again

1. Deploy `wyoming`. The first start downloads the models.
2. Add the **Wyoming Protocol** integration in Home Assistant twice, both with
   host `speech.bykaj.io`: once with port `10300` and once with port `10200`.
3. Add the **LiteLLM** integration with `https://litellm.bykaj.app` and the key
   from the Secret `home-assistant-litellm`:

    ```sh
    just k8s view-secret ai home-assistant-litellm
    ```

    Add a conversation agent with `scaleway/qwen3.5-397b-a17b`, write its
    instructions in Dutch, with the name Athena and the description of the house,
    and let it control Home Assistant.

4. Create the assistant in **Settings > Voice assistants**: name Athena, Dutch,
   the Qwen agent, **Prefer handling commands locally** on, and the two Wyoming
   services for speech to text and text to speech, with the voice Ruth.
5. Expose the devices that voice control may use.
6. Select Athena on the voice device, then
   [approve a voice](app-notes.md#wyoming). Until then, nobody gets through.

## Finding a fault

Start with what Home Assistant heard and did: **Settings > Voice assistants**,
then **Debug** in the menu of Athena. It shows every step with its text and
duration.

| Symptom | Where to look |
| --- | --- |
| The device says it doesn't know the voice, or stays silent | The voice check: `kubectl -n ai logs deploy/wyoming -c voice-gate` shows when a voice was refused and how close it was |
| A refused voice gets an odd answer from Athena | Home Assistant's own sentence for `REFUSED_TEXT` is missing or has another text |
| F2 answers instead of Ruth | `kubectl -n ai logs deploy/wyoming -c dutch-text` gives the reason. Afterwards run the action `tts.clear_cache`, or repeated answers stay F2 |
| Athena says it can't do something that it can | It repeats an earlier refusal from the same conversation. Wait about ten minutes, or reload the voice device's ESPHome integration |
| Athena can't find a device | The device isn't exposed to voice control, or the room or floor has another name |
| Athena mixes up rooms or floors | Correct the description of the house in its instructions |
