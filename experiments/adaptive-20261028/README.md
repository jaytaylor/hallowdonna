# Adaptive button experiment — 2026-10-28

This branch preserves the adaptive implementation deployed during diagnosis. The Pi was subsequently restored to its exact pre-session script and service configuration at the owner's request. The service unit itself was unchanged; the temporary verbose drop-in was removed on restoration.

## Behavior

- Learn a stable resting level for 10 seconds after startup, without firing.
- Debounce input transitions for 50 ms; accept an excursion lasting 0.1–5 seconds that returns to rest. Trigger on return, not on initial departure.
- After 30 seconds at the opposite level, adopt it as rest without firing.
- Keep monitoring while output is active for 50 seconds, followed by a 10-second cooldown. Completed presses during either period are ignored.
- Use a monotonic clock; log raw/debounced transitions, learning, accepted/rejected cycles, and output cycles. SIGTERM/SIGINT return output to idle HIGH.

The temporary debug override is saved under experiments/adaptive-20261028/debug.conf. It overrides ExecStart to /usr/bin/knocker.py --verbose. The original deployed script and unit are retained alongside it; the original deployed script differed from the repository's main version, so rollback used the device backup, not main.

## Verification and limits

Run `python3 tests/test_adaptive.py` from the repository root. Simulated checks cover both polarities, startup, brief contact noise, rejected long holds, baseline adaptation, and presses after adaptation. They do not validate physical wiring or output timing on hardware.

The adaptive deployment learned LOW as rest and logged no output triggers during the reported continuous cycling. Cycling continued with the service stopped and GPIO17 fixed HIGH. The owner subsequently identified upstream miswiring. The software cannot distinguish a real press from an electrically identical noise waveform; automatic baseline learning can also adopt a held button as rest.

## Restoration

The Pi's original /usr/bin/knocker.py was restored from knocker.py.pre-adaptive-20261028, SHA-256 2653fd830a05c95b4c911955e1e839f97cbeae7108d034988d549e8ef2a12f27. The debug drop-in was removed, systemd reloaded, and the original service started. A second copy of the adaptive script, unit, and drop-in was retained on the Pi in /var/backups/hallowdonna/adaptive-20261028/.
