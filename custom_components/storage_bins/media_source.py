"""A bin photo as an item of Home Assistant's media system.

Only there so that an AI that is set up in Home Assistant can be handed a photo (photo naming, Bins._ask_ha_ai in
__init__.py): Home Assistant's "AI Task" part takes pictures as media items. Nothing can be browsed here. The link a
photo resolves to is the add-on's own photo address, which checks the login and the "may not use it" list like
everywhere else, and a photo is only found by its own long random name.
"""
from __future__ import annotations

from homeassistant.components.media_player import BrowseError
from homeassistant.components.media_source import MediaSource, MediaSourceItem, PlayMedia, Unresolvable
from homeassistant.core import HomeAssistant

from . import core
from .const import CONTENT_TYPES, DOMAIN, TITLE


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    return BinPhotoSource(hass)


class BinPhotoSource(MediaSource):
    name = TITLE

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        bins = self.hass.data.get(DOMAIN)
        photo_id = item.identifier
        if bins is None or not core.valid_photo_id(photo_id):
            raise Unresolvable("That photo was not found.")
        path = bins.photo_dir / photo_id
        if not await self.hass.async_add_executor_job(path.is_file):
            raise Unresolvable("That photo was not found.")
        url, mime = f"/api/{DOMAIN}/photo/{photo_id}", CONTENT_TYPES[photo_id.rsplit(".", 1)[1]]
        try:
            return PlayMedia(url, mime, path=path)
        except TypeError:                              # a Home Assistant from before media items had a file path
            return PlayMedia(url, mime)

    async def async_browse_media(self, item: MediaSourceItem):
        raise BrowseError("The photos of the bins are shown on the bins page, not here.")
