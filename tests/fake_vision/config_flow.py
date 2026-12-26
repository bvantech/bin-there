"""Only there because Home Assistant wants every integration with a stored entry to have this file."""
from homeassistant.config_entries import ConfigFlow


class FakeVisionFlow(ConfigFlow, domain="fake_vision"):
    VERSION = 1
