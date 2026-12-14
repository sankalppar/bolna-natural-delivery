"""With natural delivery on, the reply cache is keyed on what the voice is asked to say, delivery included.

The cache is keyed on the voice and the text. Scripted lines such as "I understand, these things can happen" are
exactly what it learns, so keyed on the words alone a softened reading would replay on a routine turn, or the
stored plain reading would replace the softened one (and a dues line would lose its slowed amount).
"""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bolna.agent_manager.task_manager import TaskManager
from bolna.helpers import tts_clips
from bolna.helpers import tts_response_cache as cache_module
from bolna.helpers.tts_response_cache import TtsResponseCache, encode_clip

TEXT = "I understand, these things can happen."
DUES = "Your balance is rupees thirty thousand, due on the fifteenth December."
CHUNKS = [(b"\x7f" * 8000, "I understand,"), (b"\x7e" * 8000, " these things can happen.")]


@pytest.fixture(autouse=True)
def fresh_pod_state():
    cache_module._manifests.clear()
    tts_clips._clips.clear()
    yield
    cache_module._manifests.clear()
    tts_clips._clips.clear()


def _stored_cache(text=TEXT):
    """A cache holding the plain reading of `text`."""
    cache = TtsResponseCache(scope="org-1", min_plays=1, max_age_days=30, record_play=AsyncMock(return_value=1))
    prefix = cache.prefix("voice", "mulaw")
    key = cache.object_key(prefix, text)
    cache_module._manifests[prefix] = cache_module.Manifest(keys={key}, loaded_at=time.time())
    tts_clips.remember_clip(key, encode_clip("mulaw", CHUNKS))
    return cache


def _tm(cache, natural_delivery=True):
    tm = TaskManager.__new__(TaskManager)
    tm.natural_delivery = natural_delivery
    tm.tts_response_cache = cache
    tm._response_captures = {}
    tm._synth_pushed_sequences = set()
    tm._replayed_reply_keys = set()
    tm.synthesizer_cached_characters = 0
    tm.turn_based_conversation = False
    tm.is_web_based_call = False
    tm.sampling_rate = 8000
    tm.synthesizer_provider = "cartesia"
    tm.run_id = "run"
    tm.fixed_line_voices = {None: "voice"}
    tm.tools = {
        "output": SimpleNamespace(get_provider=lambda: "plivo"),
        "synthesizer": MagicMock(spec=["get_engine", "_upsert_turn_latency"]),
    }
    tm._TaskManager__enqueue_synthesized = MagicMock()
    return tm


def _meta(delivery):
    return {"sequence_id": 3, "turn_id": 2, "end_of_llm_stream": True, "delivery": delivery}


async def _replays(tm, text, delivery):
    with patch("bolna.agent_manager.task_manager.convert_to_request_log"):
        return await tm._TaskManager__replay_cached_reply(text, _meta(delivery))


async def test_an_empathetic_reply_does_not_replay_the_plain_reading():
    tm = _tm(_stored_cache())
    assert not await _replays(tm, TEXT, "empathetic")
    tm._TaskManager__enqueue_synthesized.assert_not_called()


async def test_an_empathetic_reply_is_learned_apart_from_the_plain_reading():
    cache = _stored_cache()
    plain_key = cache.object_key(cache.prefix("voice", "mulaw"), TEXT)
    tm = _tm(cache)
    assert not await _replays(tm, TEXT, "empathetic")
    [capture] = tm._response_captures.values()
    assert capture.object_key != plain_key


async def test_a_reply_with_figures_does_not_replay_the_plain_reading():
    tm = _tm(_stored_cache(DUES))
    assert not await _replays(tm, DUES, "neutral")


async def test_a_neutral_reply_without_figures_still_uses_the_cache():
    tm = _tm(_stored_cache())
    assert await _replays(tm, TEXT, "neutral")


async def test_with_natural_delivery_off_the_cache_works_as_today():
    tm = _tm(_stored_cache(), natural_delivery=False)
    assert await _replays(tm, TEXT, "empathetic")


async def test_a_styled_reading_once_stored_is_found_again():
    """Capture and lookup must compute the same key from the same delivered text.
    Without this: the styled reading is captured under one key and looked up under another, so it is learned
    on every call and never replayed (all cost, no saving)."""
    cache = _stored_cache()
    tm = _tm(cache)
    assert not await _replays(tm, TEXT, "empathetic")
    [capture] = tm._response_captures.values()
    prefix = cache.prefix("voice", "mulaw")
    cache_module._manifests[prefix].keys.add(capture.object_key)
    tts_clips.remember_clip(capture.object_key, encode_clip("mulaw", CHUNKS))

    assert await _replays(_tm(cache), TEXT, "empathetic")
