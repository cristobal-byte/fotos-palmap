#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fotos.palmap  —  servidor principal

Rutas publicas:
  GET  /                    galeria / inicio
  GET  /admin               panel admin
  GET  /api/fotos           lista todas las fotos
  GET  /api/secciones       lista de secciones
  GET  /api/eventos         lista de eventos  (?seccion=id)
  GET  /api/fotos-evento    fotos de un evento (?evento=id)
  GET  /foto/<name>         sirve imagen  (?dl)
  GET  /api/config          config donacion
  GET  /api/es-admin

Rutas admin (requieren sesion):
  POST /api/login
  POST /api/logout
  POST /api/subir           subir fotos (campo: foto0..N, evento_id opcional)
  POST /api/eliminar        eliminar foto
  POST /api/seccion/crear   {nombre, icono}
  POST /api/seccion/editar  {id, nombre, icono}
  POST /api/seccion/borrar  {id}
  POST /api/evento/crear    {seccion_id, nombre, fecha, descripcion}
  POST /api/evento/editar   {id, seccion_id, nombre, fecha, descripcion}
  POST /api/evento/borrar   {id}
  POST /api/foto/etiquetar  {foto, evento_id, numero_camiseta}
"""
import json, os, re, secrets, sys, time, urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler

BASE       = os.path.dirname(os.path.abspath(__file__))
FOTOS_DIR  = os.environ.get("FOTOS_DIR", os.path.join(BASE, "fotos"))
STATIC_DIR = os.path.join(BASE, "static")
CFG_FILE   = os.path.join(BASE, "config.json")
META_FILE  = os.path.join(BASE, "meta.json")   # secciones, eventos, etiquetas

# ── config ──────────────────────────────────────────────────────────────────
DEFAULT_CFG = {
    "admin_password": "palmap2026",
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
    if os.path.exists(CFG_FILE):
        try:
            with open(CFG_FILE, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    else:
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    return cfg

CFG = load_cfg()

# ── metadata (secciones / eventos / etiquetas de fotos) ─────────────────────
DEFAULT_META = {
    "secciones": [],   # [{id, nombre, icono, orden}]
    "eventos":   [],   # [{id, seccion_id, nombre, fecha, descripcion}]
    "fotos_meta":{}    # {filename: {evento_id, numero_camiseta}}
}

def load_meta():
    if os.path.exists(META_FILE):
        try:
            with open(META_FILE, encoding="utf-8") as f:
                data = json.load(f)
                # rellenar claves que falten
                for k, v in DEFAULT_META.items():
                    if k not in data:
                        data[k] = type(v)()
                return data
        except Exception:
            pass
    return {k: (type(v))() for k, v in DEFAULT_META.items()}

def save_meta(meta):
    with open(META_FILE, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

META = load_meta()

# ── sesiones ─────────────────────────────────────────────────────────────────
SESSIONS  = {}
SESSION_T = 48 * 3600

EXT_OK = {".jpg",".jpeg",".png",".gif",".webp",".bmp",".avif",".tiff",".heic"}
MIME   = {
    ".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",
    ".gif":"image/gif", ".webp":"image/webp", ".bmp":"image/bmp",
    ".avif":"image/avif",".tiff":"image/tiff",".heic":"image/heic",
    ".html":"text/html; charset=utf-8",
    ".css":"text/css; charset=utf-8",
    ".js":"application/javascript; charset=utf-8",
    ".svg":"image/svg+xml",".ico":"image/x-icon",".json":"application/json",
}

# ── multipart parser ─────────────────────────────────────────────────────────
def parse_multipart(body, boundary):
    parts = {}
    delim = b"--" + boundary
    for chunk in body.split(delim):
        if chunk in (b"", b"--", b"--\r\n"):
            continue
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        if b"\r\n\r\n" not in chunk:
            continue
        hdr, content = chunk.split(b"\r\n\r\n", 1)
        hdr_str = hdr.decode("utf-8", errors="replace")
        m_name  = re.search(r'name="([^"]+)"', hdr_str)
        m_file  = re.search(r'filename="([^"]*)"', hdr_str)
        if not m_name:
            continue
        campo    = m_name.group(1)
        filename = m_file.group(1) if m_file else None
        parts[campo] = (filename, content if filename else content.decode("utf-8", errors="replace"))
    return parts

def new_id():
    return secrets.token_hex(6)

# ── handler ───────────────────────────────────────────────────────────────────
class H(BaseHTTPRequestHandler):
    server_version = "palmap/3.0"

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

    def read_json(self):
        try:
            return json.loads(self.read_body().decode("utf-8") or "{}")
        except Exception:
            return {}

    def is_admin(self):
        for part in self.headers.get("Cookie","").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "palmap_session" and SESSIONS.get(v, 0) > time.time():
                return True
        return False

    def set_session_cookie(self, token):
        self.send_header("Set-Cookie",
            "palmap_session=%s; Path=/; HttpOnly; SameSite=Lax; Secure" % token)

    # ── GET ──────────────────────────────────────────────────────────────────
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
            fotos = sorted(
                [f for f in os.listdir(FOTOS_DIR)
                 if os.path.splitext(f)[1].lower() in EXT_OK],
                key=lambda f: os.path.getmtime(os.path.join(FOTOS_DIR, f)),
                reverse=True
            )
            # adjuntar metadatos
            result = []
            for f in fotos:
                m = META["fotos_meta"].get(f, {})
                result.append({"nombre": f, "evento_id": m.get("evento_id",""),
                                "numero": m.get("numero_camiseta","")})
            return self.send_json({"ok": True, "fotos": result})

        # secciones
        if path == "/api/secciones":
            return self.send_json({"ok": True,
                "secciones": sorted(META["secciones"], key=lambda s: s.get("orden",0))})

        # eventos (todos o filtrados por seccion)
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
                if m.get("evento_id") == ev_id:
                    if numero and str(m.get("numero_camiseta","")) != numero:
                        continue
                    if os.path.isfile(os.path.join(FOTOS_DIR, fname)):
                        result.append({"nombre": fname,
                                       "numero": m.get("numero_camiseta","")})
            return self.send_json({"ok": True, "fotos": result})

        # servir imagen
        if path.startswith("/foto/"):
            name = os.path.basename(urllib.parse.unquote(path[6:]))
            return self.serve_file(os.path.join(FOTOS_DIR, name),
                                   download="dl" in parsed.query)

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

    # ── POST ─────────────────────────────────────────────────────────────────
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path

        # login
        if path == "/api/login":
            body = urllib.parse.parse_qs(self.read_body().decode("utf-8", errors="replace"))
            pwd  = (body.get("password") or [""])[0]
            if pwd == CFG["admin_password"]:
                token = secrets.token_urlsafe(40)
                SESSIONS[token] = time.time() + SESSION_T
                self.send_response(200)
                self.set_session_cookie(token)
                self.send_header("Content-Type","application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'{"ok":true,"admin":true}')
            else:
                self.send_json({"ok":False,"error":"Contraseña incorrecta"},401)
            return

        # logout
        if path == "/api/logout":
            for part in self.headers.get("Cookie","").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "palmap_session":
                    SESSIONS.pop(v, None)
            self.send_response(200)
            self.send_header("Set-Cookie","palmap_session=; Path=/; Max-Age=0")
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return

        # subir fotos
        if path == "/api/subir":
            body = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"Solo el admin puede subir"},403)
            ctype = self.headers.get("Content-Type","")
            m = re.search(r'boundary="?([^";]+)"?', ctype)
            if not m:
                return self.send_json({"ok":False,"error":"Formato inválido"},400)
            partes  = parse_multipart(body, m.group(1).encode())
            ev_id   = ""
            if "evento_id" in partes:
                _, val = partes["evento_id"]
                ev_id = str(val).strip()
            subidas = []
            for campo, (filename, content) in partes.items():
                if not campo.startswith("foto") or not filename:
                    continue
                ext = os.path.splitext(filename)[1].lower()
                if ext not in EXT_OK:
                    continue
                base  = re.sub(r"[^A-Za-z0-9_.-]","_",os.path.splitext(filename)[0])[:60]
                fname = "%s_%d%s" % (base, int(time.time()*1000), ext)
                while os.path.exists(os.path.join(FOTOS_DIR, fname)):
                    fname = "x" + fname
                with open(os.path.join(FOTOS_DIR, fname), "wb") as f:
                    f.write(content)
                if ev_id:
                    META["fotos_meta"][fname] = {"evento_id": ev_id, "numero_camiseta": ""}
                    save_meta(META)
                subidas.append(fname)
            if not subidas:
                return self.send_json({"ok":False,"error":"Sin archivos válidos"},400)
            return self.send_json({"ok":True,"subidas":subidas})

        # eliminar foto
        if path == "/api/eliminar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            name  = os.path.basename(data.get("foto",""))
            fpath = os.path.join(FOTOS_DIR, name)
            if name and os.path.isfile(fpath):
                os.remove(fpath)
                META["fotos_meta"].pop(name, None)
                save_meta(META)
                return self.send_json({"ok":True})
            return self.send_json({"ok":False,"error":"Foto no encontrada"},404)

        # etiquetar foto
        if path == "/api/foto/etiquetar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            foto = os.path.basename(data.get("foto",""))
            if not foto:
                return self.send_json({"ok":False,"error":"Foto requerida"},400)
            if foto not in META["fotos_meta"]:
                META["fotos_meta"][foto] = {}
            if "evento_id" in data:
                META["fotos_meta"][foto]["evento_id"] = data["evento_id"]
            if "numero_camiseta" in data:
                META["fotos_meta"][foto]["numero_camiseta"] = str(data["numero_camiseta"])
            save_meta(META)
            return self.send_json({"ok":True})

        # ── secciones ────────────────────────────────────────────────────────
        if path == "/api/seccion/crear":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            nombre = data.get("nombre","").strip()
            if not nombre:
                return self.send_json({"ok":False,"error":"Nombre requerido"},400)
            sec = {
                "id":     new_id(),
                "nombre": nombre,
                "icono":  data.get("icono","📁"),
                "orden":  len(META["secciones"])
            }
            META["secciones"].append(sec)
            save_meta(META)
            return self.send_json({"ok":True,"seccion":sec})

        if path == "/api/seccion/editar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            sid = data.get("id","")
            for s in META["secciones"]:
                if s["id"] == sid:
                    if "nombre" in data: s["nombre"] = data["nombre"].strip()
                    if "icono"  in data: s["icono"]  = data["icono"]
                    save_meta(META)
                    return self.send_json({"ok":True,"seccion":s})
            return self.send_json({"ok":False,"error":"Sección no encontrada"},404)

        if path == "/api/seccion/borrar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            sid = data.get("id","")
            META["secciones"] = [s for s in META["secciones"] if s["id"] != sid]
            META["eventos"]   = [e for e in META["eventos"]   if e["seccion_id"] != sid]
            save_meta(META)
            return self.send_json({"ok":True})

        # ── eventos ──────────────────────────────────────────────────────────
        if path == "/api/evento/crear":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            nombre = data.get("nombre","").strip()
            sec_id = data.get("seccion_id","").strip()
            if not nombre or not sec_id:
                return self.send_json({"ok":False,"error":"Nombre y sección requeridos"},400)
            ev = {
                "id":          new_id(),
                "seccion_id":  sec_id,
                "nombre":      nombre,
                "fecha":       data.get("fecha",""),
                "descripcion": data.get("descripcion","")
            }
            META["eventos"].append(ev)
            save_meta(META)
            return self.send_json({"ok":True,"evento":ev})

        if path == "/api/evento/editar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            eid = data.get("id","")
            for e in META["eventos"]:
                if e["id"] == eid:
                    for k in ("nombre","fecha","descripcion","seccion_id"):
                        if k in data: e[k] = data[k]
                    save_meta(META)
                    return self.send_json({"ok":True,"evento":e})
            return self.send_json({"ok":False,"error":"Evento no encontrado"},404)

        if path == "/api/evento/borrar":
            raw = self.read_body()
            if not self.is_admin():
                return self.send_json({"ok":False,"error":"No autorizado"},403)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                data = {}
            eid = data.get("id","")
            META["eventos"] = [e for e in META["eventos"] if e["id"] != eid]
            # quitar evento de fotos
            for f in META["fotos_meta"]:
                if META["fotos_meta"][f].get("evento_id") == eid:
                    META["fotos_meta"][f]["evento_id"] = ""
            save_meta(META)
            return self.send_json({"ok":True})

        self.send_error(404)

    # ── serve_file ───────────────────────────────────────────────────────────
    def serve_file(self, path, download=False):
        ext  = os.path.splitext(path)[1].lower()
        mime = MIME.get(ext, "application/octet-stream")
        try:
            with open(path, "rb") as f:
                data = f.read()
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
    os.makedirs(FOTOS_DIR, exist_ok=True)
    puerto = int(os.environ.get("PORT",
                 sys.argv[1] if len(sys.argv) > 1
                 else CFG.get("puerto", 8080)))
    srv = HTTPServer(("0.0.0.0", puerto), H)
    print("="*52)
    print("  fotos.palmap v3  —  puerto %d" % puerto)
    print("  Admin:  /admin   Pass: %s" % CFG["admin_password"])
    print("="*52)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nDetenido.")

if __name__ == "__main__":
    main()
