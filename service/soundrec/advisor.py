"""Warnings about the selected classes: close classes, risky combinations, per-source settings."""
from . import catalog as cat_mod
from . import settings as st
from .config import LISTENS_NOTHING, SOURCE_OFFLINE, advice_entry

NEW_SOURCE_GRACE_S = 3600     # a source added less than this ago is given time to be set up before it is said to listen to nothing
SHOWN_SOUNDS = 6

TEXTS = {
    "en": {
        "source_offline": "« {source} » has not delivered any sound for {minutes} min, so it detects nothing (fire alarm and glass break included). Last error: {error}. Use « Reconnect » on the source, then check the camera or microphone and its stream.",
        "listens_nothing_place": "« {source} » is on but listens to no sound, so it detects nothing. For {environment}, the preset « {preset} » proposes: {classes}.",
        "listens_nothing_unknown": "« {source} » is on but listens to no sound, so it detects nothing. Tell the panel what kind of place it is in to get sounds proposed, or choose the sounds yourself.",
    },
    "fr": {
        "source_offline": "« {source} » ne fournit plus de son depuis {minutes} min, donc elle ne détecte rien (alarme incendie et bris de verre compris). Dernière erreur : {error}. Utilisez « Reconnecter » sur la source, puis vérifiez la caméra ou le micro et son flux.",
        "listens_nothing_place": "« {source} » est activée mais n'écoute aucun son, donc elle ne détecte rien. Pour {environment}, le préréglage « {preset} » propose : {classes}.",
        "listens_nothing_unknown": "« {source} » est activée mais n'écoute aucun son, donc elle ne détecte rien. Indiquez dans le panneau le type de pièce pour que des sons vous soient proposés, ou choisissez les sons vous-même.",
    },
}


class _Safe(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def _fmt(text, **kw):
    return (text or "").format_map(_Safe(**kw))


# How each field of a gesture is compared with the resolved value to tell that it is already in place
_AT_LEAST, _AT_MOST = {"min_duration_s", "threshold"}, {"clip_retention_days"}


def _gesture(sid, fix, enabled, res):
    """A gesture {enable: [mid], disable: [mid], set: {mid: {field: value}}} -> (patch for the panel | None, already in place).
    `disable` and `set` only concern sounds that are listened to on this source."""
    cp = {}
    for m in fix.get("enable") or []:
        cp.setdefault(m, {})["enabled"] = True
    for m in fix.get("disable") or []:
        if m in enabled:
            cp.setdefault(m, {})["enabled"] = False
    for m, vals in (fix.get("set") or {}).items():
        if m in enabled:
            cp.setdefault(m, {}).update(vals)
    if not cp:
        return None, False

    def ok(m, k, v):
        if k == "enabled":
            return (m in enabled) == v
        cur = (res.get(m) or {}).get(k)
        if cur is None:
            return False
        return cur >= v if k in _AT_LEAST else cur <= v if k in _AT_MOST else cur == v

    return {"source": sid, "class_patch": cp}, all(ok(m, k, v) for m, b in cp.items() for k, v in b.items())


def _keep_choices(sid, hit, recommended, enabled, res):
    """One gesture per sound that is on: keep it, switch the other close sounds off. The recommended one comes first."""
    out = []
    for keep in sorted(hit, key=lambda m: m != recommended):
        patch, _ = _gesture(sid, {"disable": [m for m in hit if m != keep]}, enabled, res)
        if patch:
            out.append({"keep": keep, "recommended": keep == recommended, "apply": patch})
    return out


def _apply_overrides(cfg, catalog, out):
    """Apply `advice` overrides (source level wins over global). `ignore` on a safety warning needs confirm: true."""
    srcs = {s["id"]: s for s in cfg.get("sources", [])}
    final = []
    for w in out:
        w["safety"] = any(st.is_safety(catalog.get(m)) for m in w["classes"])
        entry = (srcs[w["source"]].get("advice") or {}).get(w["rule"])
        if entry is None:
            entry = (cfg.get("advice") or {}).get(w["rule"])
        lvl, confirm = advice_entry(entry)
        if lvl in (None, "default"):
            final.append(w)
        elif lvl == "ignore":
            if w["safety"] and not confirm:
                final.append(w)  # protected: a safety warning is only hidden when explicitly confirmed
            continue
        else:
            w["level"] = lvl
            final.append(w)
    return final


def _listens_nothing(src, lang, merged, catalog, places, ages):
    """The warning for a source that is on but listens to no sound, with the preset of its kind of room as the way out (None when it does not apply)."""
    sid = src["id"]
    if ages is not None and ages.get(sid, 0) < NEW_SOURCE_GRACE_S:
        return None
    txt = {**TEXTS["en"], **TEXTS.get(lang, {})}
    sname = src.get("name") or sid
    envs = {e["id"]: e for e in merged["environments"]}
    env = envs.get(src.get("environment") or (places or {}).get(sid))
    preset = next((q for q in merged.get("presets", []) if env and q.get("place") == env["id"]), None)
    names = {c["mid"]: c["name"] for c in merged["classes"]}
    row = {"rule": LISTENS_NOTHING, "kind": "auto", "level": "warning", "source": sid, "classes": [], "applied": False, "choices": []}
    if preset is None:
        return {**row, "message": txt["listens_nothing_unknown"].format(source=sname), "apply": None}
    sounds = []
    for key, blk in preset["sounds"].items():
        try:
            mid = catalog.get(key)["mid"]
        except KeyError:
            continue
        if (blk or {}).get("enabled", True) and mid in names:
            sounds.append(names[mid])
    shown = ", ".join(sounds[:SHOWN_SOUNDS]) + (f" (+{len(sounds) - SHOWN_SOUNDS})" if len(sounds) > SHOWN_SOUNDS else "")
    return {**row, "apply": {"source": sid, "add_presets": [preset["id"]]},
            "message": txt["listens_nothing_place"].format(source=sname, environment=env["name"], preset=preset["name"], classes=shown)}


def compute(cfg, lang="en", root=None, overrides=True, places=None, ages=None, offline=None):
    """List of warnings: {rule, kind, level, source, classes (mids), safety, message}.
    `places` ({source: kind of room}, deduced by the integration) and `ages` ({source: seconds since it was first seen}), `offline` ({source: (seconds disconnected, last error)}) only matter for
    the warning about a source that listens to nothing: the first names the sounds to propose, the second leaves a new source time to be set up."""
    merged = cat_mod.load_lang(lang, root)
    raw = cat_mod.load_raw(root)
    catalog = st.Catalog(raw)
    by = {c["mid"]: c for c in merged["classes"]}
    rules = {r["id"]: r for r in merged["rules"]}
    autos = {r["id"]: r for r in merged["auto_rules"]}
    out = []
    txt = {**TEXTS["en"], **TEXTS.get(lang, {})}
    for src in cfg.get("sources", []):
        if not src.get("enabled", True):
            continue
        sid = src["id"]
        if offline and sid in offline:           # {source: (seconds without sound, last error)}: down long enough to be reported
            secs, err = offline[sid]
            out.append({"rule": SOURCE_OFFLINE, "kind": "auto", "level": "danger", "source": sid, "classes": [], "apply": None, "applied": False,
                        "choices": [], "message": txt["source_offline"].format(source=src.get("name") or sid, minutes=max(1, int(secs // 60)),
                                                                              error=err or "?")})
        sname = src.get("name") or sid
        res = {}
        for mid in by:
            r = st.resolve(cfg, catalog, sid, mid)
            if r["enabled"]:
                res[mid] = r
        enabled = set(res)
        if not enabled:
            row = _listens_nothing(src, lang, merged, catalog, places, ages)
            if row:
                out.append(row)

        def add(rule, kind, level, classes, message, fix=None, keep=None):
            row = {"rule": rule, "kind": kind, "level": level, "source": sid, "classes": list(classes), "message": message,
                   "apply": None, "applied": False, "choices": []}
            if keep is not None:          # a choice between close sounds: no single gesture, one per sound to keep
                row["choices"] = _keep_choices(sid, list(classes), keep.get("recommended"), enabled, res)
            if fix:                       # a warning that has a gesture: the patch the panel applies, and whether it is already in place
                row["apply"], row["applied"] = _gesture(sid, fix, enabled, res)
            out.append(row)

        # catalog groups: several members enabled on the same source
        for g in merged["groups"]:
            hit = [m for m in g["members"] if m in enabled]
            if len(hit) >= 2:
                add(g["id"], "group", "info", hit, f"{g['name']}: {g['risk']} {g['advice']}")
        # specific combination rules
        for r in rules.values():
            hit = [m for m in r["classes"] if m in enabled]
            ok = {"all": len(hit) == len(r["classes"]), "at_least_two": len(hit) >= 2, "any": len(hit) >= 1}[r["match"]]
            if ok:
                add(r["id"], "rule", r["level"], hit, r["message"], r.get("fix"), r.get("choose"))
        # automatic rules
        for mid in enabled:
            c, r = by[mid], res[mid]
            name = c["name"]
            for other in c["descendants"]:
                # a context (Fireworks, Television, Music) only raises thresholds: it has no alert rule that could conflict with its parent or child
                if other in enabled and "context" not in (c["role"], by[other]["role"]):
                    add("parent_child", "auto", autos["parent_child"]["level"], [mid, other],
                        _fmt(autos["parent_child"]["message"], parent=name, child=by[other]["name"]), keep={})
            if c["clip_forbidden"] and r["clip_retention_days"] > 0:
                add("clip_forbidden", "auto", "warning", [mid], _fmt(autos["clip_forbidden"]["message"], **{"class": name}),
                    {"set": {mid: {"clip_retention_days": 0}}} if _retention_on_source(cfg, src, mid) else None)
            if c["false_positives"]["level"] == "high" and r["threshold"] < c["suggestions"]["threshold"]:
                add("low_threshold_high_fp", "auto", autos["low_threshold_high_fp"]["level"], [mid],
                    _fmt(autos["low_threshold_high_fp"]["message"], **{"class": name}),
                    {"set": {mid: {"threshold": c["suggestions"]["threshold"]}}})
            if c["role"] == "generic":
                ex = ", ".join(by[d]["name"] for d in c["descendants"][:3])
                add("generic_class", "auto", autos["generic_class"]["level"], [mid],
                    _fmt(autos["generic_class"]["message"], **{"class": name}, examples=ex),
                    {"disable": [mid], "enable": c["descendants"][:3]})
            if c["inhibiting_contexts"] and not any(x in enabled for x in c["inhibiting_contexts"]):
                add("missing_context", "auto", autos["missing_context"]["level"], [mid],
                    _fmt(autos["missing_context"]["message"], **{"class": name}),
                    {"enable": [x for x in c["inhibiting_contexts"] if x in by]})
    # per-source settings rules (schedule gaps, volume gate, clips)
    srcname = {s["id"]: (s.get("name") or s["id"]) for s in cfg.get("sources", [])}
    for rule, sid, cname, params in st.warnings(cfg, catalog):
        c = catalog.get(cname)
        a = autos[rule]
        out.append({"rule": rule, "kind": "auto", "level": a["level"], "source": sid, "classes": [c["mid"]],
                    "message": _fmt(a["message"], **{"class": by[c["mid"]]["name"]}, source=srcname[sid], **params),
                    # the gap in a safety class's schedule is closed by giving it a continuous schedule of its own
                    "apply": {"source": sid, "class_patch": {c["mid"]: {"schedule": {"mode": "continuous"}}}} if rule == "schedule_gap_safety" else None,
                    "applied": False, "choices": []})
    return _apply_overrides(cfg, catalog, out) if overrides else _apply_overrides({**cfg, "advice": {}, "sources": [{**s, "advice": {}} for s in cfg.get("sources", [])]}, catalog, out)


def _retention_on_source(cfg, src, mid):
    """The explicit retention lives only on this source (a patch on the source can remove it); False if the global class block carries one too."""
    catalog = st.Catalog(cat_mod.load_raw())
    on = lambda blk: any(catalog.get(k)["mid"] == mid and (v or {}).get("clip_retention_days", 0) > 0 for k, v in (blk or {}).items())
    return on(src.get("classes")) and not on(cfg.get("classes"))
