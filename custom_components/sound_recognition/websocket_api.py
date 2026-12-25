"""WebSocket commands used by the sound recognition panel. Admin only; they relay to the service, whose token never reaches the browser."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import devices as dev, home_rules, structure_link
from .api import InvalidConfig, SoundRecError
from .const import DOMAIN, SIGNAL_LIVE
from .esphome_devices import CONF_IGNORED, annotate, find_devices, pending
from .repairs import set_ignored, sync_esp_issues
from .go2rtc import CONF_GO2RTC_URL, Go2RtcError, fetch_streams, normalize_url

ENTRY = {vol.Optional("entry_id"): str}


def _entry(hass: HomeAssistant, entry_id: str | None):
    entries = [e for e in hass.config_entries.async_entries(DOMAIN) if hasattr(e, "runtime_data")]
    if entry_id:
        entries = [e for e in entries if e.entry_id == entry_id]
    return entries[0] if entries else None


def _with_entry(func):
    """Resolves the config entry (first loaded one by default) and turns service errors into WebSocket errors."""
    async def wrapper(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
        entry = _entry(hass, msg.get("entry_id"))
        if entry is None:
            connection.send_error(msg["id"], "not_loaded", "Sound Recognition is not set up or not loaded")
            return
        try:
            await func(hass, connection, msg, entry)
        except InvalidConfig as err:
            connection.send_error(msg["id"], "invalid_config", "; ".join(err.errors))
        except SoundRecError as err:
            connection.send_error(msg["id"], "service_error", str(err))
    return wrapper


def _lang(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict) -> str:
    return msg.get("language") or hass.config.language


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/overview", **ENTRY, vol.Optional("language"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_overview(hass, connection, msg, entry):
    """Everything the live view needs in one call."""
    client, lang = entry.runtime_data.client, _lang(hass, connection, msg)
    connection.send_result(msg["id"], {
        "entry_id": entry.entry_id,
        "entries": [{"entry_id": e.entry_id, "title": e.title} for e in hass.config_entries.async_entries(DOMAIN)],
        "version": entry.runtime_data.coordinator.version,
        "language": lang,
        "sources": await client.sources(),
        "warnings": await client.warnings(lang),
        "config": await client.get_config(),
    })


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/update", **ENTRY, vol.Optional("refresh"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_update(hass, connection, msg, entry):
    """Installed and latest service release, and the progress of an update (the panel polls this while one runs)."""
    up = entry.runtime_data.coordinator.updates
    if msg.get("refresh"):
        await up.async_check(force=True)
    if up.installing:
        try:
            up.status = await entry.runtime_data.client.update_status()
        except SoundRecError:
            pass                                            # restarting
    connection.send_result(msg["id"], up.summary())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/update_install", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_update_install(hass, connection, msg, entry):
    up = entry.runtime_data.coordinator.updates
    try:
        await up.async_start()
    except SoundRecError as err:
        connection.send_error(msg["id"], "update_failed", str(err))
        return
    connection.send_result(msg["id"], up.summary())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/catalog", **ENTRY, vol.Optional("language"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_catalog(hass, connection, msg, entry):
    connection.send_result(msg["id"], await entry.runtime_data.client.catalog(_lang(hass, connection, msg)))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/warnings", **ENTRY, vol.Optional("language"): str,
                                  vol.Optional("overrides", default=True): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_warnings(hass, connection, msg, entry):
    connection.send_result(msg["id"], {"warnings": await entry.runtime_data.client.warnings(_lang(hass, connection, msg), msg["overrides"])})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/config", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_config(hass, connection, msg, entry):
    connection.send_result(msg["id"], await entry.runtime_data.client.get_config())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/config_validate", **ENTRY, vol.Optional("language"): str,
                                  vol.Required("config"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_config_validate(hass, connection, msg, entry):
    connection.send_result(msg["id"], await entry.runtime_data.client.validate_config(msg["config"], _lang(hass, connection, msg)))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/config_save", **ENTRY, vol.Optional("language"): str,
                                  vol.Required("config"): dict})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_config_save(hass, connection, msg, entry):
    """Saves the configuration in the service; the integration reloads so entities follow the sources and classes."""
    result = await entry.runtime_data.client.put_config(msg["config"], _lang(hass, connection, msg))
    hass.config_entries.async_schedule_reload(entry.entry_id)
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/resolved", **ENTRY, vol.Required("source"): str, vol.Required("mid"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_resolved(hass, connection, msg, entry):
    connection.send_result(msg["id"], await entry.runtime_data.client.resolved(msg["source"], msg["mid"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/events", **ENTRY, vol.Optional("language"): str,
                                  vol.Optional("source"): str, vol.Optional("mid"): str, vol.Optional("since"): vol.Coerce(float),
                                  vol.Optional("limit", default=100): vol.All(int, vol.Range(min=1, max=1000))})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_events(hass, connection, msg, entry):
    from . import signed_clip_url  # noqa: PLC0415 - circular at import time
    rows = await entry.runtime_data.client.events(
        _lang(hass, connection, msg), source=msg.get("source"), mid=msg.get("mid"), since=msg.get("since"), limit=msg["limit"])
    for r in rows:
        if r.get("clip"):
            r["clip_url"] = signed_clip_url(hass, entry.entry_id, r["clip"])
    connection.send_result(msg["id"], {"events": rows})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/clips", **ENTRY, vol.Optional("language"): str,
                                  vol.Optional("source"): str, vol.Optional("mid"): str, vol.Optional("usage"): str,
                                  vol.Optional("since"): vol.Coerce(float), vol.Optional("until"): vol.Coerce(float),
                                  vol.Optional("feedback"): vol.In(["false", "good", "unjudged"]),
                                  vol.Optional("limit", default=100): vol.All(int, vol.Range(min=1, max=500)),
                                  vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0))})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_clips(hass, connection, msg, entry):
    """The clips kept (size, sound, source, date), filtered and paged, with the totals of the whole selection and the disk usage."""
    from . import signed_clip_url  # noqa: PLC0415
    res = await entry.runtime_data.client.clips(
        _lang(hass, connection, msg), **{k: msg.get(k) for k in ("source", "mid", "usage", "since", "until", "feedback")}, limit=msg["limit"], offset=msg["offset"])
    for r in res["clips"]:
        r["clip_url"] = signed_clip_url(hass, entry.entry_id, r["clip"])
    connection.send_result(msg["id"], res)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/clips_delete", **ENTRY, vol.Optional("ids"): [str], vol.Optional("filter"): dict,
                                  vol.Optional("dry_run", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_clips_delete(hass, connection, msg, entry):
    """Deletes clips by event ids or by filter (empty filter = every clip); with dry_run only counts them, for the confirmation."""
    if ("ids" in msg) == ("filter" in msg):
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "give either ids or filter")
        return
    try:
        res = await entry.runtime_data.client.delete_clips(msg.get("ids"), msg.get("filter"), msg["dry_run"])
    except SoundRecError as err:
        connection.send_error(msg["id"], "service_error", str(err))
        return
    connection.send_result(msg["id"], res)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/storage", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_storage(hass, connection, msg, entry):
    """Size of the clips, free space and growth, with the two limits chosen by the administrator."""
    connection.send_result(msg["id"], await entry.runtime_data.client.storage())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/storage_move", vol.Required("path"): str, **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_storage_move(hass, connection, msg, entry):
    """Asks the service to move the clips to another folder. A folder that cannot be used answers `invalid_path` with the reasons (codes) separated by commas."""
    try:
        res = await entry.runtime_data.client.storage_move(msg["path"])
    except InvalidConfig as err:
        connection.send_error(msg["id"], "invalid_path", ",".join(err.errors))
        return
    connection.send_result(msg["id"], res)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/storage_old_delete", vol.Required("path"): str, **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_storage_old_delete(hass, connection, msg, entry):
    """Asks the service to have the clips left in a folder kept after a move deleted."""
    connection.send_result(msg["id"], await entry.runtime_data.client.storage_old_delete(msg["path"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/noise", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_noise(hass, connection, msg, entry):
    """The noise measured on each source and the minimum volume suggested from it."""
    connection.send_result(msg["id"], await entry.runtime_data.client.noise())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/noise_delete", vol.Optional("source"): str, **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_noise_delete(hass, connection, msg, entry):
    """Forgets the noise measurements of one source, or of all of them."""
    connection.send_result(msg["id"], await entry.runtime_data.client.delete_noise(msg.get("source")))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/restart_source", vol.Required("source"): str, **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_restart_source(hass, connection, msg, entry):
    """Reconnects one audio source without restarting the service (service API level 15)."""
    try:
        connection.send_result(msg["id"], await entry.runtime_data.client.restart_source(msg["source"]))
    except SoundRecError as err:
        connection.send_error(msg["id"], "restart_failed", str(err))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/connection", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_connection(hass, connection, msg, entry):
    """Where the service is and whether it answers (never the token)."""
    coordinator = entry.runtime_data.coordinator
    connection.send_result(msg["id"], {"host": entry.data[CONF_HOST], "port": entry.data[CONF_PORT], "version": coordinator.version,
                                       "connected": coordinator.last_update_success})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/token_rotate", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_token_rotate(hass, connection, msg, entry):
    """Changes the token between Home Assistant and the service: the service makes a new one, it is stored here and the entry reloads. The token is never sent to the panel."""
    token = await entry.runtime_data.client.rotate_token()
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_TOKEN: token})
    hass.config_entries.async_schedule_reload(entry.entry_id)
    connection.send_result(msg["id"], {"ok": True})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/recommendations", **ENTRY, vol.Optional("language"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_recommendations(hass, connection, msg, entry):
    lang = _lang(hass, connection, msg)
    rows = await entry.runtime_data.client.recommendations(lang)
    cfg = await entry.runtime_data.client.get_config()          # fresh: a saved change reloads the entry later, the cached copy can still be the old one
    hs = await structure_link.status(hass)
    _, origin = await structure_link.effective_links(hass, cfg)
    _, to_add = await _esp_state(hass, entry)
    try:
        storage = await entry.runtime_data.client.storage()
    except SoundRecError:
        storage = None
    mine = dev.recommendations(hass, cfg, lang, hs, origin == "home_structure", to_add, storage)
    if origin == "home_structure":
        cat = await entry.runtime_data.client.catalog(lang)
        rules = await hass.async_add_executor_job(home_rules.load_rules)
        st = await structure_link.structure(hass)
        mine += home_rules.compute(cfg, st, lang, rules, {c["mid"]: c["name"] for c in cat.get("classes", [])},
                                  {c["mid"]: {c["mid"], c.get("audioset_name") or c["name"]} for c in cat.get("classes", [])})
        placed = home_rules.places_for(cfg, st, rules)
        mine += home_rules.set_room_type_rows(cfg, st, lang, rules)
        # the room described in Home Structure decides the place: the generic request to choose one only stays for rooms it does not know
        rows = [r for r in rows if not (r["rule"] == "set_environment" and placed.get(r["source"], (None, None))[1] is not None)]
    connection.send_result(msg["id"], {"recommendations": rows + mine})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/areas"})
@websocket_api.require_admin
@callback
def ws_areas(hass, connection, msg):
    connection.send_result(msg["id"], {"areas": dev.areas(hass)})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/openings"})
@websocket_api.require_admin
@callback
def ws_openings(hass, connection, msg):
    connection.send_result(msg["id"], {"openings": dev.openings(hass)})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/devices", vol.Required("area_id"): str, **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_devices(hass, connection, msg, entry):
    """Devices of a room and of the rooms connected to it in the Home Structure plan (only the room itself without it)."""
    links, _ = await structure_link.effective_links(hass, entry.runtime_data.coordinator.service_config)
    names = {a["area_id"]: a["name"] for a in dev.areas(hass)}
    states = {l["sensor"]: s.state for l in links if l.get("sensor") and (s := hass.states.get(l["sensor"]))}
    rows = []
    for area in dev.reachable_areas(msg["area_id"], links):
        weight = dev.coupling(msg["area_id"], area, links, states)          # 1 in the room itself, the share of sound that comes through otherwise
        rows += [{**d, "area_id": area, "area": names.get(area, area), "weight": weight} for d in dev.discover(hass, area)]
    rows.sort(key=lambda r: (-r["weight"], r["area"].casefold(), r["name"].casefold()))
    connection.send_result(msg["id"], {"devices": rows})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/place", vol.Required("area_id"): str, vol.Optional("language"): str, **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_place(hass, connection, msg, entry):
    """What Home Structure says about a room, for the form of a source: the place it implies (None when none), and the type of the room."""
    rules = await hass.async_add_executor_job(home_rules.load_rules)
    st = await structure_link.structure(hass)
    space = next((s for s in (st or {}).get("spaces", []) if s["id"] == f"area:{msg['area_id']}"), None)
    connection.send_result(msg["id"], {
        "described": space is not None, "environment": home_rules.place_for(rules, space) if space else None,
        "room_type": home_rules.space_label(rules, _lang(hass, connection, msg), space) if space else "", "room": space["name"] if space else None})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/structure", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_structure(hass, connection, msg, entry):
    """State of the Home Structure integration and the plan read from it (rooms, connections); nothing is described here."""
    status = await structure_link.status(hass)
    cfg = entry.runtime_data.coordinator.service_config
    links, origin = await structure_link.effective_links(hass, cfg)
    plan = structure_link.plan_from_structure(await structure_link.structure(hass)) if origin == "home_structure" else None
    names = {a["area_id"]: a["name"] for a in dev.areas(hass)}
    states = {l["sensor"]: s.state for l in links if l.get("sensor") and (s := hass.states.get(l["sensor"]))}
    rows = [{"a": l["a"], "b": l["b"], "a_name": names.get(l["a"], l["a"]), "b_name": names.get(l["b"], l["b"]), "type": dev.link_type(l),
             "sensor": l.get("sensor"), "state": dev.link_state(l, states), "shutter_state": l.get("shutter_state")} for l in links] if origin == "home_structure" else []
    connection.send_result(msg["id"], {"status": status, "origin": origin, "links": rows, "plan": plan, "url": structure_link.HS_URL})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/stats", **ENTRY,
                                  vol.Optional("hours", default=24): vol.All(int, vol.Range(min=1, max=720))})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_stats(hass, connection, msg, entry):
    connection.send_result(msg["id"], await entry.runtime_data.client.stats(msg["hours"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/event_feedback", **ENTRY, vol.Required("event_id"): str,
                                  vol.Exclusive("false", "verdict"): bool, vol.Exclusive("good", "verdict"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_event_feedback(hass, connection, msg, entry):
    """Judges a detection: wrong (`false`) or confirmed (`good`), or clears the verdict; wrong ones feed the threshold recommendations."""
    key = "good" if "good" in msg else "false"
    if key not in msg:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "give false or good")
        return
    connection.send_result(msg["id"], await entry.runtime_data.client.event_feedback(msg["event_id"], msg[key], key))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/events_delete_clipless", **ENTRY, vol.Optional("filter", default={}): dict,
                                  vol.Optional("dry_run", default=False): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_events_delete_clipless(hass, connection, msg, entry):
    """Deletes the detections that have no clip and no verdict (they cannot be checked); with dry_run only counts them."""
    try:
        res = await entry.runtime_data.client.delete_clipless(msg["filter"], msg["dry_run"])
    except SoundRecError as err:
        connection.send_error(msg["id"], "service_error", str(err))
        return
    connection.send_result(msg["id"], res)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe", **ENTRY, vol.Optional("language"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_subscribe(hass, connection, msg, entry):
    """Live stream of the service messages (status, active classes, detections, clips)."""
    from . import signed_clip_url  # noqa: PLC0415
    names = entry.runtime_data.coordinator.index.get("by_mid", {})

    @callback
    def forward(message: dict) -> None:
        out = dict(message)
        if out.get("type") == "clip_ready":
            out["clip_url"] = signed_clip_url(hass, entry.entry_id, out["clip"])
        if out.get("mid") and not out.get("name") and out["mid"] in names:
            out["name"] = names[out["mid"]]["name"]
        connection.send_message(websocket_api.event_message(msg["id"], out))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL_LIVE.format(entry.entry_id), forward)
    connection.send_result(msg["id"])


async def _esp_state(hass: HomeAssistant, entry) -> tuple[list[dict], list[dict]]:
    """(every device running the microphone component with `added` and `ignored`, the ones still to add). The configuration is read fresh when the service answers."""
    try:
        cfg = await entry.runtime_data.client.get_config()
    except SoundRecError:
        cfg = entry.runtime_data.coordinator.service_config
    ignored = set(entry.options.get(CONF_IGNORED, []))
    devices = find_devices(hass)
    return annotate(devices, cfg, ignored), pending(devices, cfg, ignored)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/esphome_devices", **ENTRY})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_esphome_devices(hass, connection, msg, entry):
    """ESPHome devices running the Sound Recognition microphone component, and how many of them can still be added."""
    devices, to_add = await _esp_state(hass, entry)
    connection.send_result(msg["id"], {"devices": devices, "pending": len(to_add)})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/esphome_ignore", **ENTRY, vol.Required("device"): str, vol.Required("ignored"): bool})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_esphome_ignore(hass, connection, msg, entry):
    """Ignores (or stops ignoring) a device: it is no longer offered as a microphone to add."""
    set_ignored(hass, entry, msg["device"], msg["ignored"])
    sync_esp_issues(hass, entry, entry.runtime_data.coordinator.service_config)
    devices, to_add = await _esp_state(hass, entry)
    connection.send_result(msg["id"], {"devices": devices, "pending": len(to_add)})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/go2rtc_streams", **ENTRY, vol.Optional("url"): str})
@websocket_api.require_admin
@websocket_api.async_response
@_with_entry
async def ws_go2rtc_streams(hass, connection, msg, entry):
    """Streams of the go2rtc server. With `url`, tries that address and remembers it when it answers."""
    try:
        base = normalize_url(msg["url"]) if msg.get("url") is not None else (entry.options.get(CONF_GO2RTC_URL) or "")
    except Go2RtcError as err:
        connection.send_error(msg["id"], "go2rtc_invalid", str(err))
        return
    if not base:
        connection.send_result(msg["id"], {"configured": False, "url": "", "streams": []})
        return
    try:
        streams = await fetch_streams(async_get_clientsession(hass), base)
    except Go2RtcError as err:
        connection.send_error(msg["id"], "go2rtc_unreachable", f"{base}: {err}")
        return
    if msg.get("url") is not None and entry.options.get(CONF_GO2RTC_URL) != base:
        hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_GO2RTC_URL: base})
    connection.send_result(msg["id"], {"configured": True, "url": base, "streams": streams})


COMMANDS = (ws_connection, ws_noise, ws_noise_delete, ws_restart_source, ws_storage, ws_storage_move, ws_storage_old_delete, ws_token_rotate, ws_esphome_devices, ws_esphome_ignore, ws_go2rtc_streams, ws_overview, ws_update, ws_update_install, ws_catalog, ws_warnings, ws_config, ws_config_validate, ws_config_save, ws_resolved, ws_events, ws_clips, ws_clips_delete, ws_events_delete_clipless, ws_recommendations, ws_areas, ws_openings, ws_devices, ws_place, ws_structure, ws_stats, ws_event_feedback, ws_subscribe)


def async_register(hass: HomeAssistant) -> None:
    for command in COMMANDS:
        websocket_api.async_register_command(hass, command)
