"""The card reaches the dashboards by itself: a Lovelace resource whose version follows the file."""
import pytest

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.setup import async_setup_component

from custom_components import pytube_player

CARD = "/pytube_player/pytube-player-card.js"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _resources(hass):
    resources = hass.data[LOVELACE_DATA].resources
    await resources.async_get_info()
    return resources


async def test_the_card_is_added_as_a_resource(hass):
    assert await async_setup_component(hass, "lovelace", {})
    assert await async_setup_component(hass, "pytube_player", {})
    [item] = [i for i in (await _resources(hass)).async_items() if i["url"].startswith(CARD)]
    assert item["type"] == "module"
    assert item["url"].startswith(CARD + "?v=")


async def test_a_changed_card_gets_a_new_version_and_no_second_resource(hass, tmp_path, monkeypatch):
    assert await async_setup_component(hass, "lovelace", {})
    resources = await _resources(hass)
    await resources.async_create_item({"res_type": "module", "url": CARD + "?v=old"})
    card = tmp_path / "card.js"
    card.write_text("// changed")
    monkeypatch.setattr(pytube_player, "CARD_FILE", card)
    assert await async_setup_component(hass, "pytube_player", {})
    urls = [i["url"] for i in resources.async_items() if i["url"].startswith(CARD)]
    assert len(urls) == 1
    assert urls[0] != CARD + "?v=old"
