# Jam

A backing band (drums, bass, keys) that listens to you solo on guitar through the
laptop mic and follows your dynamics. You pick the key, tempo and form; the band
plays the chart and reacts to how hard and how busy you play.

Built from `Jam Band MVP PRD.md` (Nov 28, 2026).

## Setup (once)

```sh
brew install fluid-synth
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"
# Soundfont: GeneralUser GS (~30 MB, git-ignored)
mkdir -p soundfonts && curl -L -o soundfonts/GeneralUser.sf2 \
  https://raw.githubusercontent.com/mrbumpy409/GeneralUser-GS/main/GeneralUser-GS.sf2
```

Before you play:

- **Wear headphones.** If the band plays through the speakers, the mic hears it and the band chases itself.
- **Set the mic mode to Standard**, not Voice Isolation (Control Center › Mic Mode while the app is running).
- **Allow microphone access** for your terminal app (System Settings › Privacy & Security › Microphone).

## Play in the browser (recommended)

```sh
source .venv/bin/activate
jam --web                 # serves http://localhost:8765 and opens it
jam --web --sim           # same, with a simulated player instead of the mic
```

The page has song settings (key, major/minor, tempo with tap, form, feel), sounds
and a mixer, the chart with the current bar and beat, a fretboard with the scale
to play (follow the changes: a chord scale, pentatonic or blues for each chord; or
one scale for the whole tune), live meters, the band's level, what each part is
doing, and a 30-second history of energy, density, band level and comping.
Click a bar while stopped to see its scale. Keys: Space start, Esc stop, E, P, L, C.

The server only listens on 127.0.0.1. Ctrl+C in its terminal stops it.

Comping: each bar the keys pick **Fill** (you left space), **Support** or **Lay back**
(you're busy: one quiet pad), and the Band panel says which and why. Organ uses a
sustained style (held chords, no stabs). The note strip shows every note the listener
caught; if it ticks when you aren't playing, it's hearing the band (use headphones).

To tune the listener on real playing: **Record 30 s for tuning** saves
`recordings/clip-*.wav` (+ a .json of what was heard). Play it back in place of the
mic with `jam --web --play-file recordings/clip-....wav`.

## Play in the terminal

```sh
jam                                      # A, 100 BPM, 12 bar blues, shuffle
jam --key E --tempo 96 --form blues12
jam --key Am                             # minor key switches to the minor blues
jam --form vamp --key D --feel straight  # one chord modal vamp
jam --sim                                # no guitar: a simulated player swells and rests
jam --listen                             # milestone 1: meters only, no band
```

The first run calibrates (about 40 s): stay quiet for 3 s, play soft for 15 s, then
play hard for 15 s. Press `c` at the ready screen to redo it. It's saved per
instrument in `calibration.json`.

| Key | What it does |
| --- | --- |
| `space` | start (one bar of hi-hat count-in) |
| `l` | lay out: drums and bass only, quiet, until pressed again (next beat) |
| `p` | push: one level up for the next 4 bars (from the next bar line) |
| `e` | ending: finish this chorus, then a stock ending, then stop |
| `c` | recalibrate (at the ready screen) |
| `q` | quit immediately |

Other options: `--keys-sound rhodes|piano|organ`, `--bass-sound fingered|acoustic`,
`--gain 0.55`, `--device N` (see `--list-devices`), `--seed N`, `--soundfont PATH`.

Forms (`jam/charts/*.yaml`, Roman numerals, add your own without code changes):
`blues12`, `minorblues`, `vamp` (minor), `funkvamp` (dominant), `1625` (I vi ii V).

## How it works

```
mic ─▶ audio_in ─▶ listener ─▶ conductor ─▶ parts (drums, bass, keys) ─▶ clock ─▶ FluidSynth ─▶ headphones
        (queue)    energy,       level 0-4,     notes for the next beat     timestamped
                   density,      fills, comp    from the chart + state      events
                   resting       amount
```

- **listener.py**: RMS loudness mapped through the calibration; energy has a 100 ms attack and a 1.5 s release; spectral-flux onsets with an adaptive threshold (50 ms minimum gap); density = onsets per beat over the last 2 beats; resting = quiet for more than a beat.
- **conductor.py**: once per beat. A level goes up when energy stays above the next threshold for a full beat and down when it stays below for 2 bars; changes land on bar lines. It also flags building (energy rising over 2 bars, which triggers a drum fill at the phrase end and a crash after) and applies `l`/`p`/`e`.
- **parts/**: each part picks a pattern at the bar line and writes notes beat by beat.
  - Drums: five grooves (rim → hat → full hat → ride → ride + crashes), shuffle or straight feel.
  - Bass: two feel at levels 0–1, walking at level 2 and up, with chromatic, scale-step or fifth approaches into the next root.
  - Keys: rootless shells plus a 9th or 13th, voice-led within MIDI 52–72. Hits per bar go up with your energy and down with your density, and it fills when you rest.
- **clock.py**: a priority queue plus a sender thread. Beat times are computed from t0, so the tempo never drifts. Note-offs carry tokens so re-struck notes are never cut or left hanging.
- **config.py**: `player_instrument` is a setting. The band is the instrument profile's roles; bass, piano and guitar-comping are defined but not shipped.

## Status against the PRD milestones

Verified by `pytest` (43 tests, offline, virtual time) and real-time runs with `--sim`:

1. Listener: soft < 0.3 and hard > 0.7 after calibration, density jumps on fast runs, and calibration saves (synthetic signals plus a real calibration pass on the mic).
2. Clock and drums: no drift (beat times are absolute), levels change only on bar lines, count-in. Real-time sender: median ~0 ms late, worst cases 5–25 ms on a busy machine.
3. Chart and bass: blues in all 12 keys (A and E checked note by note), bass on the chord root on every bar line, two feel → walking as energy rises.
4. Keys: busy soloing gets under 60% of the comping hits of sparse soloing at the same loudness; resting gets more hits than playing.
5. Feel and controls: a 5-minute jam with no stuck notes, a clean ending, and working lay out / push / ending. Humanizing stays within ±8 ms / ±8 velocity.

**Not verified yet (needs you, a guitar and headphones):** how it feels, whether the
level thresholds suit your playing, and the PRD's open questions (GM sound quality,
Rhodes vs piano vs organ, tap tempo). The knobs to tune are `LEVEL_THRESHOLDS` in
`jam/config.py` and `ListenerProfile` (onset sensitivity, rest floor) in the same file.

```sh
.venv/bin/pytest -q
```
