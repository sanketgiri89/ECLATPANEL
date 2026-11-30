"""Email tools: autoresponders + spam filtering (Dovecot Sieve), mail queue, deliverability
check (SPF/DKIM/DMARC/MX/PTR) and delivery tracking. Reuses the mail module's tables and
ownership helpers; customers only see mailboxes/domains they own."""
import os
import re
import json
import time
import random

from flask import Blueprint, request

import core
from core import ok, query, execute, oplog, check, PanelError, DEMO, get_setting, set_setting
from modules import mail

bp = Blueprint("mailext", __name__, url_prefix="/api/mailext")
ADMIN_PATHS = ("/api/mailext/queue", "/api/mailext/global")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
QID_RE = re.compile(r"^[0-9A-Za-z]{5,20}$")
SENDER_RE = re.compile(r"^([a-z0-9._%+-]{1,64}@)?([a-z0-9-]+\.)+[a-z]{2,63}$|^@([a-z0-9-]+\.)+[a-z]{2,63}$")
MAIL_LOG = "/var/log/mail.log"

core.ensure_schema("""
CREATE TABLE IF NOT EXISTS mail_autoresp (
    id INTEGER PRIMARY KEY, email TEXT UNIQUE, enabled INTEGER DEFAULT 1, subject TEXT DEFAULT '', body TEXT DEFAULT '',
    start_date TEXT DEFAULT '', end_date TEXT DEFAULT '', days INTEGER DEFAULT 1, updated INTEGER);
CREATE TABLE IF NOT EXISTS mail_spam (
    id INTEGER PRIMARY KEY, target TEXT UNIQUE, kind TEXT DEFAULT 'domain', enabled INTEGER DEFAULT 1,
    threshold INTEGER DEFAULT 5, move_junk INTEGER DEFAULT 1, allow TEXT DEFAULT '', deny TEXT DEFAULT '', updated INTEGER);
""")


# --------------------------------------------------------------------------- helpers
def box_by_email(email):
    b = query("SELECT * FROM mailboxes WHERE email=?", ((email or "").strip().lower(),), one=True)
    check(b, "Mailbox not found")
    mail.own_domain_name(b["domain"])
    return b


def home(email):
    local, dom = email.split("@")
    return os.path.join(core.VMAIL_DIR, dom, local)


def sq(s):
    """Sieve quoted string."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def sieve_list(items):
    return "[" + ", ".join(sq(i) for i in items) + "]"


def split_senders(text):
    addrs, doms = [], []
    for raw in re.split(r"[\s,;]+", (text or "").lower()):
        if not raw:
            continue
        check(SENDER_RE.match(raw), f"Invalid sender entry: {raw}")
        if "@" in raw and not raw.startswith("@"):
            addrs.append(raw)
        else:
            doms.append(raw.lstrip("@"))
    return addrs, doms


def spam_rule(email):
    """Mailbox-level rule wins over the domain-level rule."""
    r = query("SELECT * FROM mail_spam WHERE target=?", (email,), one=True)
    return r or query("SELECT * FROM mail_spam WHERE target=?", (email.split("@")[1],), one=True)


def render_sieve(email):
    ar = query("SELECT * FROM mail_autoresp WHERE email=? AND enabled=1", (email,), one=True)
    sp = spam_rule(email)
    if sp and not sp["enabled"]:
        sp = None
    if not ar and not sp:
        return ""
    req = {"fileinto", "mailbox"}
    body = []
    if sp:
        req |= {"relational", "comparator-i;ascii-numeric"}
        da, dd = split_senders(sp["deny"])
        aa, ad = split_senders(sp["allow"])
        if da or dd:
            conds = ([f"address :is \"from\" {sieve_list(da)}"] if da else []) + \
                    ([f"address :domain :is \"from\" {sieve_list(dd)}"] if dd else [])
            body += [f"# blocked senders\nif anyof ({', '.join(conds)}) {{", "  fileinto :create \"Junk\";", "  stop;", "}"]
        allow = ([f"address :is \"from\" {sieve_list(aa)}"] if aa else []) + \
                ([f"address :domain :is \"from\" {sieve_list(ad)}"] if ad else [])
        spam = (f'anyof (header :contains "X-Spam-Flag" "YES", header :contains "X-Spam" "Yes", '
                f'header :value "ge" :comparator "i;ascii-numeric" "X-Spam-Score" "{int(sp["threshold"])}")')
        test = f"allof (not anyof ({', '.join(allow)}), {spam})" if allow else spam
        action = '  fileinto :create "Junk";\n  stop;' if sp["move_junk"] else '  addheader "X-Eclat-Spam" "yes";'
        if not sp["move_junk"]:
            req.add("editheader")
        body += [f"# spam filter (threshold {int(sp['threshold'])})\nif {test} {{", action, "}"]
    if ar:
        req |= {"vacation", "date", "relational"}
        conds = []
        if ar["start_date"]:
            conds.append(f'currentdate :value "ge" "date" {sq(ar["start_date"])}')
        if ar["end_date"]:
            conds.append(f'currentdate :value "le" "date" {sq(ar["end_date"])}')
        vac = (f"vacation :days {int(ar['days'] or 1)} :subject {sq(ar['subject'])} :addresses [{sq(email)}] "
               f"{sq(ar['body'])};")
        body.append("# autoresponder")
        body.append(f"if allof ({', '.join(conds)}) {{\n  {vac}\n}}" if conds else vac)
    return ("# Managed by Eclatrecon Panel - Email Tools. Changes here are overwritten.\n"
            f"require {sieve_list(sorted(req))};\n\n" + "\n".join(body) + "\n")


def write_sieve(email):
    h = home(email)
    path = os.path.join(h, ".dovecot.sieve")
    script = render_sieve(email)
    if not script:
        for p in (path, path.replace(".sieve", ".svbin")):
            if os.path.exists(p):
                os.remove(p)
        return
    core.write_file(os.path.join(h, "sieve", "eclat.sieve"), script, 0o600)
    core.write_file(path, script, 0o600)
    if not DEMO:
        if core.which("sievec"):
            code, out = core.run(["sievec", path])
            if code != 0:
                raise PanelError("Sieve compile failed: " + out)
        core.run(["chown", "-R", "vmail:vmail", h])


def rewrite_domain(domain):
    for b in query("SELECT email FROM mailboxes WHERE domain=?", (domain,)):
        write_sieve(b["email"])


def sieve_installed():
    return DEMO or os.path.exists("/usr/lib/dovecot/modules/lib90_sieve_plugin.so") or core.which("sievec")


def engines():
    if DEMO:
        return {"spamassassin": True, "rspamd": False}
    return {"spamassassin": core.which("spamd") or core.which("spamassassin"), "rspamd": core.which("rspamd")}


# --------------------------------------------------------------------------- overview
@bp.get("/")
def overview():
    doms = mail.my_domains()
    boxes = [b for b in query("SELECT id,email,domain FROM mailboxes ORDER BY email") if b["domain"] in doms]
    emails = {b["email"] for b in boxes}
    ars = {r["email"]: r for r in query("SELECT * FROM mail_autoresp") if r["email"] in emails}
    spam = [r for r in query("SELECT * FROM mail_spam ORDER BY target")
            if r["target"] in emails or r["target"] in doms]
    return ok({"domains": doms, "mailboxes": boxes, "autoresponders": list(ars.values()), "spam": spam,
               "sieve": bool(sieve_installed()), "engines": engines(), "admin": core.is_admin(),
               "global": {"enabled": get_setting("mailext_spam_global") == "1",
                          "engine": get_setting("mailext_spam_engine", "spamassassin")}})


# --------------------------------------------------------------------------- autoresponders
@bp.post("/autoresponder")
def save_autoresp():
    d = core.json_body(request)
    b = box_by_email(d.get("email"))
    subject = str(d.get("subject") or "").strip()
    body = str(d.get("body") or "").replace("\r\n", "\n").strip()
    check(subject and len(subject) <= 200 and "\n" not in subject, "Subject: 1-200 characters, one line")
    check(body and len(body) <= 5000, "Message: 1-5000 characters")
    start, end = (d.get("start_date") or "").strip(), (d.get("end_date") or "").strip()
    for x in (start, end):
        check(not x or DATE_RE.match(x), "Dates must be YYYY-MM-DD")
    check(not (start and end) or start <= end, "End date must be after the start date")
    days = max(1, min(int(d.get("days") or 1), 30))
    enabled = 1 if d.get("enabled", True) else 0
    execute("INSERT INTO mail_autoresp(email,enabled,subject,body,start_date,end_date,days,updated) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET enabled=excluded.enabled, subject=excluded.subject, body=excluded.body, "
            "start_date=excluded.start_date, end_date=excluded.end_date, days=excluded.days, updated=excluded.updated",
            (b["email"], enabled, subject, body, start, end, days, int(time.time())))
    write_sieve(b["email"])
    oplog("mail_autoresponder", b["email"])
    return ok(msg="Autoresponder saved")


@bp.post("/autoresponder/delete")
def delete_autoresp():
    b = box_by_email(core.json_body(request).get("email"))
    execute("DELETE FROM mail_autoresp WHERE email=?", (b["email"],))
    write_sieve(b["email"])
    oplog("mail_autoresponder_delete", b["email"])
    return ok(msg="Autoresponder removed")


@bp.get("/sieve")
def show_sieve():
    b = box_by_email(request.args.get("email"))
    return ok(render_sieve(b["email"]) or "# no rules")


# --------------------------------------------------------------------------- spam filter
def own_target(target):
    target = (target or "").strip().lower()
    if "@" in target:
        return box_by_email(target)["email"], "mailbox"
    return mail.own_domain_name(target)["domain"], "domain"


@bp.post("/spam")
def save_spam():
    d = core.json_body(request)
    target, kind = own_target(d.get("target"))
    thr = int(d.get("threshold") or 5)
    check(1 <= thr <= 20, "Spam score threshold must be 1-20")
    allow, deny = str(d.get("allow") or "")[:5000], str(d.get("deny") or "")[:5000]
    split_senders(allow)
    split_senders(deny)
    execute("INSERT INTO mail_spam(target,kind,enabled,threshold,move_junk,allow,deny,updated) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(target) DO UPDATE SET enabled=excluded.enabled, threshold=excluded.threshold, "
            "move_junk=excluded.move_junk, allow=excluded.allow, deny=excluded.deny, updated=excluded.updated",
            (target, kind, 1 if d.get("enabled", True) else 0, thr, 1 if d.get("move_junk", True) else 0,
             allow, deny, int(time.time())))
    if kind == "domain":
        rewrite_domain(target)
    else:
        write_sieve(target)
    oplog("mail_spam_filter", target)
    return ok(msg="Spam filter saved")


@bp.post("/spam/delete")
def delete_spam():
    target, kind = own_target(core.json_body(request).get("target"))
    execute("DELETE FROM mail_spam WHERE target=?", (target,))
    rewrite_domain(target) if kind == "domain" else write_sieve(target)
    return ok(msg="Spam filter removed")


MILTERS = {"spamassassin": "unix:/spamass/spamass.sock", "rspamd": "inet:127.0.0.1:11332"}


@bp.post("/global")
def global_switch():
    core.admin_only()
    d = core.json_body(request)
    on = bool(d.get("enabled"))
    eng = d.get("engine") or "spamassassin"
    check(eng in MILTERS, "Unknown spam engine")
    if on:
        check(engines()[eng], f"{'SpamAssassin' if eng == 'spamassassin' else 'Rspamd'} is not installed - install it from the App Store")
    if not DEMO:
        code, cur = core.run(["postconf", "-h", "smtpd_milters"])
        milters = [m.strip() for m in (cur if code == 0 else "").replace(",", " ").split() if m.strip()]
        milters = [m for m in milters if m not in MILTERS.values()]
        if on:
            milters.insert(0, MILTERS[eng])
            core.run(["systemctl", "enable", "--now", "spamassassin" if eng == "spamassassin" else "rspamd"])
            if eng == "spamassassin":
                core.run(["systemctl", "enable", "--now", "spamass-milter"])
        core.must(["postconf", "-e", f"smtpd_milters = {', '.join(milters)}"])
        core.run(["systemctl", "reload", "postfix"])
    set_setting("mailext_spam_global", "1" if on else "0")
    set_setting("mailext_spam_engine", eng)
    oplog("mail_spam_global", f"{eng} {'on' if on else 'off'}")
    return ok(msg=f"Server spam scanning {'enabled' if on else 'disabled'}")


# --------------------------------------------------------------------------- mail queue (admin)
def demo_queue():
    now = int(time.time())
    return [{"queue_id": "4F2A11C0D3", "queue_name": "deferred", "arrival_time": now - 5400, "message_size": 18342,
             "sender": "info@example.com", "recipients": [{"address": "someone@yahoo.com",
             "delay_reason": "host mta7.am0.yahoodns.net[67.195.204.72] said: 421 4.7.0 [TSS04] Messages temporarily deferred"}]},
            {"queue_id": "9B3E21A7F1", "queue_name": "deferred", "arrival_time": now - 86400, "message_size": 4211,
             "sender": "wordpress@acme.test", "recipients": [{"address": "bounce@nonexistent-domain.tld",
             "delay_reason": "Host or domain name not found. Name service error for name=nonexistent-domain.tld type=MX"}]},
            {"queue_id": "1C77D0E2B9", "queue_name": "active", "arrival_time": now - 20, "message_size": 2304,
             "sender": "info@example.com", "recipients": [{"address": "client@gmail.com", "delay_reason": ""}]}]


_demo_q = {"items": None}


@bp.get("/queue")
def queue():
    core.admin_only()
    if DEMO:
        if _demo_q["items"] is None:
            _demo_q["items"] = demo_queue()
        items = _demo_q["items"]
    else:
        code, out = core.run(["postqueue", "-j"])
        check(code == 0 or not out, "postqueue failed: " + out)
        items = []
        for line in out.splitlines():
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
    now = int(time.time())
    rows = [{"id": m.get("queue_id"), "queue": m.get("queue_name"), "from": m.get("sender") or "(bounce)",
             "to": [r.get("address") for r in m.get("recipients", [])],
             "reason": "; ".join(r.get("delay_reason", "") for r in m.get("recipients", []) if r.get("delay_reason")),
             "size": m.get("message_size", 0), "age": now - int(m.get("arrival_time") or now)} for m in items]
    return ok(rows)


@bp.post("/queue/flush")
def queue_flush():
    core.admin_only()
    core.must(["postqueue", "-f"])
    oplog("mail_queue_flush")
    return ok(msg="Queue flushed - delivery retried")


@bp.post("/queue/delete")
def queue_delete():
    core.admin_only()
    d = core.json_body(request)
    if d.get("all_deferred"):
        core.must(["postsuper", "-d", "ALL", "deferred"])
        if DEMO and _demo_q["items"]:
            _demo_q["items"] = [m for m in _demo_q["items"] if m["queue_name"] != "deferred"]
        oplog("mail_queue_delete", "all deferred")
        return ok(msg="All deferred messages deleted")
    qid = str(d.get("id") or "")
    check(QID_RE.match(qid), "Invalid queue id")
    core.must(["postsuper", "-d", qid])
    if DEMO and _demo_q["items"]:
        _demo_q["items"] = [m for m in _demo_q["items"] if m["queue_id"] != qid]
    oplog("mail_queue_delete", qid)
    return ok(msg="Message deleted")


# --------------------------------------------------------------------------- deliverability check
def dig(rtype, name):
    code, out = core.run(["dig", "+short", "+time=3", "+tries=1", rtype, name], timeout=15)
    if code != 0:
        return None
    return [l.strip() for l in out.splitlines() if l.strip() and not l.startswith(";")]


def txt_join(v):
    return "".join(re.findall(r'"([^"]*)"', v)) or v.strip('"')


@bp.get("/check/<domain>")
def deliverability(domain):
    md = mail.own_domain_name(core.clean_domain(domain))
    dom, ip = md["domain"], mail.server_ip()
    mailhost = f"mail.{dom}"
    exp_dkim = mail.dkim_record(dom) if md["dkim"] else ""
    if DEMO:
        rng = random.Random(dom)
        good = rng.random() > 0.4
        res = {"MX": [f"10 {mailhost}."], "A": [ip], "SPF": [f"v=spf1 mx a ip4:{ip} ~all"],
               "DKIM": [exp_dkim] if good else [], "DMARC": [f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{dom}"] if good else [],
               "PTR": [f"{mailhost}."] if good else ["vps-12345.provider.net."]}
    elif not core.which("dig"):
        raise PanelError("The 'dig' tool is missing - run: apt-get install dnsutils")
    else:
        res = {"MX": dig("MX", dom) or [], "A": dig("A", mailhost) or [],
               "SPF": [txt_join(t) for t in (dig("TXT", dom) or []) if "v=spf1" in t],
               "DKIM": [txt_join(t) for t in (dig("TXT", f"default._domainkey.{dom}") or [])],
               "DMARC": [txt_join(t) for t in (dig("TXT", f"_dmarc.{dom}") or []) if "v=DMARC1" in t],
               "PTR": dig("PTR", ".".join(reversed(ip.split("."))) + ".in-addr.arpa") if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip) else []}
    mx_hosts = [m.split()[-1].rstrip(".") for m in res["MX"]]
    spf = res["SPF"][0] if res["SPF"] else ""
    ptr = [p.rstrip(".") for p in res["PTR"] or []]
    checks = [
        {"type": "MX", "ok": mailhost in mx_hosts, "found": ", ".join(res["MX"]) or "(none)",
         "expected": f"10 {mailhost}", "tip": "Receive mail: MX must point to the mail host."},
        {"type": "A", "ok": ip in res["A"], "found": ", ".join(res["A"]) or "(none)", "expected": f"{mailhost} -> {ip}",
         "tip": "The mail host name must resolve to this server."},
        {"type": "SPF", "ok": bool(spf) and len(res["SPF"]) == 1 and (ip in spf or " mx" in spf or " a" in spf),
         "found": " | ".join(res["SPF"]) or "(none)", "expected": f"v=spf1 mx a ip4:{ip} ~all",
         "tip": "Exactly one SPF record that authorises this server." + (" Multiple SPF records found!" if len(res["SPF"]) > 1 else "")},
        {"type": "DKIM", "ok": bool(exp_dkim) and any(exp_dkim.replace(" ", "") in r.replace(" ", "") for r in res["DKIM"]),
         "found": (res["DKIM"][0][:90] + ("..." if len(res["DKIM"][0]) > 90 else "")) if res["DKIM"] else "(none)",
         "expected": f"default._domainkey.{dom} TXT (key shown on the Email page)" if exp_dkim else "DKIM key not generated",
         "tip": "Signs outgoing mail so Gmail/Outlook trust it."},
        {"type": "DMARC", "ok": bool(res["DMARC"]), "found": " | ".join(res["DMARC"]) or "(none)",
         "expected": f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{dom}", "tip": "Policy for mail that fails SPF/DKIM."},
        {"type": "PTR", "ok": bool(ptr) and (mailhost in ptr or any(p.endswith("." + dom) or p == dom for p in ptr)),
         "found": ", ".join(ptr) or "(none)", "expected": f"{ip} -> {mailhost}",
         "tip": "Reverse DNS is set at your VPS provider, not in your DNS zone."},
    ]
    score = sum(1 for c in checks if c["ok"])
    return ok({"domain": dom, "ip": ip, "checks": checks, "score": score, "total": len(checks)})


# --------------------------------------------------------------------------- delivery tracking
def demo_log(addr):
    now = time.time()
    dom = (addr.split("@")[-1] if addr else "example.com")
    lines = []
    for i, (qid, frm, to, st) in enumerate([
            ("4F2A11C0D3", f"info@{dom}", "someone@yahoo.com", "status=deferred (host mta7.am0.yahoodns.net said: 421 4.7.0 [TSS04])"),
            ("7D1E09B2C4", f"info@{dom}", "client@gmail.com", "status=sent (250 2.0.0 OK  1701338400 x12si)"),
            ("A93C44F1E0", "newsletter@shop.test", f"info@{dom}", "status=sent (delivered via dovecot service)"),
            ("B11F0E7A92", "spammer@bad.test", f"info@{dom}", "status=bounced (user unknown)")]):
        t = time.strftime("%b %d %H:%M:%S", time.localtime(now - (4 - i) * 900))
        lines += [f"{t} mail postfix/smtpd[2211]: {qid}: client=unknown[203.0.113.{10 + i}]",
                  f"{t} mail postfix/qmgr[1102]: {qid}: from=<{frm}>, size={2000 + i * 731}, nrcpt=1 (queue active)",
                  f"{t} mail postfix/smtp[2290]: {qid}: to=<{to}>, relay=mx.{to.split('@')[1]}[198.51.100.7]:25, delay=1.2, {st}"]
    return lines


@bp.get("/log")
def delivery_log():
    addr = (request.args.get("address") or "").strip().lower()
    n = max(50, min(int(request.args.get("lines") or 300), 2000))
    if addr:
        check(mail.EMAIL_RE.match(addr) or core.DOMAIN_RE.match(addr), "Enter an email address or domain")
    mine = set(mail.my_domains())
    if not core.is_admin():
        check(addr, "Enter one of your email addresses or domains")
        dom = addr.split("@")[-1]
        check(dom in mine, "You can only track mail for your own domains")
    if DEMO:
        lines = demo_log(addr)
    elif os.path.exists(MAIL_LOG):
        lines = core.tail(MAIL_LOG, 20000).splitlines()
    else:
        code, out = core.run(["journalctl", "-u", "postfix*", "-t", "postfix/smtp", "-t", "postfix/smtpd", "-t", "postfix/qmgr",
                              "-t", "postfix/lmtp", "-t", "postfix/cleanup", "--no-pager", "-n", "20000"])
        lines = out.splitlines() if code == 0 else []
    if addr:
        # exact address, or any address @domain / @sub.domain (never a domain that merely ends the same way)
        rx = re.compile((r"(?<![\w.+-])" + re.escape(addr) if "@" in addr else r"@([\w-]+\.)*" + re.escape(addr))
                        + r"(?![\w.-])", re.I)
        qids = set()
        for l in lines:
            if rx.search(l):
                m = re.search(r":\s([0-9A-F]{6,20}|[0-9A-Za-z]{10,20}):\s", l)
                if m:
                    qids.add(m.group(1))
        lines = [l for l in lines if rx.search(l) or any(f" {q}:" in l for q in qids)]
    return ok("\n".join(lines[-n:]))


# --------------------------------------------------------------------------- account hooks
def on_customer_delete(uid):
    """Called by accounts.py after the customer's mail domains were removed: drop orphaned rules."""
    doms = {d["domain"] for d in query("SELECT domain FROM mail_domains")}
    for r in query("SELECT id, email FROM mail_autoresp"):
        if r["email"].split("@")[-1] not in doms:
            execute("DELETE FROM mail_autoresp WHERE id=?", (r["id"],))
    for r in query("SELECT id, target FROM mail_spam"):
        if r["target"].split("@")[-1] not in doms:
            execute("DELETE FROM mail_spam WHERE id=?", (r["id"],))
