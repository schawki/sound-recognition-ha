import asyncio
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

import fake_service as fs
from custom_components.sound_recognition.const import DOMAIN

DATA = {CONF_HOST: "192.168.1.60", CONF_PORT: 8765, CONF_TOKEN: "tok"}
BARK, SMOKE = fs.CAT.get("Bark")["mid"], fs.CAT.get("Smoke detector, smoke alarm")["mid"]
BASE = {"classes": {"Bark": {"enabled": True}, "Smoke detector, smoke alarm": {"enabled": True}},
        "sources": [{"id": "kitchen", "name": "Kitchen", "type": "rtsp", "url": "rtsp://x/k"}]}


@pytest.fixture(autouse=True)
def fake_service():
    fs.reset(BASE)
    with patch("custom_components.sound_recognition.SoundRecClient", fs.FakeClient), \
         patch("custom_components.sound_recognition.config_flow.SoundRecClient", fs.FakeClient), \
         patch("custom_components.sound_recognition.updates.ServiceUpdate.async_check", return_value=None):   # never reach GitHub
        yield
    fs.STATE.stop.set()


async def setup_entry(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="192.168.1.60:8765", title="Sound Recognition")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def eid(hass, platform, entry, suffix):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{entry.entry_id}_{suffix}")


# ------------------------------------------------------------------------------------------------ config flow
async def test_user_flow_creates_entry(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.flow.async_configure(r["flow_id"], DATA)
    assert r["type"] is FlowResultType.CREATE_ENTRY and r["data"][CONF_HOST] == "192.168.1.60"


@pytest.mark.parametrize("down,token,error", [(True, "tok", "cannot_connect"), (False, "wrong", "invalid_auth")])
async def test_user_flow_errors(hass, down, token, error):
    fs.STATE.down = down
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], dict(DATA, token=token))
    assert r["type"] is FlowResultType.FORM and r["errors"]["base"] == error


# ------------------------------------------------------------------------------------------------ entities and live messages
async def test_entities_and_live_messages(hass):
    entry = await setup_entry(hass)
    reg = er.async_get(hass)
    bark = eid(hass, "binary_sensor", entry, f"kitchen_{BARK.strip('/').replace('/', '_')}")
    assert bark and hass.states.get(bark).state == "off"
    assert hass.states.get(bark).name.endswith("Bark")
    assert hass.states.get(eid(hass, "binary_sensor", entry, "kitchen_connection")).state == "on"
    assert float(hass.states.get(eid(hass, "sensor", entry, "kitchen_level")).state) == -42.5
    assert eid(hass, "sensor", entry, "advice") and eid(hass, "event", entry, "kitchen_event")

    handler = fs.STATE.handler
    assert handler is not None
    await handler({"type": "active", "source": "kitchen", "active_classes": [BARK]})
    await hass.async_block_till_done()
    assert hass.states.get(bark).state == "on"
    await handler({"type": "active", "source": "kitchen", "active_classes": []})
    await hass.async_block_till_done()
    assert hass.states.get(bark).state == "off"

    ev = eid(hass, "event", entry, "kitchen_event")
    await handler({"type": "detection", "id": "abc", "source": "kitchen", "mid": BARK, "class": "Bark", "name": "Bark", "score": 0.9,
                   "duration_s": 1.2, "level_dbfs": -20, "started_at": "2026-10-05T12:00:00+00:00", "clip_retention_days": 7})
    await hass.async_block_till_done()
    st = hass.states.get(ev)
    assert st.attributes["event_type"] == "detection" and st.attributes["class"] == "Bark" and st.attributes["score"] == 0.9
    await handler({"type": "clip_ready", "id": "abc", "source": "kitchen", "mid": BARK, "clip": "2026-10-05/abc.wav", "expires_at": "x"})
    await hass.async_block_till_done()
    st = hass.states.get(ev)
    assert st.attributes["event_type"] == "clip_ready" and "/api/sound_recognition/clip/" in st.attributes["clip_url"]

    await handler({"type": "source_state", "source": "kitchen", "state": "reconnecting", "error": "no audio"})
    await hass.async_block_till_done()
    assert hass.states.get(eid(hass, "binary_sensor", entry, "kitchen_connection")).state == "off"
    assert reg.async_get(bark).device_id


async def test_repairs_follow_the_advice(hass):
    fs.STATE.cfg["sources"][0]["clips"] = {"allowed": True}
    fs.STATE.cfg["classes"]["Shatter"] = {"enabled": True, "min_volume_dbfs": -30}     # gate too high for a safety class
    entry = await setup_entry(hass)
    issues = [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]
    assert any("volume" in (i.translation_placeholders or {}).get("message", "").lower() or "Kitchen" in (i.translation_placeholders or {}).get("source", "") for i in issues)
    n = len(issues)
    assert n >= 1
    fs.STATE.cfg["classes"]["Shatter"] = {"enabled": True}
    await entry.runtime_data.coordinator.async_refresh()
    issues2 = [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]
    assert len(issues2) < n
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN]


async def test_unavailable_service_retries(hass):
    fs.STATE.down = True
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="x")
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state.name == "SETUP_RETRY"


# ------------------------------------------------------------------------------------------------ options flow
async def test_options_flow_only_changes_the_address(hass):
    entry = await setup_entry(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "init"
    assert set(r["data_schema"].schema) == {CONF_HOST, CONF_PORT}                         # nothing else is set here: the panel does it
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_HOST: "192.168.1.60", CONF_PORT: 8765})
        assert r["type"] is FlowResultType.CREATE_ENTRY and not reload.called              # same address: nothing to reload
        r = await hass.config_entries.options.async_init(entry.entry_id)
        r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_HOST: "10.0.0.7", CONF_PORT: 9000})
        assert r["type"] is FlowResultType.CREATE_ENTRY and reload.called
    assert entry.data[CONF_HOST] == "10.0.0.7" and entry.data[CONF_PORT] == 9000 and entry.data[CONF_TOKEN] == "tok"
    assert entry.unique_id == "10.0.0.7:9000" and "10.0.0.7" in entry.title


async def test_options_flow_new_address_must_answer(hass):
    entry = await setup_entry(hass)
    fs.STATE.down = True
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_HOST: "10.0.0.7", CONF_PORT: 9000})
    assert r["type"] is FlowResultType.FORM and r["errors"]["base"] == "cannot_connect"
    assert entry.data[CONF_HOST] == "192.168.1.60"                                          # nothing changed


async def test_options_flow_refuses_an_address_already_configured(hass):
    entry = await setup_entry(hass)
    MockConfigEntry(domain=DOMAIN, data=dict(DATA, host="10.0.0.7"), unique_id="10.0.0.7:8765").add_to_hass(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_HOST: "10.0.0.7", CONF_PORT: 8765})
    assert r["type"] is FlowResultType.FORM and r["errors"]["base"] == "already_configured"


async def test_connection_command_never_gives_the_token(hass, hass_ws_client):
    await setup_entry(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "sound_recognition/connection"})
    r = await ws.receive_json()
    assert r["success"] and r["result"]["host"] == "192.168.1.60" and r["result"]["port"] == 8765 and r["result"]["connected"] is True
    assert "tok" not in str(r["result"]) and "token" not in r["result"]


# ------------------------------------------------------------------------------------------------ panel (WebSocket commands)
async def test_panel_commands(hass, hass_ws_client):
    entry = await setup_entry(hass)
    fs.STATE.events = [{"id": "e1", "ts": 1.0, "source": "kitchen", "mid": BARK, "class": "Bark", "score": 0.9, "clip": "kitchen/e1.wav"}]
    ws = await hass_ws_client(hass)

    async def call(**kw):
        await ws.send_json({"id": call.n, **kw})
        call.n += 1
        return await ws.receive_json()
    call.n = 1

    r = await call(type="sound_recognition/overview")
    assert r["success"] and r["result"]["entry_id"] == entry.entry_id and r["result"]["sources"][0]["id"] == "kitchen"
    assert r["result"]["config"]["api"]["token"] == "***" and r["result"]["language"] == "en"
    r = await call(type="sound_recognition/catalog", language="fr")
    assert r["success"] and len(r["result"]["classes"]) == 521
    r = await call(type="sound_recognition/events", source="kitchen")
    ev = r["result"]["events"][0]
    assert ev["clip_url"].startswith(f"/api/sound_recognition/clip/{entry.entry_id}/kitchen/e1.wav?authSig=")
    r = await call(type="sound_recognition/resolved", source="kitchen", mid=BARK)
    assert r["success"] and "threshold" in r["result"]
    r = await call(type="sound_recognition/recommendations", language="fr")
    assert r["success"] and [x["rule"] for x in r["result"]["recommendations"]] == ["set_environment", "set_area"]
    r = await call(type="sound_recognition/areas")
    assert r["success"] and r["result"]["areas"] == []
    r = await call(type="sound_recognition/openings")
    assert r["success"] and r["result"]["openings"] == []
    r = await call(type="sound_recognition/devices", area_id="salon")
    assert r["success"] and r["result"]["devices"] == []
    r = await call(type="sound_recognition/clips", source="salon", usage="animals", limit=20)
    assert r["success"] and r["result"]["total"] == 1 and r["result"]["clips"][0]["size"] == 32044 and "/api/sound_recognition/" in r["result"]["clips"][0]["clip_url"]
    assert fs.STATE.clip_calls[-1] == ("list", {"source": "salon", "mid": None, "usage": "animals", "since": None, "until": None, "feedback": None, "limit": 20, "offset": 0})
    r = await call(type="sound_recognition/clips_delete", filter={"usage": "animals"}, dry_run=True)
    assert r["success"] and r["result"] == {"count": 1, "bytes": 32044, "dry_run": True}
    assert fs.STATE.clip_calls[-1] == ("delete", {"ids": None, "filter": {"usage": "animals"}, "dry_run": True})
    assert (await call(type="sound_recognition/clips_delete", ids=["e1"]))["success"] and fs.STATE.clip_calls[-1][1]["ids"] == ["e1"]
    assert not (await call(type="sound_recognition/clips_delete"))["success"] and not (await call(type="sound_recognition/clips_delete", ids=[], filter={}))["success"]
    r = await call(type="sound_recognition/stats", hours=6)
    assert r["success"] and r["result"]["detections"]["total"] == 3 and len(r["result"]["detections"]["hourly"]) == 6
    assert not (await call(type="sound_recognition/stats", hours=0))["success"]
    r = await call(type="sound_recognition/event_feedback", event_id="e1", false=True)
    assert r["success"] and fs.STATE.feedback == {"e1": True}
    assert (await call(type="sound_recognition/event_feedback", event_id="e2", good=True))["success"] and fs.STATE.feedback["e2"] == "good:True"
    assert not (await call(type="sound_recognition/event_feedback", event_id="e2"))["success"]
    r = await call(type="sound_recognition/events_delete_clipless", filter={"source": "salon"}, dry_run=True)
    assert r["success"] and r["result"] == {"count": 4, "dry_run": True} and fs.STATE.clip_calls[-1] == ("clipless", {"filter": {"source": "salon"}, "dry_run": True})
    # validation is a dry run; a refused save reports the reasons and changes nothing
    cfg = (await call(type="sound_recognition/config"))["result"]
    bad = {**cfg, "sources": [{"id": "x", "type": "rtsp", "url": ""}]}
    r = await call(type="sound_recognition/config_validate", config=bad)
    assert r["success"] and any("url is required" in e for e in r["result"]["errors"])
    r = await call(type="sound_recognition/config_save", config=bad)
    assert not r["success"] and r["error"]["code"] == "invalid_config" and "url is required" in r["error"]["message"]
    assert len(fs.STATE.cfg["sources"]) == 1
    good = {**cfg, "advice": {"speech_target": "info"}}
    r = await call(type="sound_recognition/config_save", config=good)
    assert r["success"] and fs.STATE.cfg["advice"] == {"speech_target": "info"}
    assert fs.STATE.cfg["api"]["token"] == "tok"                      # masked token never overwrites the real one


async def test_panel_live_subscription_and_admin_only(hass, hass_ws_client, hass_read_only_access_token):
    entry = await setup_entry(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "sound_recognition/subscribe"})
    assert (await ws.receive_json())["success"]
    await fs.STATE.handler({"type": "clip_ready", "id": "e1", "source": "kitchen", "mid": BARK, "clip": "kitchen/e1.wav", "expires_at": "x"})
    msg = (await ws.receive_json())["event"]
    assert msg["type"] == "clip_ready" and msg["name"] and "authSig=" in msg["clip_url"]
    await fs.STATE.handler({"type": "active", "source": "kitchen", "active_classes": [BARK]})
    assert (await ws.receive_json())["event"]["active_classes"] == [BARK]
    # a non-admin user is refused
    ro = await hass_ws_client(hass, hass_read_only_access_token)
    await ro.send_json({"id": 1, "type": "sound_recognition/overview"})
    r = await ro.receive_json()
    assert not r["success"] and r["error"]["code"] == "unauthorized"
    assert entry.state.name == "LOADED"


# ------------------------------------------------------------------------------------------------ go2rtc stream picker
async def test_go2rtc_streams(hass, hass_ws_client):
    from custom_components.sound_recognition import go2rtc

    entry = await setup_entry(hass)
    ws = await hass_ws_client(hass)

    async def call(**kw):
        await ws.send_json({"id": call.n, "type": "sound_recognition/go2rtc_streams", **kw})
        call.n += 1
        return await ws.receive_json()
    call.n = 1

    r = await call()                                           # nothing configured yet
    assert r["success"] and r["result"] == {"configured": False, "url": "", "streams": []}

    async def fake_fetch(session, base):
        assert base == "http://192.168.1.5:1984"
        return go2rtc.parse_streams({"Salon": {}, "cuisine": {"producers": []}}, base)

    with patch("custom_components.sound_recognition.websocket_api.fetch_streams", fake_fetch):
        r = await call(url="192.168.1.5")                      # bare host: scheme and port are completed, and the address is remembered
        assert r["success"] and r["result"]["url"] == "http://192.168.1.5:1984"
        assert [s["name"] for s in r["result"]["streams"]] == ["cuisine", "Salon"]
        assert r["result"]["streams"][0]["url"] == "rtsp://192.168.1.5:8554/cuisine"
        assert entry.options["go2rtc_url"] == "http://192.168.1.5:1984"
        r = await call()                                       # later calls use the remembered address
        assert r["success"] and r["result"]["configured"] and len(r["result"]["streams"]) == 2

    async def broken(session, base):
        raise go2rtc.Go2RtcError("refused")

    with patch("custom_components.sound_recognition.websocket_api.fetch_streams", broken):
        r = await call(url="10.0.0.9:1985")
        assert not r["success"] and r["error"]["code"] == "go2rtc_unreachable" and "10.0.0.9:1985" in r["error"]["message"]
        assert entry.options["go2rtc_url"] == "http://192.168.1.5:1984"   # a failing address is not remembered
    r = await call(url="ftp://x")
    assert not r["success"] and r["error"]["code"] == "go2rtc_invalid"


def test_go2rtc_helpers():
    from custom_components.sound_recognition.go2rtc import Go2RtcError, normalize_url, rtsp_url

    assert normalize_url("frigate.local") == "http://frigate.local:1984"
    assert normalize_url(" https://h:1985/api/ ") == "https://h:1985"
    assert normalize_url("http://[fe80::1]") == "http://[fe80::1]:1984"
    assert rtsp_url("http://[fe80::1]:1984", "cam") == "rtsp://[fe80::1]:8554/cam"
    for bad in ("", "  ", "ftp://x", "http://"):
        with pytest.raises(Go2RtcError):
            normalize_url(bad)


@pytest.mark.allow_hosts(["127.0.0.1"])
async def test_go2rtc_fetch_against_a_real_server(socket_enabled):
    import aiohttp
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from custom_components.sound_recognition.go2rtc import Go2RtcError, fetch_streams

    async def streams(request):
        return web.json_response({"b_cam": {"producers": []}, "A_cam": {}})
    app = web.Application()
    app.router.add_get("/api/streams", streams)
    async with TestServer(app, host="127.0.0.1") as server, aiohttp.ClientSession() as session:
        base = f"http://127.0.0.1:{server.port}"
        got = await fetch_streams(session, base)
        assert [s["name"] for s in got] == ["A_cam", "b_cam"] and got[0]["url"] == "rtsp://127.0.0.1:8554/A_cam"
        with pytest.raises(Go2RtcError):
            await fetch_streams(session, f"http://127.0.0.1:{server.port + 1}")   # nothing listens there


async def test_panel_survives_reload_and_goes_with_the_last_entry(hass):
    from custom_components.sound_recognition import frontend

    entry = await setup_entry(hass)
    assert "sound-recognition" in hass.data["frontend_panels"]
    with patch.object(frontend, "async_remove_panel", wraps=frontend.async_remove_panel) as removed:
        assert await hass.config_entries.async_reload(entry.entry_id)    # every saved change reloads the entry
        await hass.async_block_till_done()
        removed.assert_not_called()                                      # removing it, even briefly, sends the browser to the home page
        assert "sound-recognition" in hass.data["frontend_panels"]
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        removed.assert_called_once()
    assert "sound-recognition" not in hass.data["frontend_panels"]


# ------------------------------------------------------------------------------------------------ stale entities
from custom_components.sound_recognition.repairs import issue_id as stale_issue_id


def stale_issue(hass, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, stale_issue_id(entry.entry_id))


async def make_stale(hass):
    """Sets up, then switches two sounds off and reloads (what every saved change does)."""
    entry = await setup_entry(hass)
    reg = er.async_get(hass)
    mid = lambda m: m.strip("/").replace("/", "_")
    bark = eid(hass, "binary_sensor", entry, f"kitchen_{mid(BARK)}")
    smoke = eid(hass, "binary_sensor", entry, f"kitchen_{mid(SMOKE)}")
    assert bark and smoke and stale_issue(hass, entry) is None
    fs.STATE.cfg["classes"]["Bark"] = {"enabled": False}
    fs.STATE.cfg["classes"]["Smoke detector, smoke alarm"] = {"enabled": False}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    return entry, reg, bark, smoke


async def run_fix(hass, hass_client, entry, action):
    http = await hass_client()
    resp = await http.post("/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": stale_issue_id(entry.entry_id)})
    flow = await resp.json()
    assert flow["step_id"] == "init" and flow["description_placeholders"]["count"] == "2"
    resp = await http.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={"action": action})
    assert (await resp.json())["type"] == "create_entry"


async def test_removed_sounds_raise_a_repair_instead_of_being_deleted(hass):
    entry, reg, bark, smoke = await make_stale(hass)
    assert reg.async_get(bark) and reg.async_get(smoke)                      # nothing is deleted behind the user's back
    issue = stale_issue(hass, entry)
    assert issue and issue.is_fixable and issue.translation_placeholders["count"] == "2"
    foreign = reg.async_get_or_create("binary_sensor", "other_integration", "kitchen_bark", suggested_object_id="not_ours")
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert reg.async_get(foreign.entity_id)                                  # not ours: never touched nor counted
    assert stale_issue(hass, entry).translation_placeholders["count"] == "2"


async def test_repair_remove(hass, hass_client):
    entry, reg, bark, smoke = await make_stale(hass)
    await run_fix(hass, hass_client, entry, "remove")
    assert reg.async_get(bark) is None and reg.async_get(smoke) is None
    assert stale_issue(hass, entry) is None
    assert eid(hass, "binary_sensor", entry, "kitchen_connection") and eid(hass, "sensor", entry, "advice")


async def test_repair_keep_is_not_asked_again(hass, hass_client):
    entry, reg, bark, smoke = await make_stale(hass)
    await run_fix(hass, hass_client, entry, "keep")
    assert reg.async_get(bark) and reg.async_get(smoke) and stale_issue(hass, entry) is None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert stale_issue(hass, entry) is None                                  # kept: no new question
    fs.STATE.cfg["sources"] = []                                             # something else goes away later: asked again, only about that
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    issue = stale_issue(hass, entry)
    assert issue and int(issue.translation_placeholders["count"]) >= 2
    assert reg.async_get(bark) and reg.async_get(smoke)


async def test_issue_goes_when_nothing_is_stale_and_on_unload(hass):
    entry, reg, bark, smoke = await make_stale(hass)
    assert stale_issue(hass, entry)
    fs.STATE.cfg["classes"]["Bark"] = {"enabled": True}
    fs.STATE.cfg["classes"]["Smoke detector, smoke alarm"] = {"enabled": True}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert stale_issue(hass, entry) is None                                  # the sounds are back: nothing to ask
    fs.STATE.cfg["classes"]["Bark"] = {"enabled": False}
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert stale_issue(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert stale_issue(hass, entry) is None


async def test_nothing_is_claimed_when_the_configuration_is_unreadable(hass):
    from custom_components.sound_recognition.helpers import expected_unique_ids
    from custom_components.sound_recognition.repairs import stale_entries
    entry = await setup_entry(hass)
    assert expected_unique_ids("e", {}, {}) == {"e_advice", "e_service_update"}                  # why an unreadable configuration must be refused
    coordinator = entry.runtime_data.coordinator
    assert stale_entries(hass, entry, {}, coordinator.index) == []
    assert stale_entries(hass, entry, coordinator.service_config, {}) == []


# ------------------------------------------------------------------------------------------------ service updates
from custom_components.sound_recognition import updates as upd  # noqa: E402


def test_release_helpers():
    assert upd.latest_tag(["v0.2.0", "v0.10.0", "v0.9.9", "main", "v1.0.0-rc1", "0.5.0"]) == "v0.10.0"
    assert upd.latest_tag(["main"]) is None and upd.parse_version("v1.2.3") == (1, 2, 3) and upd.parse_version("x") is None
    text = "# Changes\n\n## 0.2.0\n- a\n- b\n\n## 0.1.0\n- old\n"
    assert upd.changelog_section(text, "0.2.0") == "- a\n- b" and "Changes" in upd.changelog_section(text, "9.9.9")


async def test_update_entity_and_availability(hass):
    entry = await setup_entry(hass)
    up = entry.runtime_data.coordinator.updates
    ent = eid(hass, "update", entry, "service_update")
    st = hass.states.get(ent)
    assert st.state == "off" and st.attributes["installed_version"] == "0.2.0"
    up.latest = "v0.3.0"
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    st = hass.states.get(ent)
    assert st.state == "on" and st.attributes["latest_version"] == "0.3.0" and st.attributes["supported_features"] & 1   # INSTALL
    fs.STATE.update["capable"] = False
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not hass.states.get(ent).attributes["supported_features"] & 1


async def test_outdated_service_raises_repair(hass):
    fs.STATE.health_extra = {"api_level": 1}
    entry = await setup_entry(hass)
    iid = f"service_outdated_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, iid)
    fs.STATE.health_extra = {}
    await entry.runtime_data.coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, iid) is None


async def test_install_follows_update_and_notifies(hass):
    entry = await setup_entry(hass)
    coord = entry.runtime_data.coordinator
    coord.updates.latest = "v0.3.0"
    notes = []
    with patch.object(upd, "POLL_S", 0.01), \
         patch.object(upd.persistent_notification, "async_create", lambda h, msg, title=None, notification_id=None: notes.append(msg)):
        await hass.services.async_call("update", "install", {"entity_id": eid(hass, "update", entry, "service_update")}, blocking=True)
        assert coord.updates.installing and fs.STATE.update["state"] == "requested"
        fs.STATE.down = True                                    # the service restarts
        await asyncio.sleep(0.05)
        fs.STATE.down = False
        fs.STATE.update = {**fs.STATE.update, "state": "done", "message": "Updated", "updated": 123.0, "to": "v0.3.0"}
        for _ in range(100):
            await asyncio.sleep(0.02)
            if not coord.updates.installing:
                break
    await hass.async_block_till_done()
    assert not coord.updates.installing and len(notes) == 1 and "0.2.0" in notes[0] and "online" in notes[0]


async def test_install_failure_notifies_with_log(hass):
    entry = await setup_entry(hass)
    coord = entry.runtime_data.coordinator
    notes = []
    with patch.object(upd, "POLL_S", 0.01), \
         patch.object(upd.persistent_notification, "async_create", lambda h, msg, title=None, notification_id=None: notes.append(msg)):
        await coord.updates.async_start()
        fs.STATE.update = {**fs.STATE.update, "state": "failed", "message": "boom", "updated": 5.0, "log": "git said no"}
        for _ in range(100):
            await asyncio.sleep(0.02)
            if not coord.updates.installing:
                break
    assert len(notes) == 1 and "boom" in notes[0] and "git said no" in notes[0]


async def test_install_refused_when_not_capable_or_busy(hass):
    from custom_components.sound_recognition.api import SoundRecError
    fs.STATE.update["capable"] = False
    entry = await setup_entry(hass)
    with pytest.raises(SoundRecError):
        await entry.runtime_data.coordinator.updates.async_start()


async def test_source_device_is_linked_to_the_service_device(hass):
    from homeassistant.helpers import device_registry as dr
    entry = await setup_entry(hass)
    reg = dr.async_get(hass)
    service = reg.async_get_device(identifiers={(DOMAIN, entry.entry_id)})
    source = reg.async_get_device(identifiers={(DOMAIN, f"{entry.entry_id}_kitchen")})
    assert service and source and source.via_device_id == service.id and source.name == "Kitchen"


# ---------------------------------------------------------------------------- repairs that carry a gesture
FIREWORKS, FIRECRACKER, GUNSHOT = "/m/0g6b5", "/g/122z_qxw", "/m/032s66"


def advice_issues(hass, rule):
    return [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN and f"_{rule}_" in i.issue_id]


async def test_an_advice_that_is_already_applied_raises_no_repair(hass):
    fs.STATE.cfg["sources"][0]["classes"] = {FIREWORKS: {"enabled": True}, FIRECRACKER: {"enabled": True}}
    await setup_entry(hass)
    assert advice_issues(hass, "detonations_fireworks") == []


async def test_an_advice_with_a_gesture_is_fixable_and_the_flow_applies_it(hass, hass_client):
    fs.STATE.cfg["sources"][0]["classes"] = {GUNSHOT: {"enabled": True}}
    entry = await setup_entry(hass)
    (issue,) = advice_issues(hass, "detonations_fireworks")
    assert issue.is_fixable and set(issue.data["apply"]["class_patch"]) == {FIREWORKS, FIRECRACKER} and issue.translation_key == "advice_fixable"
    http = await hass_client()
    resp = await http.post("/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue.issue_id})
    flow = await resp.json()
    assert flow["step_id"] == "confirm" and flow["description_placeholders"]["source"] == "Kitchen" and "- Fireworks: switched on" in flow["description_placeholders"]["changes"] and flow["description_placeholders"]["message"]
    assert not fs.STATE.cfg["sources"][0]["classes"].get(FIREWORKS)                        # nothing changes before the confirmation
    resp = await http.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    assert (await resp.json())["type"] == "create_entry"
    classes = fs.STATE.cfg["sources"][0]["classes"]
    assert classes[FIREWORKS] == {"enabled": True} and classes[FIRECRACKER] == {"enabled": True} and classes[GUNSHOT] == {"enabled": True}
    trace = fs.STATE.cfg["sources"][0]["applied_advice"]                                    # kept so the panel can show it and undo it
    assert len(trace) == 1 and trace[0]["rule"] == "detonations_fireworks" and trace[0]["patch"]["class_patch"].keys() == {FIREWORKS, FIRECRACKER}
    assert trace[0]["message"] and trace[0]["at"] and trace[0]["level"] == "warning"
    await hass.async_block_till_done()
    assert advice_issues(hass, "detonations_fireworks") == []                              # applied: the alert is gone


async def test_a_source_that_listens_to_nothing_raises_a_repair_the_flow_fixes_with_the_room_preset(hass, hass_client):
    fs.STATE.cfg["classes"] = {}
    fs.STATE.cfg["sources"][0].update(classes={}, environment="kitchen")
    entry = await setup_entry(hass)
    mine = [i for i in advice_issues(hass, "listens_to_nothing") if "kitchen" in i.issue_id]
    (issue,) = mine
    assert issue.is_fixable and issue.data["apply"]["add_presets"] == ["room_kitchen"] and issue.translation_key == "advice_fixable"
    assert "listens to no sound" in issue.translation_placeholders["message"] and "Smoke detector" in issue.translation_placeholders["message"]
    http = await hass_client()
    resp = await http.post("/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue.issue_id})
    flow = await resp.json()
    assert flow["step_id"] == "confirm" and flow["description_placeholders"]["source"] == "Kitchen"
    assert not fs.STATE.cfg["sources"][0].get("presets")                                   # nothing changes before the confirmation
    resp = await http.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    assert (await resp.json())["type"] == "create_entry"
    assert fs.STATE.cfg["sources"][0]["presets"] == ["room_kitchen"]
    await hass.async_block_till_done()
    assert not [i for i in advice_issues(hass, "listens_to_nothing") if "kitchen" in i.issue_id]


async def test_a_source_that_listens_to_nothing_and_has_no_room_is_a_plain_alert(hass):
    fs.STATE.cfg["classes"] = {}
    fs.STATE.cfg["sources"][0].update(classes={})
    fs.STATE.cfg["sources"][0].pop("environment", None)
    await setup_entry(hass)
    (issue,) = [i for i in advice_issues(hass, "listens_to_nothing") if "kitchen" in i.issue_id]
    assert not issue.is_fixable and "what kind of place" in issue.translation_placeholders["message"]


async def test_a_source_that_stays_down_raises_a_plain_danger_alert_that_goes_away_with_the_stream(hass):
    fs.STATE.offline = {"kitchen": (1500.0, "no audio for 15 s")}
    entry = await setup_entry(hass)
    (issue,) = [i for i in advice_issues(hass, "source_offline") if "kitchen" in i.issue_id]
    assert not issue.is_fixable and issue.severity == ir.IssueSeverity.ERROR
    assert "25 min" in issue.translation_placeholders["message"] and "no audio for 15 s" in issue.translation_placeholders["message"]
    fs.STATE.offline = {}
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not [i for i in advice_issues(hass, "source_offline") if "kitchen" in i.issue_id]


async def test_the_connected_sensor_goes_off_when_the_service_reports_a_lost_stream(hass):
    entry = await setup_entry(hass)
    sensor = eid(hass, "binary_sensor", entry, "kitchen_connection")
    assert hass.states.get(sensor).state == "on"
    await entry.runtime_data.coordinator._on_message({"type": "source_state", "source": "kitchen", "state": "reconnecting", "error": "watchdog: no sign of life for 61 s"})
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "off" and "watchdog" in hass.states.get(sensor).attributes["error"]


async def test_the_reconnect_button_restarts_one_source(hass):
    entry = await setup_entry(hass)
    button = eid(hass, "button", entry, "kitchen_reconnect")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert fs.STATE.restarted == ["kitchen"]


async def test_a_warning_without_a_gesture_stays_a_plain_alert(hass):
    fs.STATE.cfg["sources"][0]["clips"] = {"allowed": True}
    fs.STATE.cfg["classes"]["Shatter"] = {"enabled": True, "min_volume_dbfs": -30}
    await setup_entry(hass)
    plain = [i for i in ir.async_get(hass).issues.values() if i.domain == DOMAIN and i.translation_key == "advice" and not i.is_fixable]
    assert plain


async def test_clips_are_for_administrators_only(hass, hass_client, hass_client_no_auth, hass_read_only_access_token):
    from custom_components.sound_recognition import signed_clip_url
    entry = await setup_entry(hass)
    path = f"/api/sound_recognition/clip/{entry.entry_id}/kitchen/e1.wav"
    admin = await hass_client()
    assert (await admin.get(path)).status == 200
    reader = await hass_client(hass_read_only_access_token)                       # a logged-in user who is not an administrator
    assert (await reader.get(path)).status == 403
    anonymous = await hass_client_no_auth()
    assert (await anonymous.get(path)).status == 401
    signed = signed_clip_url(hass, entry.entry_id, "kitchen/e1.wav")              # what notifications and the panel use
    assert (await anonymous.get(signed)).status == 200


async def test_a_sound_enabled_by_a_preset_gets_its_entity(hass):
    """The entities follow the configuration the service runs on (presets folded in), not the stored one."""
    fs.STATE.cfg["classes"]["Bark"] = {"enabled": False}
    fs.STATE.cfg["sources"][0]["presets"] = ["situation_pets"]
    entry = await setup_entry(hass)
    assert eid(hass, "binary_sensor", entry, f"kitchen_{BARK.strip('/').replace('/', '_')}") is not None


async def test_the_real_client_falls_back_when_the_service_has_no_effective_route():
    from custom_components.sound_recognition.api import SoundRecClient, SoundRecError
    client = SoundRecClient(None, "h", 1, "t")
    calls = []

    async def request(method, path, **kw):
        calls.append(path)
        if path == "/config/effective":
            raise SoundRecError("HTTP 404 on /config/effective")
        return {"sources": []}
    client._request = request
    assert await client.get_config_effective() == {"sources": []} and calls == ["/config/effective", "/config"]

    async def broken(method, path, **kw):
        raise SoundRecError("HTTP 500 on /config/effective")
    client._request = broken
    with pytest.raises(SoundRecError):
        await client.get_config_effective()                     # only a missing route is tolerated


async def test_panel_asks_the_service_to_move_the_clips(hass, hass_ws_client):
    await setup_entry(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "sound_recognition/storage_move", "path": "/mnt/nas/missing"})
    r = await ws.receive_json()
    assert not r["success"] and r["error"]["code"] == "invalid_path" and r["error"]["message"] == "not_found"
    await ws.send_json({"id": 2, "type": "sound_recognition/storage_move", "path": "/mnt/nas/clips"})
    r = await ws.receive_json()
    assert r["success"] and r["result"]["state"] == "requested" and fs.STATE.moved == "/mnt/nas/clips"
    await ws.send_json({"id": 3, "type": "sound_recognition/storage"})
    assert (await ws.receive_json())["result"]["move"]["state"] == "requested"


async def test_panel_asks_the_service_to_delete_an_old_folder(hass, hass_ws_client):
    await setup_entry(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "sound_recognition/storage_old_delete", "path": "/etc"})
    assert not (await ws.receive_json())["success"]
    await ws.send_json({"id": 2, "type": "sound_recognition/storage_old_delete", "path": "/var/lib/soundrec/clips"})
    r = await ws.receive_json()
    assert r["success"] and fs.STATE.deleted_old == "/var/lib/soundrec/clips"


async def test_panel_reads_the_noise_and_forgets_it(hass, hass_ws_client):
    await setup_entry(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "sound_recognition/noise"})
    r = await ws.receive_json()
    assert r["success"] and r["result"]["sources"][0]["suggestion"]["gate"] == -54
    await ws.send_json({"id": 2, "type": "sound_recognition/noise_delete", "source": "kitchen"})
    r = await ws.receive_json()
    assert r["success"] and r["result"] == {"deleted": 420} and fs.STATE.noise_deleted == ("kitchen", 420)
    await ws.send_json({"id": 3, "type": "sound_recognition/noise_delete"})
    assert (await ws.receive_json())["success"] and fs.STATE.noise_deleted == (None, 0)
