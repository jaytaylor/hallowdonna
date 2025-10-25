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

last_start_ts = 0
# Timestamp when the button press started (GPIO level LOW with PUD_UP)
press_start_ts = None

def my_callback(channel):
    global last_start_ts, press_start_ts

    now = time.time()

    # Lockout window: ignore any activity while active or within cooldown
    if now - last_start_ts < POWER_ON_DURATION + MIN_INTERVAL_SECS:
        logger.info("Ignoring activity; in lockout window")
        return

    # Read current level to determine edge meaning with PUD_UP
    # With internal pull-up: LOW=pressed (closed), HIGH=released (open)
    level = GPIO.input(DOORBELL_PIN)

    if level == GPIO.LOW:
        # Press started
        press_start_ts = now
        logger.debug('Press started (GPIO LOW)')
        return

    # level == GPIO.HIGH: release edge
    if press_start_ts is None:
        # No recorded press start; ignore spurious release
        return

    held = now - press_start_ts
    press_start_ts = None
    logger.info('Press held for %.2fs', held)

    if held < MIN_PRESS_DURATION_SECS:
        logger.info('Ignoring short press (< %.2fs)', MIN_PRESS_DURATION_SECS)
        return

    # Passed duration check; trigger in background to avoid blocking callback
    last_start_ts = now

    def activate():
        logger.info("Activating light-o-rama for %ss", POWER_ON_DURATION)
        GPIO.output(LIGHTORAMA_PIN, GPIO.LOW)
        time.sleep(POWER_ON_DURATION)
        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
        logger.info("Deactivated light-o-rama")

    threading.Thread(target=activate, daemon=True).start()

def main(args):
    flags = parse_flags(args)

    logger.info('%s starting up', __name__)

    try:
        GPIO.setmode(GPIO.BCM)
        #GPIO.setwarnings(False)

        GPIO.setup(LIGHTORAMA_PIN, GPIO.OUT)

        GPIO.setup(DOORBELL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)

        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
        # Use BOTH edges to measure press duration; stronger debounce for mechanical switch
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
