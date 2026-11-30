"""Appearance: per-user UI themes and layouts, plus admin branding / white-label defaults.

API (logged in):
  GET  /api/themes/me        effective prefs for the current user + options + brand
  POST /api/themes/me        save own prefs (partial updates; {"reset": true} goes back to defaults)
  GET  /api/themes/brand     branding that applies to the current user
Admin only:
  GET/POST /api/themes/admin defaults for new users / login page, forced theme, panel name + accent
Public (no login, so the sign-in page can use it before anyone is logged in):
  GET  /theme/boot.js        tiny synchronous script that sets data-theme etc. before first paint
  GET  /theme/brand.json     non-sensitive branding (name, accent, login theme)
"""
import json
import re
import time

from flask import Blueprint, request, Response

import core
from core import ok, query, execute, oplog, check, get_setting, set_setting

bp = Blueprint("themes", __name__, url_prefix="/api/themes")
# Public, read-only helpers for the login page. app.py registers any module-level `hook_bp`
# and its guard only enforces login on /api/ and /ws/, so these work without a session.
hook_bp = Blueprint("themes_public", __name__, url_prefix="/theme")
ADMIN_PATHS = ("/api/themes/admin",)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS user_prefs (
  user_id INTEGER PRIMARY KEY, theme TEXT, layout TEXT, density TEXT, radius TEXT, font TEXT,
  accent TEXT DEFAULT '', scale INTEGER DEFAULT 100, reduce_motion INTEGER DEFAULT 0, updated INTEGER);
""")

THEMES = {
    "dark": "Eclatrecon Dark", "light": "Eclatrecon Light", "system": "System",
    "midnight": "Midnight Blue", "graphite": "Graphite", "emerald": "Emerald", "violet": "Violet",
    "contrast": "High Contrast",
}
LAYOUTS = {"sidebar": "Sidebar", "compact": "Compact sidebar", "top": "Top navigation"}
DENSITIES = {"comfortable": "Comfortable", "compact": "Compact"}
RADII = {"rounded": "Rounded", "sharp": "Sharp"}
FONTS = {"instrument": "Instrument Sans", "inter": "Inter", "system": "System UI", "atkinson": "Atkinson Hyperlegible"}
SCALES = (90, 100, 110, 120)
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .&'_+-]{0,39}$")
FIELDS = ("theme", "layout", "density", "radius", "font", "accent", "scale", "reduce_motion")
DEFAULT_NAME = "Eclatrecon"


# --------------------------------------------------------------------------- validation
def _choice(val, allowed, what):
    v = str(val or "").strip().lower()
    check(v in allowed, f"Unknown {what}: choose one of {', '.join(allowed)}")
    return v


def _accent(val):
    v = str(val or "").strip()
    if v == "":
        return ""
    check(HEX_RE.match(v), "Accent must be a 6-digit hex colour like #E60000")
    return v.lower()


def _scale(val):
    try:
        v = int(val)
    except (TypeError, ValueError):
        v = None
    check(v in SCALES, f"Font size must be one of {', '.join(map(str, SCALES))} (%)")
    return v


def _bool(val):
    if isinstance(val, bool):
        return 1 if val else 0
    check(str(val).strip().lower() in ("0", "1", "true", "false", "on", "off", ""), "reduce_motion must be true or false")
    return 1 if str(val).strip().lower() in ("1", "true", "on") else 0


VALIDATORS = {
    "theme": lambda v: _choice(v, THEMES, "theme"),
    "layout": lambda v: _choice(v, LAYOUTS, "layout"),
    "density": lambda v: _choice(v, DENSITIES, "density"),
    "radius": lambda v: _choice(v, RADII, "corner style"),
    "font": lambda v: _choice(v, FONTS, "font"),
    "accent": _accent,
    "scale": _scale,
    "reduce_motion": _bool,
}


# --------------------------------------------------------------------------- settings (admin)
def brand_settings():
    def theme_or(key, dflt, allowed):
        v = get_setting(key, dflt) or dflt
        return v if v in allowed else dflt
    accent = get_setting("theme_brand_accent", "") or ""
    return {
        "name": get_setting("theme_brand_name", "") or "",
        "accent": accent if HEX_RE.match(accent) else "",
        "default_theme": theme_or("theme_default", "dark", THEMES),
        "default_layout": theme_or("theme_default_layout", "sidebar", LAYOUTS),
        "login_theme": theme_or("theme_login", "dark", list(THEMES) + ["device"]),
        "force_theme": theme_or("theme_force", "", list(THEMES) + [""]),
    }


def defaults():
    b = brand_settings()
    return {"theme": b["default_theme"], "layout": b["default_layout"], "density": "comfortable", "radius": "rounded",
            "font": "instrument", "accent": "", "scale": 100, "reduce_motion": 0}


def _is_customer(user):
    return bool(user) and user.get("role") == "customer"


def stored_prefs(uid):
    return query("SELECT * FROM user_prefs WHERE user_id=?", (uid,), one=True)


def effective(user):
    """Defaults <- the user's saved prefs <- admin branding / forced theme (customers only)."""
    b = brand_settings()
    prefs = defaults()
    row = stored_prefs(user["id"]) if user else None
    if row:
        for k in FIELDS:
            if row.get(k) is not None and row.get(k) != "":
                prefs[k] = row[k]
            elif k == "accent":
                prefs[k] = ""
        # stored values may predate a validator change: fall back to defaults for anything invalid
        for k in FIELDS:
            try:
                prefs[k] = VALIDATORS[k](prefs[k])
            except core.PanelError:
                prefs[k] = defaults()[k]
    locked = {"theme": False, "accent": False}
    cust = _is_customer(user)
    if cust and b["force_theme"]:
        prefs["theme"] = b["force_theme"]
        locked["theme"] = True
        if b["accent"]:
            prefs["accent"] = b["accent"]
            locked["accent"] = True
    elif cust and b["accent"] and not (row and row.get("accent")):
        prefs["accent"] = b["accent"]
    prefs["reduce_motion"] = bool(prefs["reduce_motion"])
    return prefs, locked, bool(row)


def brand_for(user):
    b = brand_settings()
    apply = user is None or _is_customer(user)   # admin keeps the stock Eclatrecon look
    return {"name": (b["name"] or DEFAULT_NAME) if apply else DEFAULT_NAME, "custom_name": bool(b["name"]) and apply,
            "accent": b["accent"] if apply else "", "login_theme": b["login_theme"], "forced": bool(b["force_theme"]) and apply}


def options():
    return {"themes": THEMES, "layouts": LAYOUTS, "densities": DENSITIES, "radii": RADII, "fonts": FONTS,
            "scales": list(SCALES)}


def _me_payload():
    u = core.me()
    prefs, locked, saved = effective(u)
    return {"prefs": prefs, "locked": locked, "saved": saved, "defaults": defaults(), "brand": brand_for(u),
            "options": options(), "admin": core.is_admin()}


# --------------------------------------------------------------------------- routes
@bp.get("/me")
def get_me():
    return ok(_me_payload())


@bp.post("/me")
def save_me():
    u = core.me()
    check(u, "Not logged in")
    body = core.json_body(request)
    if body.get("reset"):
        execute("DELETE FROM user_prefs WHERE user_id=?", (u["id"],))
        return ok(_me_payload(), "Appearance reset to the defaults")
    unknown = [k for k in body if k not in FIELDS]
    check(not unknown, f"Unknown setting: {', '.join(map(str, unknown))[:80]}")
    check(body, "Nothing to save")
    clean = {k: VALIDATORS[k](body[k]) for k in FIELDS if k in body}
    b = brand_settings()
    if _is_customer(u) and b["force_theme"]:
        check("theme" not in clean or clean["theme"] == b["force_theme"],
              "Your hosting provider has set the panel theme, so it can't be changed here")
        check("accent" not in clean or not b["accent"] or clean["accent"] in ("", b["accent"]),
              "Your hosting provider has set the accent colour, so it can't be changed here")
    row = stored_prefs(u["id"])
    cur = {k: row[k] for k in FIELDS} if row else defaults()   # accent "" = follow the theme / provider accent
    cur.update(clean)
    execute("INSERT INTO user_prefs(user_id,theme,layout,density,radius,font,accent,scale,reduce_motion,updated) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET theme=excluded.theme, layout=excluded.layout, "
            "density=excluded.density, radius=excluded.radius, font=excluded.font, accent=excluded.accent, "
            "scale=excluded.scale, reduce_motion=excluded.reduce_motion, updated=excluded.updated",
            (u["id"], cur["theme"], cur["layout"], cur["density"], cur["radius"], cur["font"], cur["accent"] or "",
             int(cur["scale"]), int(cur["reduce_motion"]), int(time.time())))
    return ok(_me_payload(), "Appearance saved")


@bp.get("/brand")
def get_brand():
    return ok(brand_for(core.me()))


@bp.get("/admin")
def get_admin():
    core.admin_only()
    return ok({"settings": brand_settings(), "options": options(),
               "customers_with_prefs": (query("SELECT COUNT(*) n FROM user_prefs p JOIN users u ON u.id=p.user_id "
                                              "WHERE u.role='customer'", one=True) or {"n": 0})["n"]})


@bp.post("/admin")
def save_admin():
    core.admin_only()
    body = core.json_body(request)
    allowed = ("name", "accent", "default_theme", "default_layout", "login_theme", "force_theme")
    unknown = [k for k in body if k not in allowed]
    check(not unknown, f"Unknown setting: {', '.join(map(str, unknown))[:80]}")
    check(body, "Nothing to save")
    changes = {}
    if "name" in body:
        name = " ".join(str(body["name"] or "").split())
        check(name == "" or NAME_OK.match(name), "Panel name: 1-40 letters, digits, spaces or . & ' _ + -")
        changes["theme_brand_name"] = name
    if "accent" in body:
        changes["theme_brand_accent"] = _accent(body["accent"])
    if "default_theme" in body:
        changes["theme_default"] = _choice(body["default_theme"], THEMES, "theme")
    if "default_layout" in body:
        changes["theme_default_layout"] = _choice(body["default_layout"], LAYOUTS, "layout")
    if "login_theme" in body:
        changes["theme_login"] = _choice(body["login_theme"], list(THEMES) + ["device"], "login theme")
    if "force_theme" in body:
        v = str(body["force_theme"] or "").strip().lower()
        changes["theme_force"] = "" if v in ("", "none", "off") else _choice(v, THEMES, "theme")
    for k, v in changes.items():
        set_setting(k, v)
    oplog("appearance_defaults", ", ".join(f"{k.replace('theme_', '')}={v or '-'}" for k, v in changes.items())[:200])
    return ok({"settings": brand_settings(), "options": options()}, "Branding and defaults saved")


# --------------------------------------------------------------------------- public (login page / first paint)
BOOT_JS = r"""/* Eclatrecon Panel appearance boot - sets theme attributes before first paint */
(function () {
  var B = %s, d = document.documentElement, p = null;
  try { p = JSON.parse(localStorage.getItem('ec_theme') || 'null'); } catch (e) { p = null; }
  var login = !B.user;
  var t = login ? (B.login_theme === 'device' ? ((p && p.theme) || B.default_theme) : B.login_theme) : ((p && p.theme) || B.default_theme);
  if (B.force && !login) t = B.force;
  var sys = t === 'system';
  if (sys) { try { t = matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'; } catch (e) { t = 'dark'; } }
  d.setAttribute('data-theme', t); d.setAttribute('data-tone', t === 'light' ? 'light' : 'dark');
  if (!login && p) {
    if (p.layout) d.setAttribute('data-layout', p.layout);
    if (p.density) d.setAttribute('data-density', p.density);
    if (p.radius) d.setAttribute('data-radius', p.radius);
    if (p.font) d.setAttribute('data-font', p.font);
    if (p.scale) d.setAttribute('data-scale', String(p.scale));
    if (p.reduce_motion) d.setAttribute('data-motion', 'reduce');
    if (p.vars) { d.setAttribute('data-accent', 'custom'); for (var k in p.vars) { if (/^--[a-z0-9-]+$/.test(k)) d.style.setProperty(k, String(p.vars[k]).replace(/[;{}<>]/g, '')); } }
  } else if (B.accent && login && B.vars) {
    d.setAttribute('data-accent', 'custom');
    for (var k2 in B.vars) d.style.setProperty(k2, B.vars[k2]);
  }
  if (B.name && login) {
    document.addEventListener('DOMContentLoaded', function () {
      var w = document.querySelector('.login-logo .wordmark'); if (w) { w.textContent = B.name.toUpperCase(); var i = document.createElement('i'); i.textContent = '.'; w.appendChild(i); }
      var im = document.querySelector('.login-logo img'); if (im) im.alt = B.name;
      document.title = 'Sign in · ' + B.name + ' Panel';
    });
  }
})();
"""


def _hex_rgb(h):
    h = h.lstrip("#")
    return ", ".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))


@hook_bp.get("/boot.js")
def boot_js():
    from flask import g
    user = getattr(g, "user", None)
    b = brand_settings()
    cust = _is_customer(user)
    data = {"user": bool(user), "default_theme": b["default_theme"], "login_theme": b["login_theme"],
            "force": b["force_theme"] if cust else "", "name": b["name"], "accent": b["accent"]}
    if b["accent"]:   # login page accent (the logged-in app recomputes everything in themes.js)
        data["vars"] = {"--accent": b["accent"], "--accent-2": b["accent"], "--acc": _hex_rgb(b["accent"]),
                        "--accent-soft": f"rgba({_hex_rgb(b['accent'])}, .14)", "--accent-glow": f"rgba({_hex_rgb(b['accent'])}, .35)"}
    body = BOOT_JS % json.dumps(data).replace("<", "\\u003c")
    return Response(body, mimetype="application/javascript", headers={"Cache-Control": "no-cache"})


@hook_bp.get("/brand.json")
def brand_json():
    b = brand_settings()
    return ok({"name": b["name"] or DEFAULT_NAME, "accent": b["accent"], "login_theme": b["login_theme"]})
