"""Two stand-in AIs: "Test vision" can look at pictures, "Text only" cannot.

Test vision writes down what it was asked (fake_vision_seen.jsonl in the config folder) and answers the way
fake_vision_mode.txt says: ok (sorted answer), text (the answer inside a sentence) or down (an error)."""
import hashlib
import json
from pathlib import Path

from homeassistant.components import ai_task
from homeassistant.exceptions import HomeAssistantError


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([TestVision(Path(hass.config.config_dir)), TextOnly()])


class TestVision(ai_task.AITaskEntity):
    _attr_name = "Test vision"
    _attr_unique_id = "fake-vision-eyes"
    _attr_supported_features = ai_task.AITaskEntityFeature.GENERATE_DATA | ai_task.AITaskEntityFeature.SUPPORT_ATTACHMENTS

    def __init__(self, folder):
        self._folder = folder

    async def _async_generate_data(self, task, chat_log):
        def note():
            try:
                mode = (self._folder / "fake_vision_mode.txt").read_text().strip()
            except OSError:
                mode = "ok"
            seen = {"name": task.name, "instructions": task.instructions,
                    "fields": sorted(str(key) for key in task.structure.schema) if task.structure is not None else None,
                    "attachments": [{"mime": a.mime_type, "id": a.media_content_id, "sha": hashlib.sha256(Path(a.path).read_bytes()).hexdigest()}
                                    for a in task.attachments or []]}
            with open(self._folder / "fake_vision_seen.jsonl", "a") as f:
                f.write(json.dumps(seen) + "\n")
            return mode

        mode = await self.hass.async_add_executor_job(note)
        if mode == "down":
            raise HomeAssistantError("the test AI is switched off")
        data = 'I see {"name": "garden things", "items": ["rake"]} in it.' if mode == "text" else {"name": "hand tools", "items": ["hammer", "pliers", "box"]}
        return ai_task.GenDataTaskResult(conversation_id=chat_log.conversation_id, data=data)


class TextOnly(ai_task.AITaskEntity):
    _attr_name = "Text only"
    _attr_unique_id = "fake-vision-text"
    _attr_supported_features = ai_task.AITaskEntityFeature.GENERATE_DATA

    async def _async_generate_data(self, task, chat_log):
        return ai_task.GenDataTaskResult(conversation_id=chat_log.conversation_id, data="words only")
