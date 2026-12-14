import pytest

from uo.live import Frames


HEADER = b"\xef\xbb\xbfProcessID,SwapChainAddress,CPUStartQPCTimeInMs,MsBetweenPresents\r\n"


def rows(start, n, ms=10, chain="game"):
    return "".join(f"42,{chain},{start+i*ms},{ms}\r\n" for i in range(n)).encode()


def test_fragments_bom_and_invalid_values():
    f = Frames(42)
    data = HEADER + b"40,a,0,10\n42,a,10,NA\n42,a,0,inf\n42,a,20,-1\n" + rows(100, 3)
    for b in data:
        f.feed(bytes([b]), 0)
    points, fps, low = f.snapshot(.2)
    assert len(points) == f.count == 3
    assert fps == 100 and low is None


def test_rolling_fps_and_low_use_different_windows():
    f = Frames(42)
    f.feed(HEADER + rows(0, 200, 20) + rows(4000, 100), 0)
    points, fps, low = f.snapshot(.1)
    assert len(points) == 300
    assert fps == 100 and low == 50
    assert f.snapshot(.95) == (points, fps, low)
    f.feed(rows(22000, 100), 17)
    assert f.snapshot(17)[1:] == (100, 100)


def test_main_swap_chain_and_stale_data():
    f = Frames(42)
    f.feed(HEADER + rows(0, 300) + rows(0, 100, 30, "ui"), 0)
    assert f.snapshot(0)[1:] == (100, 100)
    assert f.snapshot(3) == ([], None, None)
    f.feed(rows(6000, 10, 30, "ui"), 3.2)
    assert f.snapshot(3.2)[1] == pytest.approx(1000 / 30)


def test_bounded_memory_on_chain_churn():
    f = Frames(42)
    f.feed(HEADER + b"".join(rows(i*10, 1, chain=str(i)) for i in range(50)), 0)
    assert len(f.chains) == 32
    f.snapshot(0)
    with pytest.raises(ValueError):
        f.feed(b"x" * 65537, 0)
