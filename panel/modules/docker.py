"""Docker manager (admin only): containers, images, compose projects, volumes/networks, one-click templates."""
import os
import re
import json
import time
import shlex
import shutil
import socket

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("docker", __name__, url_prefix="/api/docker")
ADMIN_ONLY = True

COMPOSE_DIR = os.path.join(core.SERVER_DIR, "docker")
os.makedirs(COMPOSE_DIR, exist_ok=True)

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")             # container / volume / network name or id
IMAGE_RE = re.compile(r"^(?=.{1,255}$)[a-z0-9]+([._-][a-z0-9]+)*(:[0-9]{1,5})?(/[a-z0-9]+([._-]{1,2}[a-z0-9]+)*)*"
                      r"(:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(@sha256:[a-f0-9]{64})?$")
IMAGE_ID_RE = re.compile(r"^(sha256:)?[a-f0-9]{12,64}$")
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
PORT_MAP_RE = re.compile(r"^(?:(\d{1,3}(?:\.\d{1,3}){3}):)?(\d{1,5}):(\d{1,5})(/(tcp|udp))?$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}=[^\n\r\x00]{0,4096}$")
VOL_RE = re.compile(r"^(/[A-Za-z0-9_./-]{0,250}|[A-Za-z0-9][A-Za-z0-9_.-]{0,127}):(/[A-Za-z0-9_./-]{1,250})(:(ro|rw))?$")
RESTART = ("no", "always", "unless-stopped", "on-failure")
FORBIDDEN_MOUNTS = ("/", "/etc", "/root", "/boot", "/proc", "/sys", "/dev")


def installed():
    return DEMO or core.which("docker")


def need_docker():
    check(installed(), "Docker is not installed. Install it from the App Store first.")


def jsonlines(out):
    rows = []
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def dk(args, timeout=120):
    """Run a docker CLI command (argument list) and raise on failure."""
    need_docker()
    code, out = core.run(["docker"] + args, timeout=timeout)
    if code != 0:
        raise PanelError(out or "docker command failed")
    return out


def valid_id(x, what="Container"):
    x = str(x or "").strip()
    check(ID_RE.match(x), f"Invalid {what.lower()} name")
    return x


def valid_image(x):
    x = str(x or "").strip()
    check(IMAGE_RE.match(x), "Invalid image name (use name:tag, e.g. nginx:alpine or ghcr.io/org/app:1.0)")
    return x


def valid_project(x):
    x = str(x or "").strip().lower()
    check(PROJECT_RE.match(x), "Project name: 2-32 lowercase letters, numbers, - or _")
    return x


def project_dir(name):
    return os.path.join(COMPOSE_DIR, valid_project(name))


def compose_file(name):
    return os.path.join(project_dir(name), "docker-compose.yml")


def compose_cmd(name, *args):
    """Shell string for a compose action (name already validated, paths fixed)."""
    d = project_dir(name)
    return " ".join(["docker", "compose", "-p", shlex.quote(name), "--project-directory", shlex.quote(d),
                     "-f", shlex.quote(os.path.join(d, "docker-compose.yml"))] + list(args))


def port_free(port):
    if DEMO:
        return True
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


# --------------------------------------------------------------------------- demo data
DEMO_CONTAINERS = [
    {"ID": "3f2a9c1d7e44", "Names": "uptime-kuma-app-1", "Image": "louislam/uptime-kuma:1", "State": "running",
     "Status": "Up 3 days", "Ports": "0.0.0.0:3001->3001/tcp", "CreatedAt": "2026-11-26 10:12:01 +0000 UTC",
     "Labels": "com.docker.compose.project=uptime-kuma"},
    {"ID": "8b71e0aa2c19", "Names": "n8n-app-1", "Image": "n8nio/n8n:latest", "State": "running",
     "Status": "Up 26 hours", "Ports": "127.0.0.1:5678->5678/tcp", "CreatedAt": "2026-11-28 08:40:17 +0000 UTC",
     "Labels": "com.docker.compose.project=n8n"},
    {"ID": "c0de55f0ba11", "Names": "redis-cache", "Image": "redis:7-alpine", "State": "running",
     "Status": "Up 5 days", "Ports": "6380->6379/tcp", "CreatedAt": "2026-11-24 19:02:44 +0000 UTC", "Labels": ""},
    {"ID": "a1b2c3d4e5f6", "Names": "old-test", "Image": "nginx:alpine", "State": "exited",
     "Status": "Exited (0) 2 days ago", "Ports": "", "CreatedAt": "2026-11-20 14:22:10 +0000 UTC", "Labels": ""},
]
DEMO_STATS = {"uptime-kuma-app-1": ("0.84%", "92.4MiB / 3.82GiB", "2.36%"),
              "n8n-app-1": ("1.92%", "211.7MiB / 3.82GiB", "5.41%"),
              "redis-cache": ("0.21%", "6.1MiB / 3.82GiB", "0.16%")}
DEMO_IMAGES = [
    {"ID": "9d1b6c1f2e33", "Repository": "louislam/uptime-kuma", "Tag": "1", "Size": "430MB", "CreatedSince": "3 weeks ago"},
    {"ID": "4e1c2f0b9a87", "Repository": "n8nio/n8n", "Tag": "latest", "Size": "932MB", "CreatedSince": "9 days ago"},
    {"ID": "7f3a1d22c0e5", "Repository": "redis", "Tag": "7-alpine", "Size": "41.2MB", "CreatedSince": "5 weeks ago"},
    {"ID": "1a2b3c4d5e6f", "Repository": "nginx", "Tag": "alpine", "Size": "47.9MB", "CreatedSince": "2 months ago"},
]
DEMO_VOLUMES = [{"Name": "n8n_n8n_data", "Driver": "local", "Mountpoint": "/var/lib/docker/volumes/n8n_n8n_data/_data"},
                {"Name": "uptime-kuma_data", "Driver": "local", "Mountpoint": "/var/lib/docker/volumes/uptime-kuma_data/_data"},
                {"Name": "4c1f0e9e2b7d", "Driver": "local", "Mountpoint": "/var/lib/docker/volumes/4c1f0e9e2b7d/_data"}]
DEMO_NETWORKS = [{"ID": "f1e2d3c4b5a6", "Name": "bridge", "Driver": "bridge", "Scope": "local"},
                 {"ID": "a6b5c4d3e2f1", "Name": "host", "Driver": "host", "Scope": "local"},
                 {"ID": "0a0b0c0d0e0f", "Name": "none", "Driver": "null", "Scope": "local"},
                 {"ID": "9e8d7c6b5a40", "Name": "n8n_default", "Driver": "bridge", "Scope": "local"},
                 {"ID": "1f2e3d4c5b6a", "Name": "uptime-kuma_default", "Driver": "bridge", "Scope": "local"}]


# --------------------------------------------------------------------------- status
@bp.get("/")
def status():
    core.admin_only()
    if not installed():
        return ok({"installed": False})
    if DEMO:
        return ok({"installed": True, "demo": True, "version": "27.3.1", "compose": "v2.30.3",
                   "running": 3, "containers": 4, "images": 4})
    _, ver = core.run(["docker", "version", "--format", "{{.Server.Version}}"])
    _, comp = core.run(["docker", "compose", "version", "--short"])
    rows = jsonlines(core.run(["docker", "ps", "-a", "--format", "{{json .}}"])[1])
    imgs = jsonlines(core.run(["docker", "images", "--format", "{{json .}}"])[1])
    return ok({"installed": True, "version": ver.strip()[:40], "compose": comp.strip()[:40],
               "running": sum(1 for r in rows if r.get("State") == "running"), "containers": len(rows), "images": len(imgs)})


# --------------------------------------------------------------------------- containers
def label(labels, key):
    for part in (labels or "").split(","):
        if part.startswith(key + "="):
            return part.split("=", 1)[1]
    return ""


@bp.get("/containers")
def containers():
    core.admin_only()
    need_docker()
    if DEMO:
        rows, stats = [dict(r) for r in DEMO_CONTAINERS], DEMO_STATS
    else:
        rows = jsonlines(dk(["ps", "-a", "--no-trunc", "--format", "{{json .}}"]))
        stats = {}
        code, out = core.run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], timeout=30)
        for s in jsonlines(out) if code == 0 else []:
            stats[s.get("Name", "")] = (s.get("CPUPerc", ""), s.get("MemUsage", ""), s.get("MemPerc", ""))
    out = []
    for r in rows:
        name = r.get("Names", "").split(",")[0]
        cpu, mem, memp = stats.get(name, ("", "", ""))
        out.append({"id": r.get("ID", "")[:12], "name": name, "image": r.get("Image", ""), "state": r.get("State", ""),
                    "status": r.get("Status", ""), "ports": r.get("Ports", ""), "created": r.get("CreatedAt", "")[:19],
                    "project": label(r.get("Labels"), "com.docker.compose.project"), "cpu": cpu, "mem": mem, "mem_pct": memp})
    return ok(out)


@bp.post("/containers/<cid>/<action>")
def container_action(cid, action):
    core.admin_only()
    cid = valid_id(cid)
    check(action in ("start", "stop", "restart", "remove", "pause", "unpause"), "Invalid action")
    if action == "remove":
        dk(["rm", "-f", cid])
    else:
        dk([action, cid], timeout=90)
    oplog(f"docker_{action}", cid)
    return ok(msg=f"Container {cid}: {action} done")


@bp.get("/containers/<cid>/logs")
def container_logs(cid):
    core.admin_only()
    cid = valid_id(cid)
    if DEMO:
        return ok("2026-11-30T09:00:01Z Server started on port 3001\n2026-11-30T09:00:02Z Connected to database\n"
                  "2026-11-30T09:15:44Z [MONITOR] example.com is up (212 ms)")
    need_docker()
    code, out = core.run(["docker", "logs", "--tail", "400", "--timestamps", cid], timeout=30)
    return ok(out)


@bp.get("/containers/<cid>/inspect")
def container_inspect(cid):
    core.admin_only()
    cid = valid_id(cid)
    if DEMO:
        c = next((x for x in DEMO_CONTAINERS if cid in (x["ID"], x["Names"])), DEMO_CONTAINERS[0])
        return ok(json.dumps([{"Id": c["ID"], "Name": "/" + c["Names"], "Config": {"Image": c["Image"]},
                               "State": {"Status": c["State"]}, "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}}}], indent=2))
    return ok(dk(["inspect", cid]))


def parse_lines(text):
    return [l.strip() for l in str(text or "").replace("\r", "").split("\n") if l.strip()]


@bp.post("/containers/run")
def run_container():
    core.admin_only()
    need_docker()
    d = core.json_body(request)
    image = valid_image(d.get("image"))
    args = ["docker", "run", "-d"]
    name = str(d.get("name") or "").strip()
    if name:
        args += ["--name", valid_id(name)]
    restart = d.get("restart") or "unless-stopped"
    check(restart in RESTART, "Invalid restart policy")
    args += ["--restart", restart]
    for p in parse_lines(d.get("ports")):
        m = PORT_MAP_RE.match(p)
        check(m and 1 <= int(m.group(2)) <= 65535 and 1 <= int(m.group(3)) <= 65535,
              f"Invalid port mapping: {p} (use host:container, e.g. 8080:80 or 127.0.0.1:8080:80/udp)")
        args += ["-p", p]
    for e in parse_lines(d.get("env")):
        check(ENV_RE.match(e), f"Invalid environment variable: {e.split('=')[0]} (use KEY=value)")
        args += ["-e", e]
    for v in parse_lines(d.get("volumes")):
        m = VOL_RE.match(v)
        check(m and ".." not in v, f"Invalid volume: {v} (use /host/path:/container/path or volume_name:/path)")
        src = m.group(1)
        if src.startswith("/"):
            check(os.path.normpath(src).replace("\\", "/") not in FORBIDDEN_MOUNTS, f"Mounting {src} is not allowed")
        args += ["-v", v]
    args.append(image)
    cmd = " ".join(shlex.quote(a) for a in args)
    tid = core.start_task(f"Docker run {image}", [cmd])
    oplog("docker_run", image)
    return ok({"task": tid}, "Starting container")


# --------------------------------------------------------------------------- images
@bp.get("/images")
def images():
    core.admin_only()
    need_docker()
    rows = DEMO_IMAGES if DEMO else jsonlines(dk(["images", "--format", "{{json .}}"]))
    return ok([{"id": r.get("ID", "").replace("sha256:", "")[:12], "repo": r.get("Repository", ""), "tag": r.get("Tag", ""),
                "size": r.get("Size", ""), "created": r.get("CreatedSince", "")} for r in rows])


@bp.post("/images/pull")
def pull_image():
    core.admin_only()
    need_docker()
    image = valid_image(core.json_body(request).get("image"))
    if ":" not in image.rsplit("/", 1)[-1] and "@" not in image:
        image += ":latest"
    tid = core.start_task(f"Docker pull {image}", [f"docker pull {shlex.quote(image)}"])
    oplog("docker_pull", image)
    return ok({"task": tid}, "Pull started")


@bp.post("/images/remove")
def remove_image():
    core.admin_only()
    ref = str(core.json_body(request).get("id") or "").strip()
    check(IMAGE_ID_RE.match(ref) or IMAGE_RE.match(ref), "Invalid image")
    dk(["rmi", ref])
    oplog("docker_rmi", ref)
    return ok(msg="Image removed")


@bp.post("/images/prune")
def prune_images():
    core.admin_only()
    out = dk(["image", "prune", "-af"], timeout=600)
    oplog("docker_image_prune", "")
    return ok(out[-2000:], "Unused images removed")


# --------------------------------------------------------------------------- volumes & networks
@bp.get("/volumes")
def volumes():
    core.admin_only()
    need_docker()
    if DEMO:
        vols, nets, used = DEMO_VOLUMES, DEMO_NETWORKS, {"n8n_n8n_data", "uptime-kuma_data"}
    else:
        vols = jsonlines(dk(["volume", "ls", "--format", "{{json .}}"]))
        nets = jsonlines(dk(["network", "ls", "--format", "{{json .}}"]))
        dangling = {v.get("Name") for v in jsonlines(dk(["volume", "ls", "-f", "dangling=true", "--format", "{{json .}}"]))}
        used = {v.get("Name") for v in vols} - dangling
    return ok({"volumes": [{"name": v.get("Name", ""), "driver": v.get("Driver", ""), "mount": v.get("Mountpoint", ""),
                            "used": v.get("Name") in used} for v in vols],
               "networks": [{"id": n.get("ID", "")[:12], "name": n.get("Name", ""), "driver": n.get("Driver", ""),
                             "scope": n.get("Scope", ""), "system": n.get("Name") in ("bridge", "host", "none")} for n in nets]})


@bp.post("/volumes/remove")
def remove_volume():
    core.admin_only()
    name = valid_id(core.json_body(request).get("name"), "Volume")
    dk(["volume", "rm", name])
    oplog("docker_volume_rm", name)
    return ok(msg="Volume removed")


@bp.post("/networks/remove")
def remove_network():
    core.admin_only()
    name = valid_id(core.json_body(request).get("name"), "Network")
    check(name not in ("bridge", "host", "none"), "Built-in networks cannot be removed")
    dk(["network", "rm", name])
    oplog("docker_network_rm", name)
    return ok(msg="Network removed")


@bp.post("/prune")
def prune():
    core.admin_only()
    what = core.json_body(request).get("what")
    check(what in ("volumes", "networks", "containers", "system"), "Invalid prune target")
    args = {"volumes": ["volume", "prune", "-af"], "networks": ["network", "prune", "-f"],
            "containers": ["container", "prune", "-f"], "system": ["system", "prune", "-f"]}[what]
    out = dk(args, timeout=600)
    oplog("docker_prune", what)
    return ok(out[-2000:], f"Unused {what} removed")


# --------------------------------------------------------------------------- compose projects
def project_names():
    if not os.path.isdir(COMPOSE_DIR):
        return []
    return sorted(n for n in os.listdir(COMPOSE_DIR)
                  if PROJECT_RE.match(n) and os.path.isfile(os.path.join(COMPOSE_DIR, n, "docker-compose.yml")))


@bp.get("/compose")
def list_compose():
    core.admin_only()
    need_docker()
    live = {}
    if DEMO:
        live = {"n8n": "running(1)", "uptime-kuma": "running(1)"}
    else:
        code, out = core.run(["docker", "compose", "ls", "--all", "--format", "json"], timeout=30)
        try:
            for p in json.loads(out) if code == 0 and out.strip().startswith("[") else []:
                live[p.get("Name", "")] = p.get("Status", "")
        except ValueError:
            pass
    out = []
    for n in project_names():
        meta = {}
        try:
            meta = json.loads(core.read_file(os.path.join(COMPOSE_DIR, n, ".eclat.json"), "{}") or "{}")
        except ValueError:
            pass
        st = live.get(n, "")
        out.append({"name": n, "status": st or "not started", "running": st.startswith("running"),
                    "template": meta.get("template", ""), "domain": meta.get("domain", ""), "ports": meta.get("ports", {}),
                    "created": int(os.path.getmtime(os.path.join(COMPOSE_DIR, n, "docker-compose.yml")))})
    return ok(out)


def check_yml(yml):
    yml = str(yml or "").replace("\r\n", "\n")
    check(yml.strip(), "Paste a docker-compose.yml")
    check(len(yml) <= 200_000, "Compose file too large")
    check(re.search(r"^services\s*:", yml, re.M), "The compose file must have a top-level 'services:' section")
    return yml if yml.endswith("\n") else yml + "\n"


@bp.post("/compose")
def create_compose():
    core.admin_only()
    need_docker()
    d = core.json_body(request)
    name = valid_project(d.get("name"))
    check(not os.path.exists(project_dir(name)), "A project with this name already exists")
    yml = check_yml(d.get("yml"))
    core.write_file(compose_file(name), yml, 0o600)
    oplog("docker_compose_create", name)
    if d.get("start"):
        tid = core.start_task(f"Compose up {name}", [compose_cmd(name, "up", "-d")])
        return ok({"task": tid}, "Project created, starting")
    return ok(msg="Project created")


@bp.get("/compose/<name>")
def get_compose(name):
    core.admin_only()
    f = compose_file(name)
    check(os.path.isfile(f), "Project not found")
    return ok({"name": name, "yml": core.read_file(f), "path": f})


@bp.post("/compose/<name>/save")
def save_compose(name):
    core.admin_only()
    f = compose_file(name)
    check(os.path.isfile(f), "Project not found")
    core.write_file(f, check_yml(core.json_body(request).get("yml")), 0o600)
    oplog("docker_compose_save", name)
    return ok(msg="Saved. Run 'Up' to apply changes.")


@bp.post("/compose/<name>/action")
def compose_action(name):
    core.admin_only()
    need_docker()
    check(os.path.isfile(compose_file(name)), "Project not found")
    act = core.json_body(request).get("action")
    cmds = {"up": ["up", "-d", "--remove-orphans"], "down": ["down"], "pull": ["pull"], "restart": ["restart"],
            "stop": ["stop"], "update": None}
    check(act in cmds, "Invalid action")
    steps = [compose_cmd(name, "pull"), compose_cmd(name, "up", "-d", "--remove-orphans")] if act == "update" \
        else [compose_cmd(name, *cmds[act])]
    tid = core.start_task(f"Compose {act} {name}", steps)
    oplog(f"docker_compose_{act}", name)
    return ok({"task": tid}, f"{act} started")


@bp.get("/compose/<name>/logs")
def compose_logs(name):
    core.admin_only()
    f = compose_file(name)
    check(os.path.isfile(f), "Project not found")
    if DEMO:
        return ok(f"{name}-app-1  | Initializing...\n{name}-app-1  | Listening on 0.0.0.0\n{name}-app-1  | Ready")
    code, out = core.run(["docker", "compose", "-p", name, "--project-directory", project_dir(name), "-f", f,
                          "logs", "--tail", "300", "--no-color"], timeout=30)
    return ok(out)


@bp.post("/compose/<name>/delete")
def delete_compose(name):
    core.admin_only()
    d = project_dir(name)
    check(os.path.isfile(compose_file(name)), "Project not found")
    body = core.json_body(request)
    down = compose_cmd(name, "down", "--remove-orphans") + (" -v" if body.get("volumes") else "")

    def cleanup(log):
        shutil.rmtree(d, ignore_errors=True)
        log(f"removed {d}")
    tid = core.start_task(f"Delete compose project {name}", [down + " || true", cleanup])
    oplog("docker_compose_delete", name)
    return ok({"task": tid}, "Deleting project")


# --------------------------------------------------------------------------- one-click templates
# Placeholders: {{BIND}} ("127.0.0.1:" when not public), {{P_<key>}} host ports, {{S1}}..{{S4}} random secrets,
# {{DOMAIN}} (domain or server address), {{URL}} (https://domain or http://ip:port), {{DIR}} project folder.
def _t(key, name, desc, ports, yml, icon="box", heavy=False, creds=None, note=""):
    return {"key": key, "name": name, "desc": desc, "ports": ports, "yml": yml.strip("\n") + "\n", "icon": icon,
            "heavy": heavy, "creds": creds or [], "note": note}


TEMPLATES = [
    _t("n8n", "n8n", "Workflow automation (Zapier alternative)", [("web", "Web UI", 5678)], """
services:
  app:
    image: n8nio/n8n:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:5678"
    environment:
      - N8N_HOST={{DOMAIN}}
      - WEBHOOK_URL={{URL}}/
      - N8N_SECURE_COOKIE={{SECURE}}
      - GENERIC_TIMEZONE=UTC
    volumes:
      - n8n_data:/home/node/.n8n
volumes:
  n8n_data:
""", icon="bolt"),
    _t("uptime-kuma", "Uptime Kuma", "Self-hosted uptime monitoring with status pages", [("web", "Web UI", 3001)], """
services:
  app:
    image: louislam/uptime-kuma:1
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:3001"
    volumes:
      - data:/app/data
volumes:
  data:
""", icon="activity"),
    _t("portainer", "Portainer CE", "Web UI to manage Docker", [("web", "Web UI (HTTPS)", 9443)], """
services:
  app:
    image: portainer/portainer-ce:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:9443"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - data:/data
volumes:
  data:
""", icon="box", note="Portainer serves HTTPS with a self-signed certificate on its port. Create the admin user within 5 minutes of starting."),
    _t("gitea", "Gitea", "Lightweight self-hosted Git service", [("web", "Web UI", 3000), ("ssh", "Git SSH", 2222)], """
services:
  app:
    image: gitea/gitea:latest
    restart: unless-stopped
    environment:
      - USER_UID=1000
      - USER_GID=1000
      - GITEA__server__ROOT_URL={{URL}}/
      - GITEA__server__SSH_PORT={{P_ssh}}
    ports:
      - "{{BIND}}{{P_web}}:3000"
      - "{{P_ssh}}:22"
    volumes:
      - data:/data
volumes:
  data:
""", icon="branch"),
    _t("minio", "MinIO", "S3-compatible object storage", [("web", "Console", 9001), ("api", "S3 API", 9000)], """
services:
  app:
    image: minio/minio:latest
    restart: unless-stopped
    command: server /data --console-address ":9001"
    environment:
      - MINIO_ROOT_USER=admin
      - MINIO_ROOT_PASSWORD={{S1}}
    ports:
      - "{{BIND}}{{P_api}}:9000"
      - "{{BIND}}{{P_web}}:9001"
    volumes:
      - data:/data
volumes:
  data:
""", icon="hdd", creds=[("User", "admin"), ("Password", "{{S1}}")]),
    _t("metabase", "Metabase", "Business intelligence dashboards", [("web", "Web UI", 3010)], """
services:
  app:
    image: metabase/metabase:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:3000"
    volumes:
      - data:/metabase-data
    environment:
      - MB_DB_FILE=/metabase-data/metabase.db
volumes:
  data:
""", icon="activity"),
    _t("nextcloud", "Nextcloud", "File sync and share (Docker edition with MariaDB)", [("web", "Web UI", 8081)], """
services:
  db:
    image: mariadb:11
    restart: unless-stopped
    command: --transaction-isolation=READ-COMMITTED
    environment:
      - MARIADB_ROOT_PASSWORD={{S2}}
      - MARIADB_DATABASE=nextcloud
      - MARIADB_USER=nextcloud
      - MARIADB_PASSWORD={{S1}}
    volumes:
      - db:/var/lib/mysql
  app:
    image: nextcloud:apache
    restart: unless-stopped
    depends_on: [db]
    ports:
      - "{{BIND}}{{P_web}}:80"
    environment:
      - MYSQL_HOST=db
      - MYSQL_DATABASE=nextcloud
      - MYSQL_USER=nextcloud
      - MYSQL_PASSWORD={{S1}}
      - NEXTCLOUD_TRUSTED_DOMAINS={{DOMAIN}}
      - OVERWRITEPROTOCOL={{PROTO}}
    volumes:
      - html:/var/www/html
volumes:
  db:
  html:
""", icon="folder"),
    _t("ghost", "Ghost", "Modern publishing / blogging platform", [("web", "Web", 2368)], """
services:
  db:
    image: mysql:8.0
    restart: unless-stopped
    environment:
      - MYSQL_ROOT_PASSWORD={{S1}}
    volumes:
      - db:/var/lib/mysql
  app:
    image: ghost:5-alpine
    restart: unless-stopped
    depends_on: [db]
    ports:
      - "{{BIND}}{{P_web}}:2368"
    environment:
      - url={{URL}}
      - database__client=mysql
      - database__connection__host=db
      - database__connection__user=root
      - database__connection__password={{S1}}
      - database__connection__database=ghost
    volumes:
      - content:/var/lib/ghost/content
volumes:
  db:
  content:
""", icon="file", note="Open /ghost on the site to create the admin account."),
    _t("umami", "Umami Analytics", "Privacy-friendly web analytics (Plausible / Google Analytics alternative)", [("web", "Web UI", 3020)], """
services:
  db:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      - POSTGRES_DB=umami
      - POSTGRES_USER=umami
      - POSTGRES_PASSWORD={{S1}}
    volumes:
      - db:/var/lib/postgresql/data
  app:
    image: ghcr.io/umami-software/umami:postgresql-latest
    restart: unless-stopped
    depends_on: [db]
    ports:
      - "{{BIND}}{{P_web}}:3000"
    environment:
      - DATABASE_URL=postgresql://umami:{{S1}}@db:5432/umami
      - APP_SECRET={{S2}}
volumes:
  db:
""", icon="activity", creds=[("Login", "admin / umami (change it right away)")]),
    _t("vaultwarden", "Vaultwarden", "Bitwarden-compatible password manager server", [("web", "Web vault", 8082)], """
services:
  app:
    image: vaultwarden/server:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:80"
    environment:
      - DOMAIN={{URL}}
      - ADMIN_TOKEN={{S1}}
      - SIGNUPS_ALLOWED=true
    volumes:
      - data:/data
volumes:
  data:
""", icon="lock", creds=[("Admin page token (/admin)", "{{S1}}")],
       note="Bitwarden clients require HTTPS: add a domain and enable SSL on the created website."),
    _t("redis-commander", "Redis Commander", "Redis with a web management UI", [("web", "Web UI", 8083)], """
services:
  redis:
    image: redis:7-alpine
    restart: unless-stopped
    command: redis-server --requirepass {{S1}}
    volumes:
      - data:/data
  app:
    image: rediscommander/redis-commander:latest
    restart: unless-stopped
    depends_on: [redis]
    ports:
      - "{{BIND}}{{P_web}}:8081"
    environment:
      - REDIS_HOSTS=local:redis:6379:0:{{S1}}
      - HTTP_USER=admin
      - HTTP_PASSWORD={{S2}}
volumes:
  data:
""", icon="db", creds=[("UI user", "admin"), ("UI password", "{{S2}}"), ("Redis password", "{{S1}}")]),
    _t("phpmyadmin", "phpMyAdmin (Docker)", "phpMyAdmin container connecting to the host MySQL/MariaDB", [("web", "Web UI", 8084)], """
services:
  app:
    image: phpmyadmin:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:80"
    environment:
      - PMA_ARBITRARY=1
      - PMA_HOST=host.docker.internal
      - UPLOAD_LIMIT=256M
    extra_hosts:
      - "host.docker.internal:host-gateway"
""", icon="db", note="MariaDB must listen on the Docker bridge (bind-address) and the DB user must be allowed from 172.16.0.0/12."),
    _t("code-server", "code-server", "VS Code in the browser", [("web", "Web IDE", 8443)], """
services:
  app:
    image: lscr.io/linuxserver/code-server:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:8443"
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=UTC
      - PASSWORD={{S1}}
      - DEFAULT_WORKSPACE=/config/workspace
    volumes:
      - config:/config
volumes:
  config:
""", icon="code", creds=[("Password", "{{S1}}")]),
    _t("grafana", "Grafana + Prometheus", "Metrics dashboards with a Prometheus time-series database",
       [("web", "Grafana", 3030), ("prom", "Prometheus", 9090)], """
services:
  prometheus:
    image: prom/prometheus:latest
    restart: unless-stopped
    ports:
      - "127.0.0.1:{{P_prom}}:9090"
    volumes:
      - prom:/prometheus
  app:
    image: grafana/grafana-oss:latest
    restart: unless-stopped
    depends_on: [prometheus]
    ports:
      - "{{BIND}}{{P_web}}:3000"
    environment:
      - GF_SECURITY_ADMIN_USER=admin
      - GF_SECURITY_ADMIN_PASSWORD={{S1}}
      - GF_SERVER_ROOT_URL={{URL}}
    volumes:
      - grafana:/var/lib/grafana
volumes:
  prom:
  grafana:
""", icon="activity", creds=[("User", "admin"), ("Password", "{{S1}}")],
       note="Add Prometheus in Grafana as a data source with URL http://prometheus:9090."),
    _t("wordpress", "WordPress (Docker)", "WordPress + MariaDB in containers", [("web", "Web", 8085)], """
services:
  db:
    image: mariadb:11
    restart: unless-stopped
    environment:
      - MARIADB_ROOT_PASSWORD={{S2}}
      - MARIADB_DATABASE=wordpress
      - MARIADB_USER=wordpress
      - MARIADB_PASSWORD={{S1}}
    volumes:
      - db:/var/lib/mysql
  app:
    image: wordpress:latest
    restart: unless-stopped
    depends_on: [db]
    ports:
      - "{{BIND}}{{P_web}}:80"
    environment:
      - WORDPRESS_DB_HOST=db
      - WORDPRESS_DB_USER=wordpress
      - WORDPRESS_DB_PASSWORD={{S1}}
      - WORDPRESS_DB_NAME=wordpress
    volumes:
      - html:/var/www/html
volumes:
  db:
  html:
""", icon="wp"),
    _t("jellyfin", "Jellyfin", "Media server for movies, music and photos", [("web", "Web UI", 8096)], """
services:
  app:
    image: jellyfin/jellyfin:latest
    restart: unless-stopped
    ports:
      - "{{BIND}}{{P_web}}:8096"
    volumes:
      - config:/config
      - cache:/cache
      - {{DIR}}/media:/media
volumes:
  config:
  cache:
""", icon="play", note="Put your media files in the project's media/ folder (shown on the Compose tab)."),
    _t("mattermost", "Mattermost", "Team chat (Slack alternative)", [("web", "Web", 8065)], """
services:
  db:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      - POSTGRES_DB=mattermost
      - POSTGRES_USER=mattermost
      - POSTGRES_PASSWORD={{S1}}
    volumes:
      - db:/var/lib/postgresql/data
  app:
    image: mattermost/mattermost-team-edition:latest
    restart: unless-stopped
    depends_on: [db]
    ports:
      - "{{BIND}}{{P_web}}:8065"
    environment:
      - MM_SQLSETTINGS_DRIVERNAME=postgres
      - MM_SQLSETTINGS_DATASOURCE=postgres://mattermost:{{S1}}@db:5432/mattermost?sslmode=disable&connect_timeout=10
      - MM_SERVICESETTINGS_SITEURL={{URL}}
    volumes:
      - config:/mattermost/config
      - data:/mattermost/data
      - logs:/mattermost/logs
      - plugins:/mattermost/plugins
volumes:
  db:
  config:
  data:
  logs:
  plugins:
""", icon="users"),
    _t("odoo", "Odoo", "ERP / CRM suite (Odoo 17 + PostgreSQL)", [("web", "Web", 8069)], """
services:
  db:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      - POSTGRES_DB=postgres
      - POSTGRES_USER=odoo
      - POSTGRES_PASSWORD={{S1}}
    volumes:
      - db:/var/lib/postgresql/data
  app:
    image: odoo:17
    restart: unless-stopped
    depends_on: [db]
    ports:
      - "{{BIND}}{{P_web}}:8069"
    environment:
      - HOST=db
      - USER=odoo
      - PASSWORD={{S1}}
    volumes:
      - data:/var/lib/odoo
volumes:
  db:
  data:
""", icon="grid", heavy=True, note="Odoo needs about 2 GB of RAM."),
    _t("opensearch", "OpenSearch + Dashboards", "Search and analytics engine (Elasticsearch-compatible)",
       [("web", "Dashboards", 5601), ("api", "OpenSearch API", 9200)], """
services:
  opensearch:
    image: opensearchproject/opensearch:2
    restart: unless-stopped
    environment:
      - discovery.type=single-node
      - bootstrap.memory_lock=true
      - OPENSEARCH_JAVA_OPTS=-Xms1g -Xmx1g
      - DISABLE_SECURITY_PLUGIN=true
    ulimits:
      memlock: {soft: -1, hard: -1}
      nofile: {soft: 65536, hard: 65536}
    ports:
      - "127.0.0.1:{{P_api}}:9200"
    volumes:
      - data:/usr/share/opensearch/data
  app:
    image: opensearchproject/opensearch-dashboards:2
    restart: unless-stopped
    depends_on: [opensearch]
    ports:
      - "{{BIND}}{{P_web}}:5601"
    environment:
      - OPENSEARCH_HOSTS=["http://opensearch:9200"]
      - DISABLE_SECURITY_DASHBOARDS_PLUGIN=true
volumes:
  data:
""", icon="search", heavy=True,
       note="Heavy: needs 4 GB+ RAM and 'sysctl -w vm.max_map_count=262144'. Security is disabled - the API only listens on 127.0.0.1; keep the dashboards private."),
    _t("appwrite", "Appwrite", "Backend-as-a-service (auth, database, storage, functions)", [("web", "HTTP", 8086), ("https", "HTTPS", 8446)],
       "", icon="server", heavy=True,
       note="Heavy: about 20 containers, needs 4 GB+ RAM. The project name is always 'appwrite'. Installed with the official installer."),
]
TPL = {t["key"]: t for t in TEMPLATES}
APPWRITE_VERSION = "1.6.1"


def all_templates():
    """Built-in templates + admin-defined custom compose templates (App Store Manager)."""
    try:
        from modules import marketplace
        return TEMPLATES + marketplace.custom_docker_templates()
    except ImportError:
        return list(TEMPLATES)


def template_by_key(key):
    return TPL.get(key) or next((t for t in all_templates() if t["key"] == key), None)


@bp.get("/templates")
def templates():
    core.admin_only()
    try:
        from modules import marketplace
        items = marketplace.apply_catalog("docker", all_templates(), fields={"name": "name", "desc": "desc", "icon": "icon"})
    except ImportError:
        items = all_templates()
    return ok([{k: t[k] for k in ("key", "name", "desc", "icon", "heavy", "note")} |
               {"hidden": t.get("hidden", False), "featured": t.get("featured", False), "custom": bool(t.get("custom")),
                "color": t.get("color", "")} |
               {"ports": [{"key": p[0], "label": p[1], "default": p[2]} for p in t["ports"]]} for t in items])


def server_addr():
    ip = core.get_setting("server_ip", "")
    if ip:
        return ip
    try:
        from modules.mail import server_ip
        return server_ip()
    except Exception:  # noqa: BLE001
        return "127.0.0.1"


def create_proxy_site(domain, port):
    """Minimal copy of sites.create_site for an admin-owned reverse-proxy website."""
    from modules import sites
    check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), f"Website {domain} already exists")
    site = {"domain": domain, "aliases": "", "root": os.path.join(core.WWW_ROOT, domain), "type": "proxy", "php": "",
            "proxy_port": int(port), "ssl": 0, "ssl_type": "", "force_https": 0, "enabled": 1, "note": "Docker app",
            "owner_id": 0}
    os.makedirs(site["root"], exist_ok=True)
    core.chown_owner(site["root"], None)
    sites.write_conf(site)
    sid = execute("INSERT INTO sites(domain,aliases,root,type,php,proxy_port,ssl,ssl_type,force_https,enabled,note,created,owner_id) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (domain, "", site["root"], "proxy", "", int(port), 0, "", 0, 1, site["note"], int(time.time()), 0))
    oplog("site_create", f"{domain} (proxy to Docker port {port})")
    return sid


@bp.post("/templates/<key>/install")
def install_template(key):
    core.admin_only()
    need_docker()
    t = template_by_key(key)
    check(t, "Unknown template")
    d = core.json_body(request)
    name = "appwrite" if key == "appwrite" else valid_project(d.get("name") or key)
    check(not os.path.exists(project_dir(name)), f"A project named {name} already exists")
    ports, used = {}, set()
    for pk, label_, default in t["ports"]:
        try:
            p = int((d.get("ports") or {}).get(pk) or default)
        except (TypeError, ValueError):
            p = 0
        check(1024 <= p <= 65535, f"{label_}: port must be 1024-65535")
        check(p not in used, "Each port must be different")
        check(port_free(p), f"Port {p} is already in use on this server")
        used.add(p)
        ports[pk] = p
    domain = core.clean_domain(d["domain"]) if str(d.get("domain") or "").strip() else ""
    if domain:
        check(not query("SELECT id FROM sites WHERE domain=?", (domain,), one=True), f"Website {domain} already exists")
    public = bool(d.get("public", not domain))
    secrets_ = {f"S{i}": core.gen_password(24) for i in range(1, 5)}
    addr = server_addr()
    pdir = project_dir(name)
    vals = {"BIND": "" if public else "127.0.0.1:", "DOMAIN": domain or addr,
            "URL": f"https://{domain}" if domain else f"http://{addr}:{ports['web']}",
            "SECURE": "true" if domain else "false", "PROTO": "https" if domain else "http", "DIR": pdir.replace("\\", "/")}
    vals.update(secrets_)
    vals.update({f"P_{k}": str(v) for k, v in ports.items()})

    def fill(s):
        for k, v in vals.items():
            s = s.replace("{{" + k + "}}", v)
        return s

    yml = fill(t["yml"])
    creds = [{"label": a, "value": fill(b)} for a, b in t["creds"]]
    os.makedirs(pdir, exist_ok=True)
    if key == "jellyfin":
        os.makedirs(os.path.join(pdir, "media"), exist_ok=True)
    if key != "appwrite":   # the Appwrite installer writes its own compose file into the folder
        core.write_file(os.path.join(pdir, "docker-compose.yml"), yml, 0o600)
    core.write_file(os.path.join(pdir, ".eclat.json"), json.dumps({"template": key, "domain": domain, "ports": ports,
                                                                   "created": int(time.time())}), 0o600)
    if creds:
        core.write_file(os.path.join(pdir, "credentials.txt"), "".join(f"{c['label']}: {c['value']}\n" for c in creds), 0o600)
    site_id = None
    if domain:
        try:
            site_id = create_proxy_site(domain, ports["web"])
        except Exception:
            shutil.rmtree(pdir, ignore_errors=True)
            raise
    if key == "appwrite":
        q = shlex.quote(pdir)
        steps = [f"mkdir -p {q} && docker run --rm -v /var/run/docker.sock:/var/run/docker.sock "
                 f"-v {q}:/usr/src/code/appwrite:rw --entrypoint=install appwrite/appwrite:{APPWRITE_VERSION} "
                 f"--http-port={ports['web']} --https-port={ports['https']} --interactive=N"]
    else:
        steps = [compose_cmd(name, "pull"), compose_cmd(name, "up", "-d")]
    tid = core.start_task(f"Install {t['name']} ({name})", steps)
    oplog("docker_template", f"{t['name']} as {name}" + (f" on {domain}" if domain else ""))
    return ok({"task": tid, "project": name, "url": vals["URL"], "creds": creds, "site_id": site_id, "note": t["note"]},
              f"Installing {t['name']}")
