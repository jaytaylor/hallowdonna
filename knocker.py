#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""bare_bones_fancy.py - Solves the problem nicely!"""

import argparse
import logging
import sys
import time
import threading
from typing import Optional

import RPi.GPIO as GPIO

# Module-level logger.
logging.basicConfig(format='%(asctime)s %(levelname)-8s %(message)s [%(filename)s:%(lineno)d]', datefmt='%Y-%m-%dT%H:%M:%S%z')
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# <Config>
MIN_INTERVAL_SECS = 10

POWER_ON_DURATION = 50

# Burst/envelope detection thresholds (seconds / edges)
# Using measured chime activity (~10s), trigger early once we have enough evidence.
QUIET_GAP_SECS = 0.40          # No edges for this long ends a burst
MIN_BURST_DURATION_SECS = 1.0  # Sustain at least this long before triggering
MIN_BURST_EDGES = 150          # And accumulate at least this many edges
# </Config>

# n.b. GPIO pinout diagram for RPi4 boards:
#      https://www.tomshardware.com/reviews/raspberry-pi-gpio-pinout,6122.html

LIGHTORAMA_PIN = 17

DOORBELL_PIN = 26

def parse_flags(args):
    """
    Parse command-line arguments.

    :param args: List of command-line arguments to parse.

    :return: object containing argparse result.
    """
    # n.b. Description is automatically pulled from module top docstring comment.
    parser = argparse.ArgumentParser(description=__doc__, argument_default=False)
    parser.add_argument('-q', '--quiet', help='Reduce log output to only display errors.', action='store_true')
    parser.add_argument('-v', '--verbose', help='Activate verbose logging output for debugging.', action='store_true')
    flags = parser.parse_args(args)

    if flags.quiet and flags.verbose:
        raise Exception('Invalid flag combination, select one of -q/--quiet, -v/--verbose')
    elif flags.quiet:
        logger.setLevel(logging.ERROR)
    elif flags.verbose:
        logger.setLevel(logging.DEBUG)

    return flags

last_start_ts = 0.0
last_end_ts = 0.0
trigger_active = False

# Burst state
burst_active = False
burst_start_ts = 0.0
last_edge_ts = 0.0
edge_count = 0
activity_timer: Optional[threading.Timer] = None

state_lock = threading.Lock()
last_refractory_log_ts = 0.0
REFRACTORY_LOG_EVERY_SECS = 5.0


def _now() -> float:
    return time.time()


def _active_remaining(now_ts: float) -> float:
    return max(0.0, (last_start_ts + POWER_ON_DURATION) - now_ts)


def _is_active(now_ts: float) -> bool:
    return _active_remaining(now_ts) > 0.0


def _cooldown_remaining(now_ts: float) -> float:
    return max(0.0, MIN_INTERVAL_SECS - (now_ts - last_end_ts))


def _in_cooldown(now_ts: float) -> bool:
    return _cooldown_remaining(now_ts) > 0.0


def _cancel_activity_timer_locked() -> None:
    global activity_timer
    if activity_timer is not None:
        try:
            activity_timer.cancel()
        except BaseException:
            pass
        activity_timer = None


def _start_activity_timer_locked() -> None:
    global activity_timer

    def _on_burst_end_timer():
        on_burst_end()

    _cancel_activity_timer_locked()
    activity_timer = threading.Timer(QUIET_GAP_SECS, _on_burst_end_timer)
    activity_timer.daemon = True
    activity_timer.start()


def start_trigger_thread():
    global trigger_active, last_start_ts, last_end_ts
    def _worker():
        try:
            logger.info("Doorbell confirmed; activating light-o-rama for %ss", POWER_ON_DURATION)
            GPIO.output(LIGHTORAMA_PIN, GPIO.LOW)
            time.sleep(POWER_ON_DURATION)
        finally:
            try:
                logger.info("Deactivating light-o-rama")
                GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
            except BaseException:
                logger.exception("Error deactivating relay; forcing state cleanup")
            finally:
                with state_lock:
                    trigger_active = False
                    # Mark end of active period for cooldown tracking
                    last_end_ts = time.time()

    with state_lock:
        now = _now()
        # Guard with time-based checks to avoid relying solely on the flag
        if _is_active(now) or _in_cooldown(now):
            return
        # Mark active window start
        trigger_active = True
        last_start_ts = now

    t = threading.Thread(target=_worker, name="hallowdonna-trigger", daemon=True)
    t.start()


def on_burst_end():
    global burst_active, burst_start_ts, last_edge_ts, edge_count
    with state_lock:
        _cancel_activity_timer_locked()
        if not burst_active:
            return

        duration = max(0.0, last_edge_ts - burst_start_ts)
        count = edge_count

        # Reset burst state
        burst_active = False
        burst_start_ts = 0.0
        last_edge_ts = 0.0
        edge_count = 0

        now = _now()
        in_cooldown = _in_cooldown(now)
        if in_cooldown or _is_active(now):
            logger.info(
                "Burst ended (duration=%.2fs, edges=%d) but within cooldown/active; ignoring",
                duration,
                count,
            )
            return

    # Decide outside lock to avoid holding during logs and thread start
    should_trigger = (duration >= MIN_BURST_DURATION_SECS) and (count >= MIN_BURST_EDGES)

    if should_trigger:
        logger.info(
            "Burst ended: duration=%.2fs, edges=%d -> TRIGGER",
            duration,
            count,
        )
        start_trigger_thread()
    else:
        logger.info(
            "Burst ended: duration=%.2fs, edges=%d -> ignore (need >= %.2fs and >= %d edges)",
            duration,
            count,
            MIN_BURST_DURATION_SECS,
            MIN_BURST_EDGES,
        )


def on_edge(channel):
    global burst_active, burst_start_ts, last_edge_ts, edge_count, last_refractory_log_ts

    now = _now()
    with state_lock:
        # Force-clear active flag if time has elapsed (deadman cleanup)
        if trigger_active and not _is_active(now):
            trigger_active = False
            if last_end_ts == 0.0:
                # Best-effort end timestamp if worker didn't stamp it
                # (e.g., heavy edge activity starving the worker thread)
                pass

        # Enforce refractory period and ignore while active
        if _is_active(now):
            if (now - last_refractory_log_ts) >= REFRACTORY_LOG_EVERY_SECS:
                remaining = _active_remaining(now)
                logger.info("Ignoring edges during active; %.1fs remaining", remaining)
                last_refractory_log_ts = now
            return

        if _in_cooldown(now):
            # Throttled info so you know why nothing else logs
            if (now - last_refractory_log_ts) >= REFRACTORY_LOG_EVERY_SECS:
                remaining = _cooldown_remaining(now)
                logger.info("Ignoring edges during cooldown; %.1fs remaining", remaining)
                last_refractory_log_ts = now
            return

        if not burst_active:
            burst_active = True
            burst_start_ts = now
            last_edge_ts = now
            edge_count = 1
            _start_activity_timer_locked()
            logger.info(
                "Burst started (edge on channel %s); thresholds: quiet_gap=%.2fs min_duration=%.2fs min_edges=%d",
                channel,
                QUIET_GAP_SECS,
                MIN_BURST_DURATION_SECS,
                MIN_BURST_EDGES,
            )
        else:
            last_edge_ts = now
            edge_count += 1
            _start_activity_timer_locked()

            # If evidence threshold reached, trigger immediately (don't wait for burst end)
            duration = max(0.0, last_edge_ts - burst_start_ts)
            reached = (duration >= MIN_BURST_DURATION_SECS) and (edge_count >= MIN_BURST_EDGES)
            if reached:
                # Snapshot for decision and log
                count = edge_count
                _cancel_activity_timer_locked()
                # Reset burst state before releasing lock
                burst_active = False
                burst_start_ts = 0.0
                last_edge_ts = 0.0
                edge_count = 0

                should_trigger_now = (not _is_active(now)) and (not _in_cooldown(now))
            else:
                should_trigger_now = False

    # Start trigger outside the lock to avoid re-entrancy
    if 'should_trigger_now' in locals() and should_trigger_now:
        logger.info(
            "Burst threshold reached early: duration=%.2fs, edges=%d -> TRIGGER",
            duration,
            count,
        )
        start_trigger_thread()

def main(args):
    flags = parse_flags(args)

    logger.info('%s starting up', __name__)

    try:
        GPIO.setmode(GPIO.BCM)
        #GPIO.setwarnings(False)

        GPIO.setup(LIGHTORAMA_PIN, GPIO.OUT)

        GPIO.setup(DOORBELL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)

        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)

        # Listen for both edges; no RPi.GPIO debounce (we implement our own burst filter)
        GPIO.add_event_detect(DOORBELL_PIN, GPIO.BOTH, callback=on_edge)

        logger.info(
            "Listening on GPIO %s (BOTH edges, no debounce), controlling GPIO %s; refractory=%ss",
            DOORBELL_PIN,
            LIGHTORAMA_PIN,
            POWER_ON_DURATION + MIN_INTERVAL_SECS,
        )

        while True:
            time.sleep(60)
    except BaseException:
        logging.exception('Caught exception in main')
        return 1
    finally:
        try:
            with state_lock:
                _cancel_activity_timer_locked()
        finally:
            GPIO.cleanup()
    return 0

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
