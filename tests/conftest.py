"""Settings shared by all tests."""

from hypothesis import settings

# Property tests check what the code does, not how fast: without this, a busy computer
# (e.g. during mutation testing) failed examples that took longer than 200 ms.
settings.register_profile("firmfinds", deadline=None)
settings.load_profile("firmfinds")
