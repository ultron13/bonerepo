"""One organisation's Git server that never answers is not everybody's."""

import asyncio
import uuid

import pytest

from plimsoll_api.git import client as git


class Busy:
    """An organisation that asks for a place a great many times, and gives none back."""

    def __init__(self, places: git._Places, times: int = 12) -> None:
        self.has = 0
        self.owner = uuid.uuid4()
        self._places = places
        self.tasks = [asyncio.create_task(self._hold()) for _ in range(times)]

    async def _hold(self) -> None:
        async with self._places.one(self.owner):
            self.has += 1
            try:
                await asyncio.sleep(3600)
            finally:
                self.has -= 1

    async def over(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_there_is_a_place_for_the_next_organisation() -> None:
    places = git._Places(git.MAX_CONCURRENT_OPERATIONS)
    # As many as everybody had together before.
    first = Busy(places)
    await _settle()
    assert first.has == 4
    second = Busy(places)
    await _settle()
    assert (first.has, second.has) == (4, 2)
    async with asyncio.timeout(1), places.one(uuid.uuid4()):
        pass
    await first.over()
    await second.over()
    assert not places._taken


async def test_a_place_that_is_given_back_goes_to_who_waits() -> None:
    places = git._Places(1)
    first = Busy(places, 1)
    await _settle()
    second = Busy(places, 2)
    await _settle()
    assert (first.has, second.has) == (1, 0)
    await first.over()
    await _settle()
    assert second.has == 1
    await second.over()


async def test_nobody_waits_for_ever(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git, "WAIT_SECONDS", 0.05)
    places = git._Places(2)
    busy = Busy(places, 1)
    await _settle()
    with pytest.raises(git.GitError, match="Look for a Git server"):
        async with places.one(busy.owner):
            pass
    await busy.over()
    assert not places._taken
