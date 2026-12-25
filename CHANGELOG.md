# Changelog

Releases are tagged `vX.Y.Z`; the service updates itself from Home Assistant to the latest tag.

## 0.21.2

- **A frozen source can no longer stay "connected" for ever.** A source read through `ffmpeg` (go2rtc, RTSP...) could stop delivering sound while the service still showed it as connected, with no error: fire alarm and glass break were no longer heard and nothing said so, until the service was restarted. The cleanup after a lost stream waited without limit (for the process to end, for its error output to close); it is now bounded, `ffmpeg` runs in its own process group that is killed as a whole, its error output is read continuously (only the end is kept) and *reconnecting* is announced **before** the cleanup.
- **An independent watchdog.** Every 5 seconds the service checks that each source sends sound or shows signs of life; after `watchdog_s` seconds (60 by default, 30 to 3600, `0` = off; in *Default values* or per source) it cuts the connection and starts a new one, whatever the cause. A task that was replaced can no longer write over the state of the new one.
- **Home Assistant is told.** The *Connected* sensor goes to *off* as soon as the stream is lost. If a source stays down for `offline_alert_s` seconds (600 by default, `0` = no alert), a **Repairs** entry and an **Advice** card (rule `source_offline`, level danger) say so, and go away by themselves when the sound is back.
- **Reconnect one source** without restarting the service: *Reconnect* in the *Sources* tab and a *Reconnect* button entity on each source (an automation can press it). The status of a source also gives `restarts`, `last_audio_age` and `watchdog_s`.
- Service API level 15: update the service from Home Assistant after updating the integration. With an older service the watchdog and the buttons are missing (the button says so when pressed). To go back: in HACS download version 0.21.1 again, then update the service; an older service simply ignores `watchdog_s` and `offline_alert_s`, there is nothing to remove.

## 0.21.1

- **ESP32 microphones build again with ESPHome 2026.12.** ESPHome 2026.12 uses ESP-IDF 6, whose Mbed TLS no longer offers `mbedtls_md_hmac`, so the `sound_recognition_stream` component failed to compile (`'mbedtls_md_hmac' was not declared in this scope`). The component now computes the HMAC-SHA256 itself on top of plain SHA-256 (RFC 2104), with every ESP-IDF version. The result is identical: the password and the service do not change.
- The component takes the microphone audio as `microphone::AudioCapture` with ESPHome 2026.11 or newer (the `std::vector` callback is deprecated and removed in 2027.5.0), and keeps the old form for older ESPHome versions.
- No change to the service or the integration: update the device (reference `@v0.21.1` in `external_components`) and install it again from ESPHome.

## 0.21.0

- **A source that listens to nothing is now reported.** A source that is on but has no sound enabled detects nothing while it still uses the machine. The *Advice* tab and Home Assistant *Repairs* now say so, one hour after the service first sees the source (so that a new source can be set up first). When the kind of place is known, the message names the **sounds proposed for that kind of room** (from its preset) and *Apply* / *Fix* adds the preset after your confirmation; otherwise it asks you to choose the type of place or the sounds, and guesses nothing. Nothing is enabled without you; it can be hidden for a source that is off on purpose. See [Advice](docs/advice.en.md#a-source-that-listens-to-nothing).
- No new service API level: the advice goes through the existing route, so with an older service it simply does not appear.

## 0.20.0

- **The minimum volume in use is now visible.** In the list of the sources, each line says the minimum volume in use and who set it: *automatic*, *set by hand*, *from a preset* or *default*. The per-sound table of a sound's settings shows the same value.
- **Automatic minimum volume (optional).** Each source can let the service follow the noise measures by itself: *Who sets the minimum volume* → *Automatic* (or *Follow the default*, with the default turned on in *Settings → Default values* for every source at once). Manual stays the default. Once a day the service applies the suggestion, only after 6 hours of calm and only when it differs from the value in use by at least 3 dB; the value typed by hand is never overwritten and is used again if you go back to *Manual*. The source form shows the value in use and the last changes. See [Noise assistant](docs/noise-assistant.en.md#automatic-mode).
- Service API level 14: update the service from Home Assistant after updating the integration. With an older service the setting is saved but has no effect, and the list shows the values of the configuration.

## 0.19.0

- **Noise assistant.** Under *Minimum volume* in the form of a source, the service now measures the ambient level of the room (one number per minute, never audio) and, after 6 hours of calm, **suggests a minimum volume**: the level of the room at rest plus 6 dB, never above -50 dBFS so that a distant alarm is still heard. A chart shows the quiet level by hour of the day. *Use this value* only fills the field; **you can always type your own value**, which wins, and nothing is kept until you save the source. See [Noise assistant](docs/noise-assistant.en.md).
- **Measures you control.** *Settings → Noise measurements* shows how many measures each source has, since when and how much room they take, with buttons to delete them (one source or all, with a confirmation) and the number of days to keep them (7 by default; 0 measures nothing).
- Service API level 13: update the service from Home Assistant after updating the integration. With an older service the assistant simply does not appear.

## 0.18.0

- **Conditions on Home Assistant states.** A source or a sound can be told to listen **only when a condition holds**, for example "only when nobody is home" or "only while the alarm is disarmed". The condition adds to the schedule: a sound is heard when the schedule allows it *and* the condition holds. It is set in the source form and in the settings of a sound (all sources, or one source), with the usual order: source × sound, sound, source, defaults. Rules: the state of any entity ("is" / "is not" a state), or the shortcuts *nobody is home* / *someone is home* (the `person` entities); "every rule" or "at least one rule". See [Conditions](docs/conditions.en.md).
- **When a state is not known** (Home Assistant restarting, an entity removed, the link cut), listening goes on by default, because a missed alarm is worse than an extra detection; each condition can choose to stay paused instead. The *Live* tab shows when a sound is paused by its condition or when a state is unknown. Safety sounds (fire, security, baby) can be given a condition, with a warning in the panel.
- Service API level 12 (`PUT /conditions`): update the service from Home Assistant after updating the integration. With an older service the integration keeps working and simply ignores the conditions.

## 0.17.0

- **Move the clips from Home Assistant.** In *Settings → Storage*, type the new folder (another disk, a NAS share) and press *Move the clips…*: after your confirmation a small helper on the service machine copies the clips, checks the copy, points the service at the new folder and restarts it, with the progress shown in the card. **The move deletes nothing**: the old folder stays, and the card then offers a **Delete the old clips…** button (with a confirmation) as long as it exists. When the folder cannot be removed completely (mounted disk or share, other files in it, no right to delete), the card says what to do by hand. During the copy detections go on without keeping new clips. Details and limits (Docker excluded): [Storage of the clips](docs/storage.en.md#moving-the-clips).
- **Clips elsewhere from the start.** `CLIPS_HOST=/mnt/storage/soundrec-clips bash deploy/create-lxc.sh` on Proxmox mounts the folder in the container and gives it to the service; `SOUNDREC_CLIPS` does the same with `install.sh`.
- **The integration is tested against a service one release behind** (loads, panel, *Update* entity, panel commands), and every route of the service must say how the integration copes without it. This is what would have caught the problem of 0.16.0.
- Service API level 11: update the service from Home Assistant after updating the integration (the panel says so until you do; the integration works meanwhile, only the *Move the clips* button waits for the new service).

## 0.16.1

- **Fix: the panel could disappear after updating the integration before the service.** Version 0.16.0 asked the service for something only the new service knows, so with the old service it did not start: no sidebar shortcut, no *Update* button. It now starts with the old service and shows the "service outdated" banner, so the service can be updated from Home Assistant as usual. If you are in that situation, update the integration to 0.16.1 through HACS, restart Home Assistant, then use *Update now*.

## 0.16.0

- **Presets.** Ready-made settings by kind of room (living room, kitchen, bedroom, baby's room, office, bathroom, laundry, gym, storage, entrance, outdoors, garage) and by situation (TV nearby, outside noise, baby, pets, empty home). Pick several for a source: they add up, the one lower in the list wins on a shared value, and what you set yourself always wins. Create your own in *Settings → Presets*, with any detectable sound, or duplicate one. See [Presets](docs/presets.en.md).
- Safety sounds (fire, break-in, baby) are never made harder to detect by a preset, and a preset cannot set a quietest sound above -50 dBFS.
- The *Advice* tab suggests the preset that fits a source's room, with a button and Undo. The *Sounds* tab shows when a value comes from a preset, and *Settings* lists the presets of each source.
- Home Assistant creates entities for the sounds a preset switches on.
- Service API level 10: update the service from Home Assistant after updating the integration (the panel says so until you do).

## 0.15.1

- **More in the *Settings* tab.** The retention of the clips by kind of sound moves there from the *Clips* tab; the **sensitivity to contexts** (how much a TV, radio or music raises the thresholds of look-alike sounds), which could no longer be changed since 0.15.0, is back among the default values; the **go2rtc address** can be tried and saved there (it is still offered when you add a source).
- **Sources with their own settings** are listed in *Settings*, with what each one sets for itself (sensitivity, volume, hours, clips, place, sounds, advice) and an *Open* button. The advice you changed or hid for all sources are listed there too, with *Restore*.
- No service change: only the version number moves. Update the integration through HACS and restart Home Assistant.

## 0.15.0

- **A new *Settings* tab** gathers what is set once and rarely changed, on one page: the **connection** (address of the service, its version, the **Change the token** button), the **storage** (the two limits), the **default values** (quietest sound taken into account, clips kept by default, longest retention), the **link with Home Structure** (and why Sound Recognition uses it), and the ESP32 microphones you put aside (with *Stop ignoring*). Sources, sounds and advice keep their own tabs.
- The *Storage* card of the *Clips* tab now only shows the figures, with a *Change the limits* button that leads to *Settings*.
- **Home Assistant's *Configure* form is reduced to the address of the service**, with a text that says where everything else is set. Sources, sounds, advice and defaults were already in the panel; the default values (which were only in that form) now live in *Settings*.
- No service change: only the version number moves. Update the integration through HACS and restart Home Assistant.

## 0.14.0

- **A Storage card in the Clips tab.** It shows where the clips are, what they take, the free space, how fast they grow, how long before the disk is full and how much your retention would take. An advice appears when less than 2 GB is left or the disk would be full within two weeks. New guide: [Storage of the clips](docs/storage.en.md), including how to keep the clips on another disk or a NAS.
- **Two optional limits, off by default:** stop keeping clips when the free space is under a size you choose, and delete the oldest clips automatically to keep the clips under a size you choose (the ones you judged go last). The history says why a detection has no clip.
- **A "Change the token" button** on the same card: the service makes a new token, Home Assistant stores it and reloads, nothing to copy. The old token works for one more minute.
- The "Protect the service" section of the installation guide became "Keep the service private": no firewall settings are asked of you.
- Service API level 9: update the service from Home Assistant after updating the integration (the panel says so until you do).

## 0.13.0

- **Clips are for administrators.** A Home Assistant user who is not an administrator can no longer fetch a clip by its address, since clips can hold private speech. The links given by the panel and by the notifications (signed links) keep working.
- **The service's token is only accepted in the `Authorization` header**, no longer in the address (`?token=`), where it ends up in logs. The integration already used the header; nothing to change unless you wrote your own client.
- **New section "Protect the service"** in the installation guide: firewall rules (Proxmox or `ufw`) so that only Home Assistant reaches port 8765, and the other precautions.
- Update the integration through HACS, restart Home Assistant, then update the service from Home Assistant.

## 0.12.1

- **A microphone you added is never shown as "ignored".** An ESP32 that was ignored (for example by pressing *Submit* in the Repairs alert) and then added as a source stayed marked as ignored. It is now forgotten by the ignored list as soon as it is a source, so removing the source later offers it again.
- The history (`/events`) answers a clear error instead of a server error when `since` or `limit` is not a number.
- Small clean-ups found by a code review (unused imports and variables, a hash flagged as not for security).
- **Documentation:** new page [Why and how Home Structure is used](docs/home-structure.en.md); the README no longer says that ESP32 microphones were never tried on real hardware.
- Update the integration through HACS, restart Home Assistant, then update the service from Home Assistant.

## 0.12.0

- **You are told when an ESP32 microphone is ready to be added.** Sound Recognition now recognises the ESPHome devices that run the microphone component and are not a source yet, and says so with a banner at the top of the panel (it opens *Sources → Add → ESP32 microphone*), a counter on the *Sources* tab, an advice, and an alert in Home Assistant *Repairs*. That alert is the only one Sound Recognition sends to Repairs on purpose, and only for microphones to add.
- **Ignore a device.** A board that is not meant to be a microphone can be ignored from the list (or with *Submit* in the Repairs alert); *Stop ignoring* brings it back. Added devices stop being reported by themselves.
- Update the integration through HACS, restart Home Assistant, then update the service from Home Assistant.

## 0.11.4

- **ESP32 microphones are now found by themselves.** The panel's *Sources → Add → ESP32 microphone* list stayed empty even for a device running the component: Home Assistant files the text sensors of ESPHome under the `sensor` domain, and the search looked elsewhere. Found on the first real microphone. Adding a device by hand with its address always worked.

## 0.11.3

- **Easier to check that the link with Home Structure works.** With debug logging on for Sound Recognition, the log now says when Home Structure announced a change and how many links were read again. No change in behaviour.

## 0.11.2

- **The service now reports the right version.** After updating the service to 0.11.1 it still said 0.11.0, so Home Assistant kept offering the same update. The service and the integration now carry the same number. Update the service once from Home Assistant; the offer then disappears.

## 0.11.1

- **Sound Recognition re-reads the home as soon as Home Structure announces a change** (event `home_structure_changed`), instead of waiting for its next refresh. Several events in a row give one re-read, and nothing breaks if Home Structure is not loaded yet. Nothing to set up; needs Home Structure 0.9.0 or later to be instant (older versions are still read every 20 seconds).

## 0.11.0

- **How long to keep clips, by kind of sound.** Four settings (usual sounds, sensitive sounds, context sounds such as music and television, conversations), global (*Clips* tab) or per source (source form). A sound's own setting still wins, and the maximum and the "allow clips" switch of each source still apply. Nothing changes until you set them.
- **Conversations can be kept, knowingly.** The catalog's ban is now only the default (0 days). The panel and the advice warn about private speech and the law whenever clips of conversations are kept.
- **The detection is good.** A new button next to "The detection is wrong", on detections that have a clip (*Live* and *Clips*). The *Overview* shows the confirmed ones and the share of good detections among those you judged; *Clips* filters on the verdict.
- **No verdict without a clip.** Detections that have no clip cannot be checked, so the control is not offered; their "No clip" line says why.
- **Delete the detections without a clip** (*Clips*), following the filters. The ones you marked wrong or confirmed stay.
- Service API level 8: update the service from Home Assistant after updating the integration.

## 0.10.1

- **"No clip" now says why.** In *Live*, a detection without a clip explains the real cause: you turned clips off for this sound or this source, the sound is not recorded by default (a context sound), it is a private sound, the retention maximum is 0 days, or the clip was deleted or expired. Only causes the service really recorded are shown; an older detection gets a neutral sentence.
- **"The detection is wrong"** replaces "Not a real sound", and the same control is now on every clip in the *Clips* tab.

## 0.10.0

- **ESP32 microphones (ESPHome) as sources.** A small ESPHome component (`esphome/components/sound_recognition_stream`) streams the audio of an I2S microphone (INMP441...) over the network; the service connects to it, reads it and reconnects by itself if the Wi-Fi drops. Guide: `docs/esphome-microphone.en.md`.
- **A password protects the stream.** It is mandatory in the ESPHome configuration (8 characters or more, in `secrets.yaml`). The service proves it knows it without ever sending it, and the device sends no audio to anyone who cannot. The service never shows the password again (the API and the panel show `***`). The audio is **not encrypted** on the network: see the guide for a separate IoT network.
- **Found by themselves.** In *Sources → Add → ESP32 microphone*, the devices that run the component are listed (Home Assistant already knows their address and room) with a *Use* button. For a device not flashed yet, the form shows the ESPHome configuration to copy.
- Service API level 7: update the service from Home Assistant after updating the integration.
- The component is checked on a PC against the service client (audio, wrong password, takeover by a second client) and compiled for an ESP32 by the CI. It has not been tried on a real microphone yet.

## 0.9.2

- The *parent and child* advice no longer concerns a context at all (*Fireworks*, *Television*, *Music*...): a context only raises thresholds, so it has no alert rule that could conflict with its parent or child. 0.9.1 only covered two contexts together.
- A test now follows the gestures of the advice one after the other, from the sounds of every rule and every pair of rules, with the home recommendations that switch contexts on, and checks that it always ends: no advice undoes what another asks for. It found the loop of 0.9.1 before the fix, and none after.

## 0.9.1

- Fix: enabling *Fireworks* and *Firecracker* (what the fireworks advice and the advice drawn from a garden next door both do) raised a *parent and child* advice about those same two sounds, and choosing one of its buttons brought the first advice back. Two sounds that are only contexts, used to raise thresholds, are no longer treated as conflicting alerts.

## 0.9.0

- Advice between close sounds now offers a choice instead of plain text: one button per sound that is on, *Keep X only*, which switches the others off. The sound the catalog recommends comes first, as the main button. It covers close doorbell sounds, dog sounds (*Dog*, *Bark*, canids), glass sounds, shouts and screams, and any class that contains another one (parent and child, with no recommendation).
- *Music*: one button, keep *Music* as context and switch its sub-classes off. A broad class (such as *Dog*): one button that switches it off and switches on its sub-classes.
- After a choice the advice leaves *To do* and appears under *Applied* with its date and *Undo*. Sounds the choice switched off stay off after *Undo*, because their base value is off: the card says so before you click, and they come back from the Sounds tab.
- Service API level 6 (`choices` on warnings): update the service from Home Assistant after updating the integration. Without it the panel works but shows no choice buttons. In Repairs these advice stay plain alerts.
- Catalog rules say it once: `choose: {recommended: <sound>}` for a choice between the sounds of the rule, `fix` for a single gesture; `tools/validate.py` checks both.

## 0.8.1

- Fix for the Home Assistant validation (hassfest, red since 0.6.4): an issue in Repairs is either fixable or has a description, never both. The advice that has a *Fix* button now has its own entry whose confirmation shows the advice, then what will change. A test now guards this rule.

## 0.8.0

- The Advice tab is rebuilt around decisions. A summary at the top (*3 to do · 5 applied · 2 hidden*) and a filter by source, then four sections: *To do*, *Information*, *Applied*, *Hidden*.
- Every advice now says **why** (the problem), **what its button changes** (one line per setting, for example *Smoke detector: minimum duration 3 s*) and **where it stands**.
- **Undo** on every applied advice: it takes the settings of the advice off the source, so the base value of the catalog (or your global setting) applies again; the card says what will come back before you click. Afterwards the advice is back in *To do*, and you can hide it right away. For an advice that switched a sound off, the base value is *off*: undoing does not switch it back on (use the Sounds tab).
- An advice applied with its button leaves a small trace on its source (`applied_advice` in the configuration: rule, message, date, settings). That is what keeps an advice visible under *Applied* once its cause is gone from the list, with the date. The same trace is written by the *Fix* button of Home Assistant Repairs. Advice applied before this version has no date; it is shown while its warning is, and undone the same way.
- Hiding moved out of the folded settings: *Hide* on the card, *Show again* in the *Hidden* section. The level of each advice (information, warning, danger) is still adjustable, folded under *Importance*.
- No service API change: the service only checks the trace in the configuration.

## 0.7.0

- More advice now has an *Apply* button (and a *Fix* button in Home Assistant Repairs), when the warning says exactly what to do:
  - a threshold that is too low for a sound often triggered by mistake goes back to the suggested one;
  - a safety sound whose source schedule has gaps gets a continuous schedule of its own;
  - a sound sensitive to television, radio or music gets its inhibiting contexts switched on (*Television* and *Radio* for the sounds that react to them);
  - *Baby cry* asked to hold for 2 seconds when a cat is also listened to;
  - *Beep* switched off and 3 seconds required for *Smoke detector*; *Fire* and *Crackle* switched off as fire alerts;
  - a clip retention that the catalog forbids is removed from the source (when the global setting does not ask for it too).
- When the gesture switches something on or sets a duration the advice stays, marked *Already applied*. When it removes the cause (a sound switched off, a threshold corrected) the advice leaves the list.
- The confirmation of the Repairs fix now lists each change (*Beep: switched off*, *Smoke detector: minimum duration 3 s*...), not only the sounds switched on.
- Catalog rules can now carry a gesture made of `enable`, `disable` and `set` (duration, threshold, cooldown, retention); `tools/validate.py` checks it. The advice API format is unchanged, no service update is required beyond the version.

## 0.6.5

- The alert at the top of the Live view counts what the Advice tab shows first (advice to do and warnings), no longer the advice that is already applied: it used to announce an advice you could not find. A hidden advice is never counted.
- The alert is a link: a click opens the Advice tab on the first advice and highlights it. Each line of the summary in the Overview leads to its own advice in the same way.

## 0.6.4

- Repairs: an advice that is already applied no longer raises an alert in Home Assistant (the warning about fireworks and firecrackers kept coming back after the two sounds were enabled).
- Repairs: an advice that has a gesture is now fixable. The *Fix* button of the alert opens a confirmation that says what will be switched on, then saves it on the source, like the *Apply* button of the panel. Warnings without a gesture stay plain alerts.

## 0.6.3

- One list of advice: the recommendations of the Overview and the warnings of the Advice tab are now in the Advice tab. What can be done in one click has an *Apply* button; what is already in place says *Already applied* and is kept in a folded group at the bottom, so you can check it took effect. Warnings with nothing to apply stay information, with their display settings folded under *Display*. The Overview only summarises what needs attention and opens the tab.
- The warning about fireworks and firecrackers being mistaken for gunshots now has its gesture (enable those two sounds as contexts) and no longer contradicts the recommendation drawn from the home: it is one advice, shown once.
- Service API level 5 (`applied` and `apply` on warnings, `applied` on recommendations): update the service from Home Assistant after updating the integration.

## 0.6.2

- Fix: a recommendation drawn from the home (such as enabling the sounds of a TV next door) stayed in the list after being applied. The list now reads the saved configuration instead of a copy kept before the integration reloads, and recognises a sound switched on under its AudioSet name as well as under its id; a choice made on the source wins over the global one, as in the service.

## 0.6.1

- Fix: opening a panel right after an update no longer logs a "custom element already defined" error in the browser.
- Fix: the device registry lookup deprecated in recent Home Assistant versions is replaced.

## 0.6.0

- The kind of place of a source now comes from Home Structure: the type of its room (or the kind of its space) gives it automatically and follows any change there. Choosing a place in the source still overrides it. A room without a type is asked to get one in Home Structure. Needs Home Structure 0.6.0, which adds room types (master bedroom, child's bedroom, baby's room, guest room, game room, home cinema, gym, workshop, pantry, cellar, attic, staircase) organised in groups.
- Five new kinds of place so that every Home Structure room type has one: dining room, bathroom (and toilet), laundry and utility room, gym, storage (cellar, attic, pantry, dressing room).
- The source form shows a summary of the devices that count (in the room, in connected rooms, with the share of sound reaching the source); the detailed list and its settings are folded into expert settings.
- Fix: the rooms reached from a source could go beyond two connections, offering devices of far rooms.
- Service API level 4 (`PUT /sources/{id}/place`): update the service from Home Assistant after updating the integration.

## 0.5.0

- Clips tab: the size of each clip, the total of the selection and what all clips take on the disk (with the free space). Filters by source, sound, category (animals, fire…) and period.
- Delete one clip, a selection, everything the filters show, or all clips, after a confirmation that shows the number of clips and the space freed. Detections stay in the history; only the audio goes.
- Service API level 3 (`GET /clips`, `POST /clips/delete`): update the service from Home Assistant after updating the integration.

## 0.4.0

- Sound Recognition no longer describes rooms: the built-in "connected rooms" editor is removed (nothing is transferred; describe the home in Home Structure). Without Home Structure a source only sees the devices of its own room. Needs Home Structure 0.5.0 for the new recommendations.
- Recommendations from the home: the place of a source is proposed from the type of its room, and rules based on the spaces linked to it (street, garden, living room, garage…) propose the adaptive setting or the sounds to enable. The rules are a readable data file, `home_rules.yaml`.
- The plan in the Sources tab shows the type of each room and the kind of each outside space.

## 0.3.0

- The Sources tab draws the plan of your home as laid out in Home Structure (read-only, with the live state of each separation) and links to its editor. Needs Home Structure 0.4.0.
- New separation type *security grille* (grille or mesh door: almost no sound reduction), and a shutter named on one particular window or door of Home Structure now lowers only that separation.
- The update banner shows the version number without a leading "v".

## 0.2.1

- Fix a Home Assistant deprecation warning: audio source devices are now linked to the service device with its registry id (`via_device_id`).

## 0.2.0

- Update the service from Home Assistant: an Update entity and a panel banner tell when a newer release exists, one click installs it, and a notification says when the service is back online (or why the update failed).
- The service reports its `api_level`; a repair asks for an update when the service is too old for the integration.
- Context-aware sensitivity driven by Home Assistant devices (TV, music, vacuum…) and rooms, with a shared context between connected rooms.
- Home Structure (separate integration) is used for rooms, separations and opening sensors when installed; the internal description stays as a fallback.
- Manual update remains possible: `git -C /opt/sound-recognition-ha pull && bash /opt/sound-recognition-ha/deploy/install.sh` (needed once to install the update helper).

## 0.1.0

- First release: YAMNet service, Home Assistant integration, sidebar panel.
