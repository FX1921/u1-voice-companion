# U1 Voice Companion（U1 语音播报助手）

Local-first spoken print status for the Snapmaker U1, Chinese first,
English included (`--lang en`). It polls Moonraker on your own LAN
(read-only — it never sends G-code) and speaks each event once per
process through a local TTS command you choose: job started (or joined
mid-print), 25/50/75/90% milestones, pause, printer messages (filament
runout messages are called out specifically), per-toolhead over-
temperature warnings, error, completion (with a hot-bed caution),
cancellation, and connection loss / restore. No cloud and no account
in this tool itself; your chosen TTS command is yours to keep local.

## Try it without a printer

```bash
python3 u1_voice.py --mock            # Chinese
python3 u1_voice.py --mock --lang en  # English
```

Replays a built-in job and prints the announcements it would speak.

## Use it with a U1

```bash
python3 u1_voice.py --host 192.168.1.50:7125 --tts-cmd "your-local-tts"
# or: python3 u1_voice.py --config config.example.json
```

`--tts-cmd` is optional; without it announcements print to the terminal.
Any local TTS that takes the text as one argument works (e.g. a
CosyVoice / Piper wrapper), so the voice can be your own. TTS failures
are retried once on the next poll instead of silently dropping events.
Options: `--lang zh|en`, `--temp-limit C` (per-toolhead warning,
default 300), `--interval S` (>= 1), `--log FILE`, `--config FILE`
(JSON, see config.example.json; CLI flags override it).

## Status / honesty box

- Working prototype, verified in mock mode + unit tests (12/12).
- Not yet validated on real U1 hardware — the author does not own a U1 yet,
  which is why this entry asks for the U1 Hardware Sponsorship track:
  with a machine, the next step is on-printer validation of the
  Moonraker object names, runout message source, and warning thresholds.
- Filament runout is announced from the printer's own status message;
  this tool does not read a runout sensor directly.
- Original work, MIT license (see LICENSE).
