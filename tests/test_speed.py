from gentoo_chan.speed import SpeedMeter


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_live_and_exact():
    c = Clock()
    m = SpeedMeter(c)
    m.start()
    c.t = 10.0  # time to first token is not counted
    for i in range(11):
        c.t = 10.0 + i * 0.1
        m.chunk()
    assert abs(m.live() - 10.0) < 1e-6  # 10 chunks after the first in 1.0 s
    rate, n = m.finish(completion_tokens=21)  # server says 21 tokens (chunks can hold several)
    assert n == 21 and abs(rate - 20.0) < 1e-6 and not m.active


def test_too_little_data():
    m = SpeedMeter(Clock())
    m.start()
    assert m.live() is None
    assert m.finish() == (None, 0)
