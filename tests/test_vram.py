"""B4: one card, several roles, and a broker that decides instead of every call site guessing.

The rules are the ones the README promises: what fits gets loaded, what does not gets the smallest
model that does, the model the user is talking to is never thrown out, and an idle card goes back.
"""
import asyncio

import jinx_vram

MODELS = {"day": {"name": "big", "num_ctx": 8192}, "night": {"name": "big", "num_ctx": 8192},
          "small": {"name": "little", "num_ctx": 8192}, "heavy": {"name": "huge", "num_ctx": 8192}}
ESTIMATES = {"estimates_mb": {"big": 6300, "little": 2900, "huge": 13000}, "vram_mb": 8192,
             "never_evict": ["day"], "release_after_idle_minutes": 10}


def broker(loaded, **over):
    cfg = {**ESTIMATES, **over}

    async def probe():
        return loaded

    return jinx_vram.Broker(MODELS, cfg, loaded=probe)


def test_what_is_already_loaded_is_used_as_it_is():
    choice = asyncio.run(broker([{"name": "big", "size": 6000, "size_vram": 6000}]).plan("day"))
    assert choice.model == "big" and choice.reason == "loaded" and not choice.evict


def test_a_role_that_fits_gets_its_own_weights():
    choice = asyncio.run(broker([]).plan("small"))
    assert choice.model == "little" and choice.reason == "fits" and not choice.degraded


def test_a_role_that_does_not_fit_gets_the_smallest_model_that_does():
    choice = asyncio.run(broker([{"name": "little", "size": 3000, "size_vram": 3000},
                                 {"name": "big", "size": 6000, "size_vram": 3000}]).plan("day"))
    # big is only half on the card, so the smaller weights are the faster answer
    assert choice.model == "little" and choice.reason == "fits-or-smaller" and choice.smaller_than == "big"
    choice = asyncio.run(broker([]).plan("heavy"))
    assert choice.model == "little" and choice.reason == "fits-or-smaller" and choice.smaller_than == "huge"
    assert choice.degraded and "does not fit" in choice.describe()


def test_the_model_the_user_is_talking_to_is_never_thrown_out():
    loaded = [{"name": "big", "size": 6000, "size_vram": 6000}, {"name": "little", "size": 3000, "size_vram": 3000}]
    choice = asyncio.run(broker(loaded).plan("heavy"))
    assert "big" not in choice.evict and "little" not in choice.evict
    assert choice.reason == "fits-or-smaller"


def test_something_idle_can_be_evicted_for_the_weights_that_were_asked_for():
    loaded = [{"name": "huge", "size": 13000, "size_vram": 12000}]
    choice = asyncio.run(broker(loaded).plan("day"))
    assert choice.reason == "needs-eviction" and choice.evict == ("huge",) and choice.model == "big"
    assert "unloading huge" in choice.describe()
    running = asyncio.run(broker(loaded).plan("day", running=("huge",)))
    assert running.evict == ()                      # the model that is answering right now stays


def test_an_idle_card_is_released_and_a_busy_one_is_not():
    loaded = [{"name": "little", "size": 3000, "size_vram": 3000}, {"name": "big", "size": 6000, "size_vram": 6000}]
    seen = {"little": 0.0, "big": 0.0}              # both were last used "long ago"
    released = asyncio.run(broker(loaded).release_idle(seen, now=100_000))
    assert released == ["little"]                   # big is never_evict: day
    fresh = asyncio.run(broker(loaded).release_idle({"little": 99_999, "big": 99_999}, now=100_000))
    assert fresh == []
    busy = asyncio.run(broker(loaded).release_idle(seen, now=100_000, running=("little",)))
    assert busy == []
    assert asyncio.run(broker(loaded, release_after_idle_minutes=0).release_idle(seen, now=100_000)) == []


def test_the_shipped_config_has_an_estimate_for_every_model_it_names():
    from jinx_runtime.config import config
    cfg = config()
    estimates = (cfg["residency"]["estimates_mb"] or {})
    names = {spec["name"] for role, spec in cfg["models"].items() if isinstance(spec, dict) and "num_ctx" in spec}
    assert names and names <= set(estimates)
    assert set(cfg["residency"]["never_evict"]) <= set(cfg["models"])
    assert all(size > 0 for size in estimates.values())
