import threading
import time

from meeting_recorder.gpulock import gpu_lock


def test_second_holder_waits_and_sees_name():
    release, calls, got = threading.Event(), [], threading.Event()
    held = threading.Event()

    def first():
        with gpu_lock("meeting-A"):
            held.set()
            release.wait(5)

    def second():
        with gpu_lock("meeting-B", on_wait=calls.append):
            got.set()

    t1 = threading.Thread(target=first)
    t1.start()
    assert held.wait(2)
    t2 = threading.Thread(target=second)
    t2.start()
    time.sleep(0.3)
    assert calls == ["meeting-A"]
    assert not got.is_set()
    release.set()
    assert got.wait(2)
    t1.join()
    t2.join()


def test_free_lock_no_wait():
    calls = []
    with gpu_lock("x", on_wait=calls.append):
        pass
    assert calls == []
