import importlib.util
import logging
spec = importlib.util.spec_from_file_location('knocker', str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'knocker.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.logger.setLevel(logging.CRITICAL)
class Rig:
    def __init__(self):
        self.b = m.AdaptiveButton()
        self.t = 0
        self.events = []
    def hold(self, level, seconds):
        for _ in range(round(seconds / .01)):
            self.t += .01
            if self.b.update(level, self.t):
                self.events.append(self.t)
for idle in (0, 1):
    r = Rig()
    r.hold(idle, 12)
    assert r.b.baseline == idle and not r.events
    r.hold(1-idle, .5)
    r.hold(idle, .2)
    assert len(r.events) == 1
    # Short contact noise cannot trigger.
    for _ in range(20):
        r.hold(1-idle, .02)
        r.hold(idle, .02)
    r.hold(idle, .2)
    assert len(r.events) == 1
    # Long excursions rejected, even when returned to rest.
    r.hold(1-idle, 8)
    r.hold(idle, .2)
    assert len(r.events) == 1
    # A stuck level becomes rest, without firing.
    r.hold(1-idle, 35)
    assert r.b.baseline == 1-idle and len(r.events) == 1
    r.hold(1-idle, 60)
    assert len(r.events) == 1
    # The new polarity accepts completed presses.
    r.hold(idle, .5)
    r.hold(1-idle, .2)
    assert len(r.events) == 2
# Startup with a held input never fires; release only restarts learning.
r = Rig()
r.hold(1, 4)
r.hold(0, 12)
assert r.b.baseline == 0 and not r.events
print('PASS: both polarities, startup, contact noise, long holds, adaptation, and subsequent presses')
