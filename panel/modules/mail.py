"""Email hosting: mail domains, mailboxes, forwarders, DKIM, DNS records, webmail.

Postfix (SMTP) + Dovecot (IMAP/POP3/LMTP) + OpenDKIM read flat files that this module
regenerates in MAIL_ETC (/etc/eclat-mail). The App Store "Mail Server" item configures them.
"""
import os
import re
import time
import shutil
import socket

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO

bp = Blueprint("mail", __name__, url_prefix="/api/mail")
LOCAL_RE = re.compile(r"^[a-z0-9]([a-z0-9._-]{0,62}[a-z0-9])?$")
EMAIL_RE = re.compile(r"^[a-z0-9._%+-]{1,64}@([a-z0-9-]+\.)+[a-z]{2,63}$")
ETC = core.MAIL_ETC


def installed():
    return DEMO or (core.which("postfix") and os.path.exists("/usr/sbin/dovecot"))


def server_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 53))  # no packet is sent for UDP connect
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "YOUR_SERVER_IP"


def hash_password(pw):
    check(8 <= len(pw) <= 128 and not any(c in pw for c in ":\n\r"), "Password: 8-128 chars, no ':'")
    if DEMO:
        return "$6$demo$" + core.gen_password(20)
    code, out = core.run(["openssl", "passwd", "-6", "-stdin"], input=pw + "\n")
    if code != 0 or not out.startswith("$6$"):
        raise PanelError("Could not hash password: " + out)
    return out.strip()


def key_dir(domain):
    return os.path.join(ETC, "keys", domain)


def rebuild():
    """Regenerate all map files from the database and reload mail services."""
    domains = query("SELECT * FROM mail_domains ORDER BY domain")
    boxes = query("SELECT * FROM mailboxes WHERE enabled=1 ORDER BY email")
    fwds = query("SELECT * FROM mail_forwards ORDER BY source")
    core.write_file(os.path.join(ETC, "domains"), "".join(f"{d['domain']} OK\n" for d in domains))
    core.write_file(os.path.join(ETC, "mailboxes"), "".join(f"{b['email']} OK\n" for b in boxes))
    alias = {}
    for f in fwds:
        alias.setdefault(f["source"], []).append(f["dest"])
    core.write_file(os.path.join(ETC, "aliases"), "".join(f"{s} {','.join(d)}\n" for s, d in alias.items()))
    users = []
    for b in boxes:
        local, dom = b["email"].split("@")
        home = f"{core.VMAIL_DIR}/{dom}/{local}"
        users.append(f"{b['email']}:{{SHA512-CRYPT}}{b['pw_hash']}:5000:5000::{home}::"
                     f"userdb_quota_rule=*:storage={int(b['quota_mb'])}M\n")
    core.write_file(os.path.join(ETC, "users"), "".join(users), 0o640)
    kt, st = [], []
    for d in domains:
        if d["dkim"]:
            kt.append(f"default._domainkey.{d['domain']} {d['domain']}:default:{key_dir(d['domain'])}/default.private\n")
            st.append(f"*@{d['domain']} default._domainkey.{d['domain']}\n")
    core.write_file(os.path.join(ETC, "KeyTable"), "".join(kt))
    core.write_file(os.path.join(ETC, "SigningTable"), "".join(st))
    if not DEMO:
        core.run(["chown", "root:dovecot", os.path.join(ETC, "users")])
        core.run(["systemctl", "reload", "postfix"])
        core.run(["systemctl", "reload", "dovecot"])
        core.run(["systemctl", "restart", "opendkim"])


def dkim_record(domain):
    txt = core.read_file(os.path.join(key_dir(domain), "default.txt"))
    parts = re.findall(r'"([^"]*)"', txt)
    return "".join(parts) if parts else ""


def make_dkim(domain):
    if DEMO:
        core.write_file(os.path.join(key_dir(domain), "default.txt"),
                        'default._domainkey IN TXT ( "v=DKIM1; h=sha256; k=rsa; " "p=MIIBIjANBgkqDEMOKEY" )')
        return True
    if not core.which("opendkim-genkey"):
        return False
    os.makedirs(key_dir(domain), exist_ok=True)
    code, _ = core.run(["opendkim-genkey", "-b", "2048", "-d", domain, "-s", "default", "-D", key_dir(domain)])
    core.run(["chown", "-R", "opendkim:opendkim", os.path.join(ETC, "keys")])
    return code == 0


def get_domain(did):
    return core.own(query("SELECT * FROM mail_domains WHERE id=?", (did,), one=True), "Mail domain")


def own_domain_name(domain):
    return core.own(query("SELECT * FROM mail_domains WHERE domain=?", (domain,), one=True), "Mail domain")


def my_domains():
    where, args = core.scope()
    return [d["domain"] for d in query(f"SELECT domain FROM mail_domains WHERE {where}", args)]


def maildir_size(email):
    local, dom = email.split("@")
    path = os.path.join(core.VMAIL_DIR, dom, local)
    if DEMO or not os.path.isdir(path):
        return 0
    code, out = core.run(["du", "-sb", path])
    try:
        return int(out.split()[0]) if code == 0 else 0
    except (ValueError, IndexError):
        return 0


# --------------------------------------------------------------------------- routes
@bp.get("/status")
def status():
    hostname = socket.getfqdn()
    if not DEMO and core.which("postconf"):
        code, out = core.run(["postconf", "-h", "myhostname"])
        if code == 0:
            hostname = out.strip()
    return ok({"installed": bool(installed()),
               "webmail": DEMO or os.path.isdir(os.path.join(core.SERVER_DIR, "roundcube")),
               "hostname": hostname, "ip": server_ip(),
               "admin": core.is_admin(),
               "counts": {"domains": len(my_domains()),
                          "mailboxes": sum(1 for b in query("SELECT domain FROM mailboxes") if b["domain"] in my_domains()),
                          "forwards": sum(1 for f in query("SELECT source FROM mail_forwards")
                                          if f["source"].split("@")[-1] in my_domains())}})


@bp.get("/domains")
def list_domains():
    where, args = core.scope()
    rows = query(f"SELECT * FROM mail_domains WHERE {where} ORDER BY domain", args)
    for r in rows:
        r["mailboxes"] = query("SELECT COUNT(*) n FROM mailboxes WHERE domain=?", (r["domain"],), one=True)["n"]
    return ok(rows)


@bp.post("/domains")
def add_domain():
    check(installed(), "Install the Mail Server from the App Store first")
    body = core.json_body(request)
    domain = core.clean_domain(body.get("domain"))
    check(not query("SELECT id FROM mail_domains WHERE domain=?", (domain,), one=True), "Domain already added")
    owner = core.owner_for_new(body)
    if owner:  # customers may only add email for a domain they host here
        check(query("SELECT id FROM sites WHERE owner_id=? AND (domain=? OR (' '||aliases||' ') LIKE ?)",
                    (owner["id"], domain, f"% {domain} %"), one=True),
              "Add this domain as a website in your account first")
    dkim = 1 if make_dkim(domain) else 0
    execute("INSERT INTO mail_domains(domain,dkim,created,owner_id) VALUES(?,?,?,?)",
            (domain, dkim, int(time.time()), owner["id"] if owner else 0))
    rebuild()
    oplog("mail_domain_add", domain)
    return ok(msg="Mail domain added. Now add the DNS records shown.")


@bp.post("/domains/<int:did>/delete")
def delete_domain(did):
    d = get_domain(did)
    execute("DELETE FROM mailboxes WHERE domain=?", (d["domain"],))
    execute("DELETE FROM mail_forwards WHERE source LIKE ?", (f"%@{d['domain']}",))
    execute("DELETE FROM mail_domains WHERE id=?", (did,))
    if core.json_body(request).get("remove_mail"):
        shutil.rmtree(os.path.join(core.VMAIL_DIR, d["domain"]), ignore_errors=True)
    shutil.rmtree(key_dir(d["domain"]), ignore_errors=True)
    rebuild()
    oplog("mail_domain_delete", d["domain"])
    return ok(msg="Mail domain deleted")


@bp.get("/domains/<int:did>/dns")
def dns_records(did):
    d = get_domain(did)
    dom, ip = d["domain"], server_ip()
    recs = [
        {"type": "A", "name": f"mail.{dom}", "value": ip, "note": "Mail server address"},
        {"type": "MX", "name": dom, "value": f"mail.{dom}", "priority": 10, "note": "Receive email"},
        {"type": "TXT", "name": dom, "value": f"v=spf1 mx a ip4:{ip} ~all", "note": "SPF - who may send"},
        {"type": "TXT", "name": f"_dmarc.{dom}", "value": f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{dom}",
         "note": "DMARC policy"},
    ]
    dk = dkim_record(dom) if d["dkim"] else ""
    if dk:
        recs.insert(3, {"type": "TXT", "name": f"default._domainkey.{dom}", "value": dk, "note": "DKIM signature key"})
    return ok({"records": recs, "ptr": f"Ask your VPS provider to set reverse DNS (PTR) of {ip} to mail.{dom}"})


@bp.get("/mailboxes")
def list_boxes():
    dom = request.args.get("domain")
    mine = set(my_domains())
    rows = [r for r in query("SELECT id,email,domain,quota_mb,enabled,created FROM mailboxes "
                             + ("WHERE domain=? " if dom else "") + "ORDER BY email", (dom,) if dom else ())
            if r["domain"] in mine]
    for r in rows:
        r["used"] = maildir_size(r["email"])
    return ok(rows)


@bp.post("/mailboxes")
def add_box():
    d = core.json_body(request)
    local = (d.get("local") or "").strip().lower()
    domain = (d.get("domain") or "").strip().lower()
    check(LOCAL_RE.match(local), "Invalid mailbox name")
    md = own_domain_name(domain)
    core.check_limit("mail", core.user_by_id(md["owner_id"]) if md["owner_id"] else None)
    email = f"{local}@{domain}"
    check(not query("SELECT id FROM mailboxes WHERE email=?", (email,), one=True), "Mailbox already exists")
    quota = max(10, min(int(d.get("quota_mb") or 1024), 1024 * 1024))
    pw_hash = hash_password(d.get("password") or "")
    execute("INSERT INTO mailboxes(email,domain,pw_hash,quota_mb,enabled,created) VALUES(?,?,?,?,1,?)",
            (email, domain, pw_hash, quota, int(time.time())))
    rebuild()
    oplog("mailbox_add", email)
    return ok({"email": email}, "Mailbox created")


def get_box(bid):
    b = query("SELECT * FROM mailboxes WHERE id=?", (bid,), one=True)
    if not b:
        raise PanelError("Mailbox not found")
    own_domain_name(b["domain"])
    return b


@bp.post("/mailboxes/<int:bid>/update")
def update_box(bid):
    b = get_box(bid)
    d = core.json_body(request)
    if d.get("password"):
        execute("UPDATE mailboxes SET pw_hash=? WHERE id=?", (hash_password(d["password"]), bid))
    if d.get("quota_mb"):
        execute("UPDATE mailboxes SET quota_mb=? WHERE id=?", (max(10, min(int(d["quota_mb"]), 1024 * 1024)), bid))
    if "enabled" in d:
        execute("UPDATE mailboxes SET enabled=? WHERE id=?", (1 if d["enabled"] else 0, bid))
    rebuild()
    oplog("mailbox_update", b["email"])
    return ok(msg="Mailbox updated")


@bp.post("/mailboxes/<int:bid>/delete")
def delete_box(bid):
    b = get_box(bid)
    execute("DELETE FROM mailboxes WHERE id=?", (bid,))
    if core.json_body(request).get("remove_mail"):
        local, dom = b["email"].split("@")
        shutil.rmtree(os.path.join(core.VMAIL_DIR, dom, local), ignore_errors=True)
    rebuild()
    oplog("mailbox_delete", b["email"])
    return ok(msg="Mailbox deleted")


@bp.get("/forwards")
def list_forwards():
    mine = set(my_domains())
    return ok([f for f in query("SELECT * FROM mail_forwards ORDER BY source") if f["source"].split("@")[-1] in mine])


@bp.post("/forwards")
def add_forward():
    d = core.json_body(request)
    src, dest = (d.get("source") or "").strip().lower(), (d.get("dest") or "").strip().lower()
    check(EMAIL_RE.match(src) or re.match(r"^@([a-z0-9-]+\.)+[a-z]{2,63}$", src), "Source must be an email (or @domain for catch-all)")
    check(EMAIL_RE.match(dest), "Destination must be an email address")
    own_domain_name(src.split("@")[1])
    execute("INSERT INTO mail_forwards(source,dest,created) VALUES(?,?,?)", (src, dest, int(time.time())))
    rebuild()
    oplog("mail_forward_add", f"{src} -> {dest}")
    return ok(msg="Forwarder added")


@bp.post("/forwards/<int:fid>/delete")
def delete_forward(fid):
    f = query("SELECT * FROM mail_forwards WHERE id=?", (fid,), one=True)
    check(f, "Forwarder not found")
    own_domain_name(f["source"].split("@")[-1])
    execute("DELETE FROM mail_forwards WHERE id=?", (fid,))
    rebuild()
    return ok(msg="Forwarder deleted")


@bp.post("/settings")
def mail_settings():
    """Set mail hostname and use a website's SSL certificate for SMTP/IMAP."""
    d = core.json_body(request)
    if d.get("hostname"):
        host = core.clean_domain(d["hostname"])
        core.must(["postconf", "-e", f"myhostname = {host}"])
    if d.get("site_id"):
        from modules.sites import get_site, ssl_paths
        site = get_site(int(d["site_id"]))
        check(site["ssl"], "That website has no SSL certificate yet")
        cert, key = ssl_paths(site)
        core.must(["postconf", "-e", f"smtpd_tls_cert_file = {cert}", f"smtpd_tls_key_file = {key}"])
        conf = "/etc/dovecot/conf.d/99-zz-eclat-ssl.conf" if not DEMO else os.path.join(ETC, "dovecot-ssl.conf")
        core.write_file(conf, f"ssl_cert = <{cert}\nssl_key = <{key}\n")
    if not DEMO:
        core.run(["systemctl", "reload", "postfix"])
        core.run(["systemctl", "reload", "dovecot"])
    oplog("mail_settings", ", ".join(d.keys()))
    return ok(msg="Mail settings saved")
