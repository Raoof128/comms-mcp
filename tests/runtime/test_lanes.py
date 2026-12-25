"""R-TG6: tool calls run off the event loop; one thread at a time works on ``comms.db``."""

from __future__ import annotations

import asyncio
import threading
import time

import httpx
import pytest

from comms.core.storage.db import open_comms_db, write_tx
from comms.core.turn import TurnClosed, provider_io
from comms.runtime.lanes import Lanes
from comms.runtime.workers import Loop, Workers
from comms.transports.net import pinned_client

KEY = b"k" * 32
WAIT = 5.0


@pytest.fixture
def conn(tmp_path):
    conn = open_comms_db(tmp_path / "comms.db", KEY)
    conn.execute("CREATE TABLE IF NOT EXISTS lane_probe (n INTEGER)")
    yield conn
    try:
        conn.close()
    except Exception:  # noqa: BLE001, S110 -- a test closed it
        pass


def _count(conn):
    return conn.execute("SELECT count(*) FROM lane_probe").fetchone()[0]


def _thread(target):
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


def test_a_slow_provider_leaves_the_loop_and_the_reads_free(conn):
    asked, answer = threading.Event(), threading.Event()

    def slow_provider(request):
        asked.set()
        assert answer.wait(WAIT)
        return httpx.Response(200, json={})

    client = pinned_client(
        "https://provider.test", timeout=WAIT, transport=httpx.MockTransport(slow_provider)
    )

    def write():
        client.post("https://provider.test/send")
        with write_tx(conn):
            conn.execute("INSERT INTO lane_probe VALUES (1)")

    async def scenario():
        lanes = Lanes(conn.turn)
        writing = asyncio.create_task(lanes.run(write, read_only=False))
        while not asked.is_set():
            await asyncio.sleep(0.001)
        assert await asyncio.wait_for(lanes.run(lambda: _count(conn), read_only=True), WAIT) == 0
        assert _count(conn) == 0  # and the loop's own thread
        answer.set()
        await writing
        assert _count(conn) == 1
        assert await lanes.close(timeout=WAIT)

    asyncio.run(scenario())


def test_writes_never_overlap_even_while_one_waits_for_its_provider(conn):
    running, most, order = 0, 0, []

    def write(name):
        def step():
            nonlocal running, most
            running += 1
            most = max(most, running)
            with provider_io():
                time.sleep(0.01)
            order.append(name)
            running -= 1

        return step

    async def scenario():
        lanes = Lanes(conn.turn)
        await asyncio.gather(*(lanes.run(write(n), read_only=False) for n in range(5)))
        await lanes.close(timeout=WAIT)

    asyncio.run(scenario())
    assert most == 1
    assert order == [0, 1, 2, 3, 4]


def test_a_transaction_is_never_seen_or_joined_by_another_thread(conn):
    seen = []
    with write_tx(conn):
        conn.execute("INSERT INTO lane_probe VALUES (1)")
        other = _thread(lambda: seen.append((conn.in_transaction, _count(conn))))
        with provider_io():  # never hands over an open transaction
            other.join(0.1)
        assert seen == []
        conn.execute("INSERT INTO lane_probe VALUES (2)")
    other.join(WAIT)
    assert seen == [(False, 2)]


def test_a_rolled_back_transaction_gives_the_turn_back(conn):
    with pytest.raises(ZeroDivisionError), write_tx(conn):
        conn.execute("INSERT INTO lane_probe VALUES (1)")
        1 / 0  # noqa: B018
    seen = []
    _thread(lambda: seen.append(_count(conn))).join(WAIT)
    assert seen == [0]


def test_a_refused_statement_gives_the_turn_back(conn):
    with pytest.raises(Exception, match="no such table"):
        conn.execute("SELECT * FROM missing")
    seen = []
    _thread(lambda: seen.append(_count(conn))).join(WAIT)
    assert seen == [0]


def test_many_threads_keep_every_row(conn):
    def work():
        for _ in range(20):
            with conn.turn.held():
                before = _count(conn)
                with write_tx(conn):
                    conn.execute("INSERT INTO lane_probe VALUES (1)")
                assert _count(conn) == before + 1
                with provider_io():
                    time.sleep(0)

    threads = [_thread(work) for _ in range(6)]
    for thread in threads:
        thread.join(30)
    assert _count(conn) == 120


def test_an_exclusive_step_runs_on_the_loop_thread_between_two_writes(conn):
    events = []

    def write(name):
        def step():
            events.append(f"{name} starts")
            with provider_io():
                time.sleep(0.02)
            events.append(f"{name} ends")

        return step

    async def scenario():
        lanes, here = Lanes(conn.turn), threading.get_ident()
        first = asyncio.create_task(lanes.run(write("first"), read_only=False))
        await asyncio.sleep(0)
        operator = asyncio.create_task(
            lanes.exclusive(lambda: events.append(threading.get_ident() == here))
        )
        await asyncio.sleep(0)
        second = asyncio.create_task(lanes.run(write("second"), read_only=False))
        await asyncio.gather(first, operator, second)
        await lanes.close(timeout=WAIT)

    asyncio.run(scenario())
    assert events == ["first starts", "first ends", True, "second starts", "second ends"]


def test_a_failed_exclusive_step_releases_the_write_lane(conn):
    async def scenario():
        lanes = Lanes(conn.turn)
        with pytest.raises(ValueError, match="refused"):
            await lanes.exclusive(lambda: (_ for _ in ()).throw(ValueError("refused")))
        assert await asyncio.wait_for(lanes.run(lambda: 7, read_only=False), WAIT) == 7
        await lanes.close(timeout=WAIT)

    asyncio.run(scenario())


def test_closing_drops_what_waits_and_a_call_still_out_can_never_write(conn):
    asked, answer, ended = threading.Event(), threading.Event(), []

    def stuck():
        try:
            with provider_io():
                asked.set()
                answer.wait(WAIT)
            conn.execute("INSERT INTO lane_probe VALUES (1)")
        except TurnClosed:
            ended.append("closed")
            raise

    async def scenario():
        lanes = Lanes(conn.turn)
        out = asyncio.create_task(lanes.run(stuck, read_only=False))
        while not asked.is_set():
            await asyncio.sleep(0.001)
        waiting = asyncio.create_task(lanes.run(lambda: ended.append("ran"), read_only=False))
        parked = asyncio.create_task(lanes.exclusive(lambda: ended.append("ran")))
        await asyncio.sleep(0.01)
        assert not await lanes.close(timeout=0.01)
        conn.close()
        answer.set()
        results = await asyncio.wait_for(
            asyncio.gather(out, waiting, parked, return_exceptions=True), WAIT
        )
        assert isinstance(results[0], TurnClosed)
        assert all(isinstance(r, asyncio.CancelledError) for r in results[1:])

    asyncio.run(scenario())
    assert ended == ["closed"]


def test_each_worker_step_runs_in_its_lane(conn):
    ran = {}

    def step(name):
        return lambda: ran.setdefault(name, threading.current_thread().name)

    async def scenario():
        lanes, stop = Lanes(conn.turn), asyncio.Event()
        loops = tuple(
            Loop(lane, step(lane), 60.0, False, lane)
            for lane in ("loop", "exclusive", "write", "read")
        )
        workers = Workers(conn, loops, clock=lambda: None, lanes=lanes)
        running = asyncio.create_task(workers.run(stop))
        while len(ran) < 4:
            await asyncio.sleep(0.001)
        stop.set()
        await running
        await lanes.close(timeout=WAIT)
        return threading.current_thread().name

    here = asyncio.run(asyncio.wait_for(scenario(), WAIT))
    assert ran["loop"] == ran["exclusive"] == here
    assert ran["write"].startswith("write-lane")
    assert ran["read"].startswith("read-lane")
