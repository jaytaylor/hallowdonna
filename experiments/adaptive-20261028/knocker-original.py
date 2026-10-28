#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""bare_bones_fancy_debounced.py - Reliable debounce and trigger filtering."""

import argparse
import logging
import sys
import time
import RPi.GPIO as GPIO

# --- Config ---
MIN_INTERVAL_SECS = 10
POWER_ON_DURATION = 50
DEBOUNCE_MIN_HOLD_SECS = 1.0  # Require button held for this long

LIGHTORAMA_PIN = 17
DOORBELL_PIN = 26

# --- Logging ---
logging.basicConfig(format='%(asctime)s %(levelname)-8s %(message)s [%(filename)s:%(lineno)d]',
                    datefmt='%Y-%m-%dT%H:%M:%S%z')
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

def parse_flags(args):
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


def main(args):
    parse_flags(args)
    logger.info('%s starting up', __name__)

    try:
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(LIGHTORAMA_PIN, GPIO.OUT)
        GPIO.setup(DOORBELL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)

        last_trigger_time = 0

        while True:
            # Wait for a press
            if GPIO.input(DOORBELL_PIN) == GPIO.LOW:
                press_start = time.time()
                logger.debug("Press detected, verifying hold duration...")

                # Wait up to debounce threshold
                while GPIO.input(DOORBELL_PIN) == GPIO.LOW:
                    if time.time() - press_start >= DEBOUNCE_MIN_HOLD_SECS:
                        break
                    time.sleep(0.05)

                hold_time = time.time() - press_start

                # Check if it was a long-enough press
                if hold_time >= DEBOUNCE_MIN_HOLD_SECS:
                    now = time.time()
                    if now - last_trigger_time < POWER_ON_DURATION + MIN_INTERVAL_SECS:
                        logger.info("Ignored: cooldown active.")
                    else:
                        last_trigger_time = now
                        logger.info(f"Valid press held {hold_time:.2f}s — triggering.")
                        GPIO.output(LIGHTORAMA_PIN, GPIO.LOW)
                        time.sleep(POWER_ON_DURATION)
                        GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
                        logger.info("Cycle complete, system ready soon.")
                else:
                    logger.debug(f"Ignored short blip ({hold_time:.2f}s)")

                # Ensure release before next check
                while GPIO.input(DOORBELL_PIN) == GPIO.LOW:
                    time.sleep(0.05)

            # Sleep briefly before polling again
            time.sleep(0.05)

    except KeyboardInterrupt:
        logger.info("Exiting gracefully on Ctrl+C")
    except Exception as e:
        logger.exception(f"Caught exception: {e}")
    finally:
        GPIO.cleanup()
        logger.info("GPIO cleanup complete")


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
