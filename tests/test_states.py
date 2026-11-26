from gentoo_chan.states import State, StateController


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(min_hold=0.5, sleep_after=10.0):
    clock = Clock()
    seen = []
    c = StateController(seen.append, min_hold=min_hold, sleep_after=sleep_after, clock=clock)
    return c, clock, seen


def test_min_hold_delays_and_keeps_latest():
    c, clock, seen = make()
    clock.t = 1.0
    c.request(State.THINKING)
    assert seen == [State.THINKING]
    clock.t = 1.1
    c.request(State.LISTENING)
    c.request(State.TALKING)  # replaces LISTENING (not sticky) while THINKING is held
    assert c.state == State.THINKING
    clock.t = 1.6
    c.tick()
    assert seen == [State.THINKING, State.TALKING]


def test_transient_returns_after_hold():
    c, clock, seen = make()
    clock.t = 1.0
    c.request(State.SUCCESS, hold=2.0, then=State.IDLE)
    clock.t = 2.0
    c.tick()
    assert c.state == State.SUCCESS
    clock.t = 3.1
    c.tick()
    assert c.state == State.IDLE


def test_new_request_cancels_transient_fallback():
    c, clock, seen = make()
    clock.t = 1.0
    c.request(State.ERROR, hold=2.0, then=State.IDLE)
    clock.t = 1.6
    c.request(State.THINKING)
    clock.t = 5.0
    c.tick()
    assert c.state == State.THINKING


def test_sleep_and_wake():
    c, clock, seen = make(sleep_after=10)
    clock.t = 11
    c.tick()
    assert c.state == State.SLEEPING
    clock.t = 12
    c.activity()
    assert c.state == State.IDLE


def test_no_sleep_while_busy():
    c, clock, seen = make(sleep_after=10)
    c.request(State.THINKING)
    clock.t = 100
    c.tick()
    assert c.state == State.THINKING


def test_sticky_states_are_not_skipped():
    c, clock, seen = make()
    clock.t = 1.0
    c.request(State.THINKING)
    clock.t = 1.1
    c.request(State.ASKING)
    c.request(State.WRITING)
    c.request(State.TALKING)
    for t in (1.6, 2.2, 2.8):
        clock.t = t
        c.tick()
    assert seen == [State.THINKING, State.ASKING, State.WRITING, State.TALKING]


def test_non_sticky_collapses():
    c, clock, seen = make()
    clock.t = 1.0
    c.request(State.READING)
    clock.t = 1.1
    c.request(State.THINKING)
    c.request(State.TALKING)
    c.request(State.IDLE)
    clock.t = 1.6
    c.tick()
    assert seen == [State.READING, State.IDLE]


def test_queue_is_bounded():
    c, clock, seen = make()
    clock.t = 1.0
    c.request(State.THINKING)
    for s in (State.READING, State.WRITING, State.RUNNING, State.ASKING, State.ERROR):
        c.request(s)
    assert len(c.pending) <= 3
