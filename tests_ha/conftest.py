import pytest


@pytest.fixture
def expected_lingering_timers():
    # The mocked MQTT client keeps its periodic housekeeping timer after teardown.
    return True
