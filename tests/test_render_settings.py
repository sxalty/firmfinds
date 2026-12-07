"""The live server's settings (render.yaml) that tests can't see working."""

from pathlib import Path


def test_the_server_keeps_freed_memory_in_two_allocator_pools_only():
    # Regression: with one pool per thread, memory freed after large careers-board reads
    # stayed held, about 180 MB for ten at once on a 512 MB server.
    blueprint = Path("render.yaml").read_text()

    assert '- key: MALLOC_ARENA_MAX\n        value: "2"\n' in blueprint
