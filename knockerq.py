#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""knockerq.py - Doorbell trigger with qualify window to filter noise."""

import argparse
import logging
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

# Qualify window settings: sample the input for a short window and
# require that the signal remains in the "active" state most of the time.
# This helps reject short glitches and EMI.
QUALIFY_WINDOW_SECS = 0.2            # 200 ms window
QUALIFY_SAMPLE_PERIOD_SECS = 0.002   # sample every 2 ms
QUALIFY_REQUIRED_RATIO = 0.80        # require >=80% samples active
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


def _qualified_active(pin, window_secs=QUALIFY_WINDOW_SECS, sample_period=QUALIFY_SAMPLE_PERIOD_SECS, required_ratio=QUALIFY_REQUIRED_RATIO):
    """Return True if the GPIO input on `pin` stays in its current active level
    for a sustained portion of the qualify window.

    We infer the active level from the state observed immediately after the
    triggering edge and then sample for `window_secs`, requiring that the
    proportion of samples matching the active level is at least `required_ratio`.
    """
    # Infer active level from current state right after the event (for RISING, this is typically HIGH)
    active_level = GPIO.input(pin)
    end = time.monotonic() + window_secs

    total = 0
    active = 0

    # Ensure at least one sample even if window is very small
    while True:
        if GPIO.input(pin) == active_level:
            active += 1
        total += 1

        now = time.monotonic()
        if now >= end:
            break

        # Sleep in small increments; this is cooperative and not real-time
        time.sleep(sample_period)

    ratio = float(active) / float(total if total else 1)
    logger.debug('Qualify window: active=%s total=%s ratio=%.2f (need >= %.2f)', active, total, ratio, required_ratio)
    return ratio >= required_ratio


last_start_ts = 0
#last_end_ts = 0
last_press_ts = 0
press_count = 0


def my_callback(channel):
    global last_start_ts, last_press_ts, press_count  # , last_end_ts

    # Enforce lockout window to prevent rapid retriggers
    if time.time() - last_start_ts < POWER_ON_DURATION + MIN_INTERVAL_SECS:
        logger.info("It's too soon to run again, ignoring event")
        last_press_ts = time.time()
        return

    # Qualify the event: ensure sustained activity for the configured window
    if not _qualified_active(DOORBELL_PIN):
        logger.info('Ignoring transient event: did not meet qualify window (%.0f ms)', QUALIFY_WINDOW_SECS * 1000)
        return

    # If we wanted double-tap, we'd maintain press_count here; keep single trigger logic
    logger.info('Qualified event detected; triggering because press_count=%s', press_count)

    last_start_ts = time.time()

    logger.info("Doorbell press detected, activating light-o-rama for the next %ss", POWER_ON_DURATION)
    GPIO.output(LIGHTORAMA_PIN, GPIO.LOW)
    time.sleep(POWER_ON_DURATION)
    logger.info("Deactivating light-o-rama")
    GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)

    #last_end_ts = time.time()


def main(args):
    flags = parse_flags(args)

    logger.info('%s starting up', __name__)

    try:
        GPIO.setmode(GPIO.BCM)
        #GPIO.setwarnings(False)

        GPIO.setup(LIGHTORAMA_PIN, GPIO.OUT)

        GPIO.setup(DOORBELL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)

        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
        GPIO.add_event_detect(DOORBELL_PIN, GPIO.RISING, callback=my_callback, bouncetime=20)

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

