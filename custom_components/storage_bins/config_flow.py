"""The settings screens: Settings > Devices & services > Add integration > Bin There, and its settings button.

Three screens, the same for adding it and for changing it later:
  1. who may not use it, names from photos (off / an Ollama server), the house printer (none / one Home Assistant
     knows / another one);
  2. the Ollama server and model, shown only when names from photos are switched on;
  3. the printer's address and name, shown only when "another printer" is picked.
What comes out is tidied by core.clean_options and kept by Home Assistant as the entry's options.
The storage_bins: lines that older versions needed in configuration.yaml arrive here once (async_step_import).
"""
from __future__ import annotations

import asyncio

import aiohttp

try:
    import probatio as vol
except ImportError:                      # Home Assistant from before it changed its checking library
    import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import core, net
from .const import DOMAIN, TITLE

AI_CHECK_TIMEOUT = 10                    # seconds to wait for the Ollama server's list of models


def known_printers(hass) -> list[tuple[str, str]]:
    """(choice, name) for each printer that Home Assistant's own IPP integration knows."""
    return [
        (core.PRINTER_ENTRY + entry.entry_id, core.printer_title(entry.title) or "Printer")
        for entry in hass.config_entries.async_entries("ipp")
        if entry.data.get("host")
    ]


def _suggest(value):
    return {"suggested_value": value} if value not in (None, "") else None


class _Screens:
    """The screens themselves. The two classes below say where they start and what happens with the result."""

    _raw: dict
    _ai_done = False
    _printer_done = False

    def _finish(self, options: dict):
        raise NotImplementedError

    async def _first(self, step_id: str, user_input: dict | None, current: dict):
        paper = core.paper_of(current, self.hass.config.country)
        errors: dict[str, str] = {}
        if user_input is not None:
            self._raw = {**current, "blocked_users": user_input.get("blocked_users") or [],
                         "ai": user_input["ai"], "printer": user_input["printer"], "paper": user_input.get("paper") or paper,
                         "sidebar_name": user_input.get("sidebar_name") or ""}
            if self._raw["printer"] != current["printer"]:           # another printer: the old one's address and name go
                self._raw.pop("printer_url", None)
                self._raw.pop("printer_name", None)
            if self._raw["ai"] == core.AI_TASK and not self._vision_ais():
                errors = {"ai": "no_ai_task"}
            else:
                return await self._next()
            current = self._raw

        users = await self.hass.auth.async_get_users()
        people = {u.name for u in users if u.name and not u.system_generated and u.is_active} | set(current["blocked_users"])
        printers = [(core.PRINTER_NONE, "No house printer"), *known_printers(self.hass),
                    (core.PRINTER_CUSTOM, "Another printer (type its address)")]
        printer = current["printer"] if current["printer"] in {value for value, _ in printers} else core.PRINTER_NONE
        schema = vol.Schema({
            vol.Optional("blocked_users", description=_suggest(current["blocked_users"])): selector.SelectSelector(
                selector.SelectSelectorConfig(options=sorted(people, key=str.lower), multiple=True, custom_value=True,
                                              mode=selector.SelectSelectorMode.DROPDOWN)),
            vol.Required("ai", default=current["ai"]): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[selector.SelectOptionDict(value=core.AI_OFF, label="Off"),
                         selector.SelectOptionDict(value=core.AI_TASK, label="On, with an AI that is set up in Home Assistant"),
                         selector.SelectOptionDict(value=core.AI_OLLAMA, label="On, with my Ollama server")],
                mode=selector.SelectSelectorMode.LIST)),
            vol.Required("printer", default=printer): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[selector.SelectOptionDict(value=value, label=label) for value, label in printers],
                mode=selector.SelectSelectorMode.LIST)),
            vol.Required("paper", default=paper): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[selector.SelectOptionDict(value="letter", label="Letter (8.5 × 11 inch)"),
                         selector.SelectOptionDict(value="a4", label="A4 (210 × 297 mm)")],
                mode=selector.SelectSelectorMode.LIST)),
            vol.Optional("sidebar_name", description=_suggest(core.sidebar_name(current))): selector.TextSelector(),
        })
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    def _vision_ais(self) -> dict[str, str]:
        """The AIs set up in Home Assistant that can be handed a picture: {entity id: name}."""
        return {state.entity_id: state.name for state in self.hass.states.async_all("ai_task")
                if core.ai_task_fits(state.attributes.get("supported_features"))}

    async def _next(self):
        if self._raw["ai"] == core.AI_OLLAMA and not self._ai_done:
            return await self.async_step_ai()
        if self._raw["ai"] == core.AI_TASK and not self._ai_done:
            return await self.async_step_ai_task()
        if self._raw["printer"] == core.PRINTER_CUSTOM and not self._printer_done:
            return await self.async_step_printer()
        return self._finish(core.clean_options(self._raw))

    async def async_step_ai(self, user_input: dict | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._check_ai(user_input)
            if not errors:
                self._raw.update(user_input)
                self._ai_done = True
                return await self._next()
        shown = user_input or self._raw
        schema = vol.Schema({
            vol.Required("ai_url", description=_suggest(shown.get("ai_url"))): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.URL)),
            vol.Required("ai_model", description=_suggest(shown.get("ai_model"))): selector.TextSelector(),
            vol.Required("ai_timeout", default=shown.get("ai_timeout") or core.AI_TIMEOUT_DEFAULT): selector.NumberSelector(
                selector.NumberSelectorConfig(min=core.AI_TIMEOUT_MIN, max=core.AI_TIMEOUT_MAX, step=1, unit_of_measurement="seconds",
                                              mode=selector.NumberSelectorMode.BOX)),
        })
        return self.async_show_form(step_id="ai", data_schema=schema, errors=errors)

    async def async_step_ai_task(self, user_input: dict | None = None):
        ais, errors = self._vision_ais(), {}
        if user_input is not None:
            if user_input.get("ai_entity") in ais:
                self._raw.update(user_input)
                self._ai_done = True
                return await self._next()
            errors = {"ai_entity": "no_ai_task"}
        shown = user_input or self._raw
        picked = shown.get("ai_entity") if shown.get("ai_entity") in ais else next(iter(ais), None)
        schema = vol.Schema({
            vol.Required("ai_entity", **({"default": picked} if picked else {})): selector.SelectSelector(selector.SelectSelectorConfig(
                options=[selector.SelectOptionDict(value=entity, label=name) for entity, name in sorted(ais.items(), key=lambda kv: kv[1].lower())],
                mode=selector.SelectSelectorMode.LIST)),
            vol.Required("ai_timeout", default=shown.get("ai_timeout") or core.AI_TIMEOUT_DEFAULT): selector.NumberSelector(
                selector.NumberSelectorConfig(min=core.AI_TIMEOUT_MIN, max=core.AI_TIMEOUT_MAX, step=1, unit_of_measurement="seconds",
                                              mode=selector.NumberSelectorMode.BOX)),
        })
        return self.async_show_form(step_id="ai_task", data_schema=schema, errors=errors)

    async def _check_ai(self, user_input: dict) -> dict[str, str]:
        """Ask the server for its list of models, so a wrong address or model name shows now and not at the first photo."""
        url = str(user_input.get("ai_url") or "").strip().rstrip("/")
        if not core.valid_http_url(url):
            return {"ai_url": "bad_address"}
        try:
            async with asyncio.timeout(AI_CHECK_TIMEOUT):
                async with async_get_clientsession(self.hass).get(url + "/api/tags") as resp:
                    if resp.status != 200:
                        raise aiohttp.ClientError(f"answer {resp.status}")
                    reply = await net.json_capped(resp, net.MODEL_LIST_MAX)
        except (TimeoutError, aiohttp.ClientError, ValueError):
            return {"ai_url": "cannot_connect"}
        models = reply.get("models") if isinstance(reply, dict) else None
        names = [m.get(key) for m in models or [] if isinstance(m, dict) for key in ("name", "model")]
        if not core.ai_model_listed(user_input.get("ai_model"), names):
            return {"ai_model": "model_not_found"}
        return {}

    async def async_step_printer(self, user_input: dict | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                core.printer_address_from_url(str(user_input.get("printer_url") or "").strip())
            except core.BinError:
                errors = {"printer_url": "bad_printer"}
            else:
                self._raw.update(printer_url=user_input.get("printer_url"), printer_name=user_input.get("printer_name"))
                self._printer_done = True
                return await self._next()
        shown = user_input or self._raw
        schema = vol.Schema({
            vol.Required("printer_url", description=_suggest(shown.get("printer_url"))): selector.TextSelector(),
            vol.Optional("printer_name", description=_suggest(shown.get("printer_name"))): selector.TextSelector(),
        })
        return self.async_show_form(step_id="printer", data_schema=schema, errors=errors)


class HomeInventoryConfigFlow(_Screens, ConfigFlow, domain=DOMAIN):
    """Adding it (once: there is one inventory per Home Assistant)."""

    VERSION = 1

    def __init__(self) -> None:
        self._raw = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HomeInventoryOptionsFlow()

    async def async_step_user(self, user_input: dict | None = None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self._first("user", user_input, core.default_options())

    async def async_step_import(self, conf: dict):
        """The storage_bins: lines of an older version in configuration.yaml, taken over once."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        first = next((choice[len(core.PRINTER_ENTRY):] for choice, _ in known_printers(self.hass)), None)
        return self.async_create_entry(title=TITLE, data={}, options=core.options_from_yaml(conf, first))

    def _finish(self, options: dict):
        return self.async_create_entry(title=TITLE, data={}, options=options)


class HomeInventoryOptionsFlow(_Screens, OptionsFlow):
    """Changing it later, with the settings button. The add-on starts again by itself with the new settings."""

    def __init__(self) -> None:
        self._raw = {}

    async def async_step_init(self, user_input: dict | None = None):
        return await self._first("init", user_input, core.clean_options(dict(self.config_entry.options)))

    def _finish(self, options: dict):
        return self.async_create_entry(title="", data=options)
