"""Setting the integration up from the UI, and the one-time import of YAML speakers."""
import pytest

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "pytube_player"
SERVER = "http://pytube.test:114"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def healthy(aioclient_mock):
    aioclient_mock.get(SERVER + "/health", json={"status": "healthy", "cache_directory": "/c"})
    return aioclient_mock


def _entry(hass, *speakers):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERVER, data={"server": SERVER}, subentries_data=[
        {"subentry_type": "speaker", "title": name, "unique_id": key,
         "data": {"name": name, "target": target, "key": key}} for name, target, key in speakers])
    entry.add_to_hass(hass)
    return entry


async def test_a_server_that_answers_its_health_is_added(hass, healthy):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"server": SERVER + "/ "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"server": SERVER}
    assert result["result"].unique_id == SERVER


async def test_an_address_where_no_server_answers_is_refused(hass, aioclient_mock):
    aioclient_mock.get(SERVER + "/health", status=404)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"server": SERVER})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_a_server_already_added_is_not_added_twice(hass, healthy):
    _entry(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"server": SERVER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_the_servers_address_can_change(hass, aioclient_mock):
    moved = "http://moved.test:114"
    aioclient_mock.get(moved + "/health", json={"status": "healthy"})
    entry = _entry(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"server": moved})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"server": moved}
    assert entry.unique_id == moved


async def _add_speaker(hass, entry, name, target):
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "speaker"),
                                                             context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.subentries.async_configure(result["flow_id"], {"name": name, "target": target})


async def test_an_added_speaker_becomes_a_player_named_after_it(hass, healthy):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await _add_speaker(hass, entry, "Pytube Kitchen", "media_player.kitchen")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entity = er.async_get(hass).async_get("media_player.pytube_kitchen")
    assert entity is not None
    assert entity.unique_id == "pytube_player_pytube_kitchen"
    assert entity.config_subentry_id == next(iter(entry.subentries))


async def test_a_speaker_name_already_used_is_refused(hass, healthy):
    entry = _entry(hass, ("Pytube Kitchen", "media_player.kitchen", "pytube_kitchen"))
    result = await _add_speaker(hass, entry, "Pytube  kitchen", "media_player.other")
    assert result["errors"] == {"name": "name_taken"}


async def test_a_player_of_this_integration_is_not_a_speaker(hass, healthy):
    entry = _entry(hass, ("Pytube Kitchen", "media_player.kitchen", "pytube_kitchen"))
    assert await hass.config_entries.async_setup(entry.entry_id)
    result = await _add_speaker(hass, entry, "Loop", "media_player.pytube_kitchen")
    assert result["errors"] == {"target": "target_is_pytube"}


def _yaml(*speakers):
    return {"media_player": [{"platform": "pytube_player", "name": name, "target": target, "server": SERVER}
                             for name, target in speakers]}


async def test_yaml_speakers_are_imported_once_and_keep_their_entity_ids(hass, healthy):
    registry = er.async_get(hass)
    # As the YAML entities were registered before: no config entry, unique id from the name.
    registry.async_get_or_create("media_player", DOMAIN, "pytube_player_pytube_r1", suggested_object_id="pytube_r1")
    registry.async_get_or_create("media_player", DOMAIN, "pytube_player_pytube_mom", suggested_object_id="pytube_mom")

    assert await async_setup_component(hass, "media_player", _yaml(("Pytube R1", "media_player.r1"),
                                                                   ("Pytube Mom", "media_player.mom")))
    await hass.async_block_till_done()

    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.data == {"server": SERVER}
    assert sorted(s.title for s in entry.subentries.values()) == ["Pytube Mom", "Pytube R1"]
    for entity_id in ("media_player.pytube_r1", "media_player.pytube_mom"):
        assert registry.async_get(entity_id).config_entry_id == entry.entry_id
        assert hass.states.get(entity_id) is not None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "yaml_imported") is not None


async def test_importing_the_same_yaml_again_adds_nothing(hass, healthy):
    entry = _entry(hass, ("Pytube R1", "media_player.r1", "pytube_r1"))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_IMPORT},
        data={"name": "Pytube R1", "target": "media_player.r1", "server": SERVER + "/"})
    assert result["type"] is FlowResultType.ABORT
    assert len(entry.subentries) == 1
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
