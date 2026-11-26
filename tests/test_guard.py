from gentoo_chan.guard import LoopGuard, repeated_unit

PI = "3.14159265358979323846264338327950288419716939937510582097494459230781640628620899862803482534211706798214808651328230664709384460955058223172535940812848111745028410270193852110555964462294895493038196"


def feed_chunks(g, kind, text, size=7):
    for i in range(0, len(text), size):
        r = g.feed(kind, text[i:i + size])
        if r:
            return r
    return None


def test_endless_digits_in_thinking_detected():
    g = LoopGuard()
    assert feed_chunks(g, "think", "Pi = " + PI * 3) and "ohne Leerzeichen" in feed_chunks(LoopGuard(), "think", PI * 3)


def test_hundred_digits_are_fine():
    assert feed_chunks(LoopGuard(), "text", "Pi auf 100 Stellen:\n\n" + PI[:102] + "\n\nFertig.") is None


def test_verbatim_loop_detected():
    loop = "Ich muss die Ziffern noch einmal prüfen. " * 12
    assert "wiederholt" in feed_chunks(LoopGuard(), "think", loop)


def test_think_budget():
    g = LoopGuard(think_budget=1000)
    text = "Ein normaler Gedanke mit wechselndem Inhalt Nummer {}. "
    out = None
    for i in range(100):
        out = out or g.feed("think", text.format(i))
    assert out and "Denken" in out
    assert LoopGuard(think_budget=1000).feed("text", "x " * 1000) is None  # budget only for thinking


def test_normal_code_is_not_flagged():
    code = "\n".join(f"def f{i}(x):\n    return x * {i} + {i * 7}\n" for i in range(80))
    code += "\n# " + "=" * 120 + "\n" + "    " * 30 + "pass\n"
    assert feed_chunks(LoopGuard(), "text", code) is None


def test_short_repeats_are_not_flagged():
    assert repeated_unit("a = [0, 0, 0, 0, 0, 0, 0, 0]") is None
    assert repeated_unit("-" * 400) is None  # fewer than 3 distinct chars
