# U1 Voice Companion（U1 语音播报助手）

Local-first spoken print status for the Snapmaker U1, in Chinese first.
It polls Moonraker on your own LAN (read-only — it never sends G-code),
detects start / progress milestones / pause / filament-runout messages /
error / completion, and speaks each event once through a local TTS command
you choose. No cloud, no account, nothing leaves your network.

## Try it without a printer

```bash
python3 u1_voice.py --mock
```

Replays a built-in job and prints the announcements it would speak.

## Use it with a U1

```bash
python3 u1_voice.py --host 192.168.1.50:7125 --tts-cmd "your-local-tts"
```

`--tts-cmd` is optional; without it announcements print to the terminal.
Any local TTS that takes text as one argument works (e.g. a CosyVoice /
Piper wrapper), so the voice can be your own.

## Status / honesty box

- Working prototype, verified in mock mode + unit tests (4/4).
- Not yet validated on real U1 hardware — the author does not own a U1 yet,
  which is why this entry asks for the U1 Hardware Sponsorship track:
  with a machine, the next step is on-printer validation, English
  announcements, and per-toolhead temperature warnings.
- Original work, MIT license.
