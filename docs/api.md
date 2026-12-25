# Service API

For developers. The service exposes a local HTTP/WebSocket API under `/api/v1`, protected by a bearer token (`Authorization: Bearer <token>`). The Home Assistant integration is its main client.

| Endpoint | Purpose |
|---|---|
| `health` | Status, version and API level |
| `languages`, `catalog?lang=` | Available languages and the class catalog |
| `config` (GET/PUT), `config/validate` | Read and write the configuration; dry run with warnings |
| `config/effective` (GET) | The configuration with the presets folded in (what the service runs on; secrets masked). API level 10. Presets are described in [Presets](presets.en.md); the catalog lists the built-in ones under `presets`. |
| `warnings`, `recommendations` | Advice computed from the configuration (see [the Advice tab](advice.en.md)) |
| `stats?hours=` | Counts for the overview |
| `sources`, `resolved` | Sources and the effective setting of each class, with its origin |
| `events`, `events/{id}/feedback` | Detections; POST `{"false": true}` marks one as a wrong detection, `{"good": true}` confirms it (`false` values clear the verdict); an event without clip carries `clip_reason` (why: `source_class`, `class`, `source_category`, `category`, `catalog`, `catalog_confidential`, `cap`, `source_clips_disallowed`, `expired`, `deleted`, `quota`, `disk_low`) |
| `events/delete_clipless` | POST `{"filter": {...}, "dry_run": true}`: deletes the detections that have no clip and no verdict (marked or confirmed ones stay); returns the count |
| `clips`, `clips/delete`, `clips/{path}` | List (filter by `source`, `mid`, `usage`, `since`, `until`, `feedback` = `false`, `good` or `unjudged`), delete (`ids` or `filter`, `dry_run`), download |
| `storage` | GET: folder, size, free space, growth per day, days left, and the two limits (`storage.clips_max_gb`, `storage.clips_min_free_gb`); a clip missing because of them carries `clip_reason` `quota` or `disk_low` |
| `storage/move` | POST `{path}`: asks the root helper to move the clips to another folder (API level 11). 202 with the state; 422 `{errors: [codes]}` when the folder cannot be used; 501 without helper; 409 when a move is already under way. `GET storage` carries `move` (`capable`, `roots`, `state`, `message`, `from`, `to`, `stalled`) and `moved_skipped`; a clip missing because of a move carries `clip_reason` `moving` |
| `storage/old/delete` | POST `{path}`: asks the root helper to delete the clips left in a folder it kept after a move (API level 11). 202; 404 when the folder is not in the helper's list; 501 without helper; 409 when busy. `GET storage` lists those folders under `move.old` (`path`, `clips`, `bytes`, `other`, `notes`: `mount_point`, `other_files`, `not_writable`, `no_helper`) and the deletion state under `move.clean` |
| `conditions` | PUT `{states: {entity_id: state}, ttl_s}` (10 to 900 s, default 120): the states of the Home Assistant entities the conditions read, pushed by the integration (API level 12). The service forgets them after `ttl_s`; a state not pushed is *unknown*. The status of each source (`sources`, live `context` messages) carries `held_by_condition` (the sounds kept silent by their condition) and `condition_unknown`. See [Conditions](conditions.en.md) |
| `noise` | GET: for each source the noise measured (`minutes`, `calm_minutes`, `since`, `until`, `bytes`, `hourly` = quiet level by hour of the day, `level_dbfs` of the moment, `current_gate`) and the minimum volume suggested (`suggestion`: `status` `ready` with `gate`, `quiet_dbfs`, `typical_dbfs`, `loud_dbfs`, `margin_db`, `capped`; or `not_enough` with `minutes` and `needed`); also `retention_days`, `recording` and `step_db` (the smallest change of an automatic value). Per source, since API level 14: `current_gate` is the minimum volume in use at the level of the source, `gate_origin` says where it comes from (`auto`, `source`, `preset`, `defaults`, `none`) and `auto` = `{enabled, gate, since, checked, history: [{ts, old, new}]}` describes the automatic mode (API level 13, extended in 14). See [Noise assistant](noise-assistant.en.md) |
| `sources/{id}/restart` | POST: cuts the connection of one source and opens a new one, the others are not touched (API level 15). 200 `{ok, source}`; 404 for an unknown or disabled source. The sources' status (`sources`, WebSocket `status`) also carries `restarts`, `last_audio_age` (s) and `watchdog_s`. The watchdog (`defaults.watchdog_s` or per source, 60 by default, 0 = off) does the same by itself for a source that sent neither sound nor sign of life for that long; `defaults.offline_alert_s` (600) sets when the advice `source_offline` (danger) is raised in `warnings`. |
| `noise/delete` | POST `{source?}`: forgets the measures of one source, or of all of them; returns `{deleted}` (API level 13) |
| `token/rotate` | POST: makes a new API token and returns it; the old one works for one more minute |
| `ws` | Live events |

The settings and their resolution order are described in [source-settings.en.md](source-settings.en.md) and [context-and-adaptive.en.md](context-and-adaptive.en.md).

## Development

```
cd service && pip install -e '.[test]' && SOUNDREC_MODEL=/path/to/yamnet.tflite python -m pytest
SOUNDREC_CONFIG=config.yaml SOUNDREC_MODEL=... SOUNDREC_CATALOG=../catalog python -m soundrec
```

Panel (Lit + TypeScript in `panel/`; the bundle in `custom_components/sound_recognition/frontend/` is committed because HACS does not run builds):

```
cd panel && npm install && npm run build      # rebuilds the committed file
python3 test/run.py                            # headless Chromium checks against a stand-in for Home Assistant
python3 test/shots.py                          # regenerates docs/images (demo data)
```
