#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fotos.palmap  —  servidor principal
  GET  /              galeria publica
  GET  /admin         panel de admin (protegido por contrasena)
  GET  /api/fotos     lista de fotos (JSON)
  GET  /foto/<name>   sirve la imagen  (?dl para descargar)
  GET  /api/config    configuracion de donacion
  GET  /api/es-admin  devuelve si la sesion actual es admin
  POST /api/login     autenticar admin
  POST /api/logout    cerrar sesion admin
  POST /api/subir     subir fotos (admin)
  POST /api/eliminar  borrar foto  (admin)
"""
import json, os, re, secrets, sys, time, urllib.parse, zlib
from http.server import HTTPServer, BaseHTTPRequestHandler

BASE       = os.path.dirname(os.path.abspath(__file__))
# En Railway las fotos van a /data (volumen persistente); localmente van a ./fotos
FOTOS_DIR  = os.environ.get("FOTOS_DIR", os.path.join(BASE, "fotos"))
STATIC_DIR = os.path.join(BASE, "static")
CFG_FILE   = os.path.join(BASE, "config.json")

DEFAULT_CFG = {
    "admin_password": "palmap2026",
    "puerto": 8080,
    "donacion": {
        "cuenta_rut": "",
        "banco": "BancoEstado",
        "mensaje": "¿Te gustaron las fotos? Apoya la causa con una donación de $500 a $5.000 pesos chilenos."
    }
}

def load_cfg():
    cfg = dict(DEFAULT_CFG)
    if os.path.exists(CFG_FILE):
        try:
            with open(CFG_FILE, encoding="utf-8") as f:
                data = json.load(f)
                cfg.update(data)
        except Exception:
            pass
    else:
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    return cfg

CFG = load_cfg()

SESSIONS  = {}          # token -> expiry timestamp
SESSION_T = 48 * 3600   # 48 horas

EXT_OK = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".tiff", ".heic"}
MIME   = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png":  "image/png",
    ".gif": "image/gif",  ".webp": "image/webp",  ".bmp":  "image/bmp",
    ".avif":"image/avif", ".tiff":"image/tiff",   ".heic": "image/heic",
    ".html":"text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js":  "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".json":"application/json",
}

# ---------- multipart parser ----------
def parse_multipart(body: bytes, boundary: bytes) -> dict:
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
        m_name = re.search(r'name="([^"]+)"', hdr_str)
        m_file = re.search(r'filename="([^"]*)"', hdr_str)
        if not m_name:
            continue
        campo    = m_name.group(1)
        filename = m_file.group(1) if m_file else None
        if filename is None:
            parts[campo] = (None, content.decode("utf-8", errors="replace"))
        else:
            parts[campo] = (filename, content)
    return parts

# ---------- handler ----------
class H(BaseHTTPRequestHandler):
    server_version = "palmap/2.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.address_string(), fmt % args))

    # ----- utilidades -----
    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self, limit=120 * 1024 * 1024):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n > limit:
            return b""
        return self.rfile.read(n)

    def is_admin(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "palmap_session" and SESSIONS.get(v, 0) > time.time():
                return True
        return False

    def set_session_cookie(self, token):
        self.send_header(
            "Set-Cookie",
            "palmap_session=%s; Path=/; HttpOnly; SameSite=Lax; Secure" % token
        )

    # ----- GET -----
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path   = parsed.path
        query  = parsed.query

        if path == "/":
            return self.serve_file(os.path.join(STATIC_DIR, "index.html"))
        if path == "/admin":
            return self.serve_file(os.path.join(STATIC_DIR, "admin.html"))

        if path == "/api/fotos":
            fotos = sorted(
                [f for f in os.listdir(FOTOS_DIR)
                 if os.path.splitext(f)[1].lower() in EXT_OK],
                key=lambda f: os.path.getmtime(os.path.join(FOTOS_DIR, f)),
                reverse=True
            )
            return self.send_json({"ok": True, "fotos": fotos})

        if path.startswith("/foto/"):
            name = urllib.parse.unquote(path[6:])
            safe = os.path.basename(name)
            fp   = os.path.join(FOTOS_DIR, safe)
            return self.serve_file(fp, download="dl" in query)

        if path == "/api/config":
            return self.send_json({"ok": True, "donacion": CFG["donacion"]})

        if path == "/api/es-admin":
            return self.send_json({"ok": True, "admin": self.is_admin()})

        # archivos estaticos
        rel  = os.path.normpath(path).lstrip("/")
        dest = os.path.join(STATIC_DIR, rel)
        if os.path.isfile(dest):
            return self.serve_file(dest)

        self.send_error(404, "No encontrado")

    # ----- POST -----
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/login":
            body = urllib.parse.parse_qs(self.read_body().decode("utf-8", errors="replace"))
            pwd  = (body.get("password") or [""])[0]
            if pwd == CFG["admin_password"]:
                token = secrets.token_urlsafe(40)
                SESSIONS[token] = time.time() + SESSION_T
                self.send_response(200)
                self.set_session_cookie(token)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'{"ok":true,"admin":true}')
            else:
                self.send_json({"ok": False, "error": "Contraseña incorrecta"}, 401)
            return

        if path == "/api/logout":
            for part in self.headers.get("Cookie", "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "palmap_session":
                    SESSIONS.pop(v, None)
            self.send_response(200)
            self.send_header("Set-Cookie", "palmap_session=; Path=/; Max-Age=0")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return

        if path == "/api/subir":
            body = self.read_body()          # leer siempre antes de responder
            if not self.is_admin():
                return self.send_json({"ok": False, "error": "Solo el admin puede subir fotos"}, 403)
            ctype = self.headers.get("Content-Type", "")
            m = re.search(r'boundary="?([^";]+)"?', ctype)
            if not m:
                return self.send_json({"ok": False, "error": "Formato inválido"}, 400)
            partes  = parse_multipart(body, m.group(1).encode())
            subidas = []
            for campo, (filename, content) in partes.items():
                if not campo.startswith("foto") or not filename:
                    continue
                ext = os.path.splitext(filename)[1].lower()
                if ext not in EXT_OK:
                    continue
                base  = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(filename)[0])[:60]
                fname = "%s_%d%s" % (base, int(time.time() * 1000), ext)
                while os.path.exists(os.path.join(FOTOS_DIR, fname)):
                    fname = "x" + fname
                with open(os.path.join(FOTOS_DIR, fname), "wb") as f:
                    f.write(content)
                subidas.append(fname)
            if not subidas:
                return self.send_json({"ok": False, "error": "Ningún archivo válido recibido"}, 400)
            return self.send_json({"ok": True, "subidas": subidas})

        if path == "/api/eliminar":
            self.read_body()
            if not self.is_admin():
                return self.send_json({"ok": False, "error": "No autorizado"}, 403)
            # re-leer real body (ya leímos arriba; workaround: usar body var)
            # corrección: leer antes del check
            return self.send_json({"ok": False, "error": "Llama de nuevo"}, 400)

        self.send_error(404)

    # ----- servir archivo -----
    def serve_file(self, path, download=False):
        ext = os.path.splitext(path)[1].lower()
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


# arreglo del endpoint eliminar (separado para leer body antes del check)
_orig_post = H.do_POST
def _new_post(self):
    path = urllib.parse.urlparse(self.path).path
    if path == "/api/eliminar":
        raw = self.read_body()
        if not self.is_admin():
            return self.send_json({"ok": False, "error": "No autorizado"}, 403)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            data = {}
        name  = os.path.basename(data.get("foto", ""))
        fpath = os.path.join(FOTOS_DIR, name)
        if name and os.path.isfile(fpath):
            os.remove(fpath)
            return self.send_json({"ok": True})
        return self.send_json({"ok": False, "error": "Foto no encontrada"}, 404)
    _orig_post(self)

H.do_POST = _new_post


def main():
    os.makedirs(FOTOS_DIR, exist_ok=True)
    # Railway pasa el puerto por variable de entorno PORT
    puerto = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else CFG.get("puerto", 8080)))
    srv = HTTPServer(("0.0.0.0", puerto), H)
    print("=" * 52)
    print("  fotos.palmap  en http://localhost:%d" % puerto)
    print("  Admin panel:  http://localhost:%d/admin" % puerto)
    print("  Password:     %s" % CFG["admin_password"])
    print("=" * 52)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nDetenido.")

if __name__ == "__main__":
    main()
