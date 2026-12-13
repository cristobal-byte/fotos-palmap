#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fotos.palmap v4 — con almacenamiento en Cloudinary (fotos) y JSONBin (metadatos)
Las fotos y metadatos se guardan en servicios externos, por lo que el servidor
funciona en Railway (sin disco persistente).

Variables de entorno requeridas en Railway:
  ADMIN_PASSWORD   contrasena del admin
  CLOUDINARY_URL   cloudinary://api_key:api_secret@cloud_name
  JSONBIN_KEY      $2a$10$... (X-Master-Key de jsonbin.io)
  JSONBIN_BIN_ID   id del bin donde se guardan los metadatos

Variables opcionales:
  PORT             puerto (Railway lo pone automaticamente)
"""
import json, os, re, secrets, sys, time, urllib.parse, urllib.request, urllib.error, base64, hmac, hashlib
from http.server import HTTPServer, BaseHTTPRequestHandler

BASE       = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE, "static")
CFG_FILE   = os.path.join(BASE, "config.json")
# Fotos locales como fallback (desarrollo local)
FOTOS_DIR_LOCAL = os.path.join(BASE, "fotos")

# ── variables de entorno ─────────────────────────────────────────────────────
ADMIN_PASSWORD  = os.environ.get("ADMIN_PASSWORD", "palmap2026")
CLOUDINARY_URL  = os.environ.get("CLOUDINARY_URL", "")
JSONBIN_KEY     = os.environ.get("JSONBIN_KEY", "")
JSONBIN_BIN_ID  = os.environ.get("JSONBIN_BIN_ID", "")

# modo local: sin cloudinary ni jsonbin
LOCAL_MODE = not CLOUDINARY_URL or not JSONBIN_KEY

if LOCAL_MODE:
    FOTOS_DIR = FOTOS_DIR_LOCAL
    os.makedirs(FOTOS_DIR, exist_ok=True)
    META_FILE = os.path.join(BASE, "meta.json")
else:
    FOTOS_DIR = None
    META_FILE = None

# ── config donacion ───────────────────────────────────────────────────────────
DEFAULT_CFG = {
    "admin_password": ADMIN_PASSWORD,
    "puerto": 8080,
    "donacion": {
        "mensaje": "¿Te gustaron las fotos? Apoya la causa.",
        "cuenta_rut": "23.669.261-2",
        "banco": "BancoEstado",
        "mercado_pago": "",
        "email": ""
    }
}

def load_cfg():
    cfg = dict(DEFAULT_CFG)
    if os.path.exists(CFG_FILE or ""):
        try:
            with open(CFG_FILE, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    cfg["admin_password"] = ADMIN_PASSWORD
    return cfg

CFG = load_cfg()

# ── metadatos en memoria + JSONBin ────────────────────────────────────────────
DEFAULT_META = {"secciones": [], "eventos": [], "fotos_meta": {}}

def _jsonbin_get():
    if not JSONBIN_KEY or not JSONBIN_BIN_ID:
        return None
    try:
        req = urllib.request.Request(
            "https://api.jsonbin.io/v3/b/%s/latest" % JSONBIN_BIN_ID,
            headers={"X-Master-Key": JSONBIN_KEY}
        )
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read())["record"]
    except Exception as e:
        sys.stderr.write("JSONBin GET error: %s\n" % e)
        return None

def _jsonbin_put(data):
    if not JSONBIN_KEY or not JSONBIN_BIN_ID:
        return False
    try:
        body = json.dumps(data, ensure_ascii=False).encode()
        req = urllib.request.Request(
            "https://api.jsonbin.io/v3/b/%s" % JSONBIN_BIN_ID,
            data=body, method="PUT",
            headers={"X-Master-Key": JSONBIN_KEY, "Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=8):
            return True
    except Exception as e:
        sys.stderr.write("JSONBin PUT error: %s\n" % e)
        return False

def load_meta():
    # 1. intentar leer de archivo local (modo dev)
    if LOCAL_MODE and META_FILE and os.path.exists(META_FILE):
        try:
            with open(META_FILE, encoding="utf-8") as f:
                data = json.load(f)
                for k, v in DEFAULT_META.items():
                    if k not in data:
                        data[k] = type(v)()
                return data
        except Exception:
            pass
    # 2. intentar leer de JSONBin (modo Railway)
    if not LOCAL_MODE:
        data = _jsonbin_get()
        if data:
            for k, v in DEFAULT_META.items():
                if k not in data:
                    data[k] = type(v)()
            return data
    return {k: type(v)() for k, v in DEFAULT_META.items()}

def save_meta(meta):
    if LOCAL_MODE and META_FILE:
        try:
            with open(META_FILE, "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)
        except Exception as e:
            sys.stderr.write("save_meta local error: %s\n" % e)
    else:
        _jsonbin_put(meta)

META = load_meta()

# ── Cloudinary ────────────────────────────────────────────────────────────────
def _parse_cloudinary_url(url):
    # cloudinary://api_key:api_secret@cloud_name
    m = re.match(r'cloudinary://([^:]+):([^@]+)@(.+)', url)
    if not m:
        return None, None, None
    return m.group(1), m.group(2), m.group(3)

def cloudinary_upload(file_bytes, filename):
    api_key, api_secret, cloud_name = _parse_cloudinary_url(CLOUDINARY_URL)
    if not api_key:
        return None
    ts        = str(int(time.time()))
    folder    = "fotospalmap"
    pub_id    = folder + "/" + re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(filename)[0])[:60] + "_" + ts
    to_sign   = "public_id=%s&timestamp=%s" % (pub_id, ts)
    signature = hmac.new(api_secret.encode(), to_sign.encode(), hashlib.sha1).hexdigest()
    # multipart manual
    boundary  = "----PalmapBoundary" + secrets.token_hex(8)
    body_parts = []
    for name, value in [("api_key", api_key), ("timestamp", ts),
                        ("public_id", pub_id), ("signature", signature)]:
        body_parts.append(("--" + boundary).encode())
        body_parts.append(('Content-Disposition: form-data; name="%s"' % name).encode())
        body_parts.append(b"")
        body_parts.append(value.encode())
    body_parts.append(("--" + boundary).encode())
    body_parts.append(('Content-Disposition: form-data; name="file"; filename="%s"' % filename).encode())
    body_parts.append(b"Content-Type: application/octet-stream")
    body_parts.append(b"")
    body_parts.append(file_bytes)
    body_parts.append(("--" + boundary + "--").encode())
    body = b"\r\n".join(body_parts)
    try:
        req = urllib.request.Request(
            "https://api.cloudinary.com/v1_1/%s/image/upload" % cloud_name,
            data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary}
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            result = json.loads(r.read())
            return result.get("secure_url")
    except Exception as e:
        sys.stderr.write("Cloudinary upload error: %s\n" % e)
        return None

def cloudinary_delete(public_id):
    api_key, api_secret, cloud_name = _parse_cloudinary_url(CLOUDINARY_URL)
    if not api_key:
        return
    ts        = str(int(time.time()))
    to_sign   = "public_id=%s&timestamp=%s" % (public_id, ts)
    signature = hmac.new(api_secret.encode(), to_sign.encode(), hashlib.sha1).hexdigest()
    body = json.dumps({"public_id": public_id, "api_key": api_key,
                       "timestamp": ts, "signature": signature}).encode()
    try:
        req = urllib.request.Request(
            "https://api.cloudinary.com/v1_1/%s/image/destroy" % cloud_name,
            data=body, method="POST",
            headers={"Content-Type": "application/json"}
        )
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        sys.stderr.write("Cloudinary delete error: %s\n" % e)

# ── sesiones ──────────────────────────────────────────────────────────────────
SESSIONS  = {}
SESSION_T = 48 * 3600

EXT_OK = {".jpg",".jpeg",".png",".gif",".webp",".bmp",".avif",".tiff",".heic"}
MIME   = {
    ".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",
    ".gif":"image/gif", ".webp":"image/webp", ".bmp":"image/bmp",
    ".avif":"image/avif",".tiff":"image/tiff",".heic":"image/heic",
    ".html":"text/html; charset=utf-8",".css":"text/css; charset=utf-8",
    ".js":"application/javascript; charset=utf-8",
    ".svg":"image/svg+xml",".ico":"image/x-icon",".json":"application/json",
}

# ── multipart parser ──────────────────────────────────────────────────────────
def parse_multipart(body, boundary):
    parts = {}
    delim = b"--" + boundary
    for chunk in body.split(delim):
        if chunk in (b"", b"--", b"--\r\n"):
            continue
        if chunk.startswith(b"\r\n"): chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):   chunk = chunk[:-2]
        if b"\r\n\r\n" not in chunk: continue
        hdr, content = chunk.split(b"\r\n\r\n", 1)
        hdr_str = hdr.decode("utf-8", errors="replace")
        m_name  = re.search(r'name="([^"]+)"', hdr_str)
        m_file  = re.search(r'filename="([^"]*)"', hdr_str)
        if not m_name: continue
        campo    = m_name.group(1)
        filename = m_file.group(1) if m_file else None
        parts[campo] = (filename, content if filename else content.decode("utf-8", errors="replace"))
    return parts

def new_id():
    return secrets.token_hex(6)

# ── handler ───────────────────────────────────────────────────────────────────
class H(BaseHTTPRequestHandler):
    server_version = "palmap/4.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.address_string(), fmt % args))

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self, limit=120*1024*1024):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(min(n, limit))

    def is_admin(self):
        for part in self.headers.get("Cookie","").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "palmap_session" and SESSIONS.get(v, 0) > time.time():
                return True
        return False

    def set_session_cookie(self, token):
        self.send_header("Set-Cookie",
            "palmap_session=%s; Path=/; HttpOnly; SameSite=Lax; Secure" % token)

    # ── GET ───────────────────────────────────────────────────────────────────
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path   = parsed.path
        qs     = urllib.parse.parse_qs(parsed.query)

        if path == "/":
            return self.serve_file(os.path.join(STATIC_DIR, "index.html"))
        if path == "/admin":
            return self.serve_file(os.path.join(STATIC_DIR, "admin.html"))

        # fotos (todas)
        if path == "/api/fotos":
            if LOCAL_MODE:
                fotos = sorted(
                    [f for f in os.listdir(FOTOS_DIR)
                     if os.path.splitext(f)[1].lower() in EXT_OK],
                    key=lambda f: os.path.getmtime(os.path.join(FOTOS_DIR, f)),
                    reverse=True
                )
                result = []
                for f in fotos:
                    m = META["fotos_meta"].get(f, {})
                    result.append({"nombre": f, "evento_id": m.get("evento_id",""),
                                   "numero": m.get("numero_camiseta",""), "url": "/foto/"+f})
            else:
                # cloudinary: las fotos estan en fotos_meta con su URL
                result = []
                for fname, m in META["fotos_meta"].items():
                    result.append({"nombre": fname, "evento_id": m.get("evento_id",""),
                                   "numero": m.get("numero_camiseta",""),
                                   "url": m.get("url","")})
                result.sort(key=lambda x: x.get("nombre",""), reverse=True)
            return self.send_json({"ok": True, "fotos": result})

        # secciones
        if path == "/api/secciones":
            return self.send_json({"ok": True,
                "secciones": sorted(META["secciones"], key=lambda s: s.get("orden",0))})

        # eventos
        if path == "/api/eventos":
            sec_id = (qs.get("seccion") or [""])[0]
            evs = META["eventos"]
            if sec_id:
                evs = [e for e in evs if e["seccion_id"] == sec_id]
            evs = sorted(evs, key=lambda e: e.get("fecha",""), reverse=True)
            return self.send_json({"ok": True, "eventos": evs})

        # fotos de un evento
        if path == "/api/fotos-evento":
            ev_id  = (qs.get("evento") or [""])[0]
            numero = (qs.get("numero") or [""])[0]
            result = []
            for fname, m in META["fotos_meta"].items():
                if m.get("evento_id") != ev_id:
                    continue
                if numero and str(m.get("numero_camiseta","")) != numero:
                    continue
                url = m.get("url","") if not LOCAL_MODE else "/foto/"+fname
                if LOCAL_MODE and not os.path.isfile(os.path.join(FOTOS_DIR, fname)):
                    continue
                result.append({"nombre": fname, "numero": m.get("numero_camiseta",""), "url": url})
            return self.send_json({"ok": True, "fotos": result})

        # servir imagen (solo local)
        if path.startswith("/foto/"):
            if LOCAL_MODE:
                name = os.path.basename(urllib.parse.unquote(path[6:]))
                return self.serve_file(os.path.join(FOTOS_DIR, name),
                                       download="dl" in parsed.query)
            return self.send_error(404, "Usar URL directa de Cloudinary")

        if path == "/api/config":
            return self.send_json({"ok": True, "donacion": CFG["donacion"]})

        if path == "/api/es-admin":
            return self.send_json({"ok": True, "admin": self.is_admin()})

        # estáticos
        rel  = os.path.normpath(path).lstrip("/")
        dest = os.path.join(STATIC_DIR, rel)
        if os.path.isfile(dest):
            return self.serve_file(dest)

        self.send_error(404, "No encontrado")

    # ── POST ──────────────────────────────────────────────────────────────────
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/login":
            body = urllib.parse.parse_qs(self.read_body().decode("utf-8", errors="replace"))
            pwd  = (body.get("password") or [""])[0]
            if pwd == ADMIN_PASSWORD:
                token = secrets.token_urlsafe(40)
                SESSIONS[token] = time.time() + SESSION_T
                self.send_response(200)
                self.set_session_cookie(token)
                self.send_header("Content-Type","application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'{"ok":true,"admin":true}')
            else:
                self.send_json({"ok":False,"error":"Contrasena incorrecta"},401)
            return

        if path == "/api/logout":
            for part in self.headers.get("Cookie","").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "palmap_session": SESSIONS.pop(v, None)
            self.send_response(200)
            self.send_header("Set-Cookie","palmap_session=; Path=/; Max-Age=0")
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return

        if path == "/api/subir":
            body = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"Solo el admin puede subir"},403)
            ctype = self.headers.get("Content-Type","")
            m = re.search(r'boundary="?([^";]+)"?', ctype)
            if not m:
                return self.send_json({"ok":False,"error":"Formato invalido"},400)
            partes  = parse_multipart(body, m.group(1).encode())
            ev_id   = ""
            if "evento_id" in partes:
                _, val = partes["evento_id"]
                ev_id = str(val).strip()
            subidas = []
            for campo, (filename, content) in partes.items():
                if not campo.startswith("foto") or not filename: continue
                ext = os.path.splitext(filename)[1].lower()
                if ext not in EXT_OK: continue
                base  = re.sub(r"[^A-Za-z0-9_.-]","_",os.path.splitext(filename)[0])[:60]
                fname = "%s_%d%s" % (base, int(time.time()*1000), ext)
                if LOCAL_MODE:
                    while os.path.exists(os.path.join(FOTOS_DIR, fname)):
                        fname = "x" + fname
                    with open(os.path.join(FOTOS_DIR, fname), "wb") as f:
                        f.write(content)
                    url = "/foto/" + fname
                else:
                    url = cloudinary_upload(content, fname)
                    if not url:
                        continue
                META["fotos_meta"][fname] = {"evento_id": ev_id, "numero_camiseta": "", "url": url}
                save_meta(META)
                subidas.append(fname)
            if not subidas:
                return self.send_json({"ok":False,"error":"Sin archivos validos"},400)
            return self.send_json({"ok":True,"subidas":subidas})

        if path == "/api/eliminar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try: data = json.loads(raw.decode("utf-8") or "{}")
            except: data = {}
            nombre = os.path.basename(data.get("foto",""))
            if LOCAL_MODE:
                fpath = os.path.join(FOTOS_DIR, nombre)
                if nombre and os.path.isfile(fpath): os.remove(fpath)
            META["fotos_meta"].pop(nombre, None)
            save_meta(META)
            return self.send_json({"ok":True})

        if path == "/api/foto/etiquetar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try: data = json.loads(raw.decode("utf-8") or "{}")
            except: data = {}
            foto = os.path.basename(data.get("foto",""))
            if not foto:
                return self.send_json({"ok":False,"error":"Foto requerida"},400)
            if foto not in META["fotos_meta"]:
                META["fotos_meta"][foto] = {}
            if "evento_id" in data:        META["fotos_meta"][foto]["evento_id"] = data["evento_id"]
            if "numero_camiseta" in data:  META["fotos_meta"][foto]["numero_camiseta"] = str(data["numero_camiseta"])
            save_meta(META)
            return self.send_json({"ok":True})

        # secciones
        if path == "/api/seccion/crear":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try: data = json.loads(raw.decode("utf-8") or "{}")
            except: data = {}
            nombre = data.get("nombre","").strip()
            if not nombre:
                return self.send_json({"ok":False,"error":"Nombre requerido"},400)
            sec = {"id":new_id(),"nombre":nombre,"icono":data.get("icono","📁"),"orden":len(META["secciones"])}
            META["secciones"].append(sec)
            save_meta(META)
            return self.send_json({"ok":True,"seccion":sec})

        if path == "/api/seccion/borrar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try: data = json.loads(raw.decode("utf-8") or "{}")
            except: data = {}
            sid = data.get("id","")
            META["secciones"] = [s for s in META["secciones"] if s["id"] != sid]
            META["eventos"]   = [e for e in META["eventos"]   if e["seccion_id"] != sid]
            save_meta(META)
            return self.send_json({"ok":True})

        # eventos
        if path == "/api/evento/crear":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try: data = json.loads(raw.decode("utf-8") or "{}")
            except: data = {}
            nombre = data.get("nombre","").strip()
            sec_id = data.get("seccion_id","").strip()
            if not nombre or not sec_id:
                return self.send_json({"ok":False,"error":"Nombre y seccion requeridos"},400)
            ev = {"id":new_id(),"seccion_id":sec_id,"nombre":nombre,
                  "fecha":data.get("fecha",""),"descripcion":data.get("descripcion","")}
            META["eventos"].append(ev)
            save_meta(META)
            return self.send_json({"ok":True,"evento":ev})

        if path == "/api/evento/borrar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try: data = json.loads(raw.decode("utf-8") or "{}")
            except: data = {}
            eid = data.get("id","")
            META["eventos"] = [e for e in META["eventos"] if e["id"] != eid]
            for f in META["fotos_meta"]:
                if META["fotos_meta"][f].get("evento_id") == eid:
                    META["fotos_meta"][f]["evento_id"] = ""
            save_meta(META)
            return self.send_json({"ok":True})

        self.send_error(404)

    # ── serve_file ────────────────────────────────────────────────────────────
    def serve_file(self, path, download=False):
        ext  = os.path.splitext(path)[1].lower()
        mime = MIME.get(ext, "application/octet-stream")
        try:
            with open(path, "rb") as f: data = f.read()
        except OSError:
            return self.send_error(404, "No encontrado")
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        if download:
            self.send_header("Content-Disposition",
                'attachment; filename="%s"' % os.path.basename(path))
        self.end_headers()
        self.wfile.write(data)


def main():
    if LOCAL_MODE:
        os.makedirs(FOTOS_DIR, exist_ok=True)
    puerto = int(os.environ.get("PORT",
                 sys.argv[1] if len(sys.argv) > 1
                 else CFG.get("puerto", 8080)))
    srv = HTTPServer(("0.0.0.0", puerto), H)
    modo = "LOCAL" if LOCAL_MODE else "RAILWAY (Cloudinary+JSONBin)"
    print("="*52)
    print("  fotos.palmap v4  —  puerto %d  —  %s" % (puerto, modo))
    print("="*52)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nDetenido.")

if __name__ == "__main__":
    main()
