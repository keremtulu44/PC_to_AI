"""File / sandbox tools: read, write, list, info, mkdir, copy, move, delete, download."""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..errors import ToolError, invalid_arguments, not_found, permission_denied
from ..safety import as_bool, as_int, as_str, resolve_path, unique_path
from .registry import ToolDef

D_FILE_WRITE = (
    "Sandbox (veya izin verilen herhangi bir yol) içine dosya yazar. text metin içeriği içindir; "
    "base64 parametresi ikili içerik (resim, zip, exe...) içindir. overwrite=false ise var olan dosya "
    "ezilmez, benzersiz ad üretilir. Uzantı ne olursa olsun yazabilir."
)
D_FILE_READ = (
    "Bir dosyayı okur. mode='text' metin döndürür (encoding kestirimi utf-8 → latin-1); mode='base64' ikili içerik "
    "döndürür; mode='head' yalnızca ilk max_bytes kadarını metin olarak döndürür (büyük loglar için). "
    "Boş olmayan dosyalarda sha256 de döner."
)
D_FILE_LIST = "Bir dizini listeler: ad, tür (dosya/dizin), boyut, değişim zamanı. pattern ile glob filtresi ('*.log')."
D_FILE_INFO = "Dosya/dizin üst verisi: boyut, zaman damgaları, sha256, mime türü, var mı."
D_FILE_MKDIR = "Dizin oluşturur (iç içe; var olan dizin hata değildir)."
D_FILE_COPY = "Dosya kopyalar (dst dizin ise içine kopyalar)."
D_FILE_MOVE = "Dosya taşır/yeniden adlandırır."
D_FILE_DELETE = "Dosya siler. Dizin ise recursive=true olmadan silinmez."
D_FILE_DOWNLOAD = (
    "URL'den dosyayı sandbox'a indirir — uzantısı ne olursa olsun (zip, exe, pdf, bin...). "
    "url, headers (örn. Authorization), dest (sandbox'a göreli ad) ve timeout_s alır. "
    "Yönlendirmeler (redirect) en fazla 5 adım izlenir ve her adımda http/https dışı şemalar reddedilir; "
    "headers (Authorization gibi) yalnızca ilk istekte gönderilir, başka hosta sızmaz. "
    "Dönüş: kaydedilen yol, boyut, sha256, http durumu, içerik türü. Büyük dosyalarda config.files.max_download_mb uygulanır."
)
D_FILE_UPLOAD_TO = (
    "Sandbox'taki (veya verilen yoldaki) bir dosyayı HTTP PUT/POST ile uzak adrese gönderir "
    "(ör. ekran görüntüsünü bulut ajanına/panoya iletmek). method='PUT'|'POST', headers ile kimlik doğrulama verilebilir."
)


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _human(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    v = float(n)
    for u in units:
        if v < 1024 or u == units[-1]:
            return f"{v:.0f} {u}" if u == "B" else f"{v:.1f} {u}"
        v /= 1024
    return f"{n} B"


def register(reg, ctx):
    def _p(args, name="path", *, must_exist=False, default_name=None) -> Path:
        return resolve_path(args.get(name), ctx.sandbox, ctx.cfg.files.allow_outside_sandbox,
                            must_exist=must_exist, default_name=default_name)

    def file_write(args, _ctx):
        p = _p(args, default_name=None)
        if p.exists() and p.is_dir():
            raise invalid_arguments(f"{p} bir dizin; dosya yolu ver.")
        p.parent.mkdir(parents=True, exist_ok=True)
        b64 = args.get("base64")
        if b64 is not None:
            try:
                payload = base64.b64decode(str(b64))
            except Exception as exc:
                raise invalid_arguments(f"base64 çözülemedi: {exc}")
        else:
            text = as_str(args.get("text"), "text", allow_empty=True, max_len=50_000_000)
            payload = text.encode("utf-8")
        mode = "wb"
        overwrite = as_bool(args.get("overwrite"), True)
        target = p
        if not overwrite:
            if p.exists():
                target = unique_path(p)
        elif as_bool(args.get("backup"), False) and p.exists():
            shutil.copy2(p, p.with_suffix(p.suffix + ".bak"))
        with open(target, mode) as f:
            f.write(payload)
        return {"path": str(target), "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                "created": True}

    def file_read(args, _ctx):
        p = _p(args, must_exist=True)
        if p.is_dir():
            raise invalid_arguments(f"{p} bir dizin; file_list kullan.")
        mode = as_str(args.get("mode") or "text", "mode").lower()
        size = p.stat().st_size
        limit = int(ctx.cfg.files.max_read_mb) * 1024 * 1024
        if mode == "base64":
            if size > limit:
                raise permission_denied(f"Dosya çok büyük ({_human(size)}); base64 okuma sınırı {ctx.cfg.files.max_read_mb} MB.",
                                        "mode='head' ile başını oku ya da PowerShell ile parçala.")
            data = p.read_bytes()
            return {"path": str(p), "bytes": size, "sha256": hashlib.sha256(data).hexdigest(),
                    "base64": base64.b64encode(data).decode("ascii"), "mime": _mime(p)}
        if mode in ("head", "text"):
            max_bytes = as_int(args.get("max_bytes"), "max_bytes", lo=1, hi=limit, default=min(size, 2_000_000))
            with open(p, "rb") as f:
                data = f.read(max_bytes)
            encoding = args.get("encoding")
            text = None
            if encoding:
                text = data.decode(str(encoding), errors="replace")
            else:
                for enc in ("utf-8", "utf-8-sig", "latin-1"):
                    try:
                        text = data.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
                if text is None:
                    text = data.decode("utf-8", errors="replace")
            res = {"path": str(p), "bytes": size, "read_bytes": len(data),
                   "truncated": len(data) < size, "text": text}
            if size <= limit:
                res["sha256"] = _sha256_file(p)
            return res
        raise invalid_arguments("mode 'text', 'base64' ya da 'head' olabilir.")

    def file_list(args, _ctx):
        p = _p(args, must_exist=True)
        if not p.is_dir():
            raise invalid_arguments(f"{p} dizin değil.")
        pattern = args.get("pattern") or "*"
        limit = as_int(args.get("limit"), "limit", lo=1, hi=5000, default=500)
        entries = []
        try:
            items = sorted(p.glob(str(pattern)), key=lambda x: (not x.is_dir(), x.name.lower()))
        except Exception as exc:
            raise invalid_arguments(f"Glob deseni geçersiz: {pattern}: {exc}")
        for i, item in enumerate(items):
            if i >= limit:
                break
            try:
                st = item.stat()
                entries.append({
                    "name": item.name, "type": "dir" if item.is_dir() else "file",
                    "size": st.st_size, "size_human": _human(st.st_size),
                    "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                })
            except OSError as exc:
                entries.append({"name": item.name, "error": str(exc)})
        return {"dir": str(p), "pattern": pattern, "count": len(entries), "entries": entries,
                "truncated": len(items) > limit}

    def file_info(args, _ctx):
        raw = args.get("path")
        try:
            p = _p(args)
        except ToolError as te:
            if te.code == "permission_denied":
                raise
            raw = raw or ""
            return {"path": str(resolve_path(raw, ctx.sandbox, True, default_name=".")), "exists": False}
        if not p.exists():
            return {"path": str(p), "exists": False}
        st = p.stat()
        out = {"path": str(p), "exists": True, "type": "dir" if p.is_dir() else "file", "size": st.st_size,
               "size_human": _human(st.st_size),
               "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
               "ctime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_ctime))}
        if p.is_file():
            out["mime"] = _mime(p)
            if st.st_size <= 256 * 1024 * 1024:
                try:
                    out["sha256"] = _sha256_file(p)
                except OSError:
                    pass
        return out

    def file_mkdir(args, _ctx):
        p = _p(args)
        p.mkdir(parents=True, exist_ok=True)
        return {"path": str(p), "created": True}

    def file_copy(args, _ctx):
        src = _p(args, "src", must_exist=True)
        dst = _p(args, "dst")
        if dst.is_dir() or str(args.get("dst", "")).endswith(("/", "\\")):
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return {"src": str(src), "dst": str(dst), "bytes": dst.stat().st_size}

    def file_move(args, _ctx):
        src = _p(args, "src", must_exist=True)
        dst = _p(args, "dst")
        if dst.is_dir():
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return {"src": str(src), "dst": str(dst)}

    def file_delete(args, _ctx):
        p = _p(args, must_exist=True)
        recursive = as_bool(args.get("recursive"), False)
        if p.is_dir():
            if not recursive:
                raise invalid_arguments(f"{p} bir dizin; recursive=true vermeden silinmez.")
            shutil.rmtree(p)
        else:
            p.unlink()
        return {"deleted": str(p)}

    def file_download(args, _ctx):
        url = as_str(args.get("url"), "url", max_len=4096).strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise invalid_arguments("Yalnız http/https URL desteklenir.")
        allowed = ctx.cfg.files.allow_url_hosts
        if allowed and parsed.hostname not in allowed:
            raise permission_denied(f"Host izinli değil: {parsed.hostname}",
                                    f"İzinli hostlar: {', '.join(allowed)}")
        from ..safety import canonical
        dest_arg = args.get("dest") or args.get("path")
        if not dest_arg:
            name = os.path.basename(parsed.path) or f"download-{int(time.time())}"
            name = urllib.parse.unquote(name)
            dest_arg = name
        dest = resolve_path(str(dest_arg), ctx.sandbox, ctx.cfg.files.allow_outside_sandbox,
                            default_name="download.bin")
        if dest.is_dir():
            raise invalid_arguments("dest bir dizin; dosya adı ver.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not as_bool(args.get("overwrite"), True) and dest.exists():
            dest = unique_path(dest)
        headers = {"User-Agent": args.get("user_agent") or "pc-agent-host/1.0"}
        extra = args.get("headers")
        if isinstance(extra, dict):
            headers.update({str(k): str(v) for k, v in extra.items()})
        timeout_s = float(args.get("timeout_s") or ctx.cfg.files.download_timeout_s)
        max_bytes = int(ctx.cfg.files.max_download_mb) * 1024 * 1024
        class _LimitedRedirect(urllib.request.HTTPRedirectHandler):
            max_redirections = 5

            def redirect_request(self, req_, fp, code, msg, hdrs, newurl):  # noqa: N802
                scheme = urllib.parse.urlparse(newurl).scheme
                if scheme not in ("http", "https"):
                    raise permission_denied(f"Yönlendirme desteklenmeyen şemaya gidiyor: {scheme}", None, url=newurl)
                host = urllib.parse.urlparse(newurl).hostname
                if allowed and host not in allowed:
                    raise permission_denied(f"Yönlendirme izinsiz hosta gidiyor: {host}",
                                            f"İzinli hostlar: {', '.join(allowed)}")
                # never forward credentials to a different host
                if host != urllib.parse.urlparse(req_.full_url).hostname:
                    hdrs = {k: v for k, v in hdrs.items() if k.lower() != "authorization"}
                return super().redirect_request(req_, fp, code, msg, hdrs, newurl)

        opener = urllib.request.build_opener(_LimitedRedirect())
        req = urllib.request.Request(url, headers=headers, method="GET")
        h = hashlib.sha256()
        total = 0
        t0 = time.time()
        final_url = url
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                status = resp.status
                final_url = resp.geturl() or url
                ctype = resp.headers.get("Content-Type", "")
                clen = resp.headers.get("Content-Length")
                with open(dest, "wb") as f:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            f.close()
                            dest.unlink(missing_ok=True)
                            raise permission_denied(f"Dosya {ctx.cfg.files.max_download_mb} MB sınırını aştı.",
                                                    "config.files.max_download_mb değerini artır.")
                        f.write(chunk)
                        h.update(chunk)
        except urllib.error.HTTPError as exc:
            raise ToolError("http_error", f"İndirme başarısız: HTTP {exc.code} {exc.reason}",
                            "URL'yi ve kimlik doğrulama başlıklarını kontrol et.", {"url": url, "status": exc.code})
        except urllib.error.URLError as exc:
            raise ToolError("network_error", f"İndirme başarısız: {exc.reason}",
                            "Ağ bağlantısını/proxy'yi kontrol et.", {"url": url})
        expect_len = int(clen) if clen and clen.isdigit() else None
        return {"url": url, "final_url": final_url, "path": str(dest), "bytes": total, "sha256": h.hexdigest(),
                "http_status": status, "content_type": ctype, "content_length": expect_len,
                "complete": (expect_len is None or expect_len == total),
                "duration_s": round(time.time() - t0, 2)}

    def file_upload_to(args, _ctx):
        src = _p(args, "path", must_exist=True)
        url = as_str(args.get("url"), "url", max_len=4096)
        method = (args.get("method") or "PUT").upper()
        if method not in ("PUT", "POST"):
            raise invalid_arguments("method PUT ya da POST olmalı.")
        headers = {"User-Agent": "pc-agent-host/1.0",
                   "Content-Type": args.get("content_type") or _mime(src) or "application/octet-stream"}
        extra = args.get("headers")
        if isinstance(extra, dict):
            headers.update({str(k): str(v) for k, v in extra.items()})
        data = src.read_bytes()
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=float(args.get("timeout_s") or 120)) as resp:
                body = resp.read(4096).decode("utf-8", errors="replace")
                return {"url": url, "method": method, "http_status": resp.status, "bytes": len(data),
                        "duration_s": round(time.time() - t0, 2), "response": body[:2000]}
        except urllib.error.HTTPError as exc:
            raise ToolError("http_error", f"Gönderim başarısız: HTTP {exc.code} {exc.reason}",
                            None, {"url": url, "status": exc.code,
                                   "body": exc.read(2048).decode("utf-8", errors="replace")})

    reg.register(ToolDef("file_write", D_FILE_WRITE, {
        "type": "object",
        "properties": {"path": {"type": "string"},
                       "text": {"type": "string", "description": "Metin içerik (UTF-8)"},
                       "base64": {"type": "string", "description": "İkili içerik (base64)"},
                       "overwrite": {"type": "boolean", "description": "false ise benzersiz ad üretir"},
                       "backup": {"type": "boolean", "description": "true ise var olan dosyayı .bak olarak saklar"}},
        "required": ["path"],
    }, file_write, group="files"))

    reg.register(ToolDef("file_read", D_FILE_READ, {
        "type": "object",
        "properties": {"path": {"type": "string"},
                       "mode": {"type": "string", "enum": ["text", "base64", "head"]},
                       "max_bytes": {"type": "integer", "minimum": 1},
                       "encoding": {"type": "string"}},
        "required": ["path"],
    }, file_read, group="files", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("file_list", D_FILE_LIST, {
        "type": "object",
        "properties": {"path": {"type": "string"}, "pattern": {"type": "string"},
                       "limit": {"type": "integer", "minimum": 1, "maximum": 5000}},
    }, file_list, group="files", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("file_info", D_FILE_INFO, {
        "type": "object", "properties": {"path": {"type": "string"}},
    }, file_info, group="files", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("file_mkdir", D_FILE_MKDIR, {
        "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"],
    }, file_mkdir, group="files"))

    reg.register(ToolDef("file_copy", D_FILE_COPY, {
        "type": "object", "properties": {"src": {"type": "string"}, "dst": {"type": "string"}},
        "required": ["src", "dst"],
    }, file_copy, group="files"))

    reg.register(ToolDef("file_move", D_FILE_MOVE, {
        "type": "object", "properties": {"src": {"type": "string"}, "dst": {"type": "string"}},
        "required": ["src", "dst"],
    }, file_move, group="files"))

    reg.register(ToolDef("file_delete", D_FILE_DELETE, {
        "type": "object", "properties": {"path": {"type": "string"}, "recursive": {"type": "boolean"}},
        "required": ["path"],
    }, file_delete, group="files"))

    reg.register(ToolDef("file_download", D_FILE_DOWNLOAD, {
        "type": "object",
        "properties": {"url": {"type": "string"}, "dest": {"type": "string"},
                       "headers": {"type": "object"}, "timeout_s": {"type": "number"},
                       "overwrite": {"type": "boolean"}},
        "required": ["url"],
    }, file_download, group="files"))

    reg.register(ToolDef("file_upload_to", D_FILE_UPLOAD_TO, {
        "type": "object",
        "properties": {"path": {"type": "string"}, "url": {"type": "string"},
                       "method": {"type": "string", "enum": ["PUT", "POST"]},
                       "headers": {"type": "object"}, "content_type": {"type": "string"},
                       "timeout_s": {"type": "number"}},
        "required": ["path", "url"],
    }, file_upload_to, group="files"))


def _mime(p: Path) -> str:
    mt, _ = mimetypes.guess_type(str(p))
    return mt or "application/octet-stream"
