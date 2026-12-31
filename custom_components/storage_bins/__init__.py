"""Bin There: numbered storage bins with photos, for everyone in the house.

It is added and changed on Home Assistant's settings screens (Settings > Devices & services > Add integration >
Bin There; the screens are in config_flow.py): who may not use it, names from photos (an Ollama server with a
model that reads pictures), and the house printer for the labels. A change there takes effect at once; Home
Assistant is not restarted.

Older versions were switched on with storage_bins: lines in configuration.yaml. Those lines are copied into the
settings screens once and are not read after that; a notice under Settings > System > Repairs says they can go.

What it adds:
  - a page in the sidebar (frontend/storage-bins-panel.js), for all users; each house can give it its own name.
  - Websocket commands storage_bins/list, /save, /delete, /subscribe, /suggest (photo -> suggested name + list).
  - POST /api/storage_bins/photo (the picture as the request body; ?thumb_for=<id> adds its small copy)
    and GET /api/storage_bins/photo/<id>[?thumb=1]. Both need a Home Assistant login.
Data: .storage/storage_bins (the list) and storage_bins_photos/ (the pictures), both in the config folder.
  - POST /api/storage_bins/print: one label page (a picture made by the page) goes to the house printer as an IPP
    print job, in the kind of file that printer says it takes: the JPEG picture as it is, a PWG raster page made
    from a PNG picture, or a PDF around the JPEG. The page asks first what to draw (storage_bins/print_info).
  - GET /api/storage_bins/backup: every bin and photo as one zip file, and POST /api/storage_bins/restore: such a
    file as the request body replaces every bin and photo. Both are for administrators only.

The rules for bins are in core.py, which has no Home Assistant in it and its own tests.
Photo suggestions: the photo goes from this Home Assistant to the Ollama server named in the settings and nowhere
else. The answer is a suggestion for the form. One thing is saved from it without a person: when a bin is saved with
a photo and an empty name before the answer has come (the page says so with auto_name), the name is added to that
bin when it comes, and only if the bin still has no name then.
"""
from __future__ import annotations

import asyncio
import base64
from datetime import timedelta
import io
import json
import logging
import os
from pathlib import Path
import secrets
import tempfile
import time

import aiohttp
from aiohttp import web

try:
    import probatio as vol
except ImportError:                      # Home Assistant from before it changed its checking library
    import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, issue_registry as ir, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import core, net
from .const import CONTENT_TYPES, DOMAIN, TITLE, VERSION

_LOGGER = logging.getLogger(__name__)

LISTENERS = f"{DOMAIN}_listeners"      # pages that are open and want to hear about changes; kept when the settings change
PANEL_URL = "storage-bins"             # also inside the scan codes on printed labels: do not change it
YAML_ISSUE = "yaml_settings"
MAX_PHOTO_BYTES = core.MAX_PHOTO_BYTES
MAX_THUMB_BYTES = core.MAX_THUMB_BYTES
MAX_PHOTO_FILES = 2 * core.MAX_BINS * core.MAX_PHOTOS_PER_BIN      # pictures plus their small copies
NOT_ALLOWED = "This page is not switched on for your login."
NOT_LOADED = f"{TITLE} is not set up."
AI_FAILED = "The photo helper did not answer this time."
AI_BUSY = "The photo helper has been asked a lot. Try again in a few minutes, or type the name."
# what an AI that is set up in Home Assistant is asked to fill in for a photo
AI_STRUCTURE = vol.Schema({
    vol.Required("name", description="What the things are, in 1 to 3 words"): selector.TextSelector(),
    vol.Required("items", description="The things in the photo, the most obvious first"): selector.TextSelector(
        selector.TextSelectorConfig(multiple=True)),
})
PRINT_TIMEOUT = 60                # seconds for the printer to take one page
ASK_TIMEOUT = 15                  # seconds for the printer to say what it takes
PLAN_KEEP = 600                   # seconds that answer is used for the pages that follow
PRINTER_DOWN = "The printer did not answer. Check that it is switched on."
ADMIN_ONLY = "Only an administrator of this Home Assistant can save a backup or put one back."
BACKUP_FAILED = "The backup could not be made. The disk of this Home Assistant may be full."
RESTORE_FAILED = "The backup could not be put back. The disk of this Home Assistant may be full. The list of bins was not changed."
RESTORE_TOO_BIG = "That file is too big to be a backup of this add-on. Nothing was changed."

# the settings lines of older versions; they are only read to take them over (see async_setup)
CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.All(
            lambda value: value or {},
            vol.Schema({
                vol.Optional("blocked_users", default=list): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional("ai"): vol.Schema({
                    vol.Required("url"): cv.url,
                    vol.Required("model"): cv.string,
                    vol.Optional("timeout", default=90): vol.All(vol.Coerce(int), vol.Range(min=3, max=600)),
                }),
                vol.Optional("printer"): vol.Any(None, vol.Schema({vol.Optional("url"): cv.string, vol.Optional("name"): cv.string})),
            }),
        )
    },
    extra=vol.ALLOW_EXTRA,
)


class Bins:
    """Everything the add-on keeps while Home Assistant runs."""

    def __init__(self, hass: HomeAssistant, store: Store, data: dict, photo_dir: Path, options: dict, listeners: set,
                 list_loaded: bool = True) -> None:
        self.hass = hass
        self.store = store
        self.data = data
        self.list_loaded = list_loaded            # False: no saved list was read at start, so no photo is cleared out
        self.photo_dir = photo_dir
        self.blocked = core.blocked_set(options["blocked_users"])
        self.ai = core.ai_settings(options)       # an Ollama server, an AI set up in Home Assistant, or None when switched off
        self.ai_lock = asyncio.Lock()             # one photo at a time: the model runs on a processor
        self.ai_warned = False
        self.asking: dict[str, asyncio.Task] = {}  # photo id -> the question to the AI that is under way for it
        self.printer = core.printer_choice(options)   # ("none", None), ("entry", id of a printer HA knows) or ("custom", address)
        self.printer_name = options.get("printer_name")
        self.title = core.sidebar_name(options)     # the name in the sidebar, on the page and on print jobs
        self.paper = core.paper_of(options, hass.config.country)     # "letter" or "a4"
        self.plans: dict[str, tuple[float, dict]] = {}               # printer -> (when asked, how pages go to it)
        self.print_lock = asyncio.Lock()          # one page at a time, so the pages come out in order
        self.print_times: list[float] = []        # when pages were sent lately (for the limit)
        self.ai_times: list[float] = []           # when the photo AI was asked lately (for the limit)
        self.backup_lock = asyncio.Lock()         # one backup is made or put back at a time
        self.listeners = listeners

    def allowed(self, user) -> bool:
        return user is not None and core.user_allowed(user.name, self.blocked)

    def photo_names(self) -> set[str]:
        return set(os.listdir(self.photo_dir))

    def remove_photos(self, photo_ids: list[str]) -> None:
        """Delete picture files (and their small copies) that no bin uses any more."""
        used = {pid for b in self.data["bins"].values() for pid in b.get("photos", [])}
        for pid in photo_ids:
            if pid in used or not core.valid_photo_id(pid):
                continue
            for name in (pid, core.thumb_name(pid)):
                try:
                    os.remove(self.photo_dir / name)
                except FileNotFoundError:
                    pass

    def remove_orphans(self) -> int:
        files = {}
        for name in os.listdir(self.photo_dir):
            try:
                files[name] = os.path.getmtime(self.photo_dir / name)
            except OSError:
                continue
        gone = core.orphan_photos(self.data, files, time.time(), self.list_loaded)
        for name in gone:
            try:
                os.remove(self.photo_dir / name)
            except OSError:
                pass
        return len(gone)

    def notify(self) -> None:
        """Tell the pages that are open to ask for the list again."""
        for send in list(self.listeners):
            send()

    async def async_save(self) -> None:
        await self.store.async_save(self.data)
        self.notify()

    def printer_target(self) -> dict | None:
        """Where label pages go: {"post", "uri", "verify_ssl", "name"}, or None when there is no printer to use.
        A printer picked from the ones Home Assistant knows is looked up each time, so its address stays up to date
        when the printer gets a new one."""
        mode, value = self.printer
        if mode == "custom":
            try:
                target = core.printer_address_from_url(value)
            except core.BinError:
                return None
            return {**target, "verify_ssl": False, "name": self.printer_name or "house printer"}
        if mode == "entry":
            entry = self.hass.config_entries.async_get_entry(value)
            if entry is None or entry.domain != "ipp" or not entry.data.get("host"):
                return None
            d = entry.data
            target = core.printer_address(d["host"], d.get("port", 631), d.get("base_path", "/ipp/print"), bool(d.get("ssl")))
            name = self.printer_name or core.printer_title(entry.title) or "house printer"
            return {**target, "verify_ssl": bool(d.get("verify_ssl")), "name": name}
        return None

    async def print_plan(self, target: dict, fresh: bool = False) -> dict:
        """How label pages go to this printer (core.print_plan), from what the printer itself says it takes.
        The printer is asked when someone taps Print (fresh); the answer is used for the pages that follow.
        Raises core.BinError with words for the person."""
        kept = self.plans.get(target["uri"])
        if kept and not fresh and time.time() - kept[0] < PLAN_KEEP:
            return kept[1]
        self.plans.pop(target["uri"], None)
        try:
            async with asyncio.timeout(ASK_TIMEOUT):
                session = async_get_clientsession(self.hass, target["verify_ssl"])
                async with session.post(target["post"], data=core.ipp_printer_request(target["uri"]),
                                        headers={"Content-Type": "application/ipp"}) as resp:
                    if resp.status != 200:
                        raise aiohttp.ClientError(f"answer {resp.status}")
                    status, attrs = core.ipp_attributes(await net.read_capped(resp, net.PRINTER_ANSWER_MAX))
            if status >= 0x0100:
                raise aiohttp.ClientError(f"status 0x{status:04x}")
        except (TimeoutError, aiohttp.ClientError, core.BinError) as err:
            _LOGGER.warning("The printer at %s did not say what it takes for a label page (%s: %s)", target["post"], type(err).__name__, err)
            raise core.BinError("printer_down", PRINTER_DOWN) from None
        plan = core.print_plan(attrs, self.paper)
        self.plans[target["uri"]] = (time.time(), plan)
        return plan

    async def page_document(self, data: bytes, info: dict, plan: dict) -> bytes:
        """The picture the page sent, as the file this printer takes."""
        if plan["format"] == core.FORMAT_PDF:
            return core.jpeg_pdf(data, info["width"], info["height"], info["colors"], self.paper)
        if plan["format"] == core.FORMAT_PWG:
            return await self.hass.async_add_executor_job(_raster_page, data, info, plan, self.paper)
        return data

    async def suggestion(self, photo_id: str) -> dict:
        """What the AI sees in one photo: {"name", "items"}, or a core.BinError. Whoever asks about the same photo
        while a question is under way shares its answer, and the question goes on if the person who asked leaves."""
        task = self.asking.get(photo_id)
        if task is None:
            if not core.take_ai_slot(self.ai_times, time.time()):
                raise core.BinError("ai_busy", AI_BUSY)
            task = self.hass.async_create_background_task(self._ask_ai(photo_id), f"storage_bins photo {photo_id}")
            self.asking[photo_id] = task

            def done(finished: asyncio.Task) -> None:
                self.asking.pop(photo_id, None)
                if not finished.cancelled():
                    finished.exception()             # looked at here, so a failure nobody waited for is not logged as lost

            task.add_done_callback(done)
        return await asyncio.shield(task)

    def _ai_trouble(self, who: str, err: BaseException) -> core.BinError:
        if not self.ai_warned:                                           # once per start, so the log does not fill up
            self.ai_warned = True
            _LOGGER.warning("The photo AI %s did not answer (%s: %s)", who, type(err).__name__, err)
        return core.BinError("ai_failed", AI_FAILED)

    async def _ask_ha_ai(self, photo_id: str) -> dict:
        """Ask an AI that is set up in Home Assistant (its "AI Task" part). The photo goes along as an attachment,
        which Home Assistant fetches through this add-on's media source (media_source.py)."""
        if not core.valid_photo_id(photo_id) or not await self.hass.async_add_executor_job((self.photo_dir / photo_id).is_file):
            raise core.BinError("bad_photo", "That photo was not found.")
        attachment = {"media_content_id": f"media-source://{DOMAIN}/{photo_id}", "media_content_type": CONTENT_TYPES[photo_id.rsplit(".", 1)[1]]}
        try:
            from homeassistant.components import ai_task     # loaded only for this choice: older Home Assistants do not have it

            async with self.ai_lock:
                async with asyncio.timeout(self.ai["timeout"]):          # waiting for a turn does not count
                    result = await ai_task.async_generate_data(
                        self.hass, task_name=f"{TITLE} photo", entity_id=self.ai["entity"], instructions=core.AI_PROMPT,
                        structure=AI_STRUCTURE, attachments=[attachment])
        except (TimeoutError, ImportError, HomeAssistantError, aiohttp.ClientError, ValueError, TypeError, KeyError, AttributeError) as err:
            # whatever goes wrong inside the other integration counts as "did not answer"
            raise self._ai_trouble(self.ai["entity"], err) from None
        return core.clean_suggestion(result.data)

    async def _ask_ai(self, photo_id: str) -> dict:
        if self.ai["kind"] == core.AI_TASK:
            return await self._ask_ha_ai(photo_id)
        data = None
        if core.valid_photo_id(photo_id):
            try:
                data = await self.hass.async_add_executor_job((self.photo_dir / photo_id).read_bytes)
            except OSError:
                data = None
        if data is None:
            raise core.BinError("bad_photo", "That photo was not found.")
        body = core.ai_request(self.ai["model"], base64.b64encode(data).decode())
        try:
            async with self.ai_lock:
                async with asyncio.timeout(self.ai["timeout"]):          # waiting for a turn does not count
                    async with async_get_clientsession(self.hass).post(self.ai["url"].rstrip("/") + "/api/chat", json=body) as resp:
                        if resp.status != 200:
                            raise aiohttp.ClientError(f"answer {resp.status}")
                        reply = await net.json_capped(resp, net.AI_ANSWER_MAX)
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            raise self._ai_trouble("at " + self.ai["url"], err) from None
        message = reply.get("message") if isinstance(reply, dict) else None
        return core.clean_suggestion(message.get("content") if isinstance(message, dict) else None)

    async def name_later(self, photo_id: str) -> None:
        """A bin was saved with a photo and no name: when the AI has looked at the photo, its name goes on the bin,
        unless someone gave the bin a name in the meantime."""
        try:
            suggestion = await self.suggestion(photo_id)
        except core.BinError:
            return
        if core.apply_auto_name(self.data, photo_id, suggestion["name"], dt_util.now().isoformat(timespec="seconds")):
            await self.async_save()


def _raster_page(data: bytes, info: dict, plan: dict, paper: str) -> bytes:
    """A PNG label page as the PWG raster file for the printer. Not run in the event loop: it reads every dot."""
    from PIL import Image          # one of Home Assistant's own parts; only loaded for printers that need raster pages

    try:
        with Image.open(io.BytesIO(data)) as picture:
            if picture.format != "PNG" or picture.size != (info["width"], info["height"]):
                raise ValueError("not the picture its header says it is")
            gray = picture.convert("L").tobytes()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as err:
        raise core.BinError("bad_page", "That page could not be read. Reload the page and try again.") from err
    return core.pwg_raster(gray, info["width"], info["height"], plan["out_dpi"], paper, plan["scale"], plan["colors"])


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """The parts Home Assistant cannot take back are added here, once. They answer "not set up" until
    async_setup_entry has run, and again after the add-on is removed."""
    hass.data.setdefault(LISTENERS, set())
    for command in (ws_list, ws_save, ws_delete, ws_subscribe, ws_suggest, ws_print_info):
        websocket_api.async_register_command(hass, command)
    for view in (PhotoUploadView, PhotoView, PrintView, BackupView, RestoreView):
        hass.http.register_view(view(hass))
    await hass.http.async_register_static_paths(
        [StaticPathConfig("/storage_bins_static", str(Path(__file__).parent / "frontend"), False)]
    )
    if DOMAIN in config:                 # an older version's settings lines: take them over (once) and say they can go
        ir.async_create_issue(hass, DOMAIN, YAML_ISSUE, is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key=YAML_ISSUE)
        hass.async_create_task(
            hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_IMPORT}, data=dict(config[DOMAIN] or {}))
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, YAML_ISSUE)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Start with the settings from the settings screens. Runs again whenever they are changed."""
    store = Store(hass, 1, DOMAIN)
    loaded = await store.async_load()    # None on a new install, and when Home Assistant set a damaged list file aside
    data = loaded or core.new_data()
    photo_dir = Path(hass.config.path("storage_bins_photos"))
    await hass.async_add_executor_job(lambda: photo_dir.mkdir(exist_ok=True))
    bins = Bins(hass, store, data, photo_dir, core.clean_options(dict(entry.options)), hass.data[LISTENERS], bool(loaded))
    hass.data[DOMAIN] = bins

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name="storage-bins-panel",
        sidebar_title=bins.title,
        sidebar_icon="mdi:package-variant-closed",
        module_url=f"/storage_bins_static/storage-bins-panel.js?v={VERSION}",
        embed_iframe=False,
        require_admin=False,
        config={"version": VERSION},
    )

    async def cleanup(_now=None) -> None:
        gone = await hass.async_add_executor_job(bins.remove_orphans)
        if gone:
            _LOGGER.info("Removed %s photo files that no bin uses", gone)

    await cleanup()
    entry.async_on_unload(async_track_time_interval(hass, cleanup, timedelta(hours=24)))
    entry.async_on_unload(entry.add_update_listener(_async_settings_changed))
    bins.notify()                        # pages left open over a change of settings ask again
    return True


async def _async_settings_changed(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop (the settings were changed, or the add-on was removed). The bins and photos stay where they are."""
    bins: Bins | None = hass.data.pop(DOMAIN, None)
    frontend.async_remove_panel(hass, PANEL_URL)
    if bins is not None:
        for task in list(bins.asking.values()):
            task.cancel()
    return True


def _bins(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> Bins | None:
    """The running add-on for someone who may use it; otherwise the reason is sent and None comes back."""
    bins: Bins | None = hass.data.get(DOMAIN)
    if bins is None:
        connection.send_error(msg["id"], "not_loaded", NOT_LOADED)
        return None
    if not bins.allowed(connection.user):
        connection.send_error(msg["id"], "not_allowed", NOT_ALLOWED)
        return None
    return bins


def _limits() -> dict:
    return {"name": core.NAME_MAX, "location": core.LOCATION_MAX, "contents": core.CONTENTS_MAX,
            "photos": core.MAX_PHOTOS_PER_BIN, "bins": core.MAX_BINS, "number": core.MAX_NUMBER}


@websocket_api.websocket_command({vol.Required("type"): "storage_bins/list"})
@callback
def ws_list(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    bins = _bins(hass, connection, msg)
    if bins is None:
        return
    connection.send_result(msg["id"], {
        "bins": core.list_bins(bins.data), "locations": core.locations(bins.data),
        "next_number": core.next_number(bins.data), "limits": _limits(), "user": connection.user.name,
        "ai": bins.ai is not None,
        "admin": bool(connection.user.is_admin),      # may save a backup and put one back
        "printer": (bins.printer_target() or {}).get("name"),
        "paper": bins.paper,
        "title": bins.title,
    })


@websocket_api.websocket_command({vol.Required("type"): "storage_bins/print_info"})
@websocket_api.async_response
async def ws_print_info(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Asked when someone taps Print: which picture the page has to draw for the house printer. The printer is
    asked what it takes, so a printer that is off is noticed before any page is drawn."""
    bins = _bins(hass, connection, msg)
    if bins is None:
        return
    target = bins.printer_target()
    if target is None:
        connection.send_error(msg["id"], "no_printer", "Printing on the house printer is not set up.")
        return
    try:
        plan = await bins.print_plan(target, fresh=True)
    except core.BinError as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    width, height = core.page_dots(bins.paper, plan["dpi"])
    connection.send_result(msg["id"], {"picture": CONTENT_TYPES[plan["picture"]], "dpi": plan["dpi"], "width": width, "height": height,
                                       "paper": bins.paper})


@websocket_api.websocket_command({
    vol.Required("type"): "storage_bins/save", vol.Required("bin"): dict,
    vol.Optional("auto_name", default=False): bool,       # the page asks for the photo's name to be added when it comes
})
@websocket_api.async_response
async def ws_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    bins = _bins(hass, connection, msg)
    if bins is None:
        return
    payload = msg["bin"]
    known = await hass.async_add_executor_job(bins.photo_names)
    original = payload.get("original_number")
    before = bins.data["bins"].get(str(original), {}) if isinstance(original, int) else {}
    old_photos = list(before.get("photos", []))
    try:
        saved = core.save_bin(bins.data, payload, connection.user.name, dt_util.now().isoformat(timespec="seconds"), known)
    except core.BinError as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    await bins.async_save()
    dropped = [pid for pid in old_photos if pid not in saved["photos"]]
    if dropped:
        await hass.async_add_executor_job(bins.remove_photos, dropped)
    if msg["auto_name"] and bins.ai is not None and not saved["name"] and saved["photos"]:
        hass.async_create_background_task(bins.name_later(saved["photos"][0]), "storage_bins name later")
    connection.send_result(msg["id"], {"bin": dict(saved)})


@websocket_api.websocket_command({vol.Required("type"): "storage_bins/delete", vol.Required("number"): int})
@websocket_api.async_response
async def ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    bins = _bins(hass, connection, msg)
    if bins is None:
        return
    try:
        removed = core.delete_bin(bins.data, msg["number"])
    except core.BinError as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    await bins.async_save()
    await hass.async_add_executor_job(bins.remove_photos, removed.get("photos", []))
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command({vol.Required("type"): "storage_bins/subscribe"})
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    bins = _bins(hass, connection, msg)
    if bins is None:
        return

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], {"changed": True}))

    listeners: set = hass.data[LISTENERS]
    listeners.add(send)
    connection.subscriptions[msg["id"]] = lambda: listeners.discard(send)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "storage_bins/suggest", vol.Required("photo"): str})
@websocket_api.async_response
async def ws_suggest(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> None:
    """Show one uploaded photo to the picture-reading model and give back a suggested name and list."""
    bins = _bins(hass, connection, msg)
    if bins is None:
        return
    if bins.ai is None:
        connection.send_error(msg["id"], "ai_off", "Photo suggestions are not switched on.")
        return
    try:
        suggestion = await bins.suggestion(msg["photo"])
    except core.BinError as err:
        connection.send_error(msg["id"], err.code, str(err))
        return
    connection.send_result(msg["id"], suggestion)


class PhotoUploadView(HomeAssistantView):
    """Take one picture as the request body. Needs a login."""

    url = "/api/storage_bins/photo"
    name = "api:storage_bins:photo_upload"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        bins: Bins | None = self.hass.data.get(DOMAIN)
        if bins is None:
            return web.Response(status=503, text=NOT_LOADED)
        if not bins.allowed(request.get("hass_user")):
            return web.Response(status=403, text=NOT_ALLOWED)
        thumb_for = request.query.get("thumb_for")
        limit = MAX_THUMB_BYTES if thumb_for else MAX_PHOTO_BYTES
        data = bytearray()
        seen = 0
        async for chunk in request.content.iter_chunked(65536):       # read it all, keep only what fits
            seen += len(chunk)
            if seen <= limit:
                data += chunk
        if seen > limit:
            return web.Response(status=413, text="That picture is too big.")
        ext = core.sniff_image(bytes(data))
        if ext is None or (thumb_for and ext != "jpg"):
            return web.Response(status=415, text="That file is not a picture.")
        names = await bins.hass.async_add_executor_job(bins.photo_names)
        if thumb_for:
            if not core.valid_photo_id(thumb_for) or thumb_for not in names:
                return web.Response(status=400, text="That photo was not found.")
            photo_id, file_name = thumb_for, core.thumb_name(thumb_for)
        else:
            if len(names) >= MAX_PHOTO_FILES:
                return web.Response(status=507, text="The photo folder is full.")
            photo_id = file_name = f"{secrets.token_hex(8)}.{ext}"
        await bins.hass.async_add_executor_job((bins.photo_dir / file_name).write_bytes, bytes(data))
        return self.json({"id": photo_id})


class PrintView(HomeAssistantView):
    """Take one label page (a picture drawn by the page, as ws_print_info asked for it) as the request body and pass
    it on to the house printer in the kind of file that printer takes. Needs a login."""

    url = "/api/storage_bins/print"
    name = "api:storage_bins:print"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        bins: Bins | None = self.hass.data.get(DOMAIN)
        if bins is None:
            return web.Response(status=503, text=NOT_LOADED)
        user = request.get("hass_user")
        if not bins.allowed(user):
            return web.Response(status=403, text=NOT_ALLOWED)
        target = bins.printer_target()
        if target is None:
            return web.Response(status=503, text="Printing on the house printer is not set up.")
        data = bytearray()
        seen = 0
        async for chunk in request.content.iter_chunked(65536):       # read it all, keep only what fits
            seen += len(chunk)
            if seen <= MAX_PHOTO_BYTES:
                data += chunk
        if seen > MAX_PHOTO_BYTES:
            return web.Response(status=413, text="That page is too big.")
        try:
            plan = await bins.print_plan(target)
        except core.BinError as err:
            return web.Response(status=502, text=str(err))
        data = bytes(data)
        info = core.picture_info(data)
        if info is None or info["kind"] != plan["picture"]:
            return web.Response(status=415, text="That page is not a JPEG picture." if plan["picture"] == "jpg"
                                else "That page is not the kind of picture this printer needs. Reload the page and try again.")
        if (info["width"], info["height"]) != core.page_dots(bins.paper, plan["dpi"]):
            return web.Response(status=400, text="That page is not the size of the paper. Reload the page and try again.")
        try:
            page, pages = int(request.query.get("page", "1")), int(request.query.get("pages", "1"))
        except ValueError:
            page = pages = 0
        if not 1 <= page <= pages <= 99:
            return web.Response(status=400, text="That page number is not valid.")
        if not core.take_print_slot(bins.print_times, time.time()):
            return web.Response(status=429, text="That is a lot of pages in a short time. Wait a few minutes and try again.")
        try:
            document = await bins.page_document(data, info, plan)
        except core.BinError as err:
            return web.Response(status=415, text=str(err))
        body = core.ipp_job_request(core.IPP_PRINT_JOB, target["uri"], user.name, f"{bins.title} labels, page {page} of {pages}",
                                    document, plan["format"], bins.paper)
        try:
            async with bins.print_lock:
                async with asyncio.timeout(PRINT_TIMEOUT):
                    session = async_get_clientsession(bins.hass, target["verify_ssl"])
                    async with session.post(target["post"], data=body, headers={"Content-Type": "application/ipp"}) as resp:
                        if resp.status != 200:
                            raise aiohttp.ClientError(f"answer {resp.status}")
                        answer = await net.read_capped(resp, net.PRINTER_ANSWER_MAX)
            result = core.ipp_result(answer)
        except (TimeoutError, aiohttp.ClientError, core.BinError) as err:
            _LOGGER.warning("The printer at %s did not take a label page (%s: %s)", target["post"], type(err).__name__, err)
            bins.plans.pop(target["uri"], None)
            return web.Response(status=502, text=PRINTER_DOWN)
        if not result["ok"]:
            bins.plans.pop(target["uri"], None)                      # ask it again next time: it may want another kind of file
            _LOGGER.warning("The printer refused a label page (status 0x%04x)", result["status"])
            return web.Response(status=502, text="The printer did not take the page. Look at the printer: it may be out of paper or show an error.")
        return self.json({"job": result["job_id"]})


class PhotoView(HomeAssistantView):
    """Give one picture back. Needs a login."""

    url = "/api/storage_bins/photo/{photo_id}"
    name = "api:storage_bins:photo"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, photo_id: str) -> web.StreamResponse:
        bins: Bins | None = self.hass.data.get(DOMAIN)
        if bins is None:
            return web.Response(status=503, text=NOT_LOADED)
        if not bins.allowed(request.get("hass_user")):
            return web.Response(status=403, text=NOT_ALLOWED)
        if not core.valid_photo_id(photo_id):
            return web.Response(status=404)
        names = await bins.hass.async_add_executor_job(bins.photo_names)
        file_name = photo_id
        if request.query.get("thumb") and core.thumb_name(photo_id) in names:
            file_name = core.thumb_name(photo_id)
        if file_name not in names:
            return web.Response(status=404)
        return web.FileResponse(bins.photo_dir / file_name, headers={
            "Content-Type": CONTENT_TYPES[file_name.rsplit(".", 1)[1]],
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        })


def _temp_file() -> str:
    handle, path = tempfile.mkstemp(suffix=".zip", prefix="bin_there_")
    os.close(handle)
    return path


def _remove_file(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _backup_access(hass: HomeAssistant, request: web.Request) -> tuple[Bins | None, web.Response | None]:
    """The running add-on, for an administrator who may use the page; otherwise the answer that says why not."""
    bins: Bins | None = hass.data.get(DOMAIN)
    if bins is None:
        return None, web.Response(status=503, text=NOT_LOADED)
    user = request.get("hass_user")
    if not bins.allowed(user):
        return None, web.Response(status=403, text=NOT_ALLOWED)
    if not user.is_admin:
        return None, web.Response(status=403, text=ADMIN_ONLY)
    return bins, None


class BackupView(HomeAssistantView):
    """Give every bin and photo back as one zip file (core.write_backup). Needs an administrator's login."""

    url = "/api/storage_bins/backup"
    name = "api:storage_bins:backup"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.StreamResponse:
        bins, refused = _backup_access(self.hass, request)
        if bins is None:
            return refused
        job = self.hass.async_add_executor_job
        made = dt_util.now()
        path = await job(_temp_file)
        try:
            try:
                async with bins.backup_lock:
                    snapshot = json.loads(json.dumps(bins.data))       # the list as it is now; it may change while the file is written
                    await job(core.write_backup, path, snapshot, str(bins.photo_dir), made.isoformat(timespec="seconds"), bins.title)
                size = await job(os.path.getsize, path)
                source = await job(open, path, "rb")
            except OSError as err:
                _LOGGER.warning("The backup file could not be made (%s: %s)", type(err).__name__, err)
                return web.Response(status=507, text=BACKUP_FAILED)
            try:
                response = web.StreamResponse(headers={
                    "Content-Type": "application/zip",
                    "Content-Disposition": f'attachment; filename="bin-there-backup-{made:%Y-%m-%d}.zip"',
                    "Content-Length": str(size),
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                })
                await response.prepare(request)
                while chunk := await job(source.read, 1024 * 1024):
                    await response.write(chunk)
                await response.write_eof()
                return response
            finally:
                await job(source.close)
        finally:
            await job(_remove_file, path)


class RestoreView(HomeAssistantView):
    """Take a backup file as the request body and replace every bin and photo with what is in it. The file is looked
    at first (core.check_backup); a file that is not right changes nothing. Needs an administrator's login."""

    url = "/api/storage_bins/restore"
    name = "api:storage_bins:restore"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        bins, refused = _backup_access(self.hass, request)
        if bins is None:
            return refused
        if (request.content_length or 0) > core.MAX_BACKUP_BYTES:
            return web.Response(status=413, text=RESTORE_TOO_BIG)
        job = self.hass.async_add_executor_job
        async with bins.backup_lock:
            path = await job(_temp_file)
            try:
                seen = 0
                target = await job(open, path, "wb")
                try:
                    async for chunk in request.content.iter_chunked(1024 * 1024):   # read it all, keep only what fits
                        seen += len(chunk)
                        if seen <= core.MAX_BACKUP_BYTES:
                            await job(target.write, chunk)
                finally:
                    await job(target.close)
                if seen > core.MAX_BACKUP_BYTES:
                    return web.Response(status=413, text=RESTORE_TOO_BIG)
                plan = await job(core.check_backup, path)
                await job(core.unpack_photos, path, plan["files"], str(bins.photo_dir))
            except core.BinError as err:
                return web.Response(status=400, text=str(err))
            except OSError as err:
                _LOGGER.warning("A backup could not be put back (%s: %s)", type(err).__name__, err)
                return web.Response(status=507, text=RESTORE_FAILED)
            finally:
                await job(_remove_file, path)
            if self.hass.data.get(DOMAIN) is not bins:               # the settings were changed in the meantime
                return web.Response(status=503, text="The settings were changed just now. Nothing was changed; try again.")
            old = [pid for b in bins.data["bins"].values() for pid in b.get("photos", [])]
            bins.data["bins"] = plan["bins"]
            bins.list_loaded = True
            await bins.async_save()
            await job(bins.remove_photos, old)                       # the pictures of the bins that were replaced
        _LOGGER.info("A backup was put back by %s: %s bins, %s photos", request["hass_user"].name, len(plan["bins"]), plan["photos"])
        return self.json({"bins": len(plan["bins"]), "photos": plan["photos"], "missing_photos": plan["missing_photos"],
                          "skipped_bins": plan["skipped_bins"]})
