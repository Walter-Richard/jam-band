"""jam: CLI entry point. `jam --web` serves the browser UI; plain `jam` runs in the terminal."""

from __future__ import annotations

import argparse
import sys
import time

from jam.chart import available_forms
from jam.config import BASS_PATCHES, INSTRUMENTS, KEYS_PATCHES
from jam.engine import CALIB_PHASES, Engine, Settings  # noqa: F401  (CALIB_PHASES re-exported)


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="jam", description="A backing band that follows your dynamics.")
    p.add_argument("--web", action="store_true", help="Run the browser UI on localhost")
    p.add_argument("--port", type=int, default=8765, help="Port for --web (default 8765)")
    p.add_argument("--no-browser", action="store_true", help="With --web, don't open a browser tab")
    p.add_argument("--key", default="A", help="Key, e.g. A, Bb, F#, Em, C minor (default A)")
    p.add_argument("--tempo", type=float, default=100, help="BPM (default 100)")
    p.add_argument("--form", default="blues12", help=f"Song form: {', '.join(available_forms())}")
    p.add_argument("--feel", choices=["shuffle", "straight"], help="Override the form's feel")
    p.add_argument("--instrument", default="guitar", choices=sorted(INSTRUMENTS),
                   help="What you play (only guitar ships in the MVP)")
    p.add_argument("--keys-sound", default="rhodes", choices=sorted(KEYS_PATCHES))
    p.add_argument("--bass-sound", default="fingered", choices=sorted(BASS_PATCHES))
    p.add_argument("--listen", action="store_true", help="Listener only: meters, no band")
    p.add_argument("--calibrate", action="store_true", help="Recalibrate before starting")
    p.add_argument("--sim", action="store_true", help="Use a simulated player instead of the mic")
    p.add_argument("--play-file", help="Use a recorded WAV (e.g. recordings/clip-*.wav) instead of the mic")
    p.add_argument("--device", help="Input device index or name (see --list-devices)")
    p.add_argument("--list-devices", action="store_true")
    p.add_argument("--soundfont", help="Path to a GM .sf2 soundfont")
    p.add_argument("--gain", type=float, default=0.55, help="Synth output gain (default 0.55)")
    p.add_argument("--seed", type=int, help="Random seed for repeatable takes")
    p.add_argument("--autostart", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--seconds", type=float, help=argparse.SUPPRESS)  # press 'e' after N seconds
    p.add_argument("--no-audio", action="store_true", help=argparse.SUPPRESS)  # synth without a driver
    return p.parse_args(argv)


def make_engine(args: argparse.Namespace) -> Engine:
    settings = Settings(key=args.key, tempo=args.tempo, form=args.form, feel=args.feel,
                        instrument=args.instrument, keys_sound=args.keys_sound,
                        bass_sound=args.bass_sound, gain=args.gain)
    device = int(args.device) if args.device and args.device.isdigit() else args.device
    return Engine(settings, sim=args.sim, device=device, soundfont=args.soundfont,
                  no_audio=args.no_audio, listen_only=args.listen, seed=args.seed,
                  play_file=args.play_file)


class TerminalApp:
    """The original terminal UI, now a thin layer over Engine."""

    def __init__(self, args: argparse.Namespace):
        from rich.console import Console

        self.args = args
        self.console = Console()
        self.engine = make_engine(args)

    def _title(self) -> str:
        e, a = self.engine, self.args
        return (f"[bold]JAM[/]  {e.chart.name} in {e.key.name} · {e.settings.tempo:g} BPM "
                f"{e.chart.feel} · you: {a.instrument} · band: {', '.join(e.profile.band_roles)}"
                + ("  [yellow](simulated player)[/]" if a.sim else ""))

    def handle_key(self, k: str) -> bool:
        e = self.engine
        if k in ("q", "Q", "\x03"):
            return False
        try:
            if k == " " and e.mode == "ready":
                e.start()
            elif k == "c" and e.mode in ("ready", "listen"):
                e.calibrate()
            elif k == "l":
                e.layout()
            elif k == "p":
                e.push()
            elif k == "e":
                e.ending()
        except ValueError as exc:
            e.message = str(exc)
        return True

    def view(self):
        from jam.ui import View

        e = self.engine
        v = View(title=self._title(), mode=e.mode, message=e.message, warning=e.warning,
                 snapshot=e.listener.snapshot, chart_labels=[b.label for b in e.chart.bars],
                 beats_per_bar=e.chart.beats_per_bar, show_band=not self.args.listen)
        if e.mode == "ready" and not e.message:
            v.message = "Headphones on? Press space to start (the drummer counts you in)."
        if e.calib:
            name, dur, label = CALIB_PHASES[e.calib["phase"]]
            v.calib_phase = label
            v.calib_left = max(0.0, dur - (time.perf_counter() - e.calib["t"]))
        if e.band and e.playing:
            pos = e.sounding_position()
            if pos is not None and not e.band.counting_in:
                v.bar_in_form, v.chorus, v.beat = pos.bar_in_form, pos.chorus, pos.beat
            v.state = e.band.state
            v.push_pending = e.conductor.push_pending
            v.ending_requested = e.conductor.ending_requested
        return v

    def run(self) -> int:
        from rich.live import Live

        from jam.ui import KeyReader, render

        e = self.engine
        e.open()
        if not self.args.sim and (self.args.calibrate or not e.cal.loaded):
            e.calibrate()
        elif self.args.autostart and not self.args.listen:
            e.start()
        started = time.perf_counter()
        took_off = False
        try:
            with KeyReader() as keys, Live(render(self.view()), console=self.console,
                                           refresh_per_second=20) as live:
                while True:
                    for k in keys.read():
                        if not self.handle_key(k):
                            return 0
                    if (self.args.seconds and e.playing
                            and time.perf_counter() - started > self.args.seconds):
                        e.ending()
                    took_off = took_off or e.playing
                    live.update(render(self.view()))
                    if self.args.autostart and took_off and e.mode == "ready":
                        return 0
                    time.sleep(1 / 30)
        except KeyboardInterrupt:
            return 0
        finally:
            sched = e.scheduler
            late = sched.late_ms_max if sched else None
            e.close()
            if late is not None:
                print(f"Scheduler: worst event lateness {late:.1f} ms; "
                      f"mic blocks dropped: {e.input.dropped}")


def main(argv=None) -> None:
    args = parse_args(argv)
    # Hand the GIL between threads every 1 ms (default 5 ms) so UI work can't
    # delay the note sender.
    sys.setswitchinterval(0.001)
    if args.list_devices:
        import sounddevice as sd

        print(sd.query_devices())
        return
    try:
        if args.web:
            from jam.web.server import serve

            sys.exit(serve(make_engine(args), port=args.port, open_browser=not args.no_browser))
        sys.exit(TerminalApp(args).run())
    except (ValueError, FileNotFoundError) as exc:
        print(f"jam: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
