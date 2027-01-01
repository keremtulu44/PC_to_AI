"""Desktop tools: screenshot, pixel inspection, mouse, keyboard, clipboard, windows, filling."""
from __future__ import annotations

import base64
import io
import time
from pathlib import Path

from ..errors import invalid_arguments, not_found, permission_denied
from ..safety import as_bool, as_float, as_int, as_str, resolve_path, unique_path
from .registry import ImageBlock, ToolDef, ToolResult

# --------------------------------------------------------------------------- #
# descriptions (Turkish: the cloud agent brief and operator are Turkish)
# --------------------------------------------------------------------------- #
D_COORDS = (
    "Koordinatlar sanal ekranın FİZİKsel pikselidir: süreç DPI farkındalığı per-monitor (shcore SetProcessDpiAwareness=2) "
    "olarak ayarlanır, bu yüzden %125/%150 ölçekte de tıklama ve ekran görüntüsü aynı koordinat uzayını kullanır. "
    "Çoklu monitörde ikincil ekranların x/y değerleri negatif olabilir (screen_list ile bak). "
    "Oturum kilitliyse veya UAC güvenli masaüstündeyse araçlar 'desktop_locked' hatası döndürür — sessizce siyah "
    "görüntü ya da boşa tıklama olmaz."
)
D_SCREENSHOT = (
    "Tüm ekranın (veya çoklu monitörde seçilen monitörün) ekran görüntüsünü PNG olarak alır ve görüntü bloğu "
    "olarak döndürür. bbox verirsen (x,y,w,h) yalnızca o bölgeyi yakalar. save_to verirsen PNG'yi diske de yazar "
    "(sandbox'a göreli ad veya mutlak yol). Büyük görüntülerde save_to kullanıp yalnızca yolu paylaşmak daha verimlidir. "
    "monitor parametresi 0..n-1 arası bir ekran dizini olabilir; screen_list ile öğrenilir."
)
D_SCREENSHOT_REGION = (
    "Ekranın belirli bir dikdörtgen bölgesini (x, y, width, height) yakalar: küçük bir alanı incelemek, bir düğmeyi "
    "okumak veya pikselleri çözmek için. Görüntü bloğu + (isteğe bağlı) diske kayıt döndürür."
)
D_PIXEL_GET = (
    "Verilen ekran koordinatındaki (veya bbox içindeki birden çok noktanın) RGB piksel değerini okur. "
    "Noktalar: points=[{x,y},...] ya da tek x,y. Dönüş: her nokta için [r,g,b] ve #RRGGBB. "
    "Bir durum göstergesinin rengini doğrulamak, tıklamanın işe yarayıp yaramadığını anlamak için kullan."
)
D_PIXEL_FIND = (
    "Ekranda (veya verilen bölgede) belirli bir renge yakın (tolerance) pikselleri bulur. "
    "color='#RRGGBB' veya 'r,g,b'; tolerance 0..255. Dönüş: eşleşen piksel sayısı, sınırlayıcı kutu ve "
    "ilk birkaç koordinat (isteğe bağlı olarak en büyük bağlı bölgenin merkezi). "
    "Renkli düğme/ikon bulmak ve tıklama merkezi hesaplamak için idealdir."
)
D_PIXEL_AVG = "Bir bölgenin ortalama rengini döndürür (bir alanın boş/dolu mu, seçili mi olduğunu anlamak için)."
D_SCREEN_LIST = "Monitörleri, çözünürlüklerini, çalışma alanını ve DPI ölçeğini listeler."

D_MOUSE_MOVE = "Fare imlecini (x,y) ekran koordinatına taşır. duration_s ile yumuşak hareket yapar."
D_MOUSE_CLICK = (
    "Fare ile (x,y) noktasına tıklar. button: left|right|middle; clicks: 1 veya 2 (çift tık); "
    "modifiers: ['ctrl','shift','alt'] gibi basılı tutulacak tuşlar; duration_s ile tıklamadan önce yumuşak hareket. "
    "Tıklamadan sonra istenirse wait_s kadar bekler."
)
D_MOUSE_SCROLL = "Fare tekerleğini döndürür: dy > 0 yukarı kaydırma, dy < 0 aşağı (her birim 120 = bir çentik)."
D_MOUSE_POS = "Fare imlecinin şu anki konumunu döndürür."
D_MOUSE_DRAG = "Fare ile (x1,y1) → (x2,y2) sürükle-bırak yapar (seçim, kaydırıcı, pencere taşıma)."

D_KEY_PRESS = "Tek tuşa basar: 'enter', 'esc', 'tab', 'f5', 'a' gibi tuş adları."
D_KEY_COMBO = "Tuş birleşimi gönderir: 'ctrl+c', 'ctrl+shift+s', 'alt+f4', 'win+r', 'ctrl+a' gibi."
D_TYPE_TEXT = "Metni klavyeyle yazar (Unicode SendInput; klavye düzeni bağımsız, Türkçe karakterler dahil). \\n yeni satırdır."
D_HOTSTRING = (
    "Bir metni panoya kopyalayıp Ctrl+V ile yapıştırır. Uzun metin veya form alanına hızlı doldurma için "
    "type_text'ten daha hızlı ve güvenilirdir. restore_clipboard=true ise önceki pano içeriği geri yüklenir."
)
D_CLIPBOARD_GET = "Pano (clipboard) içeriğini metin olarak okur."
D_CLIPBOARD_SET = "Pano içeriğini metin olarak ayarlar."

D_WINDOW_LIST = "Açık pencereleri listeler: hwnd, başlık, sınıf, pid, konum, boyut, simge durumu, ön planda mı."
D_WINDOW_FOCUS = "Pencereyi ön plana getirir (gerekirse simge durumundan geri yükler). hwnd veya title_contains kullan."
D_WINDOW_STATE = "Pencereyi simge durumuna küçültür, büyütür veya geri yükler: state=minimize|maximize|restore."
D_WINDOW_RESIZE = "Pencereyi (x,y,width,height) konum ve boyutuna taşır."
D_WINDOW_GET = "Tek bir pencerenin ayrıntılı durumunu döndürür."

D_WAIT_PIXEL = (
    "Belirtilen bölgedeki bir piksel, hedef renge (tolerance ile) ulaşana kadar bekler. "
    "Ekranın yüklenmesini, bir düğmenin aktifleşmesini veya bir işlemin bitmesini beklemek için "
    "sabit sleep yerine bunu kullan. Dönüş: bulundu mu, geçen süre, son okunan renk."
)
D_WAIT_STABLE = "Bölgenin görüntüsü iki ardışık ölçümde aynı olana kadar bekler (animasyon/geçiş bitişini beklemek)."
D_WAIT_WINDOW = "Başlığında belli bir metin geçen pencere belirene kadar bekler; bulursa hwnd döndürür."

D_FILL_FIELD = (
    "Tek bir form alanını doldurur: (x,y) noktasına tıklar, içeriği seçer (opsiyonel clear), metni yapıştırır "
    "ve doğrular. submit=true ise Enter'a basar. read_back=true ise alan içeriğini panoya kopyalayıp geri okur "
    "(Ctrl+A/Ctrl+C) — böylece yazının gerçekten girdiğini doğrularsın. "
    "replace_all: mevcut içeriği temizlemek için önce ctrl+a ve backspace uygular."
)

D_FILL_REGIONS = (
    "Birden fazla bölgeyi tek çağrıda sırayla doldurur: regions=[{x,y,width,height,text,clear?,submit?}, ...]. "
    "Her bölge için (merkeze) tıklar, temizler (clear=true, varsayılan), metni yapıştırır/yazar. "
    "Kılavuzda 'tıklama yapıp tek bölgeleri doldurabilme' olarak istenen toplu doldurma aracı budur. "
    "click_mode='center' (varsayılan) bölgenin merkezine tıklar. Dönüş: her bölge için başarı ve zamanlama."
)

D_SCREEN_OCR_HINT = (
    "Ekran görüntüsünü kaydedip (opsiyonel) yolunu döndürür; görüntü için screenshot kullan."
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _parse_color(value, name="color") -> tuple[int, int, int]:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return tuple(max(0, min(255, int(v))) for v in value[:3])  # type: ignore
    s = as_str(value, name).strip().lstrip("#")
    if "," in s:
        parts = [p.strip() for p in s.split(",")]
        if len(parts) < 3:
            raise invalid_arguments(f"{name} 'r,g,b' ya da '#RRGGBB' biçiminde olmalı.")
        return tuple(max(0, min(255, int(float(p)))) for p in parts[:3])  # type: ignore
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        raise invalid_arguments(f"{name} geçersiz renk: {value!r}. Örnek: '#FF8800'")
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        raise invalid_arguments(f"{name} geçersiz hex renk: {value!r}")


def _hex(rgb) -> str:
    return "#%02X%02X%02X" % (rgb[0], rgb[1], rgb[2])


def _center_of(region: dict) -> tuple[int, int]:
    x = as_int(region.get("x"), "x")
    y = as_int(region.get("y"), "y")
    w = as_int(region.get("width"), "width", lo=1)
    h = as_int(region.get("height"), "height", lo=1)
    return x + w // 2, y + h // 2


def _modifier_vks(backend, modifiers) -> list[int]:
    if not modifiers:
        return []
    if isinstance(modifiers, str):
        modifiers = [m.strip() for m in modifiers.replace("+", ",").split(",") if m.strip()]
    return [backend._vk_for(m) for m in modifiers]


def _save_png_if_requested(ctx, shot_bytes: bytes, save_to: str | None, default_name: str) -> str | None:
    if not save_to:
        return None
    p = resolve_path(save_to, ctx.sandbox, ctx.cfg.files.allow_outside_sandbox, default_name=default_name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(shot_bytes)
    return str(p)


def _ensure_desktop(ctx, action: str = "işlem") -> None:
    """Fail honestly when the interactive desktop is not reachable (lock screen, UAC,
    disconnected RDP session) instead of capturing black pixels or clicking blindly."""
    status = ctx.desktop_status()
    if status.get("available") and not status.get("locked"):
        return
    from ..errors import ToolError
    reason = status.get("reason") or "masaüstü erişilemiyor"
    state = "kilitli" if status.get("locked") else "erişilemiyor"
    raise ToolError(
        "desktop_locked",
        f"{action} yapılamadı: etkileşimli masaüstü {state} ({reason})",
        "PC'de oturum açık ve ekran kilitsiz olmalı. Kilitli/UAC ekranında girdi gönderilemez; "
        "oturum açıldıktan sonra tekrar dene.",
        {"desktop_status": status},
    )


def _img_result(ctx, shot, *, save_to=None, default_name="screenshot.png", caption=None, extra=None) -> ToolResult:
    data = {
        "width": shot.width, "height": shot.height,
        "bbox": {"x": shot.bbox[0], "y": shot.bbox[1], "width": shot.width, "height": shot.height},
        "bytes": len(shot.png),
    }
    if extra:
        data.update(extra)
    saved = _save_png_if_requested(ctx, shot.png, save_to, default_name)
    if saved:
        data["saved_to"] = saved
    b64 = base64.b64encode(shot.png).decode("ascii")
    embeds = len(shot.png) <= ctx.cfg.max_inline_image_bytes
    images = [ImageBlock(data_b64=b64, mime="image/png",
                         caption=caption if embeds else None)]
    if not embeds:
        if not saved:
            data["note"] = ("Görüntü çok büyük; gömülmedi. save_to ile diske kaydedip dosya yolunu okuyabilirsin "
                            "ya da screenshot_region ile bölge yakala.")
        images = []
    return ToolResult(data=data, images=images,
                      text=("Ekran görüntüsü hazır." if embeds else "Ekran görüntüsü kaydedildi (gömülmedi)."))


# --------------------------------------------------------------------------- #
# registration
# --------------------------------------------------------------------------- #
def register(reg, ctx):
    # ---------------- screen ----------------
    def screen_list(args, _ctx):
        b = ctx.desktop_backend()
        screens = b.screens()
        return {"screens": screens, "count": len(screens), "backend": getattr(b, "name", "unknown"),
                "desktop_status": ctx.desktop_status(max_age_s=0.0),
                "note": "Koordinatlar sanal ekranın fiziksel pikselidir (DPI farkındalığı açık); "
                        "ikincil monitörlerde x/y negatif olabilir."}

    def screenshot(args, _ctx):
        _ensure_desktop(ctx, "ekran görüntüsü")
        b = ctx.desktop_backend()
        bbox = None
        if args.get("bbox"):
            bb = args["bbox"]
            if isinstance(bb, (list, tuple)) and len(bb) == 4:
                x, y, w, h = [as_int(v, "bbox") for v in bb]
            elif isinstance(bb, dict):
                x = as_int(bb.get("x"), "bbox.x"); y = as_int(bb.get("y"), "bbox.y")
                w = as_int(bb.get("width"), "bbox.width", lo=1); h = as_int(bb.get("height"), "bbox.height", lo=1)
            else:
                raise invalid_arguments("bbox {x,y,width,height} ya da [x,y,w,h] olmalı.")
            bbox = (x, y, x + w, y + h)
        elif args.get("monitor") is not None:
            idx = as_int(args.get("monitor"), "monitor", lo=0)
            screens = b.screens()
            mon = next((m for m in screens if m["index"] == idx), None)
            if not mon:
                raise invalid_arguments(f"monitor={idx} yok; {len(screens)} ekran var (screen_list).")
            bbox = (mon["x"], mon["y"], mon["x"] + mon["width"], mon["y"] + mon["height"])
        shot = b.screenshot(bbox)
        return _img_result(ctx, shot, save_to=args.get("save_to"), default_name="screenshot.png",
                           caption=f"Ekran görüntüsü: {shot.width}x{shot.height}, bbox={shot.bbox}")

    def screenshot_region(args, _ctx):
        _ensure_desktop(ctx, "bölge görüntüsü")
        x = as_int(args.get("x"), "x")
        y = as_int(args.get("y"), "y")
        w = as_int(args.get("width"), "width", lo=1, hi=20000)
        h = as_int(args.get("height"), "height", lo=1, hi=20000)
        if w * h > 40_000_000:
            raise invalid_arguments("Bölge çok büyük (40MP üzeri). Daha küçük bir bölge seç.")
        b = ctx.desktop_backend()
        shot = b.screenshot((x, y, x + w, y + h))
        return _img_result(ctx, shot, save_to=args.get("save_to"), default_name="region.png",
                           caption=f"Bölge görüntüsü: x={x}, y={y}, {shot.width}x{shot.height}")

    def _grab_image(bbox):
        from PIL import Image
        b = ctx.desktop_backend()
        shot = b.screenshot(bbox)
        return Image.open(io.BytesIO(shot.png)).convert("RGB")

    def pixel_get(args, _ctx):
        _ensure_desktop(ctx, "piksel okuma")
        points = args.get("points")
        pts: list[tuple[int, int]] = []
        if points:
            if not isinstance(points, list):
                raise invalid_arguments("points bir liste olmalı: [{x,y},...]")
            for p in points:
                if isinstance(p, dict):
                    pts.append((as_int(p.get("x"), "points.x"), as_int(p.get("y"), "points.y")))
                elif isinstance(p, (list, tuple)) and len(p) >= 2:
                    pts.append((as_int(p[0], "points[0]"), as_int(p[1], "points[1]")))
                else:
                    raise invalid_arguments("points öğeleri {x,y} ya da [x,y] olmalı.")
        else:
            pts.append((as_int(args.get("x"), "x"), as_int(args.get("y"), "y")))
        if len(pts) > 500:
            raise invalid_arguments("Tek çağrıda en fazla 500 nokta okuyabilirsin.")
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        pad = 4
        x0, y0 = min(xs) - pad, min(ys) - pad
        x1, y1 = max(xs) + pad + 1, max(ys) + pad + 1
        img = _grab_image((x0, y0, x1, y1))
        out = []
        for (px, py) in pts:
            ix, iy = px - x0, py - y0
            if 0 <= ix < img.width and 0 <= iy < img.height:
                rgb = img.getpixel((ix, iy))
                out.append({"x": px, "y": py, "rgb": list(rgb), "hex": _hex(rgb)})
            else:
                out.append({"x": px, "y": py, "error": "ekran dışı"})
        return {"points": out, "count": len(out), "source": "screen"}

    def pixel_find(args, _ctx):
        _ensure_desktop(ctx, "piksel arama")
        color = _parse_color(args.get("color"))
        tol = as_int(args.get("tolerance"), "tolerance", lo=0, hi=255, default=10)
        max_points = as_int(args.get("max_points"), "max_points", lo=1, hi=500, default=20)
        bbox = None
        if args.get("bbox"):
            bb = args["bbox"]
            x = as_int(bb.get("x"), "bbox.x"); y = as_int(bb.get("y"), "bbox.y")
            w = as_int(bb.get("width"), "bbox.width", lo=1); h = as_int(bb.get("height"), "bbox.height", lo=1)
            bbox = (x, y, x + w, y + h)
        img = _grab_image(bbox)
        px = img.load()
        cr, cg, cb = color
        minx, miny, maxx, maxy = 10**9, 10**9, -1, -1
        count = 0
        sample: list[dict] = []
        sumx = sumy = 0
        for yy in range(img.height):
            for xx in range(img.width):
                r, g, bl = px[xx, yy][:3]
                if abs(r - cr) <= tol and abs(g - cg) <= tol and abs(bl - cb) <= tol:
                    count += 1
                    gx = xx + (bbox[0] if bbox else 0)
                    gy = yy + (bbox[1] if bbox else 0)
                    sumx += gx; sumy += gy
                    if gx < minx: minx = gx
                    if gy < miny: miny = gy
                    if gx > maxx: maxx = gx
                    if gy > maxy: maxy = gy
                    if len(sample) < max_points:
                        sample.append({"x": gx, "y": gy})
        res = {
            "color": list(color), "hex": _hex(color), "tolerance": tol,
            "region": {"x": bbox[0], "y": bbox[1], "width": img.width, "height": img.height} if bbox else
                      {"x": 0, "y": 0, "width": img.width, "height": img.height},
            "matches": count,
        }
        if count:
            res["bbox"] = {"x": minx, "y": miny, "width": maxx - minx + 1, "height": maxy - miny + 1}
            res["centroid"] = {"x": round(sumx / count), "y": round(sumy / count)}
            res["points"] = sample
            res["hint"] = "Bir düğmeye tıklamak için centroid ya da bbox merkezini kullan."
        else:
            res["hint"] = "Eşleşme yok: tolerance'ı artır, rengi pixel_get ile doğrula ya da bölgeyi genişlet."
        return res

    def pixel_avg(args, _ctx):
        _ensure_desktop(ctx, "ortalama renk")
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        w = as_int(args.get("width"), "width", lo=1); h = as_int(args.get("height"), "height", lo=1)
        img = _grab_image((x, y, x + w, y + h))
        small = img.resize((1, 1))
        rgb = small.getpixel((0, 0))
        return {"region": {"x": x, "y": y, "width": w, "height": h}, "avg_rgb": list(rgb), "avg_hex": _hex(rgb)}

    # ---------------- mouse ----------------
    def mouse_pos(args, _ctx):
        p = ctx.desktop_backend().mouse_position()
        return {"x": p[0], "y": p[1]}

    def mouse_move(args, _ctx):
        _ensure_desktop(ctx, "fare hareketi")
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        dur = as_float(args.get("duration_s"), "duration_s", lo=0, hi=10, default=0)
        b = ctx.desktop_backend()
        b.mouse_move(x, y, dur)
        return {"moved_to": {"x": x, "y": y}, "duration_s": dur}

    def mouse_click(args, _ctx):
        _ensure_desktop(ctx, "tıklama")
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        button = as_str(args.get("button") or "left", "button").lower()
        if button not in ("left", "right", "middle"):
            raise invalid_arguments("button left|right|middle olmalı.")
        clicks = as_int(args.get("clicks"), "clicks", lo=1, hi=5, default=1)
        dur = as_float(args.get("duration_s"), "duration_s", lo=0, hi=10, default=0)
        wait_s = as_float(args.get("wait_s"), "wait_s", lo=0, hi=60, default=0)
        b = ctx.desktop_backend()
        mods = _modifier_vks(b, args.get("modifiers"))
        if dur > 0:
            b.mouse_move(x, y, dur)
        for vk in mods:
            b.key_down(vk)
        try:
            b.mouse_click(x, y, button, clicks)
        finally:
            for vk in reversed(mods):
                b.key_up(vk)
        if wait_s:
            time.sleep(wait_s)
        return {"clicked": {"x": x, "y": y}, "button": button, "clicks": clicks,
                "modifiers": args.get("modifiers") or [], "cursor_after": list(b.mouse_position())}

    def mouse_scroll(args, _ctx):
        _ensure_desktop(ctx, "kaydırma")
        dy = as_int(args.get("dy"), "dy", lo=-12000, hi=12000, default=0)
        dx = as_int(args.get("dx"), "dx", lo=-12000, hi=12000, default=0)
        b = ctx.desktop_backend()
        x = args.get("x"); y = args.get("y")
        b.mouse_scroll(dy, dx, as_int(x, "x") if x is not None else None, as_int(y, "y") if y is not None else None)
        return {"scrolled": {"dy": dy, "dx": dx}}

    def mouse_drag(args, _ctx):
        _ensure_desktop(ctx, "sürükleme")
        x1 = as_int(args.get("x1"), "x1"); y1 = as_int(args.get("y1"), "y1")
        x2 = as_int(args.get("x2"), "x2"); y2 = as_int(args.get("y2"), "y2")
        dur = as_float(args.get("duration_s"), "duration_s", lo=0, hi=20, default=0.3)
        button = as_str(args.get("button") or "left", "button").lower()
        b = ctx.desktop_backend()
        b.mouse_drag(x1, y1, x2, y2, button, dur)
        return {"dragged": {"from": {"x": x1, "y": y1}, "to": {"x": x2, "y": y2}}, "button": button}

    # ---------------- keyboard ----------------
    def key_press(args, _ctx):
        _ensure_desktop(ctx, "tuş gönderimi")
        key = as_str(args.get("key"), "key")
        b = ctx.desktop_backend()
        count = as_int(args.get("count"), "count", lo=1, hi=50, default=1)
        interval = as_float(args.get("interval_s"), "interval_s", lo=0, hi=5, default=0.05)
        for i in range(count):
            b.key_combo(key)
            if i < count - 1:
                time.sleep(interval)
        return {"pressed": key, "count": count}

    def key_combo(args, _ctx):
        _ensure_desktop(ctx, "tuş birleşimi")
        combo = as_str(args.get("keys") or args.get("combo"), "keys")
        b = ctx.desktop_backend()
        b.key_combo(combo)
        return {"combo": combo}

    def type_text(args, _ctx):
        _ensure_desktop(ctx, "metin yazma")
        text = as_str(args.get("text"), "text", allow_empty=True, max_len=100_000)
        per_char = as_float(args.get("per_char_s"), "per_char_s", lo=0, hi=2, default=0)
        b = ctx.desktop_backend()
        n = b.type_text(text, per_char)
        return {"typed_chars": n, "text_len": len(text)}

    def hotstring(args, _ctx):
        _ensure_desktop(ctx, "yapıştırma")
        text = as_str(args.get("text"), "text", allow_empty=True, max_len=1_000_000)
        restore = as_bool(args.get("restore_clipboard"), True)
        submit = as_bool(args.get("submit"), False)
        wait_after = as_float(args.get("wait_after_s"), "wait_after_s", lo=0, hi=30, default=0.15)
        b = ctx.desktop_backend()
        prev = ""
        if restore:
            try:
                prev = b.clipboard_get()
            except Exception:
                prev = ""
        b.clipboard_set(text)
        time.sleep(0.05)
        b.key_combo("ctrl+v")
        time.sleep(wait_after)
        if submit:
            b.key_combo("enter")
        if restore:
            try:
                time.sleep(0.05)
                b.clipboard_set(prev)
            except Exception:
                pass
        return {"pasted_chars": len(text), "submitted": submit, "clipboard_restored": restore}

    def clipboard_get(args, _ctx):
        return {"text": ctx.desktop_backend().clipboard_get()}

    def clipboard_set(args, _ctx):
        _ensure_desktop(ctx, "pano yazma")
        text = as_str(args.get("text"), "text", allow_empty=True, max_len=1_000_000)
        ctx.desktop_backend().clipboard_set(text)
        return {"set_chars": len(text)}

    # ---------------- windows ----------------
    def window_list(args, _ctx):
        b = ctx.desktop_backend()
        wins = b.windows_list(visible_only=as_bool(args.get("visible_only"), True),
                             with_title=as_bool(args.get("with_title"), True))
        match = args.get("title_contains")
        if match:
            needle = str(match).lower()
            wins = [w for w in wins if needle in (w.get("title") or "").lower()]
        return {"windows": wins, "count": len(wins)}

    def _find_hwnd(args) -> int:
        if args.get("hwnd") is not None:
            return as_int(args.get("hwnd"), "hwnd", lo=1)
        needle = args.get("title_contains")
        if not needle:
            raise invalid_arguments("hwnd ya da title_contains vermelisin.")
        wins = ctx.desktop_backend().windows_list(visible_only=False)
        n = str(needle).lower()
        hits = [w for w in wins if n in (w.get("title") or "").lower()]
        if not hits:
            raise not_found(f"Başlığında '{needle}' geçen pencere yok.", "window_list ile pencereleri kontrol et.")
        fg = [w for w in hits if w.get("foreground")]
        return (fg[0] if fg else hits[0])["hwnd"]

    def window_get(args, _ctx):
        return ctx.desktop_backend().window_get(_find_hwnd(args))

    def window_focus(args, _ctx):
        _ensure_desktop(ctx, "pencere odaklama")
        hwnd = _find_hwnd(args)
        ok = ctx.desktop_backend().window_focus(hwnd)
        time.sleep(0.15)
        return {"hwnd": hwnd, "focused": ok, "window": ctx.desktop_backend().window_get(hwnd)}

    def window_state(args, _ctx):
        hwnd = _find_hwnd(args)
        state = as_str(args.get("state"), "state")
        ok = ctx.desktop_backend().window_state(hwnd, state)
        return {"hwnd": hwnd, "state": state, "ok": ok}

    def window_resize(args, _ctx):
        _ensure_desktop(ctx, "pencere taşıma")
        hwnd = _find_hwnd(args)
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        w = as_int(args.get("width"), "width", lo=50); h = as_int(args.get("height"), "height", lo=50)
        ok = ctx.desktop_backend().window_move_resize(hwnd, x, y, w, h)
        return {"hwnd": hwnd, "geometry": {"x": x, "y": y, "width": w, "height": h}, "ok": ok}

    # ---------------- waits ----------------
    def wait_pixel(args, _ctx):
        _ensure_desktop(ctx, "piksel bekleme")
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        color = _parse_color(args.get("color"))
        tol = as_int(args.get("tolerance"), "tolerance", lo=0, hi=255, default=12)
        timeout_s = as_float(args.get("timeout_s"), "timeout_s", lo=0.1, hi=120, default=10)
        interval = as_float(args.get("interval_s"), "interval_s", lo=0.05, hi=5, default=0.25)
        w = as_int(args.get("width"), "width", lo=1, hi=2000, default=1)
        h = as_int(args.get("height"), "height", lo=1, hi=2000, default=1)
        b = ctx.desktop_backend()
        t0 = time.time()
        last = None
        while time.time() - t0 < timeout_s:
            shot = b.screenshot((x, y, x + w, y + h))
            from PIL import Image
            im = Image.open(io.BytesIO(shot.png)).convert("RGB")
            last = im.resize((1, 1)).getpixel((0, 0))
            if abs(last[0] - color[0]) <= tol and abs(last[1] - color[1]) <= tol and abs(last[2] - color[2]) <= tol:
                return {"found": True, "elapsed_s": round(time.time() - t0, 2), "rgb": list(last), "hex": _hex(last)}
            time.sleep(interval)
        return {"found": False, "elapsed_s": round(time.time() - t0, 2),
                "last_rgb": list(last) if last else None, "last_hex": _hex(last) if last else None,
                "hint": "Renk eşleşmedi: tolerance'ı artır ya da hedef bölgeyi screenshot_region ile doğrula."}

    def wait_stable(args, _ctx):
        _ensure_desktop(ctx, "kararlılık bekleme")
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        w = as_int(args.get("width"), "width", lo=1); h = as_int(args.get("height"), "height", lo=1)
        timeout_s = as_float(args.get("timeout_s"), "timeout_s", lo=0.2, hi=120, default=10)
        interval = as_float(args.get("interval_s"), "interval_s", lo=0.05, hi=5, default=0.3)
        b = ctx.desktop_backend()
        t0 = time.time()
        prev = None
        while time.time() - t0 < timeout_s:
            cur = b.screenshot((x, y, x + w, y + h)).png
            if prev is not None and cur == prev:
                return {"stable": True, "elapsed_s": round(time.time() - t0, 2)}
            prev = cur
            time.sleep(interval)
        return {"stable": False, "elapsed_s": round(time.time() - t0, 2),
                "hint": "Bölge sabitlenmedi; süre doldu. Görüntüyü inceleyip tekrar dene."}

    def wait_window(args, _ctx):
        needle = as_str(args.get("title_contains"), "title_contains").lower()
        timeout_s = as_float(args.get("timeout_s"), "timeout_s", lo=0.1, hi=120, default=15)
        interval = as_float(args.get("interval_s"), "interval_s", lo=0.1, hi=5, default=0.4)
        b = ctx.desktop_backend()
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            for win in b.windows_list(visible_only=False):
                if needle in (win.get("title") or "").lower():
                    return {"found": True, "elapsed_s": round(time.time() - t0, 2), "window": win}
            time.sleep(interval)
        return {"found": False, "elapsed_s": round(time.time() - t0, 2),
                "hint": f"'{needle}' başlıklı pencere açılmadı. window_list ile kontrol et."}

    # ---------------- filling ----------------
    def _fill_one(b, x: int, y: int, text: str, *, clear_mode: str, use_paste: bool,
                  submit: bool, read_back: bool, delay_s: float) -> dict:
        started = time.time()
        b.mouse_click(x, y)
        time.sleep(0.06)
        if clear_mode == "triple_click":
            b.mouse_click(x, y, "left", 3)
            time.sleep(0.03)
        elif clear_mode in ("ctrl_a", "select_all"):
            b.key_combo("ctrl+a")
            time.sleep(0.03)
            b.key_combo("delete")
        elif clear_mode == "end_shift_home":
            b.key_combo("end")
            b.key_combo("shift+home")
            b.key_combo("delete")
        elif clear_mode == "none":
            pass
        else:
            raise invalid_arguments("Girdi temizleme yöntemi şunlardan biri olmalı: ctrl_a, triple_click, end_shift_home, none.")
        if text:
            if use_paste:
                b.clipboard_set(text)
                time.sleep(0.04)
                b.key_combo("ctrl+v")
            else:
                b.type_text(text, 0)
            time.sleep(delay_s)
        if submit:
            b.key_combo("enter")
            time.sleep(0.1)
        out: dict = {"x": x, "y": y, "chars": len(text), "cleared": clear_mode, "submitted": submit}
        if read_back:
            try:
                b.key_combo("ctrl+a")
                b.key_combo("ctrl+c")
                time.sleep(0.08)
                got = b.clipboard_get()
                out["read_back"] = got
                out["verified"] = (got.strip() == text.strip()) if text else None
                # leave the field as it was (collapse selection to end)
                b.key_combo("end")
            except Exception as exc:
                out["read_back_error"] = str(exc)
        out["duration_ms"] = int((time.time() - started) * 1000)
        return out

    def fill_field(args, _ctx):
        _ensure_desktop(ctx, "alan doldurma")
        x = as_int(args.get("x"), "x"); y = as_int(args.get("y"), "y")
        text = as_str(args.get("text"), "text", allow_empty=True, max_len=200_000)
        clear_mode = args.get("clear_mode") or ("ctrl_a" if as_bool(args.get("clear"), True) else "none")
        b = ctx.desktop_backend()
        return _fill_one(
            b, x, y, text, clear_mode=str(clear_mode), use_paste=as_bool(args.get("paste"), True),
            submit=as_bool(args.get("submit"), False), read_back=as_bool(args.get("read_back"), False),
            delay_s=as_float(args.get("delay_s"), "delay_s", lo=0, hi=10, default=0.08),
        )

    def fill_regions(args, _ctx):
        _ensure_desktop(ctx, "bölge doldurma")
        regions = args.get("regions")
        if not isinstance(regions, list) or not regions:
            raise invalid_arguments("regions boş olamaz: [{x,y,width,height,text,clear,submit}, ...]")
        if len(regions) > 200:
            raise invalid_arguments("Tek çağrıda en fazla 200 bölge doldurabilirsin.")
        b = ctx.desktop_backend()
        results = []
        t0 = time.time()
        for i, rgn in enumerate(regions):
            if not isinstance(rgn, dict):
                raise invalid_arguments(f"regions[{i}] nesne olmalı.")
            cx, cy = _center_of(rgn)
            if rgn.get("click_x") is not None:
                cx = as_int(rgn["click_x"], "click_x")
            if rgn.get("click_y") is not None:
                cy = as_int(rgn["click_y"], "click_y")
            text = as_str(rgn.get("text"), f"regions[{i}].text", allow_empty=True)
            try:
                res = _fill_one(
                    b, cx, cy, text,
                    clear_mode=str(rgn.get("clear_mode") or ("ctrl_a" if as_bool(rgn.get("clear"), True) else "none")),
                    use_paste=as_bool(rgn.get("paste"), True),
                    submit=as_bool(rgn.get("submit"), False),
                    read_back=as_bool(rgn.get("read_back"), False),
                    delay_s=as_float(rgn.get("delay_s"), "delay_s", lo=0, hi=10, default=0.06),
                )
                res["index"] = i
                res["ok"] = True
                results.append(res)
            except Exception as exc:
                results.append({"index": i, "ok": False, "error": str(exc), "x": cx, "y": cy})
                if not as_bool(args.get("continue_on_error"), True):
                    break
        ok_count = sum(1 for r in results if r.get("ok"))
        return {"filled": ok_count, "attempted": len(results), "total_ms": int((time.time() - t0) * 1000),
                "results": results}

    # ---------------- registration ----------------
    reg.register(ToolDef("screen_list", D_SCREEN_LIST, {"type": "object", "properties": {}},
                         screen_list, group="desktop", annotations={"readOnlyHint": True}))
    reg.register(ToolDef("screenshot", D_SCREENSHOT, {
        "type": "object",
        "properties": {
            "bbox": {"type": "object", "description": "{x,y,width,height} — yalnızca bu bölge",
                     "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                                    "width": {"type": "integer"}, "height": {"type": "integer"}}},
            "monitor": {"type": "integer", "description": "Ekran dizini (screen_list)."},
            "save_to": {"type": "string", "description": "PNG'yi bu yola da kaydet (sandbox'a göreli ya da mutlak)."},
        },
    }, screenshot, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("screenshot_region", D_SCREENSHOT_REGION, {
        "type": "object",
        "properties": {
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "width": {"type": "integer", "minimum": 1}, "height": {"type": "integer", "minimum": 1},
            "save_to": {"type": "string"},
        },
        "required": ["x", "y", "width", "height"],
    }, screenshot_region, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("pixel_get", D_PIXEL_GET, {
        "type": "object",
        "properties": {
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "points": {"type": "array", "description": "[{x,y}, ...] çoklu nokta",
                       "items": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}}},
        },
    }, pixel_get, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("pixel_find", D_PIXEL_FIND, {
        "type": "object",
        "properties": {
            "color": {"type": "string", "description": "'#RRGGBB' ya da 'r,g,b'"},
            "tolerance": {"type": "integer", "minimum": 0, "maximum": 255, "description": "Renk toleransı (varsayılan 10)"},
            "bbox": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                                                      "width": {"type": "integer"}, "height": {"type": "integer"}}},
            "max_points": {"type": "integer", "minimum": 1, "maximum": 500},
        },
        "required": ["color"],
    }, pixel_find, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("pixel_avg", D_PIXEL_AVG, {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                       "width": {"type": "integer", "minimum": 1}, "height": {"type": "integer", "minimum": 1}},
        "required": ["x", "y", "width", "height"],
    }, pixel_avg, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("mouse_move", D_MOUSE_MOVE, {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                       "duration_s": {"type": "number", "minimum": 0, "maximum": 10}},
        "required": ["x", "y"],
    }, mouse_move, group="desktop"))

    reg.register(ToolDef("mouse_click", D_MOUSE_CLICK, {
        "type": "object",
        "properties": {
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "button": {"type": "string", "enum": ["left", "right", "middle"]},
            "clicks": {"type": "integer", "minimum": 1, "maximum": 5},
            "modifiers": {"type": "array", "items": {"type": "string"}, "description": "Basılı tutulacak tuşlar"},
            "duration_s": {"type": "number", "minimum": 0, "maximum": 10},
            "wait_s": {"type": "number", "minimum": 0, "maximum": 60},
        },
        "required": ["x", "y"],
    }, mouse_click, group="desktop"))

    reg.register(ToolDef("mouse_scroll", D_MOUSE_SCROLL, {
        "type": "object",
        "properties": {"dy": {"type": "integer"}, "dx": {"type": "integer"},
                       "x": {"type": "integer"}, "y": {"type": "integer"}},
    }, mouse_scroll, group="desktop"))

    reg.register(ToolDef("mouse_drag", D_MOUSE_DRAG, {
        "type": "object",
        "properties": {"x1": {"type": "integer"}, "y1": {"type": "integer"},
                       "x2": {"type": "integer"}, "y2": {"type": "integer"},
                       "button": {"type": "string", "enum": ["left", "right", "middle"]},
                       "duration_s": {"type": "number", "minimum": 0, "maximum": 20}},
        "required": ["x1", "y1", "x2", "y2"],
    }, mouse_drag, group="desktop"))

    reg.register(ToolDef("mouse_position", D_MOUSE_POS, {"type": "object", "properties": {}},
                         mouse_pos, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("key_press", D_KEY_PRESS, {
        "type": "object",
        "properties": {"key": {"type": "string"}, "count": {"type": "integer", "minimum": 1, "maximum": 50},
                       "interval_s": {"type": "number", "minimum": 0, "maximum": 5}},
        "required": ["key"],
    }, key_press, group="desktop"))

    reg.register(ToolDef("key_combo", D_KEY_COMBO, {
        "type": "object",
        "properties": {"keys": {"type": "string", "description": "Örn: ctrl+shift+s"}},
        "required": ["keys"],
    }, key_combo, group="desktop"))

    reg.register(ToolDef("type_text", D_TYPE_TEXT, {
        "type": "object",
        "properties": {"text": {"type": "string"}, "per_char_s": {"type": "number", "minimum": 0, "maximum": 2}},
        "required": ["text"],
    }, type_text, group="desktop"))

    reg.register(ToolDef("paste_text", D_HOTSTRING, {
        "type": "object",
        "properties": {"text": {"type": "string"}, "submit": {"type": "boolean"},
                       "restore_clipboard": {"type": "boolean"}, "wait_after_s": {"type": "number"}},
        "required": ["text"],
    }, hotstring, group="desktop"))

    reg.register(ToolDef("clipboard_get", D_CLIPBOARD_GET, {"type": "object", "properties": {}},
                         clipboard_get, group="desktop", annotations={"readOnlyHint": True}))
    reg.register(ToolDef("clipboard_set", D_CLIPBOARD_SET, {
        "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
    }, clipboard_set, group="desktop"))

    reg.register(ToolDef("window_list", D_WINDOW_LIST, {
        "type": "object",
        "properties": {"visible_only": {"type": "boolean"}, "with_title": {"type": "boolean"},
                       "title_contains": {"type": "string"}},
    }, window_list, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("window_get", D_WINDOW_GET, {
        "type": "object", "properties": {"hwnd": {"type": "integer"}, "title_contains": {"type": "string"}},
    }, window_get, group="desktop", annotations={"readOnlyHint": True}))

    reg.register(ToolDef("window_focus", D_WINDOW_FOCUS, {
        "type": "object", "properties": {"hwnd": {"type": "integer"}, "title_contains": {"type": "string"}},
    }, window_focus, group="desktop"))

    reg.register(ToolDef("window_state", D_WINDOW_STATE, {
        "type": "object",
        "properties": {"hwnd": {"type": "integer"}, "title_contains": {"type": "string"},
                       "state": {"type": "string", "enum": ["minimize", "maximize", "restore"]}},
        "required": ["state"],
    }, window_state, group="desktop"))

    reg.register(ToolDef("window_resize", D_WINDOW_RESIZE, {
        "type": "object",
        "properties": {"hwnd": {"type": "integer"}, "title_contains": {"type": "string"},
                       "x": {"type": "integer"}, "y": {"type": "integer"},
                       "width": {"type": "integer", "minimum": 50}, "height": {"type": "integer", "minimum": 50}},
        "required": ["x", "y", "width", "height"],
    }, window_resize, group="desktop"))

    reg.register(ToolDef("wait_pixel", D_WAIT_PIXEL, {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                       "width": {"type": "integer"}, "height": {"type": "integer"},
                       "color": {"type": "string"}, "tolerance": {"type": "integer", "minimum": 0, "maximum": 255},
                       "timeout_s": {"type": "number", "minimum": 0.1, "maximum": 120},
                       "interval_s": {"type": "number", "minimum": 0.05, "maximum": 5}},
        "required": ["x", "y", "color"],
    }, wait_pixel, group="desktop"))

    reg.register(ToolDef("wait_stable", D_WAIT_STABLE, {
        "type": "object",
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"},
                       "width": {"type": "integer", "minimum": 1}, "height": {"type": "integer", "minimum": 1},
                       "timeout_s": {"type": "number", "minimum": 0.2, "maximum": 120},
                       "interval_s": {"type": "number", "minimum": 0.05, "maximum": 5}},
        "required": ["x", "y", "width", "height"],
    }, wait_stable, group="desktop"))

    reg.register(ToolDef("wait_window", D_WAIT_WINDOW, {
        "type": "object",
        "properties": {"title_contains": {"type": "string"},
                       "timeout_s": {"type": "number", "minimum": 0.1, "maximum": 120},
                       "interval_s": {"type": "number", "minimum": 0.1, "maximum": 5}},
        "required": ["title_contains"],
    }, wait_window, group="desktop"))

    reg.register(ToolDef("fill_field", D_FILL_FIELD, {
        "type": "object",
        "properties": {
            "x": {"type": "integer"}, "y": {"type": "integer"}, "text": {"type": "string"},
            "clear": {"type": "boolean", "description": "Önce alanı temizle (varsayılan true)"},
            "clear_mode": {"type": "string", "enum": ["ctrl_a", "triple_click", "end_shift_home", "none"]},
            "paste": {"type": "boolean", "description": "Panoyla yapıştır (varsayılan true), false ise tuş tuş yaz"},
            "submit": {"type": "boolean", "description": "Sonunda Enter'a bas"},
            "read_back": {"type": "boolean", "description": "Girdiyi geri okuyup doğrula"},
            "delay_s": {"type": "number", "minimum": 0, "maximum": 10},
        },
        "required": ["x", "y", "text"],
    }, fill_field, group="desktop"))

    reg.register(ToolDef("fill_regions", D_FILL_REGIONS, {
        "type": "object",
        "properties": {
            "regions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"}, "y": {"type": "integer"},
                        "width": {"type": "integer"}, "height": {"type": "integer"},
                        "text": {"type": "string"}, "clear": {"type": "boolean"},
                        "clear_mode": {"type": "string"}, "paste": {"type": "boolean"},
                        "submit": {"type": "boolean"}, "read_back": {"type": "boolean"},
                        "click_x": {"type": "integer"}, "click_y": {"type": "integer"},
                        "delay_s": {"type": "number"},
                    },
                    "required": ["x", "y", "width", "height", "text"],
                },
                "description": "Doldurulacak bölgeler; her biri için merkeze tıklanır (click_x/click_y ile değiştirilebilir).",
            },
            "continue_on_error": {"type": "boolean", "description": "Hata olsa da sonraki bölgeye geç (varsayılan true)"},
        },
        "required": ["regions"],
    }, fill_regions, group="desktop"))
