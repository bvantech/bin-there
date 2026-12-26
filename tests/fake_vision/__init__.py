"""Only for the tests: two stand-in "AIs" inside the throw-away Home Assistant, the way a real AI integration
(Google, OpenAI, Ollama ...) offers them. See ai_task.py."""


async def async_setup_entry(hass, entry):
    await hass.config_entries.async_forward_entry_setups(entry, ["ai_task"])
    return True
