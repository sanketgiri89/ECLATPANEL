"""File manager: browse, edit (with versions), chunked upload, trash, archives, search, sharing.

Security model
  * The admin works inside core.FILE_ROOT ("/" in production), a customer only inside core.home_of(user).
  * Every user supplied path goes through real() (or real(..., follow=False) for operations on a link itself):
    realpath + prefix check with os.sep, so "../", absolute paths and symlinks can never leave the root.
  * Files a customer creates are chowned to the customer; files the admin creates inherit the parent folder owner.
  * Nothing user supplied is ever passed to a shell. Uploads are stored 0644 and never executed by the panel.
  * Public share links: /share/<token> (outside /api/, so the login guard does not apply). Tokens are 256-bit random,
    only their SHA-256 is stored, and every request re-resolves the shared item and confines it to the owner's root.
"""
import os
import re
import io
import json
import stat
import time
import socket
import shutil
import fnmatch
import difflib
import hashlib
import secrets
import tarfile
import zipfile
import mimetypes
import ipaddress
import subprocess
import http.client
import urllib.parse

from flask import Blueprint, request, send_file, jsonify, current_app, make_response, Response
from werkzeug.security import generate_password_hash, check_password_hash

import core
from core import ok, oplog, check, PanelError, query, execute

bp = Blueprint("files", __name__, url_prefix="/api/files")

MAX_EDIT = 3 * 1024 * 1024               # editor / diff limit
MAX_UPLOAD = 20 * 1024 ** 3              # single file via chunked upload (customers are also bound by their plan)
CHUNK_MAX = 16 * 1024 * 1024             # one upload chunk request
CHUNK_SIZE = 8 * 1024 * 1024             # suggested to the browser
MAX_FETCH = 4 * 1024 ** 3                # upload from URL
MAX_EXTRACT = 50 * 1024 ** 3             # total uncompressed size of an archive
MAX_MEMBERS = 200000
SYNC_LIMIT = 32 * 1024 * 1024            # bigger compress/extract jobs run as background tasks
KEEP_VERSIONS = 10
MAX_LIST = 10000
# exclusive create, never through a symlink, binary on Windows
WFLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)

FM_DIR = os.path.join(core.SERVER_DIR, "panel", "filemanager")
UPLOAD_DIR = os.path.join(FM_DIR, "uploads")
THUMB_DIR = os.path.join(FM_DIR, "thumbs")
for _d in (UPLOAD_DIR, THUMB_DIR):
    os.makedirs(_d, exist_ok=True)

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS fm_trash (id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, name TEXT, orig TEXT,
    is_dir INTEGER DEFAULT 0, size INTEGER DEFAULT 0, deleted INTEGER);
CREATE TABLE IF NOT EXISTS fm_versions (id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, path TEXT, size INTEGER,
    hash TEXT, created INTEGER);
CREATE INDEX IF NOT EXISTS fm_versions_path ON fm_versions(path);
CREATE TABLE IF NOT EXISTS fm_uploads (id TEXT PRIMARY KEY, user_id INTEGER, dir TEXT, rel TEXT, size INTEGER,
    received INTEGER DEFAULT 0, conflict TEXT DEFAULT 'rename', created INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS fm_shares (id INTEGER PRIMARY KEY, owner_id INTEGER DEFAULT 0, token_hash TEXT UNIQUE,
    path TEXT, vpath TEXT, name TEXT, is_dir INTEGER DEFAULT 0, expires INTEGER DEFAULT 0, pw_hash TEXT DEFAULT '',
    max_dl INTEGER DEFAULT 0, downloads INTEGER DEFAULT 0, created INTEGER, last_access INTEGER DEFAULT 0,
    revoked INTEGER DEFAULT 0);
""")


# =========================================================================== path confinement
def _norm(p):
    return os.path.normcase(os.path.normpath(p))


def inside(p, base):
    p_n, b_n = _norm(p), _norm(base)
    return p_n == b_n or p_n.startswith(b_n.rstrip(os.sep) + os.sep)


def is_customer():
    return not core.is_admin()


def root():
    """Admin browses FILE_ROOT; a customer only ever sees their own home folder."""
    if core.is_admin():
        return os.path.realpath(core.FILE_ROOT)
    home = core.home_of(core.me())
    if core.DEMO:
        os.makedirs(home, exist_ok=True)
    return os.path.realpath(home)


def real(vpath, follow=True):
    """Map a panel path ('/www/wwwroot') to a real path confined to the user's root.

    follow=False resolves every component except the last one (to act on a symlink itself)."""
    ROOT = root()
    vpath = (vpath if isinstance(vpath, str) else "/") or "/"
    check("\x00" not in vpath, "Invalid path")
    vpath = vpath.replace("\\", "/")
    joined = os.path.normpath(os.path.join(ROOT, vpath.lstrip("/")))
    if follow or _norm(joined) == _norm(ROOT):
        p = os.path.realpath(joined)
    else:
        p = os.path.join(os.path.realpath(os.path.dirname(joined)), os.path.basename(joined))
    if not inside(p, ROOT):
        raise PanelError("Path outside allowed area")
    return p


def virt(rpath, base=None):
    rel = os.path.relpath(rpath, base or root()).replace("\\", "/")
    return "/" if rel == "." else "/" + rel


def owner(st):
    try:
        import pwd
        return pwd.getpwuid(st.st_uid).pw_name
    except (ImportError, KeyError):
        return str(getattr(st, "st_uid", ""))


def valid_name(name):
    name = (name or "").strip() if isinstance(name, str) else ""
    check(name and name not in (".", "..") and "/" not in name and "\\" not in name and "\x00" not in name
          and len(name.encode("utf-8", "ignore")) <= 255, "Invalid name")
    return name


def child(dirv, name, follow=False):
    name = valid_name(name)
    return real(dirv.rstrip("/") + "/" + name, follow=follow) if isinstance(dirv, str) else real("/" + name, follow)


PROTECTED = ("/", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/root", "/var", "/www", "/home",
             "/proc", "/sys", "/dev", "/run", "/opt", "/srv", "/tmp")


def guard_mutable(path):
    check(_norm(path) != _norm(root()), "Cannot change the root folder")
    check(path not in PROTECTED, f"Refusing to change {path}")
    check(not inside(core.DATA_DIR, path), "Refusing to change the panel data folder")


def rm_any(path):
    if os.path.islink(path) or not os.path.isdir(path):
        if os.path.lexists(path):
            os.remove(path)
    else:
        shutil.rmtree(path)


def split_ext(name):
    for e in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if name.lower().endswith(e):
            return name[:-len(e)], name[-len(e):]
    return os.path.splitext(name)


def unique(path):
    d, n = os.path.split(path)
    base, ext = split_ext(n)
    i = 1
    while os.path.lexists(path):
        path = os.path.join(d, f"{base} ({i}){ext}")
        i += 1
    return path


def resolve_conflict(dst, mode):
    """Return the destination to use, or None to skip. mode: error|skip|overwrite|rename."""
    if not os.path.lexists(dst):
        return dst
    if mode == "skip":
        return None
    if mode == "rename":
        return unique(dst)
    if mode == "overwrite":
        guard_mutable(dst)
        rm_any(dst)
        return dst
    raise PanelError(f"{os.path.basename(dst)} already exists in destination")


# =========================================================================== ownership + quota
def ids_for(parent):
    """(uid, gid) new files should get: the customer's account, or the parent folder's owner for the admin."""
    if core.DEMO or not hasattr(os, "lchown"):
        return None
    if is_customer():
        try:
            import pwd
            pw = pwd.getpwnam(core.me()["username"])
            return pw.pw_uid, pw.pw_gid
        except (ImportError, KeyError):
            return None
    try:
        st = os.stat(parent)
        return st.st_uid, st.st_gid
    except OSError:
        return None


def give(path, ids, recursive=False):
    if not ids:
        return
    try:
        os.lchown(path, *ids)
        if recursive and os.path.isdir(path) and not os.path.islink(path):
            for r, ds, fs in os.walk(path):
                for n in ds + fs:
                    os.lchown(os.path.join(r, n), *ids)
    except OSError:
        pass


_usage = {}


def quota_left():
    """Bytes the current customer may still write (None = unlimited / admin)."""
    if not is_customer():
        return None
    u = core.me()
    p = core.plan_of(u) or {}
    mb = int(p.get("disk_mb") or 0)
    if not mb:
        return None
    hit = _usage.get(u["id"])
    if not hit or time.time() - hit[0] > 60:
        from modules.accounts import disk_used
        hit = (time.time(), disk_used(u))
        _usage[u["id"]] = hit
    return max(0, mb * 1024 * 1024 - hit[1])


def charge(n):
    u = core.me()
    if u and u["id"] in _usage:
        t, used = _usage[u["id"]]
        _usage[u["id"]] = (t, used + max(0, n))


def need_space(n, where=None):
    left = quota_left()
    check(left is None or n <= left,
          f"Not enough space in your hosting plan ({fmt_bytes(left or 0)} left, {fmt_bytes(n)} needed)")
    if where:
        try:
            check(shutil.disk_usage(where).free > n, "Not enough free disk space on the server")
        except OSError:
            pass


def fmt_bytes(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def tree_size(path, limit=None, deadline=None):
    """Bytes / files / dirs below path without following symlinks. Stops early at limit bytes or deadline."""
    total = files = dirs = 0
    partial = False
    if os.path.islink(path) or not os.path.isdir(path):
        return (os.lstat(path).st_size if os.path.lexists(path) else 0), 1, 0, False
    for r, ds, fs in os.walk(path):
        dirs += len(ds)
        for f in fs:
            try:
                total += os.lstat(os.path.join(r, f)).st_size
                files += 1
            except OSError:
                pass
        if (limit and total > limit) or (deadline and time.time() > deadline):
            partial = True
            break
    return total, files, dirs, partial


def store_dir(kind):
    """Per-account hidden stores: ~/.trash and ~/.eclat-versions for customers, panel folders for the admin."""
    if is_customer():
        home = root()
        d = os.path.join(home, ".trash" if kind == "trash" else ".eclat-versions")
        check(not os.path.islink(d), "Invalid store folder")
        os.makedirs(d, exist_ok=True)
        give(d, ids_for(home))
        d = os.path.realpath(d)
        check(inside(d, home), "Invalid store folder")
        return d
    d = os.path.join(FM_DIR, kind)
    os.makedirs(d, exist_ok=True)
    return os.path.realpath(d)


def uid():
    u = core.me()
    return u["id"] if u and u.get("role") == "customer" else 0


# =========================================================================== browse
def entry(full, name):
    st = os.lstat(full)
    link = stat.S_ISLNK(st.st_mode)
    is_dir = stat.S_ISDIR(st.st_mode)
    target = ""
    if link:
        try:
            t = os.path.realpath(full)
            is_dir = os.path.isdir(t) and inside(t, root())
            target = virt(t) if inside(t, root()) else "(outside)"
        except OSError:
            pass
    return {"name": name, "dir": is_dir, "link": link, "target": target, "size": st.st_size, "mtime": int(st.st_mtime),
            "mode": oct(st.st_mode & 0o777)[2:], "owner": owner(st)}


@bp.get("/list")
def list_dir():
    path = real(request.args.get("path", "/"))
    check(os.path.isdir(path), "Not a directory")
    items = []
    try:
        entries = os.listdir(path)
    except PermissionError:
        raise PanelError("Permission denied")
    truncated = len(entries) > MAX_LIST
    for name in entries[:MAX_LIST]:
        try:
            items.append(entry(os.path.join(path, name), name))
        except OSError:
            continue
    items.sort(key=lambda i: (not i["dir"], i["name"].lower()))
    usage = shutil.disk_usage(path)
    return ok({"path": virt(path), "items": items, "truncated": truncated, "writable": os.access(path, os.W_OK),
               "disk": {"total": usage.total, "free": usage.free}})


@bp.get("/tree")
def tree():
    """Sub-folders of one folder for the sidebar tree (lazy loaded)."""
    path = real(request.args.get("path", "/"))
    check(os.path.isdir(path), "Not a directory")
    out = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if len(out) >= 2000:
                    break
                try:
                    if e.is_dir(follow_symlinks=False):
                        sub = False
                        try:
                            with os.scandir(e.path) as it2:
                                sub = any(x.is_dir(follow_symlinks=False) for x in it2)
                        except OSError:
                            pass
                        out.append({"name": e.name, "sub": sub})
                except OSError:
                    continue
    except PermissionError:
        raise PanelError("Permission denied")
    out.sort(key=lambda x: x["name"].lower())
    return ok({"path": virt(path), "dirs": out})


@bp.get("/info")
def info():
    """Account info for the file manager header."""
    left = quota_left()
    p = core.plan_of(core.me()) if is_customer() else None
    return ok({"admin": core.is_admin(), "root": "/", "home": "/" if is_customer() else virt(core.WWW_ROOT) if
               inside(core.WWW_ROOT, root()) else "/", "quota_left": left,
               "quota_total": (int(p.get("disk_mb") or 0) * 1048576) if p else None, "pillow": _pil() is not None,
               "sevenzip": bool(shutil.which("7z")), "chunk": CHUNK_SIZE, "max_upload": MAX_UPLOAD,
               "max_edit": MAX_EDIT})


# =========================================================================== editor
def _sha(data):
    return hashlib.sha256(data).hexdigest()


@bp.get("/read")
def read():
    path = real(request.args.get("path"))
    check(os.path.isfile(path), "Not a file")
    check(os.path.getsize(path) <= MAX_EDIT, "File too large to edit online (max 3 MB)")
    with open(path, "rb") as f:
        raw = f.read()
    check(b"\x00" not in raw[:8000], "Binary file cannot be edited")
    st = os.stat(path)
    return ok({"content": raw.decode("utf-8", errors="replace"), "path": virt(path), "hash": _sha(raw),
               "mtime": int(st.st_mtime), "size": st.st_size, "writable": os.access(path, os.W_OK)})


def _version_store(path, old_bytes):
    """Keep the previous content of a file saved through the editor (last KEEP_VERSIONS per file)."""
    store = store_dir("versions")
    vid = execute("INSERT INTO fm_versions(owner_id,path,size,hash,created) VALUES(?,?,?,?,?)",
                  (uid(), path, len(old_bytes), _sha(old_bytes), int(time.time())))
    vf = os.path.join(store, f"{vid}.v")
    with open(vf, "wb") as f:
        f.write(old_bytes)
    give(vf, ids_for(store))
    rows = query("SELECT id FROM fm_versions WHERE path=? AND owner_id=? ORDER BY id DESC", (path, uid()))
    for r in rows[KEEP_VERSIONS:]:
        execute("DELETE FROM fm_versions WHERE id=?", (r["id"],))
        try:
            os.remove(os.path.join(store, f"{r['id']}.v"))
        except OSError:
            pass


def atomic_write(path, data):
    d = os.path.dirname(path)
    existed = os.path.exists(path)
    st = os.stat(path) if existed else None
    tmp = os.path.join(d, f".{os.path.basename(path)}.eclat-{secrets.token_hex(4)}")
    fd = os.open(tmp, WFLAGS, 0o644)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if st:
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            if not core.DEMO and hasattr(os, "lchown"):
                try:
                    os.lchown(tmp, st.st_uid, st.st_gid)
                except OSError:
                    pass
        else:
            give(tmp, ids_for(d))
        os.replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.remove(tmp)
        raise


@bp.post("/save")
def save():
    d = core.json_body(request)
    path = real(d.get("path"))
    check(not os.path.isdir(path), "Is a directory")
    data = str(d.get("content", "")).encode("utf-8")
    check(len(data) <= MAX_EDIT * 2, "File too large to save online")
    existed = os.path.exists(path)
    old = b""
    if existed:
        if os.path.getsize(path) <= MAX_EDIT * 2:
            with open(path, "rb") as f:
                old = f.read()
        expect = d.get("hash")
        if expect and not d.get("force") and _sha(old) != expect:
            return jsonify({"status": False, "conflict": True,
                            "msg": "This file was changed on disk after you opened it"}), 409
    else:
        guard_mutable(path)
    need_space(max(0, len(data) - len(old)))
    if existed and old != data and old and b"\x00" not in old[:8000]:
        _version_store(path, old)
    atomic_write(path, data)
    charge(len(data) - len(old))
    oplog("file_save", virt(path))
    st = os.stat(path)
    return ok({"hash": _sha(data), "mtime": int(st.st_mtime)}, "Saved")


@bp.get("/versions")
def versions():
    path = real(request.args.get("path"))
    rows = query("SELECT id, size, hash, created FROM fm_versions WHERE path=? AND owner_id=? ORDER BY id DESC",
                 (path, uid()))
    return ok(rows)


def _version_file(path, vid):
    row = query("SELECT * FROM fm_versions WHERE id=? AND path=? AND owner_id=?", (int(vid or 0), path, uid()), one=True)
    check(row, "Version not found")
    vf = os.path.join(store_dir("versions"), f"{row['id']}.v")
    check(os.path.isfile(vf) and not os.path.islink(vf), "Version file is missing")
    with open(vf, "rb") as f:
        return row, f.read(MAX_EDIT * 2 + 1)


@bp.get("/version")
def version_get():
    path = real(request.args.get("path"))
    _, data = _version_file(path, request.args.get("id"))
    return ok({"content": data.decode("utf-8", errors="replace")})


@bp.get("/version/diff")
def version_diff():
    path = real(request.args.get("path"))
    row, old = _version_file(path, request.args.get("id"))
    cur = b""
    if os.path.isfile(path) and os.path.getsize(path) <= MAX_EDIT * 2:
        with open(path, "rb") as f:
            cur = f.read()
    return ok({"diff": _udiff(old, cur, f"version {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(row['created']))}",
                              "current")})


@bp.post("/version/restore")
def version_restore():
    d = core.json_body(request)
    path = real(d.get("path"))
    _, data = _version_file(path, d.get("id"))
    cur = b""
    if os.path.isfile(path):
        with open(path, "rb") as f:
            cur = f.read(MAX_EDIT * 2 + 1)
        if cur and cur != data and b"\x00" not in cur[:8000]:
            _version_store(path, cur)
    need_space(max(0, len(data) - len(cur)))
    atomic_write(path, data)
    oplog("file_version_restore", virt(path))
    return ok({"hash": _sha(data)}, "Version restored")


def _udiff(a, b, na, nb):
    la = a.decode("utf-8", errors="replace").splitlines()
    lb = b.decode("utf-8", errors="replace").splitlines()
    out = list(difflib.unified_diff(la, lb, na, nb, lineterm="", n=3))
    return out[:20000]


@bp.get("/diff")
def diff():
    a, b = real(request.args.get("a")), real(request.args.get("b"))
    blobs = []
    for p in (a, b):
        check(os.path.isfile(p), "Both items must be files")
        check(os.path.getsize(p) <= MAX_EDIT, "File too large to compare (max 3 MB)")
        with open(p, "rb") as f:
            raw = f.read()
        check(b"\x00" not in raw[:8000], "Binary files cannot be compared")
        blobs.append(raw)
    return ok({"diff": _udiff(blobs[0], blobs[1], virt(a), virt(b)), "same": blobs[0] == blobs[1]})


# =========================================================================== create / rename / copy / delete
@bp.post("/create")
def create():
    d = core.json_body(request)
    path = child(d.get("dir", "/"), d.get("name"))
    check(not os.path.lexists(path), "Already exists")
    check(os.path.isdir(os.path.dirname(path)), "Folder not found")
    if d.get("type") == "dir":
        os.makedirs(path)
    else:
        fd = os.open(path, WFLAGS, 0o644)
        os.close(fd)
    give(path, ids_for(os.path.dirname(path)))
    oplog("file_create", virt(path))
    return ok({"path": virt(path)}, "Created")


@bp.post("/rename")
def rename():
    d = core.json_body(request)
    src = real(d.get("path"), follow=False)
    check(os.path.lexists(src), "Not found")
    guard_mutable(src)
    dst = child(virt(os.path.dirname(src)), d.get("name"))
    if _norm(dst) == _norm(src) and dst != src:      # case-only rename on a case-insensitive FS
        tmp = src + ".eclat-ren"
        os.rename(src, tmp)
        os.rename(tmp, dst)
    else:
        check(not os.path.lexists(dst), "Target already exists")
        os.rename(src, dst)
    oplog("file_rename", f"{virt(src)} -> {virt(dst)}")
    return ok({"path": virt(dst)}, "Renamed")


def _paths(d, key="paths", follow=False):
    ps = d.get(key) or []
    check(isinstance(ps, list) and 0 < len(ps) <= 5000, "Select at least one item")
    return [real(p, follow=follow) for p in ps]


@bp.post("/delete")
def delete():
    """Permanent delete (use /trash for a recoverable delete)."""
    d = core.json_body(request)
    for path in _paths(d):
        guard_mutable(path)
        rm_any(path)
        oplog("file_delete", virt(path))
    return ok(msg="Deleted")


@bp.post("/copy")
def copy_move():
    d = core.json_body(request)
    dst_dir = real(d.get("dest"))
    check(os.path.isdir(dst_dir), "Destination is not a directory")
    mode = d.get("conflict") or "error"
    check(mode in ("error", "skip", "overwrite", "rename"), "Invalid conflict option")
    move = bool(d.get("move"))
    srcs = _paths(d)
    if not move:
        need_space(sum(tree_size(s, limit=MAX_EXTRACT)[0] for s in srcs), dst_dir)
    ids = ids_for(dst_dir)
    done = skipped = 0
    for src in srcs:
        check(os.path.lexists(src), f"{os.path.basename(src)} not found")
        if move:
            guard_mutable(src)
        if os.path.isdir(src) and not os.path.islink(src):
            check(not inside(dst_dir, src), "Cannot copy or move a folder into itself")
        dst = os.path.join(dst_dir, os.path.basename(src))
        if _norm(dst) == _norm(src):
            if move:
                skipped += 1
                continue
            dst = unique(dst)                      # "duplicate" when pasting into the same folder
        dst = resolve_conflict(dst, mode)
        if dst is None:
            skipped += 1
            continue
        if move:
            shutil.move(src, dst)
        elif os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dst, symlinks=True)
            give(dst, ids, recursive=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
            give(dst, ids)
        done += 1
    oplog("file_move" if move else "file_copy", f"{done} item(s) -> {virt(dst_dir)}")
    return ok({"done": done, "skipped": skipped},
              f"{'Moved' if move else 'Copied'} {done} item(s)" + (f", skipped {skipped}" if skipped else ""))


# --------------------------------------------------------------------------- trash
@bp.post("/trash")
def trash():
    d = core.json_body(request)
    tdir = store_dir("trash")
    vdir = store_dir("versions") if is_customer() else None
    n = 0
    for path in _paths(d):
        check(os.path.lexists(path), f"{os.path.basename(path)} not found")
        guard_mutable(path)
        check(not inside(path, tdir) and not inside(tdir, path), "Items in the trash are deleted from the Trash view")
        if vdir:
            check(not inside(path, vdir) and not inside(vdir, path), "The versions store cannot be moved to the trash")
        is_dir = os.path.isdir(path) and not os.path.islink(path)
        size = tree_size(path, deadline=time.time() + 3)[0]
        tid = execute("INSERT INTO fm_trash(owner_id,name,orig,is_dir,size,deleted) VALUES(?,?,?,?,?,?)",
                      (uid(), os.path.basename(path), virt(path), int(is_dir), size, int(time.time())))
        try:
            shutil.move(path, os.path.join(tdir, str(tid)))
        except Exception:
            execute("DELETE FROM fm_trash WHERE id=?", (tid,))
            raise
        n += 1
        oplog("file_trash", virt(path))
    return ok({"count": n}, f"Moved {n} item(s) to the trash")


def _trash_rows(ids=None):
    rows = query("SELECT * FROM fm_trash WHERE owner_id=? ORDER BY id DESC", (uid(),))
    if ids is not None:
        want = {int(i) for i in ids}
        rows = [r for r in rows if r["id"] in want]
    return rows


@bp.get("/trash/list")
def trash_list():
    tdir = store_dir("trash")
    rows = _trash_rows()
    for r in rows:
        r["exists"] = os.path.lexists(os.path.join(tdir, str(r["id"])))
    return ok({"items": rows, "total": sum(r["size"] or 0 for r in rows)})


@bp.post("/trash/restore")
def trash_restore():
    d = core.json_body(request)
    tdir = store_dir("trash")
    mode = d.get("conflict") or "rename"
    check(mode in ("skip", "overwrite", "rename"), "Invalid conflict option")
    n = 0
    for r in _trash_rows(d.get("ids") or []):
        src = os.path.join(tdir, str(r["id"]))
        if not os.path.lexists(src):
            execute("DELETE FROM fm_trash WHERE id=?", (r["id"],))
            continue
        dst = real(r["orig"], follow=False)
        parent = os.path.dirname(dst)
        if not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
            check(inside(os.path.realpath(parent), root()), "Path outside allowed area")
        dst = resolve_conflict(dst, mode)
        if dst is None:
            continue
        shutil.move(src, dst)
        execute("DELETE FROM fm_trash WHERE id=?", (r["id"],))
        n += 1
        oplog("file_restore", virt(dst))
    return ok({"count": n}, f"Restored {n} item(s)")


@bp.post("/trash/delete")
def trash_delete():
    d = core.json_body(request)
    tdir = store_dir("trash")
    rows = _trash_rows(None if d.get("all") else (d.get("ids") or []))
    for r in rows:
        p = os.path.join(tdir, str(r["id"]))
        if os.path.lexists(p):
            rm_any(p)
        execute("DELETE FROM fm_trash WHERE id=?", (r["id"],))
    oplog("file_trash_empty" if d.get("all") else "file_trash_delete", f"{len(rows)} item(s)")
    return ok({"count": len(rows)}, f"Permanently deleted {len(rows)} item(s)")


@bp.post("/trash/empty")
def trash_empty():
    tdir = store_dir("trash")
    rows = _trash_rows()
    for r in rows:
        p = os.path.join(tdir, str(r["id"]))
        if os.path.lexists(p):
            rm_any(p)
    execute("DELETE FROM fm_trash WHERE owner_id=?", (uid(),))
    oplog("file_trash_empty", f"{len(rows)} item(s)")
    return ok(msg="Trash emptied")


# --------------------------------------------------------------------------- permissions
def _mode(s, label="Mode"):
    s = str(s or "").strip()
    check(len(s) in (3, 4) and all(c in "01234567" for c in s), f"{label} must be octal like 755")
    m = int(s, 8)
    if is_customer():
        m &= 0o1777                    # customers may not set setuid / setgid bits
    return m


@bp.post("/chmod")
def chmod():
    """Single item (legacy: path, mode, owner, recursive) or bulk: paths, file_mode, dir_mode, recursive."""
    d = core.json_body(request)
    if d.get("paths"):
        targets = _paths(d, follow=True)
        fmode = _mode(d["file_mode"], "File mode") if d.get("file_mode") else None
        dmode = _mode(d["dir_mode"], "Folder mode") if d.get("dir_mode") else None
        check(fmode is not None or dmode is not None, "Choose a file or folder mode")
        n = 0

        def apply(p):
            nonlocal n
            if os.path.islink(p):
                return
            m = dmode if os.path.isdir(p) else fmode
            if m is not None:
                os.chmod(p, m)
                n += 1
        for t in targets:
            apply(t)
            if d.get("recursive") and os.path.isdir(t):
                for r, ds, fs in os.walk(t):
                    for x in ds + fs:
                        apply(os.path.join(r, x))
        oplog("file_chmod", f"{len(targets)} item(s) files={d.get('file_mode') or '-'} dirs={d.get('dir_mode') or '-'}")
        return ok({"changed": n}, f"Permissions updated on {n} item(s)")
    mode = _mode(d.get("mode"))
    path = real(d.get("path"))
    os.chmod(path, mode)
    own = (d.get("owner") or "").strip() if core.is_admin() else ""
    if own and not core.DEMO:
        check(re.match(r"^[a-z_][a-z0-9_.-]{0,31}$", own), "Invalid owner")
        core.run(["chown", "-R" if d.get("recursive") else "-h", "--", f"{own}:{own}", path])
    oplog("file_chmod", f"{virt(path)} {d.get('mode')}")
    return ok(msg="Permissions updated")


@bp.post("/chown")
def chown():
    core.admin_only()
    d = core.json_body(request)
    user, group = (d.get("user") or "").strip(), (d.get("group") or "").strip() or (d.get("user") or "").strip()
    for x in (user, group):
        check(re.match(r"^[a-z_][a-z0-9_.-]{0,31}$", x), "Invalid user or group name")
    targets = _paths(d)
    if core.DEMO:
        return ok(msg=f"Owner set to {user}:{group} (demo)")
    import pwd
    import grp
    try:
        u, g = pwd.getpwnam(user).pw_uid, grp.getgrnam(group).gr_gid
    except KeyError:
        raise PanelError("Unknown user or group")
    for t in targets:
        guard_mutable(t)
        give(t, (u, g), recursive=bool(d.get("recursive")))
    oplog("file_chown", f"{len(targets)} item(s) -> {user}:{group}")
    return ok(msg="Owner updated")


# =========================================================================== upload
@bp.post("/upload")
def upload():
    """Simple multipart upload (small files). Big files use /upload/init + /upload/chunk + /upload/finish."""
    dirv = request.form.get("dir", "/")
    ddir = real(dirv)
    check(os.path.isdir(ddir), "Upload directory not found")
    fl = request.files.getlist("files")
    need_space(request.content_length or 0, ddir)
    n = 0
    for f in fl:
        dst = resolve_conflict(child(dirv, os.path.basename((f.filename or "").replace("\\", "/"))),
                               request.form.get("conflict") or "rename")
        if dst is None:
            continue
        f.save(dst)
        os.chmod(dst, 0o644)
        give(dst, ids_for(ddir))
        n += 1
    charge(request.content_length or 0)
    oplog("file_upload", f"{n} file(s) to {virt(ddir)}")
    return ok(msg=f"Uploaded {n} file(s)")


def _rel_parts(rel):
    rel = (rel or "").replace("\\", "/") if isinstance(rel, str) else ""
    parts = [p for p in rel.split("/") if p != ""]
    check(parts and len(parts) <= 32, "Invalid file name")
    for p in parts:
        valid_name(p)
    return parts


def _cleanup_uploads():
    old = int(time.time()) - 86400
    for r in query("SELECT id FROM fm_uploads WHERE updated<?", (old,)):
        _drop_upload(r["id"])


def _part(upid):
    check(re.match(r"^[0-9a-f]{32}$", upid or ""), "Invalid upload id")
    return os.path.join(UPLOAD_DIR, upid + ".part")


def _drop_upload(upid):
    try:
        os.remove(_part(upid))
    except OSError:
        pass
    execute("DELETE FROM fm_uploads WHERE id=?", (upid,))


def _upload_row(upid):
    me = core.me()
    row = query("SELECT * FROM fm_uploads WHERE id=? AND user_id=?", (str(upid or ""), me["id"] if me else 0), one=True)
    check(row, "Upload not found or expired")
    return row


@bp.post("/upload/init")
def upload_init():
    d = core.json_body(request)
    _cleanup_uploads()
    me = core.me()
    dirv = d.get("dir") or "/"
    ddir = real(dirv)
    check(os.path.isdir(ddir), "Upload directory not found")
    parts = _rel_parts(d.get("name"))
    try:
        size = int(d.get("size"))
    except (TypeError, ValueError):
        raise PanelError("Invalid size")
    check(0 <= size <= MAX_UPLOAD, f"File too large (max {fmt_bytes(MAX_UPLOAD)})")
    conflict = d.get("conflict") or "rename"
    check(conflict in ("skip", "overwrite", "rename"), "Invalid conflict option")
    rel = "/".join(parts)
    real("/".join([dirv.rstrip("/")] + parts), follow=False)       # confinement check of the final path
    prev = d.get("id")
    if prev:                                                       # resume
        row = query("SELECT * FROM fm_uploads WHERE id=? AND user_id=?", (str(prev), me["id"]), one=True)
        if row and row["rel"] == rel and row["size"] == size and row["dir"] == virt(ddir):
            real_size = os.path.getsize(_part(row["id"])) if os.path.exists(_part(row["id"])) else 0
            execute("UPDATE fm_uploads SET received=?, conflict=?, updated=? WHERE id=?",
                    (real_size, conflict, int(time.time()), row["id"]))
            return ok({"id": row["id"], "received": real_size, "chunk": CHUNK_SIZE})
    n = query("SELECT COUNT(*) n FROM fm_uploads WHERE user_id=?", (me["id"],), one=True)["n"]
    check(n < 50, "Too many unfinished uploads - wait a moment or cancel some")
    need_space(size, UPLOAD_DIR)
    if conflict == "skip" and os.path.lexists(os.path.join(ddir, *parts)):
        return ok({"skipped": True}, "Already exists - skipped")
    upid = secrets.token_hex(16)
    open(_part(upid), "wb").close()
    now = int(time.time())
    execute("INSERT INTO fm_uploads(id,user_id,dir,rel,size,received,conflict,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
            (upid, me["id"], virt(ddir), rel, size, 0, conflict, now, now))
    return ok({"id": upid, "received": 0, "chunk": CHUNK_SIZE})


@bp.post("/upload/chunk")
def upload_chunk():
    row = _upload_row(request.args.get("id"))
    try:
        offset = int(request.args.get("offset", "-1"))
    except ValueError:
        offset = -1
    part = _part(row["id"])
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if offset != have:
        return ok({"received": have, "accepted": False}, "Offset mismatch - resume from received")
    clen = request.content_length
    check(clen is not None and 0 < clen <= CHUNK_MAX, "Chunk too large or empty")
    check(have + clen <= row["size"], "More data than announced")
    got = 0
    with open(part, "ab") as f:
        stream = request.stream
        while True:
            buf = stream.read(1024 * 1024)
            if not buf:
                break
            got += len(buf)
            if got > clen:
                f.truncate(have)
                raise PanelError("Chunk larger than announced")
            f.write(buf)
    if got != clen:
        with open(part, "ab") as f:
            f.truncate(have)
        raise PanelError("Incomplete chunk")
    execute("UPDATE fm_uploads SET received=?, updated=? WHERE id=?", (have + got, int(time.time()), row["id"]))
    return ok({"received": have + got, "accepted": True})


@bp.get("/upload/status")
def upload_status():
    row = _upload_row(request.args.get("id"))
    part = _part(row["id"])
    return ok({"received": os.path.getsize(part) if os.path.exists(part) else 0, "size": row["size"]})


@bp.post("/upload/finish")
def upload_finish():
    d = core.json_body(request)
    row = _upload_row(d.get("id"))
    part = _part(row["id"])
    check(os.path.exists(part) and os.path.getsize(part) == row["size"], "Upload is not complete")
    parts = _rel_parts(row["rel"])
    cur = real(row["dir"])
    check(os.path.isdir(cur), "Upload directory not found")
    ids = ids_for(cur)
    for p in parts[:-1]:                                   # folder uploads: create the sub folders safely
        nxt = os.path.join(cur, p)
        if not os.path.lexists(nxt):
            os.mkdir(nxt)
            give(nxt, ids)
        nxt = os.path.realpath(nxt)
        check(os.path.isdir(nxt) and inside(nxt, root()), "Path outside allowed area")
        cur = nxt
    dst = resolve_conflict(os.path.join(cur, parts[-1]), row["conflict"])
    if dst is None:
        _drop_upload(row["id"])
        return ok({"skipped": True}, "Already exists - skipped")
    check(inside(os.path.realpath(os.path.dirname(dst)), root()), "Path outside allowed area")
    need_space(row["size"])
    shutil.move(part, dst)
    os.chmod(dst, 0o644)
    give(dst, ids)
    execute("DELETE FROM fm_uploads WHERE id=?", (row["id"],))
    charge(row["size"])
    oplog("file_upload", virt(dst))
    return ok({"path": virt(dst)}, "Uploaded")


@bp.post("/upload/cancel")
def upload_cancel():
    d = core.json_body(request)
    row = _upload_row(d.get("id"))
    _drop_upload(row["id"])
    return ok(msg="Upload cancelled")


# --------------------------------------------------------------------------- upload from URL (SSRF safe)
def _public_ips(host, port):
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise PanelError("Could not resolve the host name")
    ips = []
    for i in infos:
        ip = ipaddress.ip_address(i[4][0].split("%")[0])
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if (not ip.is_global or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            raise PanelError("That address is not allowed (private, local or reserved network)")
        ips.append(str(ip))
    check(ips, "Could not resolve the host name")
    return ips


def _check_url(url):
    check(isinstance(url, str) and len(url) <= 2000, "Invalid URL")
    u = urllib.parse.urlsplit(url.strip())
    check(u.scheme == "https", "Only https:// URLs are allowed")
    check(u.hostname and not u.username and not u.password, "Invalid URL")
    port = u.port or 443
    return u, port, _public_ips(u.hostname, port)


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS connection to an already validated IP (no second DNS lookup, so no DNS rebinding)."""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def fetch_url(url, out, cap, log=print):
    deadline = time.time() + 1800
    for _ in range(4):
        u, port, ips = _check_url(url)
        conn = _PinnedHTTPS(u.hostname, port, ips[0], timeout=30)
        target = (u.path or "/") + (f"?{u.query}" if u.query else "")
        conn.request("GET", target, headers={"User-Agent": "EclatPanel-FileManager/1.0", "Accept": "*/*"})
        resp = conn.getresponse()
        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader("Location") or ""
            conn.close()
            url = urllib.parse.urljoin(url, loc)
            log(f"redirect -> {url}")
            continue
        if resp.status != 200:
            conn.close()
            raise PanelError(f"Server answered HTTP {resp.status}")
        clen = resp.getheader("Content-Length")
        if clen and clen.isdigit() and int(clen) > cap:
            conn.close()
            raise PanelError(f"File is larger than the allowed {fmt_bytes(cap)}")
        got, last = 0, 0
        with open(out, "wb") as f:
            while True:
                buf = resp.read(256 * 1024)
                if not buf:
                    break
                got += len(buf)
                if got > cap:
                    raise PanelError(f"File is larger than the allowed {fmt_bytes(cap)}")
                if time.time() > deadline:
                    raise PanelError("Download took too long")
                f.write(buf)
                if got - last >= 8 * 1024 * 1024:
                    last = got
                    log(f"downloaded {fmt_bytes(got)}" + (f" of {fmt_bytes(int(clen))}" if clen and clen.isdigit() else ""))
        conn.close()
        return got
    raise PanelError("Too many redirects")


@bp.post("/fetch")
def fetch():
    d = core.json_body(request)
    url = (d.get("url") or "").strip()
    u, _, _ = _check_url(url)
    ddir = real(d.get("dir") or "/")
    check(os.path.isdir(ddir), "Folder not found")
    name = d.get("name") or urllib.parse.unquote(os.path.basename(u.path)) or "download"
    name = re.sub(r"[\x00-\x1f/\\]", "_", name)[:200] or "download"
    dst = unique(child(virt(ddir), name))
    left = quota_left()
    cap = MAX_FETCH if left is None else min(MAX_FETCH, left)
    check(cap > 0, "No space left in your hosting plan")
    ids = ids_for(ddir)
    tmp = os.path.join(UPLOAD_DIR, secrets.token_hex(16) + ".part")

    def job(log):
        try:
            log(f"GET {url}")
            n = fetch_url(url, tmp, cap, log)
            final = unique(dst)
            shutil.move(tmp, final)
            os.chmod(final, 0o644)
            give(final, ids)
            log(f"saved {os.path.basename(final)} ({fmt_bytes(n)})")
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    tid = core.start_task(f"Download {os.path.basename(dst)}", [job])
    oplog("file_fetch", f"{url} -> {virt(dst)}")
    return ok({"task": tid}, "Download started")


@bp.get("/download")
def download():
    path = real(request.args.get("path"))
    check(os.path.isfile(path), "Not a file")
    r = send_file(path, as_attachment=True)
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


# =========================================================================== preview
INLINE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".bmp": "image/bmp", ".ico": "image/x-icon", ".avif": "image/avif", ".svg": "image/svg+xml",
          ".mp4": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".mov": "video/quicktime",
          ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".wav": "audio/wav", ".flac": "audio/flac",
          ".m4a": "audio/mp4", ".aac": "audio/aac", ".opus": "audio/ogg", ".pdf": "application/pdf"}


def _secure_headers(r, pdf=False):
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    if not pdf:
        r.headers["Content-Security-Policy"] = ("sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; "
                                                "style-src 'unsafe-inline'")
    return r


@bp.get("/raw")
def raw():
    """Inline preview of media / pdf / text. HTML and other active content is never rendered inline."""
    path = real(request.args.get("path"))
    check(os.path.isfile(path), "Not a file")
    ext = os.path.splitext(path)[1].lower()
    mime = INLINE.get(ext)
    if not mime:
        with open(path, "rb") as f:
            head = f.read(8000)
        if b"\x00" in head:
            return _secure_headers(send_file(path, as_attachment=True))
        mime = "text/plain; charset=utf-8"
    r = send_file(path, mimetype=mime, conditional=True, download_name=os.path.basename(path))
    r.headers["Content-Disposition"] = "inline"
    if ext == ".pdf":       # the preview shows PDFs in an iframe of the panel itself
        r.headers["X-Frame-Options"] = "SAMEORIGIN"
        r.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    return _secure_headers(r, pdf=ext == ".pdf")


def _pil():
    try:
        from PIL import Image
        return Image
    except ImportError:
        return None


IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff")


@bp.get("/thumb")
def thumb():
    path = real(request.args.get("path"))
    check(os.path.isfile(path), "Not a file")
    ext = os.path.splitext(path)[1].lower()
    check(ext in IMG_EXT or ext == ".svg", "Not an image")
    st = os.stat(path)
    Image = _pil()
    if ext == ".svg" or not Image or st.st_size > 40 * 1024 * 1024:
        check(st.st_size <= 3 * 1024 * 1024, "Too large for a thumbnail")
        return _secure_headers(send_file(path, mimetype=INLINE.get(ext, "application/octet-stream")))
    key = hashlib.sha1(f"{path}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    out = os.path.join(THUMB_DIR, key + ".png")
    if not os.path.exists(out):
        try:
            with Image.open(path) as im:
                im.thumbnail((240, 240))
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGBA")
                im.save(out, "PNG", optimize=True)
        except Exception:  # noqa: BLE001 - corrupt or unsupported image
            raise PanelError("Cannot render thumbnail")
    r = send_file(out, mimetype="image/png", max_age=3600)
    return _secure_headers(r)


@bp.get("/image/info")
def image_info():
    path = real(request.args.get("path"))
    check(os.path.isfile(path), "Not a file")
    Image = _pil()
    out = {"pillow": Image is not None, "size": os.path.getsize(path)}
    if Image and os.path.splitext(path)[1].lower() in IMG_EXT:
        try:
            with Image.open(path) as im:
                out.update(width=im.width, height=im.height, format=im.format, mode=im.mode)
        except Exception:  # noqa: BLE001
            pass
    return ok(out)


@bp.post("/image")
def image_tool():
    Image = _pil()
    check(Image, "Image tools need Pillow on the server (pip install pillow)")
    d = core.json_body(request)
    src = real(d.get("path"))
    check(os.path.isfile(src) and os.path.splitext(src)[1].lower() in IMG_EXT, "Not a supported image")
    check(os.path.getsize(src) <= 60 * 1024 * 1024, "Image too large")
    op = d.get("op")
    check(op in ("resize", "rotate", "flip", "convert", "compress"), "Unknown operation")
    fmt_map = {"jpeg": ("JPEG", ".jpg"), "png": ("PNG", ".png"), "webp": ("WEBP", ".webp"), "gif": ("GIF", ".gif"),
               "bmp": ("BMP", ".bmp")}
    base, ext = os.path.splitext(os.path.basename(src))
    fmt = None
    try:
        im = Image.open(src)
        im.load()
    except Exception as e:  # noqa: BLE001 - includes DecompressionBombError
        raise PanelError(f"Cannot open image: {e}")
    src_fmt = (im.format or "PNG").upper()
    kw = {}
    if op == "resize":
        w, h = int(d.get("width") or 0), int(d.get("height") or 0)
        check(0 < w <= 12000 or 0 < h <= 12000, "Enter a width or height")
        if d.get("keep", True) or not (w and h):
            if w:
                h = max(1, round(im.height * w / im.width))
            else:
                w = max(1, round(im.width * h / im.height))
        check(w <= 12000 and h <= 12000, "Maximum size is 12000 px")
        im = im.resize((w, h), Image.LANCZOS)
    elif op == "rotate":
        ang = int(d.get("angle") or 90)
        check(ang in (90, 180, 270), "Angle must be 90, 180 or 270")
        im = im.rotate(-ang, expand=True)
    elif op == "flip":
        im = im.transpose(Image.FLIP_LEFT_RIGHT if d.get("dir") != "v" else Image.FLIP_TOP_BOTTOM)
    elif op == "convert":
        check(d.get("format") in fmt_map, "Unsupported format")
        fmt, ext = fmt_map[d["format"]]
    elif op == "compress":
        q = int(d.get("quality") or 75)
        check(10 <= q <= 95, "Quality must be 10-95")
        kw = {"quality": q, "optimize": True}
    fmt = fmt or {"JPG": "JPEG"}.get(src_fmt, src_fmt)
    if fmt == "JPEG" and im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if fmt == "PNG":
        kw.pop("quality", None)
        kw["optimize"] = True
    if d.get("copy", True):
        dst = unique(os.path.join(os.path.dirname(src), f"{base}-{op}{ext}"))
    else:
        dst = os.path.join(os.path.dirname(src), base + ext)
        if _norm(dst) != _norm(src):
            dst = resolve_conflict(dst, "rename")
    buf = io.BytesIO()
    try:
        im.save(buf, fmt, **kw)
    except Exception as e:  # noqa: BLE001
        raise PanelError(f"Cannot save as {fmt}: {e}")
    need_space(buf.tell())
    atomic_write(dst, buf.getvalue())
    oplog("file_image", f"{op} {virt(src)} -> {virt(dst)}")
    return ok({"path": virt(dst)}, "Image saved")


# =========================================================================== archives
def _sevenzip():
    return shutil.which("7z") or shutil.which("7za")


def _archive_kind(path):
    n = path.lower()
    if n.endswith(".zip"):
        return "zip"
    if n.endswith((".tar.gz", ".tgz", ".tar", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
        return "tar"
    if n.endswith(".7z") and _sevenzip():
        return "7z"
    raise PanelError("Supported: .zip, .tar, .tar.gz, .tgz, .tar.bz2, .tar.xz" + (", .7z" if _sevenzip() else ""))


def _members(src, kind):
    """[(name, size, is_dir, is_link)] for an archive."""
    out = []
    if kind == "zip":
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                mode = i.external_attr >> 16
                out.append((i.filename, i.file_size, i.is_dir(), stat.S_ISLNK(mode)))
    elif kind == "tar":
        with tarfile.open(src) as t:
            for m in t:
                out.append((m.name, m.size, m.isdir(), not (m.isdir() or m.isreg())))
                if len(out) > MAX_MEMBERS:
                    break
    else:
        p = subprocess.run([_sevenzip(), "l", "-ba", "-slt", "--", src], capture_output=True, text=True, timeout=120)
        cur = {}
        for line in (p.stdout + "\n").splitlines():
            if not line.strip():
                if "Path" in cur:
                    out.append((cur["Path"], int(cur.get("Size") or 0), "D" in cur.get("Attributes", "")[:1],
                                cur.get("Attributes", "").find("l") > 0))
                cur = {}
            elif " = " in line:
                k, v = line.split(" = ", 1)
                cur[k.strip()] = v
    return out


def _safe_rel(name):
    name = (name or "").replace("\\", "/")
    if "\x00" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return parts


@bp.get("/archive")
def archive_preview():
    src = real(request.args.get("path"))
    check(os.path.isfile(src), "Not a file")
    kind = _archive_kind(src)
    dest = real(request.args.get("dest") or virt(os.path.dirname(src)))
    try:
        mem = _members(src, kind)
    except (zipfile.BadZipFile, tarfile.TarError, OSError, subprocess.SubprocessError) as e:
        raise PanelError(f"Cannot read archive: {e}")
    unsafe = [m[0] for m in mem if _safe_rel(m[0]) is None]
    conflicts = 0
    for m in mem[:20000]:
        parts = _safe_rel(m[0])
        if parts and not m[2] and os.path.lexists(os.path.join(dest, *parts)):
            conflicts += 1
    return ok({"kind": kind, "count": len(mem), "total": sum(m[1] for m in mem), "conflicts": conflicts,
               "unsafe": unsafe[:50], "links": sum(1 for m in mem if m[3]),
               "items": [{"name": m[0], "size": m[1], "dir": m[2], "link": m[3]} for m in mem[:1000]]})


def _extract(src, kind, dest, mode, cap, ids, log):
    """Extract only regular files and folders, confined to dest. Links and devices are skipped."""
    dest = os.path.realpath(dest)
    written = files = skipped = 0

    def target_for(parts, is_dir):
        nonlocal skipped
        parent = dest
        for p in parts[:-1] + ([parts[-1]] if is_dir else []):
            nxt = os.path.join(parent, p)
            if os.path.islink(nxt) or (os.path.lexists(nxt) and not os.path.isdir(nxt)):
                raise PanelError(f"Cannot create folder {'/'.join(parts)} (a file or link is in the way)")
            if not os.path.exists(nxt):
                os.mkdir(nxt, 0o755)
                give(nxt, ids)
            parent = os.path.realpath(nxt)
            check(inside(parent, dest), "Unsafe path in archive")
        if is_dir:
            return None
        t = os.path.join(parent, parts[-1])
        if os.path.lexists(t):
            if mode == "skip":
                skipped += 1
                return None
            if mode == "rename":
                t = unique(t)
            else:
                check(not os.path.isdir(t) or os.path.islink(t), f"{'/'.join(parts)} is a folder - not overwritten")
                os.remove(t)
        return t

    def write(t, fsrc):
        nonlocal written, files
        fd = os.open(t, WFLAGS, 0o644)
        with os.fdopen(fd, "wb") as out:
            while True:
                buf = fsrc.read(1024 * 1024)
                if not buf:
                    break
                written += len(buf)
                if written > cap:
                    raise PanelError(f"Archive expands beyond the allowed {fmt_bytes(cap)}")
                out.write(buf)
        give(t, ids)
        files += 1
        if files % 500 == 0:
            log(f"{files} files, {fmt_bytes(written)}")

    if kind == "zip":
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                parts = _safe_rel(i.filename)
                if stat.S_ISLNK(i.external_attr >> 16):
                    log(f"skipped link {i.filename}")
                    continue
                t = target_for(parts, i.is_dir())
                if t:
                    with z.open(i) as fsrc:
                        write(t, fsrc)
    elif kind == "tar":
        with tarfile.open(src) as tf:
            for m in tf:
                parts = _safe_rel(m.name)
                if not (m.isdir() or m.isreg()):
                    log(f"skipped {m.name} (link or special file)")
                    continue
                t = target_for(parts, m.isdir())
                if t:
                    fsrc = tf.extractfile(m)
                    if fsrc:
                        with fsrc:
                            write(t, fsrc)
    else:
        tmp = os.path.join(UPLOAD_DIR, "x" + secrets.token_hex(12))
        os.makedirs(tmp)
        try:
            p = subprocess.run([_sevenzip(), "x", "-y", "-snl", f"-o{tmp}", "--", src], capture_output=True,
                               text=True, timeout=7200)
            if p.returncode != 0:
                raise PanelError((p.stdout + p.stderr).strip()[-400:] or "7z failed")
            for r, ds, fs in os.walk(tmp):
                rel = os.path.relpath(r, tmp)
                base = [] if rel == "." else rel.replace("\\", "/").split("/")
                for dname in ds:
                    if not os.path.islink(os.path.join(r, dname)):
                        target_for(base + [dname], True)
                for fname in fs:
                    full = os.path.join(r, fname)
                    if os.path.islink(full) or not os.path.isfile(full):
                        log(f"skipped {'/'.join(base + [fname])} (link or special file)")
                        continue
                    t = target_for(base + [fname], False)
                    if t:
                        with open(full, "rb") as fsrc:
                            write(t, fsrc)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    log(f"extracted {files} files ({fmt_bytes(written)})" + (f", skipped {skipped} existing" if skipped else ""))
    return files, skipped


@bp.post("/extract")
def extract():
    d = core.json_body(request)
    src = real(d.get("path"))
    check(os.path.isfile(src), "Not a file")
    kind = _archive_kind(src)
    dest = real(d.get("dest") or virt(os.path.dirname(src)))
    mode = d.get("conflict") or "overwrite"
    check(mode in ("skip", "overwrite", "rename"), "Invalid conflict option")
    try:
        mem = _members(src, kind)
    except (zipfile.BadZipFile, tarfile.TarError, OSError, subprocess.SubprocessError) as e:
        raise PanelError(f"Cannot read archive: {e}")
    check(len(mem) <= MAX_MEMBERS, "Archive has too many entries")
    for m in mem:
        check(_safe_rel(m[0]) is not None, f"Unsafe path in archive: {m[0]}")
    total = sum(m[1] for m in mem)
    left = quota_left()
    cap = MAX_EXTRACT if left is None else min(MAX_EXTRACT, left)
    check(total <= cap, f"Archive expands to {fmt_bytes(total)} - more than the allowed {fmt_bytes(cap)}")
    os.makedirs(dest, exist_ok=True)
    check(inside(os.path.realpath(dest), root()), "Path outside allowed area")
    ids = ids_for(dest)
    oplog("file_extract", virt(src))
    if os.path.getsize(src) > SYNC_LIMIT or total > SYNC_LIMIT * 4:
        tid = core.start_task(f"Extract {os.path.basename(src)}", [lambda log: _extract(src, kind, dest, mode, cap, ids, log)])
        return ok({"task": tid}, "Extraction started")
    files, skipped = _extract(src, kind, dest, mode, cap, ids, lambda m: None)
    charge(total)
    return ok({"files": files, "skipped": skipped}, f"Extracted {files} file(s)" + (f", skipped {skipped}" if skipped else ""))


def _compress(out, fmt, items, ids, log):
    """items: [(real_path, arcname)]; symlinks are stored as links in tar/7z and skipped in zip."""
    tmp = out + ".eclat-part"
    n = 0
    try:
        if fmt == "zip":
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                for src, arc in items:
                    if os.path.islink(src):
                        continue
                    if os.path.isdir(src):
                        z.write(src, arc + "/")
                        for r, ds, fs in os.walk(src):
                            for dn in ds:
                                full = os.path.join(r, dn)
                                if not os.path.islink(full):
                                    z.write(full, os.path.join(arc, os.path.relpath(full, src)).replace("\\", "/") + "/")
                            for fn in fs:
                                full = os.path.join(r, fn)
                                if os.path.islink(full) or not os.path.isfile(full) or _norm(full) == _norm(tmp):
                                    continue
                                z.write(full, os.path.join(arc, os.path.relpath(full, src)).replace("\\", "/"))
                                n += 1
                                if n % 500 == 0:
                                    log(f"{n} files")
                    else:
                        z.write(src, arc)
                        n += 1
        elif fmt == "tar.gz":
            def filt(ti):
                return ti if (ti.isreg() or ti.isdir() or ti.issym()) else None
            with tarfile.open(tmp, "w:gz") as t:
                for src, arc in items:
                    t.add(src, arc, recursive=True, filter=filt)
        else:
            base = os.path.dirname(items[0][0])
            p = subprocess.run([_sevenzip(), "a", "-t7z", "-snl", "-mx=5", tmp + ".7z", "--"] +
                               [os.path.relpath(s, base) for s, _ in items], cwd=base, capture_output=True, text=True,
                               timeout=7200)
            if p.returncode != 0:
                raise PanelError((p.stdout + p.stderr).strip()[-400:] or "7z failed")
            os.replace(tmp + ".7z", tmp)
        os.replace(tmp, out)
        os.chmod(out, 0o644)
        give(out, ids)
        log(f"created {os.path.basename(out)} ({fmt_bytes(os.path.getsize(out))})")
    finally:
        for x in (tmp, tmp + ".7z"):
            if os.path.exists(x):
                os.remove(x)


@bp.post("/compress")
def compress():
    d = core.json_body(request)
    dirv = d.get("dir", "/")
    fmt = d.get("format") or "zip"
    check(fmt in ("zip", "tar.gz", "7z"), "Format must be zip, tar.gz or 7z")
    check(fmt != "7z" or _sevenzip(), "7z is not installed on the server")
    ext = {"zip": ".zip", "tar.gz": ".tar.gz", "7z": ".7z"}[fmt]
    name = (d.get("name") or f"archive_{time.strftime('%Y%m%d_%H%M%S')}{ext}").strip()
    if not name.lower().endswith(ext):
        name += ext
    out = child(dirv, name)
    check(os.path.isdir(os.path.dirname(out)), "Folder not found")
    out = resolve_conflict(out, d.get("conflict") or "rename")
    srcs = _paths(d)
    for s in srcs:
        check(os.path.lexists(s), f"{os.path.basename(s)} not found")
    items = [(s, os.path.basename(s)) for s in srcs]
    check(fmt != "7z" or len({_norm(os.path.dirname(s)) for s in srcs}) == 1, "7z needs items from one folder")
    total = sum(tree_size(s, limit=MAX_EXTRACT)[0] for s in srcs)
    need_space(total // 2, os.path.dirname(out))
    ids = ids_for(os.path.dirname(out))
    oplog("file_compress", virt(out))
    if total > SYNC_LIMIT:
        tid = core.start_task(f"Compress {os.path.basename(out)}", [lambda log: _compress(out, fmt, items, ids, log)])
        return ok({"task": tid, "path": virt(out)}, "Compression started")
    _compress(out, fmt, items, ids, lambda m: None)
    return ok({"path": virt(out)}, "Archive created")


# =========================================================================== search / tools
SKIP_DIRS = {".eclat-versions"}


@bp.get("/search")
def search():
    base = real(request.args.get("path", "/"))
    check(os.path.isdir(base), "Not a directory")
    q = (request.args.get("q") or "").strip()
    check(0 < len(q) <= 200, "Enter something to search for")
    mode = request.args.get("mode", "name")
    case = request.args.get("case") == "1"
    deadline = time.time() + 10
    results, scanned, partial = [], 0, False
    if mode == "name":
        pat = q if any(c in q for c in "*?[") else f"*{q}*"
        pat = pat if case else pat.lower()
    else:
        needle = q.encode("utf-8")
        needle = needle if case else needle.lower()
    for r, ds, fs in os.walk(base):
        ds[:] = [x for x in ds if x not in SKIP_DIRS]
        names = (ds + fs) if mode == "name" else fs
        for n in names:
            scanned += 1
            full = os.path.join(r, n)
            if scanned > 100000 or time.time() > deadline or len(results) >= 500:
                partial = True
                break
            if mode == "name":
                if fnmatch.fnmatchcase(n if case else n.lower(), pat):
                    try:
                        results.append({**entry(full, n), "path": virt(full)})
                    except OSError:
                        pass
                continue
            try:
                if os.path.islink(full) or os.path.getsize(full) > 2 * 1024 * 1024:
                    continue
                with open(full, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            if b"\x00" in data[:8000]:
                continue
            hay = data if case else data.lower()
            if needle not in hay:
                continue
            hits = []
            for i, line in enumerate(data.split(b"\n"), 1):
                if needle in (line if case else line.lower()):
                    hits.append({"line": i, "text": line[:300].decode("utf-8", "replace").strip()})
                    if len(hits) >= 5:
                        break
            results.append({"name": n, "path": virt(full), "size": len(data), "dir": False, "hits": hits})
        if partial:
            break
    return ok({"results": results, "partial": partial, "scanned": scanned})


@bp.get("/size")
def folder_size():
    path = real(request.args.get("path"))
    total, files, dirs, partial = tree_size(path, deadline=time.time() + 15)
    return ok({"size": total, "files": files, "dirs": dirs, "partial": partial})


@bp.get("/checksum")
def checksum():
    path = real(request.args.get("path"))
    check(os.path.isfile(path), "Not a file")
    algo = request.args.get("algo", "sha256")
    check(algo in ("md5", "sha1", "sha256", "sha512"), "Unknown algorithm")
    h = hashlib.new(algo)
    deadline = time.time() + 120
    with open(path, "rb") as f:
        for buf in iter(lambda: f.read(1024 * 1024), b""):
            h.update(buf)
            check(time.time() < deadline, "File too large to hash online")
    return ok({"algo": algo, "hash": h.hexdigest(), "size": os.path.getsize(path)})


@bp.get("/duplicates")
def duplicates():
    base = real(request.args.get("path", "/"))
    check(os.path.isdir(base), "Not a directory")
    deadline = time.time() + 25
    by_size, n, partial = {}, 0, False
    for r, ds, fs in os.walk(base):
        ds[:] = [x for x in ds if x not in SKIP_DIRS and x != ".trash"]
        for f in fs:
            full = os.path.join(r, f)
            try:
                if os.path.islink(full):
                    continue
                s = os.path.getsize(full)
            except OSError:
                continue
            if 0 < s <= 512 * 1024 * 1024:
                by_size.setdefault(s, []).append(full)
            n += 1
        if n > 50000 or time.time() > deadline:
            partial = True
            break
    groups = []
    for s, ps in sorted(by_size.items(), key=lambda x: -x[0]):
        if len(ps) < 2:
            continue
        if time.time() > deadline + 20:
            partial = True
            break
        by_hash = {}
        for p in ps[:200]:
            h = hashlib.sha256()
            try:
                with open(p, "rb") as f:
                    for buf in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(buf)
            except OSError:
                continue
            by_hash.setdefault(h.hexdigest(), []).append(virt(p))
        for h, vs in by_hash.items():
            if len(vs) > 1:
                groups.append({"size": s, "hash": h, "paths": vs})
        if len(groups) >= 300:
            partial = True
            break
    return ok({"groups": groups, "partial": partial, "wasted": sum(g["size"] * (len(g["paths"]) - 1) for g in groups)})


# =========================================================================== public share links
_share_fails = {}


def _token_hash(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


@bp.post("/share")
def share_create():
    d = core.json_body(request)
    path = real(d.get("path"))
    check(os.path.lexists(path), "Not found")
    check(not inside(path, core.DATA_DIR) and not inside(core.DATA_DIR, path), "The panel data folder cannot be shared")
    check(_norm(path) != _norm(root()), "Share a file or sub folder, not your whole root folder")
    hours = float(d.get("hours") or 0)
    check(0 <= hours <= 24 * 365, "Expiry must be within one year")
    max_dl = int(d.get("max_downloads") or 0)
    check(0 <= max_dl <= 100000, "Invalid download limit")
    pw = str(d.get("password") or "")
    check(len(pw) <= 128, "Password too long")
    tok = secrets.token_urlsafe(32)
    now = int(time.time())
    sid = execute("INSERT INTO fm_shares(owner_id,token_hash,path,vpath,name,is_dir,expires,pw_hash,max_dl,created) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (uid(), _token_hash(tok), path, virt(path), os.path.basename(path) or "files", int(os.path.isdir(path)),
                   now + int(hours * 3600) if hours else 0, generate_password_hash(pw) if pw else "", max_dl, now))
    oplog("file_share", virt(path))
    return ok({"id": sid, "token": tok, "url": f"/share/{tok}"}, "Share link created")


@bp.get("/shares")
def share_list():
    where, args = core.scope()
    rows = query(f"SELECT id, owner_id, path, vpath, name, is_dir, expires, max_dl, downloads, created, last_access, "
                 f"pw_hash != '' AS has_pw FROM fm_shares WHERE {where} AND revoked=0 ORDER BY id DESC", args)
    if request.args.get("path"):
        p = real(request.args.get("path"))
        rows = [r for r in rows if r["path"] == p]
    for r in rows:
        r.pop("path")
    now = time.time()
    for r in rows:
        r["expired"] = bool(r["expires"] and r["expires"] < now) or bool(r["max_dl"] and r["downloads"] >= r["max_dl"])
    return ok(rows)


@bp.post("/share/revoke")
def share_revoke():
    d = core.json_body(request)
    row = core.own(query("SELECT * FROM fm_shares WHERE id=?", (int(d.get("id") or 0),), one=True), "Share link")
    execute("UPDATE fm_shares SET revoked=1 WHERE id=?", (row["id"],))
    oplog("file_unshare", row["vpath"])
    return ok(msg="Share link revoked")


def _share_page(title, body, code=200):
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>{_h(title)}</title><style>
:root{{color-scheme:dark}}body{{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#060608;color:#f2efe9}}
.w{{max-width:760px;margin:6vh auto;padding:0 16px}}.c{{background:#0f0f14;border:1px solid rgba(242,239,233,.12);border-radius:18px;padding:22px}}
h1{{font-size:20px;margin:0 0 6px;word-break:break-all}}p.m{{color:#8d8a84;margin:0 0 18px;font-size:13px}}
a{{color:#ff9a8f;text-decoration:none}}a:hover{{text-decoration:underline}}
.b{{display:inline-block;background:linear-gradient(180deg,#ff2b2b,#c20000);color:#fff;border:0;border-radius:999px;padding:10px 20px;font:inherit;font-weight:600;cursor:pointer}}
input{{background:#050507;border:1px solid rgba(242,239,233,.16);color:#f2efe9;border-radius:10px;padding:10px 12px;font:inherit;width:100%;box-sizing:border-box;margin:0 0 12px}}
table{{width:100%;border-collapse:collapse}}td{{padding:9px 6px;border-top:1px solid rgba(242,239,233,.08);font-size:14px;word-break:break-all}}
td.s{{color:#8d8a84;text-align:right;white-space:nowrap}}.e{{color:#f87171}}.f{{color:#5c5a56;font-size:12px;margin-top:14px;text-align:center}}
</style></head><body><div class="w"><div class="c">{body}</div><div class="f">Shared with Eclatrecon Panel</div></div></body></html>"""
    r = make_response(html, code)
    r.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Cache-Control"] = "no-store"
    return r


def _h(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("'", "&#39;"))


def _share_lookup(token):
    """(row, base_real_path) for a valid share token, or (None, error page)."""
    if not re.match(r"^[A-Za-z0-9_-]{20,100}$", token or ""):
        return None, _share_page("Not found", "<h1>Link not found</h1><p class='m'>This share link does not exist.</p>", 404)
    row = query("SELECT * FROM fm_shares WHERE token_hash=?", (_token_hash(token),), one=True)
    if not row or row["revoked"]:
        return None, _share_page("Not found", "<h1>Link not found</h1><p class='m'>This share link does not exist or was revoked.</p>", 404)
    if row["expires"] and row["expires"] < time.time():
        return None, _share_page("Expired", "<h1>Link expired</h1><p class='m'>This share link has expired.</p>", 410)
    if row["max_dl"] and row["downloads"] >= row["max_dl"]:
        return None, _share_page("Limit reached", "<h1>Download limit reached</h1><p class='m'>This link has been used the maximum number of times.</p>", 410)
    if row["owner_id"]:
        u = core.user_by_id(row["owner_id"])
        if not u or u.get("status") == "suspended":
            return None, _share_page("Unavailable", "<h1>Unavailable</h1><p class='m'>This share is not available.</p>", 404)
        oroot = os.path.realpath(core.home_of(u))
    else:
        oroot = os.path.realpath(core.FILE_ROOT)
    base = os.path.realpath(row["path"])
    if _norm(base) != _norm(row["path"]) or not inside(base, oroot) or inside(base, core.DATA_DIR) \
            or not os.path.exists(base) or bool(os.path.isdir(base)) != bool(row["is_dir"]):
        return None, _share_page("Unavailable", "<h1>Unavailable</h1><p class='m'>The shared item was moved or deleted.</p>", 404)
    return row, base


def _signer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.secret_key, salt="fm-share")


def _unlocked(row, token):
    if not row["pw_hash"]:
        return True
    c = request.cookies.get(f"fms{row['id']}")
    if not c:
        return False
    try:
        return _signer().loads(c, max_age=12 * 3600) == row["token_hash"]
    except Exception:  # noqa: BLE001 - bad / expired signature
        return False


def _sub(base, sub):
    """Resolve a sub path inside a shared folder, never leaving it."""
    sub = (sub or "").replace("\\", "/")
    if "\x00" in sub:
        return None
    p = os.path.realpath(os.path.join(base, sub.lstrip("/")))
    return p if inside(p, base) else None


def share_view(token):
    row, base = _share_lookup(token)
    if row is None:
        return base
    if request.method == "POST" and not row["pw_hash"]:
        r = make_response("", 303)
        r.headers["Location"] = f"/share/{token}"
        return r
    if request.method == "POST":
        key = row["token_hash"]
        rec = _share_fails.get(key)
        if rec and rec[0] >= 10 and time.time() - rec[1] < 600:
            return _share_page("Locked", "<h1>Too many attempts</h1><p class='m'>Try again in 10 minutes.</p>", 429)
        if row["pw_hash"] and check_password_hash(row["pw_hash"], request.form.get("password") or ""):
            _share_fails.pop(key, None)
            r = make_response("", 303)
            r.headers["Location"] = f"/share/{token}"
            r.set_cookie(f"fms{row['id']}", _signer().dumps(row["token_hash"]), max_age=12 * 3600, httponly=True,
                         samesite="Lax", secure=request.is_secure, path=f"/share/{token}")
            return r
        if not rec or time.time() - rec[1] >= 600:
            rec = [0, time.time()]
        rec[0] += 1
        _share_fails[key] = rec
        return _pw_form(row, token, "Wrong password", 403)
    if not _unlocked(row, token):
        return _pw_form(row, token)
    execute("UPDATE fm_shares SET last_access=? WHERE id=?", (int(time.time()), row["id"]))
    left = f" &middot; {row['max_dl'] - row['downloads']} download(s) left" if row["max_dl"] else ""
    exp = f" &middot; expires {time.strftime('%Y-%m-%d %H:%M', time.localtime(row['expires']))}" if row["expires"] else ""
    if not row["is_dir"]:
        size = os.path.getsize(base)
        return _share_page(row["name"], f"<h1>{_h(row['name'])}</h1><p class='m'>{fmt_bytes(size)}{exp}{left}</p>"
                           f"<a class='b' href='/share/{_h(token)}/dl'>Download</a>")
    sub = request.args.get("p", "")
    cur = _sub(base, sub)
    if not cur or not os.path.isdir(cur):
        return _share_page("Not found", "<h1>Folder not found</h1>", 404)
    rel = os.path.relpath(cur, base).replace("\\", "/")
    rel = "" if rel == "." else rel
    rows = []
    if rel:
        up = "/".join(rel.split("/")[:-1])
        rows.append(f"<tr><td><a href='/share/{_h(token)}?p={urllib.parse.quote(up)}'>.. (up)</a></td><td class='s'></td></tr>")
    try:
        names = sorted(os.listdir(cur), key=lambda n: (not os.path.isdir(os.path.join(cur, n)), n.lower()))[:2000]
    except OSError:
        names = []
    for n in names:
        full = os.path.join(cur, n)
        rp = (rel + "/" + n) if rel else n
        if os.path.islink(full) and not inside(os.path.realpath(full), base):
            continue
        q = urllib.parse.quote(rp)
        if os.path.isdir(full):
            rows.append(f"<tr><td><a href='/share/{_h(token)}?p={q}'>{_h(n)}/</a></td><td class='s'>folder</td></tr>")
        elif os.path.isfile(full):
            rows.append(f"<tr><td><a href='/share/{_h(token)}/dl?p={q}'>{_h(n)}</a></td><td class='s'>{fmt_bytes(os.path.getsize(full))}</td></tr>")
    return _share_page(row["name"], f"<h1>{_h(row['name'])}{'/' + _h(rel) if rel else ''}</h1><p class='m'>Shared folder{exp}{left}</p>"
                       f"<table>{''.join(rows) or '<tr><td>Empty folder</td></tr>'}</table>")


def _pw_form(row, token, error="", code=401):
    return _share_page("Password required", f"<h1>{_h(row['name'])}</h1><p class='m'>This share is protected with a password.</p>"
                       + (f"<p class='e'>{_h(error)}</p>" if error else "") +
                       f"<form method='post' action='/share/{_h(token)}'><input type='password' name='password' "
                       f"placeholder='Password' autofocus required><button class='b'>Open</button></form>", code)


def share_download(token):
    row, base = _share_lookup(token)
    if row is None:
        return base
    if not _unlocked(row, token):
        return _pw_form(row, token)
    target = base if not row["is_dir"] else _sub(base, request.args.get("p", ""))
    if not target or not os.path.isfile(target):
        return _share_page("Not found", "<h1>File not found</h1>", 404)
    # atomic check-and-increment of the download counter
    with core.db() as c:
        cur = c.execute("UPDATE fm_shares SET downloads=downloads+1, last_access=? WHERE id=? AND revoked=0 AND "
                        "(max_dl=0 OR downloads<max_dl)", (int(time.time()), row["id"]))
        if cur.rowcount != 1:
            return _share_page("Limit reached", "<h1>Download limit reached</h1>", 410)
    r = send_file(target, as_attachment=True, download_name=os.path.basename(target))
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.record_once
def _public_routes(state):
    """Register the public share routes on the app itself (outside /api/files, so no login is required)."""
    state.app.add_url_rule("/share/<token>", "fm_share_view", share_view, methods=["GET", "POST"])
    state.app.add_url_rule("/share/<token>/dl", "fm_share_download", share_download, methods=["GET"])
