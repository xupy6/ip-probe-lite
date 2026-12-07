from __future__ import annotations

import ipaddress
import json as _json
import os
import re
import secrets
import sqlite3
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("IPPROBE_DB", str(BASE_DIR / "data" / "ipprobe.db")))
PUBLIC_BASE = os.getenv("IPPROBE_BASE", "http://127.0.0.1:8060")
CODE_ALPHABET = "ACDEFGHJKLMNPQRSTUVWXY23456789"

app = FastAPI(title="ip probe lite")


def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with closing(db()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token TEXT UNIQUE NOT NULL,
                code TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS visits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                link_id INTEGER NOT NULL,
                ip TEXT NOT NULL,
                ua TEXT DEFAULT '',
                referer TEXT DEFAULT '',
                extra TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                created_ts INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_visits_link ON visits(link_id);
            CREATE TABLE IF NOT EXISTS ip_cache (
                ip TEXT PRIMARY KEY,
                country TEXT DEFAULT '',
                region TEXT DEFAULT '',
                city TEXT DEFAULT '',
                isp TEXT DEFAULT '',
                source TEXT DEFAULT '',
                confidence TEXT DEFAULT '',
                updated_ts INTEGER NOT NULL
            );
            """
        )
        conn.commit()


app.on_event("startup")(init_db)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Real-IP") or request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _fetch_json(url: str, timeout: float = 2.5) -> dict | None:
    try:
        request_ = urllib.request.Request(url, headers={"User-Agent": "ip-probe-lite/1.0"})
        with urllib.request.urlopen(request_, timeout=timeout) as response:
            return _json.loads(response.read().decode("utf-8", "ignore"))
    except Exception:
        return None


def _norm_province(value: str) -> str:
    value = (value or "").strip()
    for suffix in ("壮族自治区", "回族自治区", "维吾尔自治区", "自治区", "特别行政区", "省", "市"):
        if value.endswith(suffix) and len(value) > 2:
            return value[: -len(suffix)]
    return value


def _geo_sources(ip: str) -> list[dict[str, str]]:
    def from_vore() -> dict[str, str] | None:
        data = _fetch_json(f"https://api.vore.top/api/IPdata?ip={ip}")
        if not data or data.get("code") != 200:
            return None
        info = data.get("ipdata") or {}
        if not info.get("info1"):
            return None
        return {
            "country": "中国",
            "region": str(info.get("info1") or ""),
            "city": str(info.get("info2") or ""),
            "isp": str(info.get("isp") or ""),
            "source": "vore",
            "priority": "cn",
        }

    def from_ip_sb() -> dict[str, str] | None:
        data = _fetch_json(f"https://api.ip.sb/geoip/{ip}")
        if not data:
            return None
        return {
            "country": str(data.get("country") or ""),
            "region": str(data.get("region") or ""),
            "city": str(data.get("city") or ""),
            "isp": str(data.get("isp") or data.get("organization") or ""),
            "source": "ip.sb",
        }

    def from_ip_api() -> dict[str, str] | None:
        data = _fetch_json(f"http://ip-api.com/json/{ip}?lang=zh-CN&fields=status,country,regionName,city,isp")
        if not data or data.get("status") != "success":
            return None
        return {
            "country": str(data.get("country") or ""),
            "region": str(data.get("regionName") or ""),
            "city": str(data.get("city") or ""),
            "isp": str(data.get("isp") or ""),
            "source": "ip-api",
        }

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda fn: fn(), (from_vore, from_ip_sb, from_ip_api)))
    return [item for item in results if item]


def geo_lookup(ip: str) -> dict[str, str]:
    empty = {"country": "", "region": "", "city": "", "isp": "", "source": "", "confidence": ""}
    try:
        if ipaddress.ip_address(ip).is_private:
            return {**empty, "country": "内网地址"}
    except ValueError:
        return empty

    now = int(time.time())
    with closing(db()) as conn:
        row = conn.execute("SELECT * FROM ip_cache WHERE ip = ?", (ip,)).fetchone()
    if row and row["source"] and now - int(row["updated_ts"]) < 86400:
        return {
            "country": row["country"], "region": row["region"], "city": row["city"],
            "isp": row["isp"], "source": row["source"], "confidence": row["confidence"],
        }

    candidates = _geo_sources(ip)
    if not candidates:
        return empty

    cn_first = next((item for item in candidates if item.get("priority") == "cn"), None)
    if cn_first:
        best, confidence = cn_first, "high"
    else:
        provinces = [_norm_province(item["region"]) for item in candidates if item["region"]]
        best, confidence = candidates[0], "low"
        if provinces:
            counts: dict[str, int] = {}
            for name in provinces:
                counts[name] = counts.get(name, 0) + 1
            winner, hits = max(counts.items(), key=lambda kv: kv[1])
            if hits >= 2:
                confidence = "high"
                for item in candidates:
                    if _norm_province(item["region"]) == winner:
                        best = item
                        break

    result = {
        "country": best["country"], "region": best["region"], "city": best["city"],
        "isp": best["isp"], "source": best["source"], "confidence": confidence,
    }
    with closing(db()) as conn:
        conn.execute(
            "INSERT INTO ip_cache (ip, country, region, city, isp, source, confidence, updated_ts) "
            "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(ip) DO UPDATE SET country=excluded.country, "
            "region=excluded.region, city=excluded.city, isp=excluded.isp, source=excluded.source, "
            "confidence=excluded.confidence, updated_ts=excluded.updated_ts",
            (ip, result["country"], result["region"], result["city"], result["isp"],
             result["source"], result["confidence"], now),
        )
        conn.commit()
    return result


def parse_ua(ua: str) -> dict[str, str]:
    ua = ua or ""
    if re.search(r"MicroMessenger", ua):
        browser = "微信"
    elif re.search(r"Edg/", ua):
        browser = "Edge"
    elif re.search(r"Firefox/", ua):
        browser = "Firefox"
    elif re.search(r"Chrome/", ua):
        browser = "Chrome"
    elif re.search(r"Safari/", ua):
        browser = "Safari"
    else:
        browser = "未知浏览器"

    if re.search(r"iPhone|iPod", ua):
        device = "iPhone"
    elif "iPad" in ua:
        device = "iPad"
    elif "Android" in ua:
        device = "Android"
    elif "Windows" in ua:
        device = "Windows"
    elif "Macintosh" in ua:
        device = "Mac"
    else:
        device = "未知设备"
    return {"device": device, "browser": browser}


class LinkIn(BaseModel):
    accepted: bool = False


class LookupIn(BaseModel):
    code: str
    accepted: bool = False


class InfoIn(BaseModel):
    data: dict = {}


_lookup_hits: dict[str, list[float]] = {}


@app.post("/api/links")
async def create_link(payload: LinkIn, request: Request) -> dict[str, Any]:
    if not payload.accepted:
        raise HTTPException(403, "需要先同意使用条款")
    token = secrets.token_urlsafe(7)
    with closing(db()) as conn:
        for _ in range(5):
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
            if not conn.execute("SELECT 1 FROM links WHERE code = ?", (code,)).fetchone():
                break
        conn.execute(
            "INSERT INTO links (token, code, created_at) VALUES (?,?,?)",
            (token, code, time.strftime("%Y-%m-%d %H:%M", time.localtime())),
        )
        conn.commit()
    return {"code": code, "url": f"{PUBLIC_BASE}/t/{token}"}


@app.get("/t/{token}", response_class=HTMLResponse)
async def track(token: str, request: Request) -> HTMLResponse:
    with closing(db()) as conn:
        link = conn.execute("SELECT * FROM links WHERE token = ?", (token,)).fetchone()
        if not link:
            return HTMLResponse(_page("链接无效", "这个链接不存在或已失效。"), status_code=404)
        conn.execute(
            "INSERT INTO visits (link_id, ip, ua, referer, extra, created_at, created_ts) VALUES (?,?,?,?,?,?,?)",
            (
                link["id"],
                client_ip(request),
                request.headers.get("User-Agent", "")[:400],
                request.headers.get("Referer", "")[:300],
                "{}",
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
                int(time.time()),
            ),
        )
        conn.commit()
    return HTMLResponse(_visit_page(token))


@app.post("/api/t/{token}/info")
async def collect_info(token: str, payload: InfoIn) -> dict[str, Any]:
    with closing(db()) as conn:
        link = conn.execute("SELECT * FROM links WHERE token = ?", (token,)).fetchone()
        if not link:
            raise HTTPException(404, "链接无效")
        visit = conn.execute(
            "SELECT id, extra FROM visits WHERE link_id = ? ORDER BY id DESC LIMIT 1", (link["id"],)
        ).fetchone()
        if not visit:
            raise HTTPException(400, "没有关联的访问记录")
        merged = {}
        if visit["extra"]:
            try:
                merged = _json.loads(visit["extra"])
            except Exception:
                merged = {}
        merged.update({k: v for k, v in list(payload.data.items())[:60] if isinstance(k, str)})
        conn.execute(
            "UPDATE visits SET extra = ? WHERE id = ?",
            (_json.dumps(merged, ensure_ascii=False)[:8000], visit["id"]),
        )
        conn.commit()
    return {"ok": True}


@app.post("/api/lookup")
async def lookup(payload: LookupIn, request: Request) -> dict[str, Any]:
    if not payload.accepted:
        raise HTTPException(403, "需要先同意使用条款")
    ip = client_ip(request)
    now = time.time()
    hits = [t for t in _lookup_hits.get(ip, []) if now - t < 60]
    if len(hits) >= 15:
        raise HTTPException(429, "查询太频繁")
    _lookup_hits[ip] = hits + [now]

    code = payload.code.strip().upper()
    with closing(db()) as conn:
        link = conn.execute("SELECT * FROM links WHERE code = ?", (code,)).fetchone()
        if not link:
            raise HTTPException(404, "查询码不存在")
        rows = conn.execute(
            "SELECT id, ip, ua, referer, created_at, extra FROM visits WHERE link_id = ? ORDER BY id DESC LIMIT 200",
            (link["id"],),
        ).fetchall()

    visits = []
    for row in rows:
        item = dict(row)
        try:
            item["extra"] = _json.loads(row["extra"]) if row["extra"] else {}
        except Exception:
            item["extra"] = {}
        item.update(parse_ua(row["ua"]))
        item.update(geo_lookup(row["ip"]))
        visits.append(item)
    return {"code": link["code"], "url": f"{PUBLIC_BASE}/t/{link['token']}", "visits": visits}


def _page(title: str, message: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#f6f7f9;color:#333;
font:15px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
.box{{max-width:420px;padding:28px;text-align:center;background:#fff;border-radius:16px;
box-shadow:0 1px 2px rgba(16,19,26,.06)}}
h1{{font-size:18px;margin:0 0 8px}}p{{color:#6b7280;font-size:13px;margin:0}}
</style></head>
<body><div class="box"><h1>{title}</h1><p>{message}</p></div></body></html>"""


def _visit_page(token: str) -> str:
    """访问页：明确告知采集范围，只采集无需权限的信息。"""
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>访问统计</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f6f7f9;color:#333;
font:15px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;padding:20px}
.box{max-width:420px;padding:26px;background:#fff;border-radius:16px;box-shadow:0 1px 2px rgba(16,19,26,.06)}
h1{font-size:17px;margin:0 0 8px}p{color:#6b7280;font-size:13px;margin:0 0 6px}
small{color:#9aa0aa;font-size:12px}
</style></head>
<body><div class="box">
<h1>本页用于访问统计</h1>
<p>打开本页时，会记录访问 IP、User-Agent、来源页与基础设备信息（屏幕、语言、时区、网络类型）。</p>
<p>不采集摄像头、定位、通讯录等敏感信息，也不会在本机写入任何文件。</p>
<small>数据仅用于访问来源统计，按部署者设定的期限保存。</small>
</div>
<script>
const TOKEN = __TOKEN__;
function hash(s){let h=5381;for(let i=0;i<s.length;i++)h=((h<<5)+h+s.charCodeAt(i))>>>0;return h.toString(16);}
function canvasFp(){try{const c=document.createElement('canvas');c.width=200;c.height=50;const x=c.getContext('2d');
x.font='15px Arial';x.fillStyle='#f60';x.fillText('fp',4,20);return hash(c.toDataURL());}catch(e){return '';}}
const nav=navigator, conn=nav.connection||{};
fetch(`/api/t/${TOKEN}/info`,{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({data:{screen:`${screen.width}x${screen.height}`,dpr:devicePixelRatio||1,
  lang:nav.language,langs:(nav.languages||[]).join(','),tz:Intl.DateTimeFormat().resolvedOptions().timeZone||'',
  tzOffset:new Date().getTimezoneOffset(),platform:nav.platform||'',cores:nav.hardwareConcurrency||'',
  touch:(nav.maxTouchPoints||0)>0,netType:conn.effectiveType||'',canvas:canvasFp()}}),keepalive:true}).catch(()=>null);
</script></body></html>""".replace("__TOKEN__", repr(token))


@app.get("/{path:path}")
async def spa(path: str) -> FileResponse:
    static = BASE_DIR / "static"
    candidate = (static / path).resolve()
    if path and str(candidate).startswith(str(static)) and candidate.is_file():
        return FileResponse(candidate)
    return FileResponse(static / "index.html")
