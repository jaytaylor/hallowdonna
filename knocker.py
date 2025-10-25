#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Hallowdonna doorbell trigger.

Activate the Light-o-rama relay only when the doorbell circuit
is held closed for a minimum duration.
"""

import argparse
import logging
import threading
import sys
import time

import RPi.GPIO as GPIO

# Module-level logger.
logging.basicConfig(format='%(asctime)s %(levelname)-8s %(message)s [%(filename)s:%(lineno)d]', datefmt='%Y-%m-%dT%H:%M:%S%z')
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# <Config>
MIN_INTERVAL_SECS = 10

POWER_ON_DURATION = 50

DOUBLE_TAP_RANGE_MIN_DURATION = 0.5
DOUBLE_TAP_RANGE_MAX_DURATION = 10.0

# Minimum time the doorbell circuit must be closed (pressed)
# before activating the relay.
MIN_PRESS_DURATION_SECS = 1.0

# Ignore any presses for the first N seconds after startup
STARTUP_LOCKOUT_SECS = 7
# </Config>

# n.b. GPIO pinout diagram for RPi4 boards:
#      https://www.tomshardware.com/reviews/raspberry-pi-gpio-pinout,6122.html

LIGHTORAMA_PIN = 17

DOORBELL_PIN = 26

# Derived at runtime after GPIO setup
IDLE_LEVEL = None  # type: ignore
PRESSED_LEVEL = GPIO.LOW  # default assumption; updated in main()
last_level = None  # last observed level
program_start_ts = None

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
    parser.add_argument('--pull', choices=['up', 'down'], default='up', help='Internal pull resistor for input (default: up).')
    parser.add_argument('--pressed-level', choices=['auto', 'low', 'high'], default='auto', help='Logical level when pressed (default: auto).')
    parser.add_argument('--startup-lockout', type=float, default=STARTUP_LOCKOUT_SECS, help='Ignore presses for the first N seconds (default: 7).')
    parser.add_argument('--hold', type=float, default=MIN_PRESS_DURATION_SECS, help='Minimum press duration in seconds to trigger (default: 1.0).')
    flags = parser.parse_args(args)

    if flags.quiet and flags.verbose:
        raise Exception('Invalid flag combination, select one of -q/--quiet, -v/--verbose')
    elif flags.quiet:
        logger.setLevel(logging.ERROR)
    elif flags.verbose:
        logger.setLevel(logging.DEBUG)

    return flags

last_start_ts = 0
# Timestamp when the button press started (GPIO level LOW with PUD_UP)
press_start_ts = None
# Whether current press already triggered (prevents double-trigger)
press_triggered = False
# Timer to confirm long hold even if release edge isn't delivered
confirm_timer = None

def my_callback(channel):
    global last_start_ts, press_start_ts, press_triggered, confirm_timer, last_level, program_start_ts

    now = time.time()

    # Startup lockout: ignore any events for the first N seconds
    if program_start_ts is not None and (now - program_start_ts) < STARTUP_LOCKOUT_SECS:
        remaining = STARTUP_LOCKOUT_SECS - (now - program_start_ts)
        logger.debug('Startup lockout active (%.2fs remaining); ignoring event', max(0.0, remaining))
        try:
            if confirm_timer is not None:
                confirm_timer.cancel()
        except Exception:
            pass
        press_start_ts = None
        return

    # Read current level and compare against derived pressed/idle levels
    level = GPIO.input(DOORBELL_PIN)
    level_str = 'LOW' if level == GPIO.LOW else 'HIGH'
    if last_level is None:
        last_lvl_str = 'None'
    else:
        last_lvl_str = 'LOW' if last_level == GPIO.LOW else 'HIGH'
    logger.debug('Edge detected: level=%s (last=%s)', level_str, last_lvl_str)

    if level == PRESSED_LEVEL:
        # Press started
        press_start_ts = now
        # reset trigger flag and arm confirmation timer (no blocking)
        press_triggered = False
        # Cancel any previous timer
        try:
            if confirm_timer is not None:
                confirm_timer.cancel()
        except Exception:
            pass

        def _confirm_and_maybe_trigger(start_ts):
            try:
                # If press changed or released, skip
                if press_start_ts is None or abs(press_start_ts - start_ts) > 0.5:
                    return
                # Still pressed?
                if GPIO.input(DOORBELL_PIN) != PRESSED_LEVEL:
                    return
                # Respect lockout here; do not block release handling
                now2 = time.time()
                if now2 - last_start_ts < POWER_ON_DURATION + MIN_INTERVAL_SECS:
                    logger.info("Ignoring confirmed hold; in lockout window")
                    return
                if not press_triggered:
                    _trigger_activation(held_duration=now2 - start_ts, min_only=True)
            except Exception:
                logger.exception('Error in confirmation timer')

        confirm_timer = threading.Timer(MIN_PRESS_DURATION_SECS, _confirm_and_maybe_trigger, args=(now,))
        confirm_timer.daemon = True
        confirm_timer.start()
        last_level = level
        logger.info('Press started')
        return

    # Release edge
    if press_start_ts is None:
        # No recorded press start; ignore spurious release
        return

    held = now - press_start_ts
    press_start_ts = None
    logger.info('Press held for %.2fs', held)
    # Cancel confirm timer if still pending
    try:
        if confirm_timer is not None:
            confirm_timer.cancel()
    except Exception:
        pass
    confirm_timer = None
    last_level = level

    if held < MIN_PRESS_DURATION_SECS:
        logger.info('Ignoring short press (< %.2fs)', MIN_PRESS_DURATION_SECS)
        return

    # If confirmation path already triggered, don't double-trigger here
    if press_triggered:
        return

    _trigger_activation(held_duration=held, min_only=False)

def _trigger_activation(held_duration, min_only):
    """Trigger activation in background and set lockout/flags.

    held_duration: exact or lower-bound duration in seconds
    min_only: if True, log as a lower-bound (>= MIN_PRESS_DURATION_SECS)
    """
    global last_start_ts, press_triggered

    now = time.time()
    if now - last_start_ts < POWER_ON_DURATION + MIN_INTERVAL_SECS:
        logger.info("Ignoring trigger; in lockout window")
        return

    press_triggered = True
    last_start_ts = now

    def activate():
        if min_only:
            logger.info(
                "Activating light-o-rama for %ss (press held >= %.2fs)",
                POWER_ON_DURATION,
                MIN_PRESS_DURATION_SECS,
            )
        else:
            logger.info(
                "Activating light-o-rama for %ss (press held %.2fs)",
                POWER_ON_DURATION,
                held_duration,
            )
        GPIO.output(LIGHTORAMA_PIN, GPIO.LOW)
        time.sleep(POWER_ON_DURATION)
        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
        logger.info("Deactivated light-o-rama after %ss", POWER_ON_DURATION)

    threading.Thread(target=activate, daemon=True).start()

def main(args):
    flags = parse_flags(args)

    logger.info('%s starting up', __name__)

    try:
        GPIO.setmode(GPIO.BCM)
        #GPIO.setwarnings(False)

        GPIO.setup(LIGHTORAMA_PIN, GPIO.OUT)

        pull_mode = GPIO.PUD_UP if flags.pull == 'up' else GPIO.PUD_DOWN
        # Apply runtime-configurable thresholds
        global STARTUP_LOCKOUT_SECS, MIN_PRESS_DURATION_SECS
        STARTUP_LOCKOUT_SECS = float(flags.startup_lockout)
        MIN_PRESS_DURATION_SECS = float(flags.hold)

        GPIO.setup(DOORBELL_PIN, GPIO.IN, pull_up_down=pull_mode)

        # Derive which level means "pressed" based on current idle reading
        global IDLE_LEVEL, PRESSED_LEVEL, last_level
        IDLE_LEVEL = GPIO.input(DOORBELL_PIN)
        if flags.pressed_level == 'auto':
            PRESSED_LEVEL = GPIO.LOW if IDLE_LEVEL == GPIO.HIGH else GPIO.HIGH
        elif flags.pressed_level == 'low':
            PRESSED_LEVEL = GPIO.LOW
        else:
            PRESSED_LEVEL = GPIO.HIGH
        last_level = IDLE_LEVEL
        logger.info(
            'Configured pressed-level as %s (idle=%s)',
            'LOW' if PRESSED_LEVEL == GPIO.LOW else 'HIGH',
            'LOW' if IDLE_LEVEL == GPIO.LOW else 'HIGH',
        )

        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
        # Use BOTH edges to measure press duration; stronger debounce for mechanical switch
        # Record program start time just before enabling events (for startup lockout)
        global program_start_ts
        program_start_ts = time.time()
        logger.info('Startup lockout engaged for %ss', STARTUP_LOCKOUT_SECS)
        GPIO.add_event_detect(DOORBELL_PIN, GPIO.BOTH, callback=my_callback, bouncetime=200)

        while True:
            time.sleep(60)
    except BaseException:
        logging.exception('Caught exception in main')
        return 1
    finally:
        GPIO.cleanup()
    return 0

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
