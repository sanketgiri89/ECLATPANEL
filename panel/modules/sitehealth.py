"""Site health: a real connection check and overview for every website.

For one site it checks, concurrently and with hard time limits:
  DNS     - A/AAAA of the domain and its aliases at public resolvers (1.1.1.1, 8.8.8.8) compared with this
            server's public IPs, nameservers, panel-hosted zone, www alias, MX/SPF/DMARC for mail domains
  HTTP    - http:// and https:// sent straight to this server (Host header + SNI, works before DNS propagates)
            and through public DNS: status, redirect chain, time, Server header, default page, gzip, HTTP/2
  SSL     - certificate served, issuer, dates, SAN coverage, chain, force-HTTPS, HSTS
  Server  - vhost, nginx -t, enabled / suspended, document root + permissions, index file, PHP-FPM pool,
            disk quota, recent 5xx count and error log tail, bandwidth block
  Apps    - App Installer installs on the site and their setup state
and turns it into a score and a one-line verdict. Every finding has a plain-English message and, when the
panel can do it, a fix (button in the UI).

Security: the only hosts ever contacted are the site's own domain / aliases. Connections go only to this
server's own IPs or to public (global) IPs those names resolve to, and only on ports 80 / 443. Redirects are
followed only while they stay on the site's own names. DNS questions go to the fixed public resolvers.
"""
import os
import re
import ssl
import time
import zlib
import socket
import struct
import secrets
import tempfile
import threading
import ipaddress
import http.client
import stat as st_
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlsplit, urljoin

from flask import Blueprint, request

import core
from core import ok, query, check, PanelError, DEMO
from modules import sites

bp = Blueprint("sitehealth", __name__, url_prefix="/api/sitehealth")
ADMIN_PATHS = ("/api/sitehealth/settings",)

CACHE_TTL = 300            # seconds a report stays fresh
FRESH_GAP = 10             # minimum seconds between two forced re-checks of one site
NET_TIMEOUT = 6.0          # any single network operation
RUN_BUDGET = 20.0          # one whole site check
DNS_TIMEOUT = 2.5
RESOLVERS = ("1.1.1.1", "8.8.8.8")
MAX_NAMES = 10             # domain + aliases checked in DNS
MAX_HOPS = 5
BODY_MAX = 64 * 1024
UA = "EclatPanel-SiteHealth/1.0 (+connection check)"
DEFAULT_MARKS = ("hosted by Eclatrecon Panel", "Site created successfully")
DEMO_IPS = ["203.0.113.10", "2001:db8:10::10"]

_cache = {}                # sid -> report
_fresh = {}                # sid -> time of last forced run
_lock = threading.Lock()
_runs = threading.BoundedSemaphore(4)       # whole-site checks running at once (server wide)
_pub = {"t": 0.0, "ips": []}
_ngx = {"t": 0.0, "code": 0, "out": ""}


# =========================================================================== helpers
def _ip(v):
    try:
        return ipaddress.ip_address(str(v).split("%")[0].strip())
    except ValueError:
        return None


def _names(site):
    out = [site["domain"]] + [a for a in (site.get("aliases") or "").split() if a]
    return [n for n in dict.fromkeys(out) if core.DOMAIN_RE.match(n)]


def _matches(name, pattern):
    if pattern.startswith("*."):
        return name.endswith(pattern[1:]) and name.count(".") == pattern.count(".")
    return name == pattern


def _covers(san, name):
    return any(_matches(name, s.lower()) for s in san)


def _apex_guess(domain):
    parts = domain.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "ac", "gov", "edu"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _item(key, status, title, msg, fix=None, link=None, detail=None):
    it = {"key": key, "status": status, "title": title, "msg": msg}
    if fix:
        it["fix"] = fix
    if link:
        it["link"] = link
    if detail:
        it["detail"] = detail
    return it


def _group_status(items):
    s = [i["status"] for i in items]
    return "fail" if "fail" in s else "warn" if "warn" in s else "ok" if s else "info"


# =========================================================================== server IPs
def _override_ips():
    raw = core.get_setting("sitehealth_ips", "") or ""
    return [str(_ip(x)) for x in re.split(r"[\s,]+", raw) if x and _ip(x)]


def _local_ips():
    out = set()
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family in (socket.AF_INET, socket.AF_INET6):
                    ip = _ip(a.address)
                    if ip:
                        out.add(str(ip))
    except Exception:  # noqa: BLE001
        pass
    return out


def _external_ips():
    """This server's public IPv4 as seen from the internet (NAT / cloud), cached for 6 hours."""
    if DEMO:
        return []
    if _pub["t"] and time.time() - _pub["t"] < 6 * 3600:
        return _pub["ips"]
    ips = []
    for host in ("api.ipify.org", "ifconfig.me"):
        try:
            c = http.client.HTTPSConnection(host, timeout=3)
            c.request("GET", "/", headers={"User-Agent": "curl/8.5.0", "Accept": "text/plain"})
            r = c.getresponse()
            ip = _ip(r.read(64).decode("ascii", "replace"))
            c.close()
            if ip and ip.is_global:
                ips.append(str(ip))
                break
        except Exception:  # noqa: BLE001
            continue
    # failed lookups are retried after 5 minutes
    _pub.update(t=time.time() if ips else time.time() - 6 * 3600 + 300, ips=ips)
    return ips


def server_ips():
    """Public IPs of this server: admin override, else global interface IPs + DNS-module setting + ipify."""
    ov = _override_ips()
    local = _local_ips()
    if ov:
        ips, src = ov, "override"
    elif DEMO:
        ips, src = list(DEMO_IPS), "demo"
    else:
        found = [ip for ip in local if _ip(ip).is_global]
        s = _ip(core.get_setting("server_ip", "") or "")
        if s:
            found.append(str(s))
        found += _external_ips()
        ips, src = list(dict.fromkeys(found)), "detected"
    own = set(ips) | local | {"127.0.0.1", "::1"}
    return {"v4": [i for i in ips if ":" not in i], "v6": [i for i in ips if ":" in i], "all": ips,
            "own": own, "source": src}


# =========================================================================== DNS
QTYPE = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "MX": 15, "TXT": 16, "AAAA": 28}
RCODE = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED"}


def _dn_name(buf, off):
    labels, end, hops = [], None, 0
    while True:
        n = buf[off]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = off + 2
            off = ((n & 0x3F) << 8) | buf[off + 1]
            hops += 1
            if hops > 30:
                raise ValueError("DNS pointer loop")
            continue
        if n == 0:
            off += 1
            break
        labels.append(buf[off + 1:off + 1 + n].decode("ascii", "replace"))
        off += 1 + n
    return ".".join(labels).lower(), (end if end is not None else off)


def _dn_parse(buf, qid, want):
    hid, flags, qd, an, _, _ = struct.unpack(">HHHHHH", buf[:12])
    if hid != qid:
        raise ValueError("DNS id mismatch")
    off = 12
    for _ in range(qd):
        _, off = _dn_name(buf, off)
        off += 4
    answers, cnames = [], []
    for _ in range(an):
        _, off = _dn_name(buf, off)
        rtype, _, _, rdlen = struct.unpack(">HHIH", buf[off:off + 10])
        off += 10
        rd = buf[off:off + rdlen]
        if rtype == 1 and rdlen == 4:
            val = socket.inet_ntop(socket.AF_INET, rd)
        elif rtype == 28 and rdlen == 16:
            val = socket.inet_ntop(socket.AF_INET6, rd)
        elif rtype in (2, 5):
            val = _dn_name(buf, off)[0]
        elif rtype == 15:
            val = f"{struct.unpack('>H', rd[:2])[0]} {_dn_name(buf, off + 2)[0] or '.'}"
        elif rtype == 16:
            parts, i = [], 0
            while i < len(rd):
                ln = rd[i]
                parts.append(rd[i + 1:i + 1 + ln].decode("utf-8", "replace"))
                i += 1 + ln
            val = "".join(parts)
        else:
            val = None
        off += rdlen
        if val is None:
            continue
        if rtype == 5:
            cnames.append(val)
        if rtype == want:
            answers.append(val)
    return {"rcode": RCODE.get(flags & 0xF, str(flags & 0xF)), "answers": answers, "cname": cnames,
            "tc": bool(flags & 0x0200)}


def _mini_query(name, rtype, server, timeout):
    """Tiny DNS client (UDP, TCP on truncation) so no extra package is needed."""
    qid = secrets.randbits(16)
    q = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    q += b"".join(bytes([len(lb)]) + lb.encode("ascii") for lb in name.split(".")) + b"\0"
    q += struct.pack(">HH", QTYPE[rtype], 1)
    deadline = time.time() + timeout
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.sendto(q, (server, 53))
        while True:
            s.settimeout(max(0.05, deadline - time.time()))
            data, addr = s.recvfrom(4096)
            if addr[0] == server and len(data) >= 12 and struct.unpack(">H", data[:2])[0] == qid:
                break
    res = _dn_parse(data, qid, QTYPE[rtype])
    if res["tc"]:
        with socket.create_connection((server, 53), timeout=max(0.5, deadline - time.time())) as s:
            s.sendall(struct.pack(">H", len(q)) + q)
            buf = b""
            while len(buf) < 2 or len(buf) < 2 + struct.unpack(">H", buf[:2])[0]:
                chunk = s.recv(65535)
                if not chunk:
                    break
                buf += chunk
        res = _dn_parse(buf[2:], qid, QTYPE[rtype])
    return res


def _dnspython_query(name, rtype, server, timeout):
    import dns.resolver  # noqa: PLC0415  (optional dependency)
    r = dns.resolver.Resolver(configure=False)
    r.nameservers = [server]
    r.lifetime = r.timeout = timeout
    try:
        ans = r.resolve(name, rtype, raise_on_no_answer=False)
    except dns.resolver.NXDOMAIN:
        return {"rcode": "NXDOMAIN", "answers": [], "cname": []}
    vals = []
    for rr in ans:
        t = rr.to_text()
        if rtype == "TXT":
            t = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', t)) or t.strip('"')
        vals.append(t.rstrip(".").lower() if rtype in ("NS", "CNAME", "MX") else t)
    return {"rcode": "NOERROR", "answers": vals, "cname": []}


def _dig_query(name, rtype, server, timeout):
    code, out = core.run(["dig", "+short", f"+time={max(1, int(timeout))}", "+tries=1", rtype, name, "@" + server],
                         timeout=int(timeout) + 2)
    if code != 0:
        raise OSError(out[-200:] or "dig failed")
    vals = []
    for ln in out.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(";"):
            continue
        if rtype in ("A", "AAAA") and not _ip(ln):
            continue
        if rtype == "TXT":
            ln = "".join(re.findall(r'"([^"]*)"', ln)) or ln.strip('"')
        vals.append(ln.rstrip(".").lower() if rtype in ("NS", "MX") else ln)
    return {"rcode": "NOERROR", "answers": vals, "cname": []}


def dns_query(run, name, rtype, server):
    """-> {rcode, answers, cname, error, via}. Never raises."""
    if DEMO:
        return _demo_dns(run, name, rtype, server)
    timeout = max(0.5, min(DNS_TIMEOUT, run.left()))
    errs = []
    for via, fn in (("dnspython", _dnspython_query), ("built-in", _mini_query), ("dig", _dig_query)):
        if via == "dig" and not core.which("dig"):
            continue
        try:
            r = fn(name, rtype, server, timeout)
            r.update(error="", via=via)
            return r
        except ImportError:
            continue
        except Exception as e:  # noqa: BLE001
            errs.append(f"{via}: {e}")
            if via == "dnspython":
                break   # dnspython answered with an error: the built-in client would see the same
    if rtype in ("A", "AAAA"):   # last resort: the system resolver
        try:
            fam = socket.AF_INET if rtype == "A" else socket.AF_INET6
            ips = sorted({a[4][0] for a in socket.getaddrinfo(name, None, fam, socket.SOCK_STREAM)})
            return {"rcode": "NOERROR", "answers": ips, "cname": [], "error": "", "via": "system resolver"}
        except OSError as e:
            errs.append(str(e))
    return {"rcode": "ERROR", "answers": [], "cname": [], "error": "; ".join(errs)[:300] or "no answer", "via": ""}


# =========================================================================== HTTP / TLS
class _Conn(http.client.HTTPConnection):
    """HTTP(S) connection to a fixed IP with the site's Host header / SNI (no DNS lookup)."""

    def __init__(self, ip, port, host, timeout, tls, verify):
        super().__init__(host, port, timeout=timeout)
        self.default_port = 443 if tls else 80
        self._ip, self._tls, self._verify = ip, tls, verify

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), timeout=self.timeout)
        if self._tls:
            ctx = _ctx(self._verify, ["http/1.1"])
            try:
                sock = ctx.wrap_socket(sock, server_hostname=self.host)
            except Exception:
                sock.close()
                raise
        self.sock = sock


def _ctx(verify, alpn):
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        ctx.set_alpn_protocols(alpn)
    except NotImplementedError:
        pass
    return ctx


def _err_text(e):
    if isinstance(e, ssl.SSLCertVerificationError):
        return getattr(e, "verify_message", "") or str(e)
    if isinstance(e, socket.timeout):
        return "timed out"
    if isinstance(e, ConnectionRefusedError):
        return "connection refused"
    return str(e) or type(e).__name__


def _fetch_once(run, ip, scheme, host, path):
    """One GET without following redirects. Only to allowed IPs on 80/443."""
    port = 443 if scheme == "https" else 80
    run.assert_target(ip, port)
    if DEMO:
        return _demo_http(run, ip, scheme, host, path)
    t0 = time.time()
    res = {"status": 0, "headers": {}, "body": b"", "ms": 0, "error": "", "tls_error": ""}
    for verify in (True, False):
        c = _Conn(ip, port, host, max(0.5, min(NET_TIMEOUT, run.left())), scheme == "https", verify)
        try:
            c.request("GET", path, headers={"User-Agent": UA, "Accept": "text/html,*/*;q=0.8",
                                            "Accept-Encoding": "gzip", "Connection": "close"})
            r = c.getresponse()
            res["status"] = r.status
            res["headers"] = {k.lower(): v for k, v in r.getheaders()}
            try:
                res["body"] = r.read(BODY_MAX)
            except Exception:  # noqa: BLE001
                res["body"] = b""
            break
        except ssl.SSLCertVerificationError as e:
            res["tls_error"] = _err_text(e)
            continue      # retry without verification to still see what the site answers
        except Exception as e:  # noqa: BLE001
            res["error"] = _err_text(e)
            break
        finally:
            c.close()
    res["ms"] = int((time.time() - t0) * 1000)
    return res


def _text(res):
    body = res.get("body") or b""
    if "gzip" in (res.get("headers", {}).get("content-encoding") or ""):
        try:
            body = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, BODY_MAX)
        except zlib.error:
            body = b""
    return body.decode("utf-8", "replace")


def fetch_chain(run, mode, scheme, host):
    """Follow redirects while they stay on the site's own names. mode: 'direct' (this server) | 'public'."""
    chain, url, final = [], f"{scheme}://{host}/", None
    for _ in range(MAX_HOPS + 1):
        u = urlsplit(url)
        h = (u.hostname or "").lower()
        try:
            port = u.port
        except ValueError:
            port = -1
        if u.scheme not in ("http", "https") or port not in (None, 80, 443) or (
                port and port != (443 if u.scheme == "https" else 80)):
            chain.append({"url": url[:300], "note": "redirects to a non-standard port - not followed"})
            break
        if not run.is_site_name(h):
            chain.append({"url": url[:300], "note": f"redirects to another website ({h}) - not followed", "external": True})
            break
        ip = run.target_ip(mode, h)
        if not ip:
            chain.append({"url": url[:300], "note": f"{h} does not resolve to a public IP"})
            break
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        res = _fetch_once(run, ip, u.scheme, h, path[:1000])
        hop = {"url": url[:300], "ip": ip, "status": res["status"], "ms": res["ms"], "error": res["error"],
               "tls_error": res["tls_error"]}
        chain.append(hop)
        final = res
        loc = res["headers"].get("location") if res["status"] in (301, 302, 303, 307, 308) else None
        if not loc:
            break
        url = urljoin(url, loc.strip())
        hop["location"] = url[:300]
        if len(chain) > MAX_HOPS:
            chain.append({"url": url[:300], "note": "too many redirects"})
            break
    return {"chain": chain, "final": final}


def _decode_der(der):
    try:
        from cryptography import x509  # noqa: PLC0415  (optional)
        from cryptography.x509.oid import NameOID, ExtensionOID  # noqa: PLC0415
        c = x509.load_der_x509_certificate(der)

        def cn(n):
            a = n.get_attributes_for_oid(NameOID.COMMON_NAME)
            return a[0].value if a else ""

        def org(n):
            a = n.get_attributes_for_oid(NameOID.ORGANIZATION_NAME)
            return a[0].value if a else ""
        try:
            san = c.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value.get_values_for_type(x509.DNSName)
        except Exception:  # noqa: BLE001
            san = []
        nb = getattr(c, "not_valid_before_utc", None) or c.not_valid_before
        na = getattr(c, "not_valid_after_utc", None) or c.not_valid_after
        return {"subject": cn(c.subject), "issuer": org(c.issuer) or cn(c.issuer), "issuer_cn": cn(c.issuer),
                "not_before": int(nb.timestamp()), "not_after": int(na.timestamp()), "san": list(san),
                "self_signed": c.subject == c.issuer}
    except ImportError:
        pass
    except Exception:  # noqa: BLE001
        return None
    fd, path = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(ssl.DER_cert_to_PEM_cert(der))
        return _cert_dict(ssl._ssl._test_decode_cert(path))  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _cert_dict(c):
    subj = dict(x[0] for x in c.get("subject", ()) if x)
    iss = dict(x[0] for x in c.get("issuer", ()) if x)
    return {"subject": subj.get("commonName", ""), "issuer": iss.get("organizationName") or iss.get("commonName", ""),
            "issuer_cn": iss.get("commonName", ""), "not_before": int(ssl.cert_time_to_seconds(c["notBefore"])),
            "not_after": int(ssl.cert_time_to_seconds(c["notAfter"])),
            "san": [v for k, v in c.get("subjectAltName", ()) if k == "DNS"], "self_signed": subj == iss}


def tls_inspect(run, ip, host):
    """TLS handshake with SNI: certificate, chain verification, protocol, ALPN (HTTP/2)."""
    run.assert_target(ip, 443)
    if DEMO:
        return _demo_tls(run, host)
    out = {"verified": False, "error": "", "conn_error": "", "alpn": "", "proto": "", "cert": None}
    for verify in (True, False):
        try:
            with socket.create_connection((ip, 443), timeout=max(0.5, min(NET_TIMEOUT, run.left()))) as raw:
                with _ctx(verify, ["h2", "http/1.1"]).wrap_socket(raw, server_hostname=host) as s:
                    out["alpn"] = s.selected_alpn_protocol() or ""
                    out["proto"] = s.version() or ""
                    if verify:
                        out["cert"] = _cert_dict(s.getpeercert())
                        out["verified"] = True
                    else:
                        der = s.getpeercert(binary_form=True)
                        out["cert"] = _decode_der(der) if der else None
            break
        except ssl.SSLCertVerificationError as e:
            out["error"] = _err_text(e)
            continue
        except Exception as e:  # noqa: BLE001
            out["conn_error"] = _err_text(e)
            break
    return out


def tcp_open(host, port, timeout=2.0):
    """Is a local upstream (reverse proxy app) listening? Only 127.0.0.1."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# =========================================================================== demo data
def _scenario(site):
    if site.get("ssl"):
        return "good"
    return ("noip6", "wrongdns")[zlib.crc32(site["domain"].encode()) % 2] if site["type"] != "proxy" else "noip6"


def _demo_dns(run, name, rtype, server):
    time.sleep(0.05)
    scn, apex = run.scn, _apex_guess(name)
    ans = []
    if rtype == "A":
        ans = ["198.51.100.77"] if scn == "wrongdns" and name == run.site["domain"] else [DEMO_IPS[0]]
        if scn == "wrongdns" and server == "8.8.8.8" and name != run.site["domain"]:
            ans = []
    elif rtype == "AAAA":
        ans = ["2001:db8:bad::1"] if scn == "noip6" and name == run.site["domain"] else []
    elif rtype == "NS":
        ans = ([f"ns1.{apex}", f"ns2.{apex}"] if scn == "good" else ["dns1.registrar-servers.com", "dns2.registrar-servers.com"]) \
            if name == apex else []
    elif rtype == "MX":
        ans = [f"10 mail.{apex}"] if name == apex else []
    elif rtype == "TXT":
        if name.startswith("_dmarc."):
            ans = [f"v=DMARC1; p=quarantine; rua=mailto:postmaster@{apex}"] if scn == "good" else []
        else:
            ans = [f"v=spf1 mx a ip4:{DEMO_IPS[0]} ~all", "google-site-verification=demo"]
    if scn == "wrongdns" and rtype == "A" and name == run.site["domain"] and server == "8.8.8.8":
        ans = ["198.51.100.77", "198.51.100.78"] if zlib.crc32(name.encode()) % 3 == 0 else ans
    return {"rcode": "NOERROR", "answers": ans, "cname": [], "error": "", "via": "demo"}


def _demo_http(run, ip, scheme, host, path):
    time.sleep(0.08)
    s, scn = run.site, run.scn
    hdr = {"server": "nginx", "content-type": "text/html; charset=utf-8"}
    res = {"status": 200, "headers": hdr, "body": b"<html><body>Welcome</body></html>", "ms": 40 + zlib.crc32(host.encode()) % 160,
           "error": "", "tls_error": ""}
    if ip == "198.51.100.77":       # the "old host" the domain still points to
        hdr["server"] = "Apache"
        res["body"] = b"<html><body>This domain is parked</body></html>"
        res["ms"] += 220
        if scheme == "https":
            res["tls_error"] = f"Hostname mismatch, certificate is not valid for '{host}'."
        return res
    if scheme == "https" and not s["ssl"]:
        res.update(status=200, tls_error=f"Hostname mismatch, certificate is not valid for '{host}'.")
        res["body"] = b"<html><body>Welcome to nginx!</body></html>"
        return res
    if scheme == "http" and s["ssl"] and s["force_https"]:
        hdr["location"] = f"https://{host}{path}"
        res.update(status=301, body=b"")
        return res
    if scheme == "https":
        hdr["strict-transport-security"] = "max-age=31536000"
        hdr["content-encoding"] = "gzip"
        res["body"] = _gzip(b"<html><head><title>Home</title></head><body>My site</body></html>")
        return res
    if s["type"] == "proxy":
        res.update(status=502, body=b"<html><head><title>502 Bad Gateway</title></head></html>")
        return res
    if os.path.exists(os.path.join(s["root"], "index.html")) and not os.path.exists(os.path.join(s["root"], "index.php")):
        res["body"] = core.read_file(os.path.join(s["root"], "index.html")).encode()[:BODY_MAX]
    return res


def _gzip(b):
    co = zlib.compressobj(6, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    return co.compress(b) + co.flush()


def _demo_tls(run, host):
    time.sleep(0.06)
    now = int(time.time())
    if run.site["ssl"]:
        days = 54 if zlib.crc32(host.encode()) % 2 else 17
        names = run.names if run.site["domain"] != "example.com" else [run.site["domain"]]
        return {"verified": True, "error": "", "conn_error": "", "alpn": "h2", "proto": "TLSv1.3",
                "cert": {"subject": run.site["domain"], "issuer": "Let's Encrypt", "issuer_cn": "R11",
                         "not_before": now - (90 - days) * 86400, "not_after": now + days * 86400, "san": names,
                         "self_signed": False}}
    return {"verified": False, "error": f"Hostname mismatch, certificate is not valid for '{host}'.", "conn_error": "",
            "alpn": "h2", "proto": "TLSv1.3",
            "cert": {"subject": "panel.localhost", "issuer": "panel.localhost", "issuer_cn": "panel.localhost",
                     "not_before": now - 300 * 86400, "not_after": now + 65 * 86400, "san": ["panel.localhost"],
                     "self_signed": True}}


# =========================================================================== one run
class Run:
    def __init__(self, site):
        self.site = site
        self.names = _names(site)
        self.t0 = time.time()
        self.ips = server_ips()
        self.resolved = {}          # name -> {"A": [...], "AAAA": [...]} from public resolvers
        self.scn = _scenario(site) if DEMO else ""

    def left(self):
        return RUN_BUDGET - (time.time() - self.t0)

    def is_site_name(self, h):
        return any(_matches(h, n) for n in self.names)

    def public_ips(self):
        out = set()
        for v in self.resolved.values():
            out.update(v.get("A", []) + v.get("AAAA", []))
        return out

    def assert_target(self, ip, port):
        """SSRF guard: only this server, or a public IP the site's own names resolve to; only 80/443."""
        a = _ip(ip)
        check(a is not None and port in (80, 443), "Blocked connection target")
        ok_ = str(a) in self.ips["own"] or (a.is_global and str(a) in self.public_ips())
        check(ok_, f"Blocked connection to {ip}")

    def target_ip(self, mode, host):
        if mode == "direct":
            return "127.0.0.1"
        if host not in self.resolved:
            if not core.DOMAIN_RE.match(host) or host.startswith("*."):
                return None
            self.resolved[host] = {"A": dns_query(self, host, "A", RESOLVERS[0])["answers"]}
        for ip in self.resolved[host].get("A", []) + self.resolved[host].get("AAAA", []):
            a = _ip(ip)
            if a and a.is_global:
                return str(a)
        return None


def _submit_all(pool, jobs, run):
    """jobs: {key: (fn, args)} -> {key: result or {'error': ...}} within the run budget."""
    futs = {pool.submit(fn, *args): k for k, (fn, args) in jobs.items()}
    done, _ = wait(futs, timeout=max(0.5, run.left() - 0.5))
    out = {}
    for f, k in futs.items():
        if f in done:
            try:
                out[k] = f.result()
            except PanelError as e:
                out[k] = {"error": str(e)}
            except Exception as e:  # noqa: BLE001
                out[k] = {"error": _err_text(e)}
        else:
            out[k] = {"error": "timed out"}
    return out


def _nginx_test():
    if time.time() - _ngx["t"] < 60:
        return _ngx["code"], _ngx["out"]
    code, out = core.run(["nginx", "-t"], timeout=15)
    _ngx.update(t=time.time(), code=code, out=out)
    return code, out


def run_check(site):
    run = Run(site)
    names = [n for n in run.names if not n.startswith("*.")][:MAX_NAMES]
    apex = _apex_guess(site["domain"])
    mail_dom = query("SELECT domain FROM mail_domains WHERE domain IN (?,?)", (site["domain"], apex), one=True)
    with ThreadPoolExecutor(max_workers=16, thread_name_prefix="sitehealth") as pool:
        # phase 1: DNS, direct HTTP/TLS to this server, local checks
        jobs = {}
        for n in names:
            for rt in ("A", "AAAA"):
                for r in RESOLVERS:
                    jobs[("dns", n, rt, r)] = (dns_query, (run, n, rt, r))
        jobs[("ns", site["domain"])] = (dns_query, (run, site["domain"], "NS", RESOLVERS[0]))
        if apex != site["domain"]:
            jobs[("ns", apex)] = (dns_query, (run, apex, "NS", RESOLVERS[0]))
        if mail_dom:
            md = mail_dom["domain"]
            jobs[("mx",)] = (dns_query, (run, md, "MX", RESOLVERS[0]))
            jobs[("spf",)] = (dns_query, (run, md, "TXT", RESOLVERS[0]))
            jobs[("dmarc",)] = (dns_query, (run, "_dmarc." + md, "TXT", RESOLVERS[0]))
        jobs[("http", "direct", "http")] = (fetch_chain, (run, "direct", "http", site["domain"]))
        jobs[("http", "direct", "https")] = (fetch_chain, (run, "direct", "https", site["domain"]))
        jobs[("tls",)] = (tls_inspect, (run, "127.0.0.1", site["domain"]))
        jobs[("server",)] = (server_checks, (site,))
        r1 = _submit_all(pool, jobs, run)
        for n in names:
            run.resolved[n] = {rt: sorted({ip for r in RESOLVERS for ip in r1[("dns", n, rt, r)].get("answers", []) if _ip(ip)})
                               for rt in ("A", "AAAA")}
        # phase 2: through public DNS (only to the public IPs the domain resolves to)
        r2 = {}
        if run.left() > 2 and run.target_ip("public", site["domain"]):
            r2 = _submit_all(pool, {("http", "public", "http"): (fetch_chain, (run, "public", "http", site["domain"])),
                                    ("http", "public", "https"): (fetch_chain, (run, "public", "https", site["domain"]))}, run)
    return build_report(run, site, names, r1, r2, mail_dom)


# =========================================================================== server-side checks
def _www_access(path):
    """Can nginx (www-data) traverse to / read `path`? None = cannot tell (demo / no such user)."""
    if DEMO or os.name != "posix":
        return None
    try:
        import pwd
        import grp
        pw = pwd.getpwnam("www-data")
    except (ImportError, KeyError):
        return None
    uid, gids = pw.pw_uid, {pw.pw_gid} | {g.gr_gid for g in grp.getgrall() if "www-data" in g.gr_mem}

    def allowed(s, u, g, o):
        if s.st_uid == uid:
            return bool(s.st_mode & u)
        if s.st_gid in gids:
            return bool(s.st_mode & g)
        return bool(s.st_mode & o)
    p = os.path.realpath(path)
    cur = "/"
    for part in [x for x in os.path.dirname(p).split("/") if x]:
        cur = os.path.join(cur, part)
        try:
            if not allowed(os.stat(cur), st_.S_IXUSR, st_.S_IXGRP, st_.S_IXOTH):
                return False, cur
        except OSError:
            return False, cur
    try:
        s = os.stat(p)
    except OSError:
        return False, p
    if st_.S_ISDIR(s.st_mode):
        return (allowed(s, st_.S_IXUSR, st_.S_IXGRP, st_.S_IXOTH), p)
    return (allowed(s, st_.S_IRUSR, st_.S_IRGRP, st_.S_IROTH), p)


def _owner_name(uid):
    try:
        import pwd
        return pwd.getpwuid(uid).pw_name
    except Exception:  # noqa: BLE001
        return str(uid)


def _service_active(name):
    code, out = core.run(["systemctl", "is-active", name], timeout=8)
    if DEMO:
        return True, "active"
    return out.strip() == "active", out.strip() or f"exit {code}"


def _recent_status(site):
    """5xx count among the last 2000 requests of the access log (and the total)."""
    from modules import domaintools
    path = domaintools.log_path(site, "access")
    domaintools.ensure_demo(site, "access", path)
    total = errs = 0
    last = ""
    pat = re.compile(r'"\s(\d{3})\s')
    for ln in core.tail(path, 2000).splitlines():
        m = pat.search(ln)
        if not m:
            continue
        total += 1
        if m.group(1).startswith("5"):
            errs += 1
            last = ln[:300]
    return total, errs, last


def _error_tail(site):
    from modules import domaintools
    path = domaintools.log_path(site, "error")
    domaintools.ensure_demo(site, "error", path)
    return [ln[:400] for ln in core.tail(path, 5).splitlines() if ln.strip()]


def server_checks(site):
    """Everything that can be checked on this server without the network."""
    out = {"items": [], "facts": {}}
    add = out["items"].append
    owner = sites.site_owner(site)
    facts = out["facts"]
    # site enabled / account state
    if not site["enabled"]:
        add(_item("enabled", "fail", "Website is stopped", "The site is turned off, so Nginx does not serve it.",
                  fix={"action": "start", "label": "Start website"}))
    else:
        add(_item("enabled", "ok", "Website is running", "The site is turned on in the panel."))
    if owner and owner.get("status") == "suspended":
        add(_item("suspended", "fail", "Hosting account suspended",
                  f"The account {owner['username']} is suspended, so its websites are offline.",
                  link={"href": "#customers", "label": "Open customers"} if core.is_admin() else None))
    try:
        bw = query("SELECT since FROM res_bw_block WHERE domain=?", (site["domain"],), one=True)
    except Exception:  # noqa: BLE001
        bw = None
    if bw:
        add(_item("bandwidth", "fail", "Monthly bandwidth used up",
                  "Visitors see a 'Bandwidth limit exceeded' page until next month or a plan upgrade.",
                  link={"href": "#resources" if core.is_admin() else "#usage", "label": "Open resource usage"}))
    # vhost + nginx -t
    conf = sites.conf_path(site["domain"])
    if not os.path.exists(conf):
        add(_item("vhost", "fail", "Nginx config missing", "There is no Nginx configuration file for this site.",
                  fix={"action": "vhost", "label": "Rebuild config"}))
    else:
        txt = core.read_file(conf)
        missing = [n for n in _names(site) if n not in txt]
        en = os.path.lexists(sites.enabled_path(site["domain"]))
        if missing:
            add(_item("vhost", "warn", "Nginx config out of date",
                      f"The config does not list {', '.join(missing[:3])}. Rebuild it so every domain is served.",
                      fix={"action": "vhost", "label": "Rebuild config"}))
        elif site["enabled"] and not en:
            add(_item("vhost", "fail", "Nginx config not enabled", "The config exists but is not linked into sites-enabled.",
                      fix={"action": "vhost", "label": "Rebuild config"}))
        else:
            add(_item("vhost", "ok", "Nginx config present", "The site's Nginx config exists and lists every domain."))
    code, txt = _nginx_test()
    if code == 0:
        add(_item("nginx_t", "ok", "Nginx config test passes", "nginx -t reports no errors."))
    else:
        add(_item("nginx_t", "fail", "Nginx config test fails",
                  "Nginx refuses to reload until the error is fixed. " + ("Contact support." if not core.is_admin() else
                                                                           "See the details below."),
                  detail=txt[-800:] if core.is_admin() else None))
    # document root
    root = site["root"]
    facts["root"] = root
    if site["type"] == "proxy":
        port = int(site.get("proxy_port") or 0)
        up = (_scenario_up(site) if DEMO else tcp_open("127.0.0.1", port)) if 0 < port < 65536 else False
        facts["upstream"] = up
        if up:
            add(_item("upstream", "ok", f"App answers on port {port}", "The app behind the reverse proxy is listening."))
        else:
            add(_item("upstream", "fail", f"Nothing listens on port {port}",
                      f"Nginx forwards visitors to 127.0.0.1:{port}, but no app is running there, so they get 502 Bad Gateway. "
                      "Start your app (Applications page) or change the port under Manage > Runtime.",
                      link={"href": "#runtimes", "label": "Open Applications"}))
    elif not os.path.isdir(root):
        add(_item("root", "fail", "Document root missing", f"The folder {root} does not exist.",
                  fix={"action": "mkroot", "label": "Create folder"}))
    else:
        acc = _www_access(root)
        if acc is not None and not acc[0]:
            add(_item("root", "fail", "Nginx cannot open the site folder",
                      f"The web server (www-data) has no permission to enter {acc[1]}.",
                      fix={"action": "perms", "label": "Fix permissions"}))
        else:
            add(_item("root", "ok", "Document root exists", root))
        idx = [f for f in (("index.php",) if site["type"] == "php" else ()) + ("index.html", "index.htm")
               if os.path.isfile(os.path.join(root, f))]
        rw = os.path.exists(os.path.join(core.VHOST_EXT_DIR, site["domain"], "rewrite.rules"))
        facts["index"] = idx[0] if idx else ""
        if idx:
            a2 = _www_access(os.path.join(root, idx[0]))
            if a2 is not None and not a2[0]:
                add(_item("index", "fail", f"{idx[0]} is not readable",
                          "Nginx / PHP cannot read the index file.", fix={"action": "perms", "label": "Fix permissions"}))
            else:
                add(_item("index", "ok", f"Index file present ({idx[0]})", "Visitors get a page at /."))
        else:
            add(_item("index", "warn" if rw else "fail", "No index file",
                      "There is no index.php / index.html in the document root"
                      + (" (a rewrite rule may route requests to an app - check it loads)." if rw else ", so visitors get 403 Forbidden. Upload your website."),
                      link={"href": "#files", "label": "Open File Manager", "fm": _root_v(site)}))
        if not DEMO:
            try:
                s = os.stat(root)
                bad = [root] if s.st_mode & 0o002 else []
                for f in os.listdir(root)[:400]:
                    p = os.path.join(root, f)
                    try:
                        if os.lstat(p).st_mode & 0o002 and not os.path.islink(p):
                            bad.append(p)
                    except OSError:
                        pass
                want = owner["username"] if owner else "www-data"
                own_name = _owner_name(s.st_uid)
                facts["owner"] = own_name
                if bad:
                    add(_item("perms", "warn", "World-writable files (777)",
                              f"{len(bad)} item(s) can be changed by any user on the server, e.g. {os.path.basename(bad[-1]) or bad[-1]}. "
                              "Use 755 for folders and 644 for files.", fix={"action": "perms", "label": "Fix permissions"}))
                elif own_name != want and not (not owner and own_name == "root"):
                    add(_item("perms", "warn", f"Files owned by {own_name}",
                              f"The site folder should belong to {want}, otherwise uploads and updates may fail.",
                              fix={"action": "perms", "label": "Fix permissions"}))
                else:
                    add(_item("perms", "ok", "File permissions look sane", f"Owned by {own_name}, nothing world-writable."))
            except OSError as e:
                add(_item("perms", "warn", "Could not read permissions", str(e)))
        else:
            add(_item("perms", "ok", "File permissions look sane", "Owner and modes are fine (demo)."))
    # PHP
    if site["type"] == "php":
        v = site.get("php") or ""
        if v not in sites.php_versions():
            add(_item("php", "fail", f"PHP {v or '?'} is not installed",
                      "The site uses a PHP version that is not installed on the server.",
                      link={"href": "#php", "label": "PHP Manager"} if core.is_admin() else None))
        else:
            sock = sites.php_socket(site)
            svc = None
            if owner:
                from modules import accounts
                svc = accounts.php_service(owner["username"], v)
            else:
                svc = f"php{v}-fpm"
            active, state = _service_active(svc)
            sock_ok = DEMO or os.path.exists(sock)
            facts["php_service"], facts["php_socket"] = svc, sock
            if active and sock_ok:
                add(_item("php", "ok", f"PHP {v} is running", f"{svc} is active and its socket exists."))
            else:
                add(_item("php", "fail", f"PHP {v} is not running",
                          f"{svc} is {state or 'not active'}" + ("" if sock_ok else f" and {sock} is missing")
                          + ", so PHP pages return 502 Bad Gateway.", fix={"action": "php", "label": "Restart PHP"}))
    # disk
    try:
        if owner:
            from modules import resources
            lim = resources.effective_limits(owner)
            used, _ = resources.disk_usage(owner, max_age=600)
            cap = (lim.get("disk_mb") or 0) * 1024 * 1024
            facts["disk"] = {"used": used, "total": cap}
        else:
            import shutil
            du = shutil.disk_usage(root if os.path.isdir(root) else core.WWW_ROOT)
            used, cap = du.used, du.total
            facts["disk"] = {"used": used, "total": cap}
        if cap:
            pct = used * 100 / cap
            what = "Your hosting quota" if owner else "The server disk"
            if pct >= 100:
                add(_item("disk", "fail", "Disk full", f"{what} is full ({pct:.0f}%). Uploads, caches and databases fail.",
                          link={"href": "#disk-usage", "label": "Find large files"}))
            elif pct >= 90:
                add(_item("disk", "warn", f"Disk {int(pct)}% full", f"{what} is almost full.",
                          link={"href": "#disk-usage", "label": "Find large files"}))
            else:
                add(_item("disk", "ok", f"Disk {int(pct)}% used", f"{what} has room."))
    except Exception as e:  # noqa: BLE001
        core.log.warning("sitehealth disk check: %s", e)
    # logs
    try:
        total, errs, last = _recent_status(site)
        facts["requests"], facts["errors5xx"] = total, errs
        lc = {"href": "#logcenter", "label": "Open logs", "lc": f"nginx-access:{site['id']}"}
        if total and errs:
            rate = errs * 100 / total
            add(_item("5xx", "fail" if rate >= 10 else "warn", f"{errs} server errors (5xx) recently",
                      f"{rate:.1f}% of the last {total} requests failed with a 5xx error.", link=lc, detail=last or None))
        else:
            add(_item("5xx", "ok", "No recent server errors", f"No 5xx responses in the last {total} requests." if total
                      else "No traffic recorded yet."))
        out["error_log"] = _error_tail(site)
    except Exception as e:  # noqa: BLE001
        out["error_log"] = []
        core.log.warning("sitehealth log check: %s", e)
    return out


def _root_v(site):
    """Document root as the File Manager shows it (relative to the user's file root)."""
    froot = os.path.realpath(core.FILE_ROOT if core.is_admin() else core.home_of(core.me()))
    rel = os.path.relpath(os.path.realpath(site["root"]), froot).replace("\\", "/")
    return "/" if rel == "." or rel.startswith("..") else "/" + rel


def _scenario_up(site):
    return False     # demo: the proxied app is "not running", so the UI shows an upstream failure


# =========================================================================== report
def _dns_group(run, site, names, r1, mail_dom):
    items, records = [], []
    v4, v6 = run.ips["v4"], run.ips["v6"]
    here = " / ".join(run.ips["all"]) or "this server"
    zone = _panel_zone(site)
    zlink = {"href": "#dns", "label": "Open DNS zone"} if zone else None
    for n in names:
        a1, a2 = r1[("dns", n, "A", RESOLVERS[0])], r1[("dns", n, "A", RESOLVERS[1])]
        q1, q2 = r1[("dns", n, "AAAA", RESOLVERS[0])], r1[("dns", n, "AAAA", RESOLVERS[1])]
        A, AAAA = run.resolved[n]["A"], run.resolved[n]["AAAA"]
        rec = {"name": n, "a": A, "aaaa": AAAA, "by": {r: {"A": x.get("answers", []), "AAAA": y.get("answers", []),
                                                         "error": x.get("error") or ""}
                                                     for r, x, y in ((RESOLVERS[0], a1, q1), (RESOLVERS[1], a2, q2))}}
        records.append(rec)
        key = "dns:" + n
        if not A and not AAAA:
            nx = "NXDOMAIN" in (a1.get("rcode"), a2.get("rcode"))
            err = a1.get("error") and a2.get("error")
            if err:
                items.append(_item(key, "warn", f"{n}: DNS lookup failed",
                                   f"The public resolvers did not answer ({a1.get('error')[:120]}). Try again later."))
            else:
                items.append(_item(key, "fail", f"{n} does not resolve",
                                   (f"{n} does not exist in DNS (NXDOMAIN). Register the domain or check its spelling. "
                                    if nx else f"{n} has no A record. ")
                                   + f"Add an A record for {n} pointing to {v4[0] if v4 else here}.", link=zlink))
            continue
        here4 = [ip for ip in A if ip in run.ips["own"]]
        other4 = [ip for ip in A if ip not in run.ips["own"]]
        if A and not here4:
            items.append(_item(key, "fail", f"{n} points to {', '.join(other4[:3])}",
                               f"Visitors are sent to {', '.join(other4[:3])}, not this server ({v4[0] if v4 else here}). "
                               f"Change the A record of {n} to {v4[0] if v4 else here} at your DNS provider"
                               + (" or in DNS Zones." if zone else ". If you use a CDN / proxy (e.g. Cloudflare) this can be expected."),
                               link=zlink))
        elif other4:
            items.append(_item(key, "warn", f"{n} partly points elsewhere",
                               f"{n} has several A records: {', '.join(A)}. Some visitors reach {', '.join(other4)} instead "
                               f"of this server. Remove the extra records.", link=zlink))
        else:
            items.append(_item(key, "ok", f"{n} points to this server", f"A record: {', '.join(A)}."))
        bad6 = [ip for ip in AAAA if ip not in run.ips["own"]]
        if bad6:
            items.append(_item(key + ":v6", "warn", f"{n} IPv6 record points elsewhere",
                               f"The AAAA record {', '.join(bad6[:2])} is not this server, so IPv6 visitors miss your site. "
                               + (f"Point it to {v6[0]}." if v6 else "This server has no public IPv6: delete the AAAA record."),
                               link=zlink))
        s1 = set(a1.get("answers", [])) if not a1.get("error") else None
        s2 = set(a2.get("answers", [])) if not a2.get("error") else None
        if s1 is not None and s2 is not None and s1 != s2:
            items.append(_item(key + ":prop", "warn", f"{n}: resolvers disagree",
                               f"1.1.1.1 says {', '.join(sorted(s1)) or 'nothing'}, 8.8.8.8 says {', '.join(sorted(s2)) or 'nothing'}. "
                               "A recent DNS change is still spreading (up to 48 hours)."))
    skipped = [n for n in run.names if n.startswith("*.")]
    if skipped:
        items.append(_item("dns:wild", "info", "Wildcard aliases", f"{', '.join(skipped)} cannot be looked up directly."))
    # nameservers
    nsr = r1.get(("ns", site["domain"]), {})
    ns_for, ns = site["domain"], nsr.get("answers", [])
    if not ns and ("ns", _apex_guess(site["domain"])) in r1:
        ns_for, ns = _apex_guess(site["domain"]), r1[("ns", _apex_guess(site["domain"]))].get("answers", [])
    apex_is_domain = bool(nsr.get("answers")) or site["domain"].count(".") == 1
    if ns:
        msg = f"{ns_for} uses {', '.join(ns[:4])}."
        if zone:
            from modules import dns as dnsmod
            want = {x.lower().rstrip(".") for x in dnsmod.nameservers(zone["domain"])}
            if want and want.issubset(set(ns)):
                items.append(_item("ns", "ok", "Nameservers point to this panel", msg + " The DNS Zones here are live.", link=zlink))
            else:
                items.append(_item("ns", "warn", "DNS zone here is not used",
                                   msg + f" The zone for {zone['domain']} in DNS Zones is ignored by the internet. "
                                   f"Set the nameservers at your registrar to {', '.join(sorted(want))}, or manage records at {ns[0]}.",
                                   link=zlink))
        else:
            items.append(_item("ns", "info", "Nameservers", msg + " Edit the records where those nameservers are managed."))
    elif not any(i["status"] == "fail" and i["key"].startswith("dns:") for i in items):
        items.append(_item("ns", "info", "Nameservers", "Could not look up the nameservers."))
    # www alias
    if apex_is_domain and not site["domain"].startswith("www."):
        www = "www." + site["domain"]
        other = query("SELECT id FROM sites WHERE domain=?", (www,), one=True)
        if www in run.names or other:
            items.append(_item("www", "ok", "www alias present", f"{www} is served{' by this site' if www in run.names else ''}."))
        else:
            items.append(_item("www", "warn", "No www alias",
                               f"People who type {www} get an error. Add it as an alias (and point its DNS here).",
                               fix={"action": "www", "label": f"Add {www}"}))
    # mail
    if mail_dom:
        md = mail_dom["domain"]
        mx = r1.get(("mx",), {}).get("answers", [])
        spf = [t for t in r1.get(("spf",), {}).get("answers", []) if t.lower().startswith("v=spf1")]
        dm = [t for t in r1.get(("dmarc",), {}).get("answers", []) if t.upper().startswith("V=DMARC1")]
        parts = [f"MX {'ok' if mx else 'missing'}", f"SPF {'ok' if len(spf) == 1 else 'missing' if not spf else 'duplicated'}",
                 f"DMARC {'ok' if dm else 'missing'}"]
        st = "ok" if mx and len(spf) == 1 and dm else "warn"
        items.append(_item("mail", st, f"Email DNS for {md}", ", ".join(parts) + (f". MX: {', '.join(mx[:2])}" if mx else ".")
                           + ("" if st == "ok" else " Fix these so mail is delivered and not marked as spam."),
                           link={"href": "#mail-tools", "label": "Open Email Tools"}))
    return {"key": "dns", "title": "DNS", "icon": "globe", "status": _group_status(items), "items": items,
            "data": {"records": records, "server_ips": run.ips["all"], "ip_source": run.ips["source"],
                     "nameservers": ns, "zone": zone["domain"] if zone else ""}}


def _panel_zone(site):
    """Hosted DNS zone covering this domain (owned by the site's owner)."""
    try:
        rows = query("SELECT * FROM dns_zones WHERE owner_id=?", (site.get("owner_id") or 0,))
    except Exception:  # noqa: BLE001
        return None
    best = None
    for z in rows:
        if site["domain"] == z["domain"] or site["domain"].endswith("." + z["domain"]):
            if not best or len(z["domain"]) > len(best["domain"]):
                best = z
    return best


def _probe_summary(pr):
    if not pr or "chain" not in pr:
        return {"chain": [], "status": 0, "error": (pr or {}).get("error", "not run"), "ms": 0}
    ch = pr["chain"]
    fin = pr.get("final") or {}
    last = ch[-1] if ch else {}
    return {"chain": ch, "status": fin.get("status", 0), "error": last.get("error") or last.get("note") or "",
            "tls_error": next((h.get("tls_error") for h in ch if h.get("tls_error")), ""),
            "ms": sum(h.get("ms", 0) for h in ch), "headers": fin.get("headers", {}), "text": _text(fin) if fin else ""}


def _http_group(run, site, r1, r2, tls):
    items = []
    d = {m + "_" + s: _probe_summary(r.get(("http", m, s))) for m, r in (("direct", r1), ("public", r2)) for s in ("http", "https")}
    main = d["direct_https"] if site["ssl"] else d["direct_http"]
    if site["ssl"] and not main["status"]:
        main = d["direct_http"]
    st = main["status"]
    if not st:
        items.append(_item("direct", "fail", "Server does not answer",
                           f"This server did not answer for {site['domain']} ({main['error'] or 'no response'}). "
                           "Check that Nginx is running.", link={"href": "#services", "label": "Open Services"} if core.is_admin() else None))
    elif st >= 500:
        items.append(_item("direct", "fail", f"Site returns {st}",
                           f"The site answers with HTTP {st} - visitors see an error page. See the error log below.",
                           link={"href": "#logcenter", "label": "Open error log", "lc": f"nginx-error:{site['id']}"}))
    elif st in (401, 403, 404):
        items.append(_item("direct", "warn" if st != 403 else "fail", f"Home page returns {st}",
                           {403: "Forbidden - usually a missing index file or wrong permissions.",
                            404: "Not found - the home page does not exist.",
                            401: "The site asks for a password (protected directory)."}[st]))
    else:
        items.append(_item("direct", "ok", f"Site answers ({st}) in {main['ms']} ms", "Tested on this server, bypassing DNS."))
    text = main.get("text", "")
    if st and any(m in text for m in DEFAULT_MARKS):
        items.append(_item("default", "warn", "Default page still shown",
                           "Visitors see the panel's 'Site created successfully' page. Upload your website or install an app.",
                           link={"href": "#installer", "label": "Install an app"}))
    hdr = main.get("headers", {})
    ms = main["ms"]
    if st and ms > 3000:
        items.append(_item("speed", "warn", f"Slow response ({ms} ms)", "The home page takes over 3 seconds. Check PHP errors, "
                           "database queries or enable caching (Manage > Advanced)."))
    if st and 200 <= st < 300:
        if "gzip" in (hdr.get("content-encoding") or "") or "br" in (hdr.get("content-encoding") or ""):
            items.append(_item("gzip", "ok", "Compression on", f"Pages are sent {hdr.get('content-encoding')}-compressed."))
        elif text and len(text) > 1024:
            items.append(_item("gzip", "info", "Compression off", "Pages are not compressed. Enable gzip in Nginx to load faster."))
    if site["ssl"] and tls and tls.get("alpn") == "h2":
        items.append(_item("h2", "ok", "HTTP/2 enabled", "Browsers can use HTTP/2 over HTTPS."))
    # public path
    pub = [d["public_https"], d["public_http"]] if site["ssl"] else [d["public_http"], d["public_https"]]
    ps = pub[0] if pub[0]["status"] else pub[1]
    pip = next((h.get("ip") for h in ps["chain"] if h.get("ip")), "")
    if r2:
        if ps["status"] and ps["status"] < 500:
            own = pip in run.ips["own"]
            same = ps.get("headers", {}).get("server", "") == hdr.get("server", "") and (
                any(m in ps.get("text", "") for m in DEFAULT_MARKS) == any(m in text for m in DEFAULT_MARKS))
            if own or same:
                items.append(_item("public", "ok", "Reachable through public DNS",
                                   f"Visitors reach the site via {pip} (HTTP {ps['status']}, {ps['ms']} ms)."))
            else:
                items.append(_item("public", "fail", "Public DNS reaches a different server",
                                   f"Through public DNS the domain is served by {pip} ({ps.get('headers', {}).get('server') or 'unknown server'}), "
                                   "not this server. Visitors see a different website."))
        elif ps["status"]:
            items.append(_item("public", "fail", f"Through public DNS: HTTP {ps['status']}", f"Visitors reach {pip} and get an error."))
        else:
            own = pip in run.ips["own"]
            items.append(_item("public", "warn" if own else "fail", "Not reachable through public DNS",
                               f"Connecting to {pip or 'the resolved IP'} failed ({ps['error'] or 'no answer'})."
                               + (" The server may not be able to reach its own public IP (NAT) - check from outside, "
                                  "and make sure ports 80 and 443 are open in the firewall." if own else "")))
    return {"key": "http", "title": "Web response", "icon": "activity", "status": _group_status(items), "items": items,
            "data": {"probes": {k: {kk: vv for kk, vv in v.items() if kk not in ("text",)} for k, v in d.items()},
                     "server": hdr.get("server", ""), "status": st, "ms": ms, "http2": bool(site["ssl"] and tls and tls.get("alpn") == "h2")}}


def _ssl_group(run, site, r1, tls):
    items = []
    cert = (tls or {}).get("cert")
    names = run.names
    local = None
    if site["ssl"]:
        cpath, _ = sites.ssl_paths(site)
        if os.path.exists(cpath):
            try:
                local = _cert_dict(ssl._ssl._test_decode_cert(cpath))  # noqa: SLF001
            except Exception:  # noqa: BLE001
                local = None
    if not site["ssl"]:
        dns_ok = all(run.resolved.get(n, {}).get("A") and set(run.resolved[n]["A"]) <= run.ips["own"]
                     for n in names if not n.startswith("*."))
        items.append(_item("ssl", "fail", "No SSL certificate",
                           "Browsers mark the site 'Not secure'. Get a free Let's Encrypt certificate"
                           + (" - the domain already points here." if dns_ok else
                              " once every domain points to this server (see DNS)."),
                           fix={"action": "ssl", "label": "Get free certificate"}))
        return {"key": "ssl", "title": "SSL / HTTPS", "icon": "lock", "status": _group_status(items), "items": items,
                "data": {"cert": None, "served": cert}}
    c = cert or local
    if not c:
        items.append(_item("ssl", "fail", "Certificate not served",
                           f"SSL is on but no certificate could be read ({(tls or {}).get('conn_error') or 'no TLS answer on port 443'}).",
                           fix={"action": "vhost", "label": "Rebuild config"}))
    else:
        days = int((c["not_after"] - time.time()) // 86400)
        c["days_left"] = days
        exp = time.strftime("%d %b %Y", time.gmtime(c["not_after"]))
        auto = site["ssl_type"] == "letsencrypt"
        if days < 0:
            items.append(_item("expiry", "fail", "Certificate expired", f"It expired on {exp}. Visitors get a security warning.",
                               fix={"action": "ssl", "label": "Renew now"} if auto else None))
        elif days < 7:
            items.append(_item("expiry", "fail", f"Certificate expires in {days} days", f"Expires {exp}." +
                               (" Automatic renewal seems to fail - renew now." if auto else " Upload a new certificate."),
                               fix={"action": "ssl", "label": "Renew now"} if auto else None))
        elif days < 21:
            items.append(_item("expiry", "warn", f"Certificate expires in {days} days",
                               f"Expires {exp}." + (" Let's Encrypt normally renews 30 days before expiry, so renewal may be failing."
                                                    if auto else " Replace it soon."),
                               fix={"action": "ssl", "label": "Renew now"} if auto else None))
        else:
            items.append(_item("expiry", "ok", f"Valid for {days} more days", f"Issued by {c['issuer']}, expires {exp}."))
        missing = [n for n in names if not _covers(c.get("san", []), n)]
        if missing:
            items.append(_item("san", "fail" if site["domain"] in missing else "warn",
                               f"Certificate does not cover {', '.join(missing[:3])}",
                               "Visitors on those names get a security warning. Reissue the certificate to include every domain.",
                               fix={"action": "ssl", "label": "Reissue certificate"} if auto else None))
        else:
            items.append(_item("san", "ok", "Covers every domain", ", ".join(c.get("san", [])[:6])))
        if tls and tls.get("error"):
            e = tls["error"]
            hint = ("the chain is incomplete - use the full chain (fullchain.pem)" if "local issuer" in e else
                    "it is self-signed" if "self" in e.lower() else e)
            items.append(_item("chain", "fail", "Browsers do not trust the certificate", f"Verification failed: {hint}.",
                               fix={"action": "ssl", "label": "Get free certificate"}))
        elif tls and tls.get("verified"):
            items.append(_item("chain", "ok", "Trusted certificate chain", f"Verified ({tls.get('proto') or 'TLS'})."))
    if site["force_https"]:
        items.append(_item("force", "ok", "HTTPS is forced", "http:// visitors are redirected to https://."))
    else:
        items.append(_item("force", "warn", "HTTPS not forced", "Visitors who type http:// stay on the insecure version.",
                           fix={"action": "force_https", "label": "Force HTTPS"}))
    hs = _probe_summary(r1.get(("http", "direct", "https"))).get("headers", {}).get("strict-transport-security", "")
    if hs:
        items.append(_item("hsts", "ok", "HSTS enabled", hs))
    elif _probe_summary(r1.get(("http", "direct", "https")))["status"]:
        items.append(_item("hsts", "warn", "HSTS missing", "The Strict-Transport-Security header is not sent.",
                           fix={"action": "vhost", "label": "Rebuild config"}))
    return {"key": "ssl", "title": "SSL / HTTPS", "icon": "lock", "status": _group_status(items), "items": items,
            "data": {"cert": c, "served": cert, "file": local}}


def _apps_group(site):
    try:
        rows = query("SELECT id, app, name, version, url, admin_url, status, setup_done, setup_mode, subdir FROM installs "
                     "WHERE site_id=? ORDER BY id", (site["id"],))
    except Exception:  # noqa: BLE001
        rows = []
    items = []
    for r in rows:
        link = {"href": "#installer", "label": "Setup & settings"}
        nm = f"{r['name']}{(' in /' + r['subdir']) if r['subdir'] else ''}"
        if r["status"] in ("failed", "error"):
            items.append(_item(f"app:{r['id']}", "fail", f"{nm}: install failed", "The installation did not finish. Open the "
                               "App Installer to see the log, delete it and try again.", link=link))
        elif r["status"] != "installed":
            items.append(_item(f"app:{r['id']}", "info", f"{nm}: {r['status']}", "The installation is still running.", link=link))
        elif not r["setup_done"] and r["setup_mode"] != "auto":
            items.append(_item(f"app:{r['id']}", "warn", f"{nm}: setup not finished",
                               "Finish the setup wizard in your browser - until then anyone could complete it.", link=link))
        else:
            items.append(_item(f"app:{r['id']}", "ok", f"{nm} {r['version'] or ''}".strip(), "Installed and set up.", link=link))
    return {"key": "apps", "title": "Apps", "icon": "box", "status": _group_status(items), "items": items,
            "data": {"installs": rows}}


WEIGHTS = {"enabled": 5, "suspended": 5, "bandwidth": 5, "direct": 5, "public": 4, "ssl": 3, "expiry": 3, "chain": 3,
           "san": 2, "nginx_t": 3, "php": 4, "upstream": 4, "index": 3, "root": 3, "vhost": 3}


def _score(groups):
    tot = got = 0.0
    for g in groups:
        for it in g["items"]:
            if it["status"] == "info":
                continue
            base = it["key"].split(":")[0]
            w = WEIGHTS.get(base, 4 if base == "dns" and ":" not in it["key"][4:] else 1)
            tot += w
            got += w * {"ok": 1, "warn": 0.6, "fail": 0}[it["status"]]
    return int(round(100 * got / tot)) if tot else 100


def _verdict(site, groups, run):
    allit = {i["key"]: i for g in groups for i in g["items"]}
    d = site["domain"]
    here = run.ips["v4"][0] if run.ips["v4"] else "this server"

    def bad(k):
        return allit.get(k, {}).get("status") == "fail"
    if bad("enabled"):
        return "fail", "Your site is stopped, so nobody can open it. Start it to bring it back."
    if bad("suspended"):
        return "fail", "Your site is offline because the hosting account is suspended."
    if bad("bandwidth"):
        return "fail", "Your site is offline because this month's bandwidth is used up."
    dk = allit.get("dns:" + d)
    if dk and dk["status"] == "fail":
        A = run.resolved.get(d, {}).get("A", [])
        if A:
            return "fail", f"Visitors can't reach your site because {d} points to {', '.join(A[:2])}, not this server ({here})."
        return "fail", f"Visitors can't reach your site because {d} does not resolve. Point its A record to {here}."
    if bad("direct") or bad("upstream") or bad("php") or bad("nginx_t") or bad("vhost") or bad("root") or bad("index"):
        first = next(i for k, i in allit.items() if k in ("direct", "upstream", "php", "nginx_t", "vhost", "root", "index")
                     and i["status"] == "fail")
        return "fail", f"Your site is not working: {first['title'][0].lower() + first['title'][1:]}."
    if bad("public"):
        return "fail", "Your site works on this server, but visitors on the internet can't reach it yet."
    if allit.get("default", {}).get("status") == "warn":
        return "warn", "Your site is online but still shows the default page. Upload your website or install an app."
    if bad("ssl"):
        return "warn", "Your site is live but not secure. Get a free SSL certificate."
    if bad("expiry") or bad("chain") or bad("san"):
        return "warn", "Your site is live, but browsers show a security warning. Fix the certificate."
    warns = sum(1 for i in allit.values() if i["status"] == "warn")
    fails = sum(1 for i in allit.values() if i["status"] == "fail")
    if fails:
        return "warn", f"Your site is live, with {fails} problem{'s' if fails > 1 else ''} to fix."
    if warns:
        return "warn", f"Your site is live and secure, with {warns} thing{'s' if warns > 1 else ''} to improve."
    return "ok", "Your site is live and secure."


def build_report(run, site, names, r1, r2, mail_dom):
    srv = r1.get(("server",)) or {}
    if "items" not in srv:
        srv = {"items": [_item("server", "warn", "Server checks did not finish", srv.get("error", ""))], "facts": {}}
    tls = r1.get(("tls",))
    if tls and "cert" not in tls:
        tls = {"conn_error": tls.get("error", ""), "cert": None}
    dns_g = _dns_group(run, site, names, r1, mail_dom)
    http_g = _http_group(run, site, r1, r2, tls)
    ssl_g = _ssl_group(run, site, r1, tls)
    srv_g = {"key": "server", "title": "Server", "icon": "server", "status": _group_status(srv["items"]),
             "items": srv["items"], "data": {"facts": srv["facts"], "error_log": srv.get("error_log", [])}}
    app_g = _apps_group(site)
    if 200 <= (http_g["data"]["status"] or 0) < 400:
        # the home page loads, so a missing index file is handled by a rewrite / app front controller
        for it in srv_g["items"]:
            if it["key"] == "index" and it["status"] == "fail":
                it["status"] = "warn"
                it["msg"] = "No index.php / index.html in the document root, but the home page still loads (an app or rewrite rule serves it)."
        srv_g["status"] = _group_status(srv_g["items"])
    groups = [dns_g, http_g, ssl_g, srv_g] + ([app_g] if app_g["items"] else [])
    status, verdict = _verdict(site, groups, run)
    score = _score(groups)
    if status == "ok" and score < 90:
        status = "warn"
    owner = sites.site_owner(site)
    ssl_c = ssl_g["data"].get("cert") or {}
    return {
        "sig": _sig(site),
        "site": {"id": site["id"], "domain": site["domain"], "aliases": site["aliases"], "type": site["type"],
                 "php": site["php"], "proxy_port": site["proxy_port"], "ssl": site["ssl"], "ssl_type": site["ssl_type"],
                 "force_https": site["force_https"], "enabled": site["enabled"], "root": site["root"],
                 "created": site["created"], "owner": owner["username"] if owner else ""},
        "checked": int(time.time()), "took_ms": int((time.time() - run.t0) * 1000), "demo": DEMO,
        "score": score, "status": status, "verdict": verdict, "server_ips": run.ips["all"],
        "overview": {"ip": run.resolved.get(site["domain"], {}).get("A", []), "http_status": http_g["data"]["status"],
                     "ms": http_g["data"]["ms"], "server": http_g["data"]["server"], "http2": http_g["data"]["http2"],
                     "ssl_days": ssl_c.get("days_left"), "ssl_issuer": ssl_c.get("issuer", ""),
                     "disk": srv["facts"].get("disk"), "requests": srv["facts"].get("requests"),
                     "errors5xx": srv["facts"].get("errors5xx"), "php_service": srv["facts"].get("php_service", "")},
        "groups": groups,
    }


# =========================================================================== cache + routes
def _summary(rep):
    if not rep:
        return None
    fails = sum(1 for g in rep["groups"] for i in g["items"] if i["status"] == "fail")
    warns = sum(1 for g in rep["groups"] for i in g["items"] if i["status"] == "warn")
    return {"status": rep["status"], "score": rep["score"], "verdict": rep["verdict"], "checked": rep["checked"],
            "fails": fails, "warns": warns, "groups": {g["key"]: g["status"] for g in rep["groups"]},
            "stale": time.time() - rep["checked"] > CACHE_TTL}


SIG_KEYS = ("domain", "aliases", "root", "type", "php", "proxy_port", "ssl", "ssl_type", "force_https", "enabled")


def _sig(site):
    return [site.get(k) for k in SIG_KEYS]


def report_for(site, fresh=False):
    sid = site["id"]
    with _lock:
        rep = _cache.get(sid)
        if rep and rep.get("sig") != _sig(site):
            rep = None      # the site changed (SSL issued, alias added, started...): always re-check
        if rep and not fresh and time.time() - rep["checked"] < CACHE_TTL:
            return rep
        if fresh and time.time() - _fresh.get(sid, 0) < FRESH_GAP and rep:
            return rep
        _fresh[sid] = time.time()
    check(_runs.acquire(timeout=25), "Too many checks are running - try again in a moment")
    try:
        rep = run_check(site)
    finally:
        _runs.release()
    with _lock:
        _cache[sid] = rep
    return rep


@bp.get("/")
def list_health():
    where, args = core.scope("s.owner_id")
    rows = query(f"SELECT s.*, COALESCE(u.username,'') AS owner FROM sites s LEFT JOIN users u ON u.id=s.owner_id "
                 f"WHERE {where} ORDER BY s.domain", args)
    out = []
    with _lock:
        for r in rows:
            rep = _cache.get(r["id"])
            h = _summary(rep)
            if h and rep.get("sig") != _sig(r):
                h["stale"] = True
            out.append({"id": r["id"], "domain": r["domain"], "aliases": r["aliases"], "type": r["type"], "php": r["php"],
                        "ssl": r["ssl"], "enabled": r["enabled"], "owner": r["owner"], "health": h})
    return ok({"sites": out, "ttl": CACHE_TTL})


@bp.get("/<int:sid>")
def site_health(sid):
    site = sites.get_site(sid)
    fresh = request.args.get("fresh") in ("1", "true")
    rep = report_for(site, fresh)
    return ok(rep)


@bp.post("/<int:sid>/fix")
def fix(sid):
    """Server-side fixes the panel can do itself (the others use the existing site endpoints)."""
    site = sites.get_site(sid)
    action = str(core.json_body(request).get("action") or "")
    owner = sites.site_owner(site)
    msg = ""
    if action == "vhost":
        sites.write_conf(site)
        msg = "Nginx config rebuilt and reloaded"
    elif action == "php":
        check(site["type"] == "php" and core.PHP_RE.match(site.get("php") or ""), "This is not a PHP site")
        v = site["php"]
        if owner:
            from modules import accounts
            accounts.ensure_pool(owner, v)
            svc = accounts.php_service(owner["username"], v)
        else:
            svc = f"php{v}-fpm"
        code, out = core.run(["systemctl", "restart", svc], timeout=60)
        check(code == 0, f"Could not restart {svc}: {out[-300:]}")
        msg = f"PHP {v} restarted"
    elif action == "mkroot":
        base = core.home_of(owner) if owner else core.WWW_ROOT
        root = os.path.realpath(site["root"])
        check(root.startswith(os.path.realpath(base) + os.sep), "The document root is outside the allowed folder")
        os.makedirs(root, exist_ok=True)
        core.chown_owner(root, owner)
        msg = "Folder created"
    elif action == "perms":
        base = os.path.realpath(core.home_of(owner) if owner else core.WWW_ROOT)
        root = os.path.realpath(site["root"])
        check(root.startswith(base + os.sep) and os.path.isdir(root), "The document root is outside the allowed folder")
        if not DEMO:
            who = owner["username"] if owner else "www-data"
            core.run(["chown", "-R", "--no-dereference", f"{who}:{who}", root], timeout=120)
            core.run(["chmod", "-R", "o-w", root], timeout=120)
            core.run(["find", root, "-xdev", "-type", "d", "-exec", "chmod", "u+rwx,g+rx", "{}", "+"], timeout=120)
            core.run(["find", root, "-xdev", "-type", "f", "-exec", "chmod", "u+rw,g+r", "{}", "+"], timeout=120)
            if owner:   # nginx reaches customer files through the customer's group (accounts.provision)
                core.run(["chmod", "750", core.home_of(owner)])
                core.run(["usermod", "-aG", owner["username"], "www-data"])
        msg = "Ownership and permissions fixed"
    else:
        raise PanelError("Unknown fix")
    core.oplog("sitehealth_fix", f"{site['domain']} {action}")
    with _lock:
        _cache.pop(sid, None)
        _fresh.pop(sid, None)
    return ok(msg=msg)


@bp.get("/settings")
def get_settings():
    core.admin_only()
    ips = server_ips()
    return ok({"override": _override_ips(), "detected": [i for i in ips["all"]] if ips["source"] != "override" else [],
               "source": ips["source"], "local": sorted(_local_ips())})


@bp.post("/settings")
def save_settings():
    core.admin_only()
    raw = str(core.json_body(request).get("ips") or "")
    vals = [x for x in re.split(r"[\s,]+", raw) if x]
    check(len(vals) <= 16, "At most 16 IPs")
    for v in vals:
        check(_ip(v) is not None, f"Not an IP address: {v[:60]}")
    core.set_setting("sitehealth_ips", " ".join(str(_ip(v)) for v in vals))
    with _lock:
        _cache.clear()
    core.oplog("sitehealth_settings", " ".join(vals) or "auto-detect")
    return ok(msg="Saved")


def on_site_delete(site):
    with _lock:
        _cache.pop(site["id"], None)
        _fresh.pop(site["id"], None)
