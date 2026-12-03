#!/usr/bin/env python3
"""廣告出圖平台 v1 — 收單 / 出圖 / 交付"""
import base64
import json
import os
import re
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
JOBS = {}
LOCK = threading.Lock()
PORT = int(os.environ.get("PORT", "8090"))
ENGINE = os.environ.get("ENGINE", "local")  # local = 用 de image；queue = 等外部出圖回填

STYLE_EN = (
    "Premium Facebook advertising creative, square 1:1. Photography direction: {tone}. "
    "Colour palette: {colors}. Clean composition with generous negative space, "
    "no watermark, no extra text besides the two headline lines."
)
PRODUCT_KEEP = (
    "Keep the product in the reference photo EXACTLY as it is — identical shape, colours, "
    "materials, labels and every line of text on the packaging. Do not redesign, retype or "
    "alter the product. Place it naturally into the scene."
)
TYPE_BLOCK = (
    "Typography: exactly TWO lines, high contrast and crisply legible at small size. "
    "Main headline 「{title}」 in large confident Chinese type; subtitle 「{sub}」 directly "
    "beneath at about one third the size."
)
SCENE_BLOCK = "Scene: {scene}"
PRICE_BLOCK = "Add a clean minimal price tag reading exactly 「NT$ {price}」, integrated into the layout, crisp and legible."


def safe_name(s, fallback="file"):
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", (s or "").strip())
    return (s.strip("-")[:40] or fallback)


def build_prompt(angle, brand, product, audience):
    return " ".join([
        PRODUCT_KEEP if brand.get("has_ref") else "",
        SCENE_BLOCK.format(scene=angle.get("scene", "").strip() or f"{product} product advertising scene"),
        f"Product: {product}. Target audience: {audience}.",
        STYLE_EN.format(tone=brand.get("tone") or "warm, premium, natural light",
                        colors=brand.get("colors") or "warm neutral tones"),
        TYPE_BLOCK.format(title=angle.get("title", ""), sub=angle.get("subtitle", "")),
        PRICE_BLOCK.format(price=(brand.get("price") or "").strip()) if brand.get("priceOnImage") and brand.get("price") else "",
    ]).strip()


def save_data_url(data_url, path):
    if not data_url or "," not in data_url:
        return False
    head, b64 = data_url.split(",", 1)
    with open(path, "wb") as f:
        f.write(base64.b64decode(b64))
    return True


def run_job(job_id, payload):
    job = JOBS[job_id]
    if ENGINE == "queue":
        qdir = os.path.join(ROOT, "queue")
        os.makedirs(qdir, exist_ok=True)
        with open(os.path.join(qdir, job_id + ".json"), "w") as f:
            json.dump({"id": job_id, "payload": payload}, f, ensure_ascii=False)
        job["status"] = "waiting"
        job["stage"] = "已收到，製作中"
        return
    brand = dict(payload.get("brand") or {})
    brand["price"] = payload.get("price") or ""
    brand["priceOnImage"] = bool(payload.get("priceOnImage"))
    product = payload.get("product", "")
    audience = payload.get("audience", "")
    angles = payload.get("angles", [])[:8]
    job_dir = os.path.join(ROOT, "jobs", job_id)
    os.makedirs(job_dir, exist_ok=True)

    ref_path = None
    if payload.get("imageDataUrl"):
        ref_path = os.path.join(ROOT, "uploads", job_id + ".png")
        try:
            if save_data_url(payload["imageDataUrl"], ref_path):
                brand["has_ref"] = True
            else:
                ref_path = None
        except Exception:
            ref_path = None

    job["total"] = len(angles)
    for i, angle in enumerate(angles):
        if job.get("cancelled"):
            break
        job["current"] = i + 1
        job["stage"] = f"第 {i + 1} 張：{angle.get('title', '')}"
        prompt = build_prompt(angle, brand, product, audience)
        out = os.path.join(job_dir, f"{i + 1:02d}-{safe_name(angle.get('title'), 'ad')}.png")
        cmd = ["de", "image", prompt, "--task", "edit" if ref_path else "poster", "-r", "1:1", "-o", out]
        if ref_path:
            cmd += ["-i", ref_path]
        item = {"index": i, "title": angle.get("title", ""), "subtitle": angle.get("subtitle", ""),
                "post": angle.get("post", ""), "cta": angle.get("cta", ""), "prompt": prompt,
                "status": "running", "image": None, "error": None}
        with LOCK:
            job["results"][i] = item
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=420)
            data = None
            for line in (proc.stdout or "").splitlines():
                line = line.strip()
                if line.startswith("{"):
                    try:
                        data = json.loads(line)
                    except Exception:
                        pass
            if not data or not data.get("ok"):
                item["status"] = "error"
                item["error"] = (proc.stderr or proc.stdout or "render failed").strip()[:300]
            else:
                item["status"] = "done"
                item["image"] = f"/img/{job_id}/{os.path.basename(data['local_path'])}"
                try:
                    from PIL import Image
                    p = data["local_path"]
                    im = Image.open(p).convert("RGB")
                    if im.size != (1080, 1080):
                        im = im.resize((1080, 1080), Image.LANCZOS)
                        im.save(p)
                except Exception:
                    pass
        except subprocess.TimeoutExpired:
            item["status"] = "error"
            item["error"] = "render timeout"
        except Exception as e:
            item["status"] = "error"
            item["error"] = str(e)[:300]
        with LOCK:
            job["results"][i] = item

    job["status"] = "done"
    job["stage"] = "完成"


class Handler(BaseHTTPRequestHandler):
    server_version = "AdStudio/1.0"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            with open(os.path.join(ROOT, "static", "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path.startswith("/img/"):
            parts = path.strip("/").split("/")
            if len(parts) == 3:
                fp = os.path.join(ROOT, "jobs", parts[1], os.path.basename(parts[2]))
                if os.path.isfile(fp):
                    with open(fp, "rb") as f:
                        return self._send(200, f.read(), "image/png")
            return self._send(404, {"error": "not found"})
        if path == "/api/orders":
            rows = []
            for jid, job in JOBS.items():
                rows.append({"id": jid, "status": job.get("status"), "stage": job.get("stage"),
                             "total": job.get("total"), "done": len(job.get("results") or {}),
                             "order": job.get("order")})
            rows.sort(key=lambda r: r["id"])
            return self._send(200, {"count": len(rows), "orders": rows})
        if path.startswith("/api/order/"):
            oid = path.rsplit("/", 1)[-1]
            job = JOBS.get(oid)
            if not job:
                return self._send(404, {"error": "no such order"})
            return self._send(200, job)
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith("/api/deliver/"):
            oid = path.rsplit("/", 1)[-1]
            job = JOBS.get(oid)
            if not job:
                return self._send(404, {"error": "no such order"})
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except Exception as e:
                return self._send(400, {"error": str(e)})
            job_dir = os.path.join(ROOT, "jobs", oid)
            os.makedirs(job_dir, exist_ok=True)
            for it in data.get("items", []):
                i = int(it.get("index", 0))
                name = f"{i + 1:02d}-{safe_name(it.get('title'), 'ad')}.png"
                if it.get("imageDataUrl"):
                    try:
                        save_data_url(it["imageDataUrl"], os.path.join(job_dir, name))
                    except Exception:
                        continue
                job["results"][i] = {
                    "index": i, "title": it.get("title", ""), "subtitle": it.get("subtitle", ""),
                    "post": it.get("post", ""), "cta": it.get("cta", ""), "prompt": "",
                    "status": "done", "image": f"/img/{oid}/{name}", "error": None,
                }
            job["status"] = "done"
            job["stage"] = "完成"
            return self._send(200, {"ok": True})
        if path != "/api/order":
            return self._send(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception as e:
            return self._send(400, {"error": f"bad request: {e}"})
        oid = uuid.uuid4().hex[:10]
        summary = {k: payload.get(k) for k in ("product", "audience", "offer", "price", "priceOnImage")}
        summary["brand"] = payload.get("brand") or {}
        summary["angles"] = payload.get("angles") or []
        JOBS[oid] = {"id": oid, "status": "running", "stage": "排隊中", "current": 0,
                     "total": len(payload.get("angles", [])), "results": {}, "created": None,
                     "order": summary}
        threading.Thread(target=run_job, args=(oid, payload), daemon=True).start()
        return self._send(200, {"id": oid})


if __name__ == "__main__":
    os.makedirs(os.path.join(ROOT, "jobs"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "uploads"), exist_ok=True)
    print(f"listening on {PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
