"""Set up from the UI: the HA Youtube server's address, then one speaker per entity.

The config entry is one server, checked through its /health. Each speaker is a subentry: a name
for the entity and the media_player it plays on. A YAML platform entry is imported once into the
same shape and keeps its entity id (see media_player.async_setup_platform).
"""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import slugify

from .const import CONF_KEY, CONF_SERVER, CONF_TARGET, DOMAIN, SUBENTRY_SPEAKER

HEALTH_TIMEOUT_S = 10


def normalized(url: str) -> str:
    return url.strip().rstrip("/")


async def server_answers(hass: HomeAssistant, url: str) -> bool:
    """True when `url` is an HA Youtube server: its /health says healthy."""
    try:
        async with async_get_clientsession(hass).get(
            url + "/health", timeout=aiohttp.ClientTimeout(total=HEALTH_TIMEOUT_S)
        ) as r:
            return r.status == 200 and (await r.json(content_type=None)).get("status") == "healthy"
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, AttributeError):
        return False


def _server_schema(default: str = "") -> vol.Schema:
    return vol.Schema({vol.Required(CONF_SERVER, default=default): selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.URL))})


class PytubePlayerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_SPEAKER: SpeakerFlow}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            url = normalized(user_input[CONF_SERVER])
            await self.async_set_unique_id(url)
            self._abort_if_unique_id_configured()
            if await server_answers(self.hass, url):
                return self.async_create_entry(title=url, data={CONF_SERVER: url})
            errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="user", data_schema=_server_schema(), errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            url = normalized(user_input[CONF_SERVER])
            if url != entry.data[CONF_SERVER]:
                self._async_abort_entries_match({CONF_SERVER: url})
            if await server_answers(self.hass, url):
                return self.async_update_reload_and_abort(entry, unique_id=url, title=url,
                                                          data_updates={CONF_SERVER: url})
            errors["base"] = "cannot_connect"
        return self.async_show_form(step_id="reconfigure", data_schema=_server_schema(entry.data[CONF_SERVER]),
                                    errors=errors)

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """A YAML speaker: its server's entry (made if missing) gains the speaker once."""
        url = normalized(import_data[CONF_SERVER])
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, url)
        speaker = {CONF_NAME: import_data[CONF_NAME], CONF_TARGET: import_data[CONF_TARGET],
                   CONF_KEY: slugify(import_data[CONF_NAME])}
        if entry is None:
            await self.async_set_unique_id(url)
            return self.async_create_entry(
                title=url, data={CONF_SERVER: url},
                subentries=[{"subentry_type": SUBENTRY_SPEAKER, "title": speaker[CONF_NAME],
                             "unique_id": speaker[CONF_KEY], "data": speaker}],
            )
        if not any(s.unique_id == speaker[CONF_KEY] for s in entry.subentries.values()):
            self.hass.config_entries.async_add_subentry(entry, ConfigSubentry(
                data=speaker, subentry_type=SUBENTRY_SPEAKER, title=speaker[CONF_NAME],
                unique_id=speaker[CONF_KEY]))
        return self.async_abort(reason="already_configured")


class SpeakerFlow(ConfigSubentryFlow):
    """Adds one speaker: a name for the new entity, and the media_player it plays on."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors = {}
        if user_input is not None:
            key = slugify(user_input[CONF_NAME])
            entry = self._get_entry()
            target = er.async_get(self.hass).async_get(user_input[CONF_TARGET])
            if not key:
                errors[CONF_NAME] = "invalid_name"
            elif any(s.unique_id == key for s in entry.subentries.values()):
                errors[CONF_NAME] = "name_taken"
            elif target is not None and target.platform == DOMAIN:
                errors[CONF_TARGET] = "target_is_pytube"
            else:
                return self.async_create_entry(title=user_input[CONF_NAME], unique_id=key,
                                               data={**user_input, CONF_KEY: key})
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Required(CONF_NAME): selector.TextSelector(),
                vol.Required(CONF_TARGET): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="media_player")),
            }), user_input),
            errors=errors,
        )
