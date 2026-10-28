#!/usr/bin/env python3
"""Adaptive doorbell trigger: learn rest, then accept bounded press/release cycles."""
import argparse
import logging
import signal
import time

MIN_INTERVAL_SECS = 10
POWER_ON_DURATION = 50
LIGHTORAMA_PIN = 17
DOORBELL_PIN = 26
DEBOUNCE_SECS = 0.05
LEARN_SECS = 10
MIN_PRESS_SECS = 0.10
MAX_PRESS_SECS = 5
ADAPT_SECS = 30

logging.basicConfig(format='%(asctime)s %(levelname)-8s %(message)s',
                    datefmt='%Y-%m-%dT%H:%M:%S%z')
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

class AdaptiveButton:
    """Clock and input supplied by caller so filtering can be tested without GPIO."""
    def __init__(self):
        self.raw = None
        self.raw_since = 0
        self.stable = None
        self.baseline = None
        self.learning_since = None
        self.excursion_since = None

    def update(self, level, now):
        if level != self.raw:
            self.raw = level
            self.raw_since = now
            logger.debug('Raw input -> %s', 'HIGH' if level else 'LOW')
        if now - self.raw_since < DEBOUNCE_SECS:
            return False
        if level != self.stable:
            self.stable = level
            logger.info('Debounced input -> %s', 'HIGH' if level else 'LOW')
            if self.baseline is None:
                self.learning_since = now
            elif level != self.baseline:
                self.excursion_since = now
                logger.debug('Departure from rest; waiting for return')
            elif self.excursion_since is not None:
                duration = now - self.excursion_since
                self.excursion_since = None
                if MIN_PRESS_SECS <= duration <= MAX_PRESS_SECS:
                    logger.info('Accepted press/release: %.2fs', duration)
                    return True
                logger.info('Ignored excursion: %.2fs (allowed %.2f–%.2fs)',
                            duration, MIN_PRESS_SECS, MAX_PRESS_SECS)
        if self.baseline is None:
            if self.learning_since is not None and now - self.learning_since >= LEARN_SECS:
                self.baseline = self.stable
                logger.info('Learned resting state: %s', 'HIGH' if self.baseline else 'LOW')
        elif self.excursion_since is not None and now - self.excursion_since >= ADAPT_SECS:
            self.baseline = self.stable
            self.excursion_since = None
            logger.warning('Input held for %.0fs; adapted resting state to %s without triggering',
                           ADAPT_SECS, 'HIGH' if self.baseline else 'LOW')
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument('-v', '--verbose', action='store_true')
    flags.add_argument('-q', '--quiet', action='store_true')
    args = parser.parse_args()
    logger.setLevel(logging.DEBUG if args.verbose else logging.ERROR if args.quiet else logging.INFO)
    import RPi.GPIO as GPIO
    stopped = False
    def stop(signum, frame):
        nonlocal stopped
        stopped = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    output_ready = False
    try:
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(LIGHTORAMA_PIN, GPIO.OUT, initial=GPIO.HIGH)
        output_ready = True
        GPIO.setup(DOORBELL_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        button = AdaptiveButton()
        active_until = None
        ready_at = 0
        logger.info('Adaptive trigger starting; learning rest for %ss; press window %.2f–%ss',
                    LEARN_SECS, MIN_PRESS_SECS, MAX_PRESS_SECS)
        while not stopped:
            now = time.monotonic()
            if active_until is not None and now >= active_until:
                GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
                active_until = None
                ready_at = now + MIN_INTERVAL_SECS
                logger.info('Cycle complete; cooldown %ss', MIN_INTERVAL_SECS)
            pressed = button.update(GPIO.input(DOORBELL_PIN), now)
            if pressed:
                if active_until is not None or now < ready_at:
                    logger.info('Ignored completed press: cycle/cooldown active')
                else:
                    GPIO.output(LIGHTORAMA_PIN, GPIO.LOW)
                    active_until = now + POWER_ON_DURATION
                    logger.info('Triggering output for %ss', POWER_ON_DURATION)
            time.sleep(0.01)
    finally:
        if output_ready:
            GPIO.output(LIGHTORAMA_PIN, GPIO.HIGH)
        GPIO.cleanup()
        logger.info('Stopped; output returned to idle')

if __name__ == '__main__':
    main()
