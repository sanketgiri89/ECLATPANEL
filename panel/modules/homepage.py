"""Customizable home page (Dashboard): per-user widget layouts, admin defaults, customer announcement.

A layout is {"v": 1, "widgets": [{"id": "w1a2b", "type": "stats", "size": "s|m|l|full", "settings": {...}}]}.
Every widget type has a settings schema below; anything unknown is dropped, anything invalid is refused.
Admin-only widget types can never be saved by (or served to) customers.

    GET  /api/homepage/me               the caller's layout (own > plan default > role default > built-in)
    POST /api/homepage/me               {"layout": {...}} save, or {"reset": true} to go back to the default
    GET  /api/homepage/defaults         admin: default layouts (admins, customers, per hosting plan)
    POST /api/homepage/defaults         admin: {"target": "admin"|"customer"|"plan:<id>", "layout": {...}|null,
                                        "replace_existing": bool}  (null clears a default)
    POST /api/homepage/announcement     admin: {"text", "level": "info"|"warn", "expires": unix|0} ("" text clears)
"""
import re
import json
import time

from flask import Blueprint, request

import core
from core import ok, check, query, execute, oplog, get_setting, set_setting, PanelError

bp = Blueprint("homepage", __name__, url_prefix="/api/homepage")
ADMIN_PATHS = ("/api/homepage/defaults", "/api/homepage/announcement")

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS homepage_layouts (user_id INTEGER PRIMARY KEY, layout TEXT, updated INTEGER);
""")

MAX_BYTES = 48 * 1024        # stored JSON per layout
MAX_WIDGETS = 40
SIZES = ("s", "m", "l", "full")
ID_RE = re.compile(r"^[a-z0-9-]{1,24}$")
ACTION_RE = re.compile(r"^(create|page):[a-z0-9-]{1,40}$")
DOC_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
TZ_RE = re.compile(r"^[A-Za-z]{1,20}(/[A-Za-z0-9_+\-]{1,30}){0,2}$")
RANGES = ("1m", "5m", "15m")

# settings schema: key -> (kind, *args)
#   ("str", maxlen) ("text", maxlen) ("int", lo, hi) ("bool",) ("enum", choices) ("list", item_re|choices, max)
#   ("ints", max) ("links", max)
COMMON = {"title": ("str", 60), "refresh": ("int", 0, 3600)}
WIDGETS = {
    "welcome":   (False, {"greeting": ("str", 80), "subtitle": ("str", 200), "bg": ("enum", ("gradient", "brand", "none")),
                          "show_health": ("bool",)}),
    "announce":  (True, {}),
    "quick":     (False, {"actions": ("list", ACTION_RE, 16), "style": ("enum", ("tiles", "list"))}),
    "stats":     (True, {"metrics": ("list", ("cpu", "mem", "disk", "load", "net"), 5), "range": ("enum", RANGES)}),
    "traffic":   (True, {"show": ("enum", ("both", "net", "io")), "range": ("enum", RANGES)}),
    "sysinfo":   (True, {}),
    "storage":   (True, {}),
    "procs":     (True, {"count": ("int", 3, 25), "sort": ("enum", ("mem", "cpu"))}),
    "counts":    (False, {}),
    "plan":      (False, {"show": ("list", ("sites", "dbs", "mail", "ftp", "cron", "disk"), 6)}),
    "resources": (False, {"count": ("int", 3, 20)}),
    "sites":     (False, {"count": ("int", 3, 50), "filter": ("enum", ("all", "active", "stopped", "nossl"))}),
    "installs":  (False, {"count": ("int", 3, 20)}),
    "monitors":  (False, {"ids": ("ints", 30), "count": ("int", 3, 30)}),
    "security":  (True, {"source": ("enum", ("both", "server", "panel"))}),
    "backups":   (False, {}),
    "activity":  (False, {"count": ("int", 3, 30), "filter": ("str", 40)}),
    "notifs":    (False, {"count": ("int", 3, 20)}),
    "email":     (False, {}),
    "disk":      (False, {"count": ("int", 3, 15)}),
    "claude":    (False, {"count": ("int", 1, 10)}),
    "docs":      (False, {"keys": ("list", DOC_RE, 12)}),
    "note":      (False, {"text": ("text", 4000), "tone": ("enum", ("plain", "info", "warn"))}),
    "links":     (False, {"links": ("links", 20)}),
    "clock":     (False, {"tz": ("str", 64), "seconds": ("bool",), "server": ("bool",)}),
}

BUILTIN = {
    "admin": [("welcome", "full", {}), ("quick", "full", {}), ("stats", "full", {}), ("sites", "l", {}),
              ("security", "s", {}), ("traffic", "m", {}), ("monitors", "m", {}), ("sysinfo", "s", {}),
              ("storage", "s", {}), ("counts", "s", {}), ("procs", "l", {}), ("activity", "s", {})],
    "customer": [("welcome", "full", {}), ("quick", "full", {}), ("plan", "full", {}), ("sites", "l", {}),
                 ("resources", "s", {}), ("backups", "s", {}), ("email", "s", {}), ("monitors", "s", {}),
                 ("docs", "s", {})],
}


def builtin(role):
    return {"v": 1, "widgets": [{"id": f"d{i}{t[:6]}", "type": t, "size": s, "settings": dict(st)}
                                for i, (t, s, st) in enumerate(BUILTIN[role])]}


def _https(url):
    return isinstance(url, str) and re.match(r"^https://[^\s/$.?#][^\s<>\"']*$", url) and len(url) <= 500


def clean_settings(wtype, raw):
    check(isinstance(raw, dict), "Widget settings must be an object")
    schema = {**COMMON, **WIDGETS[wtype][1]}
    out = {}
    for k, v in raw.items():
        spec = schema.get(k)
        if not spec or v is None:
            continue          # unknown keys are dropped
        kind = spec[0]
        if kind in ("str", "text"):
            check(isinstance(v, str), f"{k}: expected text")
            v = v.replace("\r\n", "\n")
            if kind == "str":
                v = " ".join(v.split())
            check(len(v) <= spec[1], f"{k}: at most {spec[1]} characters")
            if k == "tz" and v:
                check(TZ_RE.match(v), "Unknown time zone")
            out[k] = v
        elif kind == "int":
            check(isinstance(v, int) and not isinstance(v, bool) and spec[1] <= v <= spec[2], f"{k}: must be {spec[1]}-{spec[2]}")
            out[k] = v
        elif kind == "bool":
            check(isinstance(v, bool), f"{k}: expected true or false")
            out[k] = v
        elif kind == "enum":
            check(v in spec[1], f"{k}: invalid choice")
            out[k] = v
        elif kind == "list":
            check(isinstance(v, list) and len(v) <= spec[2], f"{k}: at most {spec[2]} items")
            items = []
            for it in v:
                good = isinstance(it, str) and (it in spec[1] if isinstance(spec[1], tuple) else spec[1].match(it))
                check(good, f"{k}: invalid item")
                if it not in items:
                    items.append(it)
            out[k] = items
        elif kind == "ints":
            check(isinstance(v, list) and len(v) <= spec[1], f"{k}: at most {spec[1]} items")
            check(all(isinstance(i, int) and not isinstance(i, bool) and 0 < i < 2 ** 31 for i in v), f"{k}: invalid id")
            out[k] = list(dict.fromkeys(v))
        elif kind == "links":
            check(isinstance(v, list) and len(v) <= spec[1], f"At most {spec[1]} links")
            links = []
            for it in v:
                check(isinstance(it, dict), "Invalid link")
                title, url = " ".join(str(it.get("title") or "").split())[:60], str(it.get("url") or "").strip()
                check(_https(url), f"Links must start with https:// ({url[:40] or 'empty'})")
                links.append({"title": title or re.sub(r"^https://", "", url)[:60], "url": url})
            out[k] = links
    return out


def validate(layout, role):
    """Return a clean layout or raise PanelError. role: 'admin' | 'customer'."""
    check(isinstance(layout, dict), "Layout must be an object")
    ws = layout.get("widgets")
    check(isinstance(ws, list), "Layout needs a widget list")
    check(len(ws) <= MAX_WIDGETS, f"At most {MAX_WIDGETS} widgets on the home page")
    out, seen = [], set()
    for w in ws:
        check(isinstance(w, dict), "Invalid widget")
        wid, wtype, size = w.get("id"), w.get("type"), w.get("size", "m")
        check(isinstance(wid, str) and ID_RE.match(wid), "Invalid widget id")
        check(wid not in seen, "Duplicate widget id")
        seen.add(wid)
        check(wtype in WIDGETS, f"Unknown widget: {str(wtype)[:30]}")
        check(role == "admin" or not WIDGETS[wtype][0], "That widget is only available to the server administrator")
        check(size in SIZES, "Invalid widget size")
        out.append({"id": wid, "type": wtype, "size": size, "settings": clean_settings(wtype, w.get("settings") or {})})
    clean = {"v": 1, "widgets": out}
    check(len(json.dumps(clean)) <= MAX_BYTES, "Layout is too large")
    return clean


def strip_for(layout, role):
    """Drop widgets the role may not see (used when serving stored/default layouts)."""
    if role == "admin" or not layout:
        return layout
    return {**layout, "widgets": [w for w in layout.get("widgets", []) if w.get("type") in WIDGETS and not WIDGETS[w["type"]][0]]}


def role_of(u):
    return "admin" if u and u["role"] == "admin" else "customer"


def defaults_store():
    try:
        d = json.loads(get_setting("homepage_defaults") or "{}")
    except ValueError:
        d = {}
    return {"admin": d.get("admin"), "customer": d.get("customer"), "plans": d.get("plans") or {}}


def default_for(u):
    role = role_of(u)
    d = defaults_store()
    if role == "customer" and u.get("plan_id") and d["plans"].get(str(u["plan_id"])):
        return d["plans"][str(u["plan_id"])], "plan"
    if d.get(role):
        return d[role], role
    return builtin(role), "builtin"


def announcement(include_inactive=False):
    try:
        a = json.loads(get_setting("homepage_announce") or "{}")
    except ValueError:
        a = {}
    if not a.get("text"):
        return None
    a["expired"] = bool(a.get("expires") and a["expires"] < time.time())
    if a["expired"] and not include_inactive:
        return None
    return a


# --------------------------------------------------------------------------- routes
@bp.get("/me")
def get_me():
    u = core.me()
    role = role_of(u)
    row = query("SELECT layout, updated FROM homepage_layouts WHERE user_id=?", (u["id"],), one=True)
    layout, source = None, "own"
    if row:
        try:
            layout = json.loads(row["layout"])
        except ValueError:
            layout = None
    if not layout:
        layout, source = default_for(u)
    return ok({"layout": strip_for(layout, role), "source": source, "role": role,
               "announcement": announcement(include_inactive=role == "admin"),
               "updated": row["updated"] if row else 0, "max_widgets": MAX_WIDGETS,
               "server_time": int(time.time())})


@bp.post("/me")
def save_me():
    u = core.me()
    d = core.json_body(request)
    if d.get("reset"):
        execute("DELETE FROM homepage_layouts WHERE user_id=?", (u["id"],))
        layout, source = default_for(u)
        return ok({"layout": strip_for(layout, role_of(u)), "source": source}, "Home page reset to the default")
    clean = validate(d.get("layout"), role_of(u))
    execute("INSERT INTO homepage_layouts(user_id, layout, updated) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET layout=excluded.layout, updated=excluded.updated",
            (u["id"], json.dumps(clean), int(time.time())))
    return ok({"layout": clean, "source": "own"}, "Home page saved")


@bp.get("/defaults")
def get_defaults():
    core.admin_only()
    d = defaults_store()
    plans = query("SELECT id, name FROM plans ORDER BY id")
    return ok({"admin": d["admin"], "customer": d["customer"], "plans": d["plans"],
               "plan_list": plans, "builtin": {"admin": builtin("admin"), "customer": builtin("customer")},
               "customized": query("SELECT COUNT(*) n FROM homepage_layouts h JOIN users u ON u.id=h.user_id "
                                   "WHERE u.role='customer'", one=True)["n"]})


@bp.post("/defaults")
def save_defaults():
    core.admin_only()
    d = core.json_body(request)
    target = str(d.get("target") or "")
    store = defaults_store()
    layout = d.get("layout")
    if target == "admin":
        role = "admin"
    elif target == "customer" or target.startswith("plan:"):
        role = "customer"
    else:
        raise PanelError("Unknown default target")
    clean = validate(layout, role) if layout is not None else None
    label = target
    if target.startswith("plan:"):
        try:
            pid = int(target[5:])
        except ValueError:
            raise PanelError("Unknown hosting plan")
        plan = query("SELECT id, name FROM plans WHERE id=?", (pid,), one=True)
        check(plan, "Unknown hosting plan")
        label = f"plan {plan['name']}"
        if clean is None:
            store["plans"].pop(str(pid), None)
        else:
            store["plans"][str(pid)] = clean
    else:
        store[target] = clean
    set_setting("homepage_defaults", json.dumps(store))
    replaced = 0
    if d.get("replace_existing") and clean is not None:
        if target == "admin":
            sub, args = "SELECT id FROM users WHERE role='admin'", ()
        elif target == "customer":
            sub, args = "SELECT id FROM users WHERE role='customer'", ()
        else:
            sub, args = "SELECT id FROM users WHERE role='customer' AND plan_id=?", (pid,)
        replaced = query(f"SELECT COUNT(*) n FROM homepage_layouts WHERE user_id IN ({sub})", args, one=True)["n"]
        execute(f"DELETE FROM homepage_layouts WHERE user_id IN ({sub})", args)
    oplog("homepage_default", f"{label}: {'cleared' if clean is None else 'saved'}"
                              f"{f', reset {replaced} custom layout(s)' if replaced else ''}")
    return ok({"replaced": replaced}, "Default home page cleared" if clean is None else
              f"Default home page saved for {'all ' + target + 's' if target in ('admin', 'customer') else label}")


@bp.post("/announcement")
def save_announcement():
    core.admin_only()
    d = core.json_body(request)
    text = str(d.get("text") or "").replace("\r\n", "\n").strip()
    check(len(text) <= 1000, "The announcement can be at most 1000 characters")
    if not text:
        set_setting("homepage_announce", "{}")
        oplog("homepage_announce", "cleared")
        return ok(None, "Announcement removed")
    level = d.get("level") if d.get("level") in ("info", "warn") else "info"
    exp = d.get("expires") or 0
    check(isinstance(exp, int) and not isinstance(exp, bool) and exp >= 0, "Invalid expiry")
    check(not exp or exp > time.time(), "The expiry must be in the future")
    a = {"id": int(time.time()), "text": text, "level": level, "expires": exp}
    set_setting("homepage_announce", json.dumps(a))
    oplog("homepage_announce", f"{level}: {text[:120]}")
    return ok(a, "Announcement published to all customers")
