# Test kaydı — pc-agent-host v1.0.2

> Bu dosya **yalnızca gerçekten koşulan** testlerin sonucunu içerir.
> Ortam kısaltmaları: **L** = Linux sandbox (Python 3.13.18, Pillow 13.0.0, wrangler 4.86.0,
> sahte PowerShell + mock masaüstü) · **W** = hedef Windows 11 PC'de doğrulanacak · **S** = statik inceleme.
> Kural (No 2 matrisi): L'de koşulamayan satır **PASS yazılmaz**, W olarak işaretlenir.

## 1. Özet

| Paket | Komut | Ortam | Sonuç |
|---|---|---|---|
| Python testleri (birim + HTTP/MCP + köprü E2E) | `python -m pytest tests/ -q` | L | **88 geçti, 0 başarısız** (köprü açık; köprü kapalıyken 81 + 7 skip) |
| ↳ `tests/test_unit.py` | — | L | 41 geçti |
| ↳ `tests/test_http.py` | — | L | 40 geçti |
| ↳ `tests/test_e2e_bridge.py` | `E2E_TOKEN=… pytest` | L (wrangler dev + agent_host açık) | 7 geçti |
| Worker birim testleri | `node cloudflare/worker/test/worker.test.mjs` | L (Node 20) | **20 geçti, 0 başarısız** |
| Worker derleme | `wrangler deploy --dry-run` | L | Başarılı — 6.52 KiB / gzip 2.33 KiB |
| Sunucu öz-kontrol | `python -m agent_host --check` | L | Pillow ✓, masaüstü (mock) ✓; PowerShell yok → beklenen `powershell_not_found` |
| PowerShell protokolü | `tests/fake_shell.py` üzerinden `PsSession` | L | Çerçeveleme, kalıcılık, timeout, interrupt, stderr ayrımı ✓ |

**Windows'a özgü (W) doğrulama:** `scripts/doctor.ps1` ve `scripts/selftest.ps1` hedef Win 11
makinesinde koşturulmalıdır. Bu satırlar bu belgede PASS değildir.

## 2. Kapsanan davranışlar (test adı → ne kanıtlıyor)

### 2.1 Çekirdek / güvenlik (`test_http.py`)
| Test | Kanıtladığı |
|---|---|
| `test_health_is_open_and_has_no_secrets` | `/health` token'sız 200; gövdede token yok; `auth_required:true`; `tools>=40` |
| `test_auth_required[...]` (3 yol) | `/mcp`, `/call`, `/tools` token'sız → **401** |
| `test_wrong_token_rejected`, `test_x_api_key_accepted` | Yanlış token 401; `X-Api-Key` kabul |
| `test_call_tool_error_returns_422_with_structured_body` | Araç hatası **422** + `{error,message,hint}`; stack trace yok |
| `test_call_unknown_tool` | `unknown_tool` yapılandırılmış hata |
| `test_mcp_initialize_negotiates_version` | `2025-06-18` yankılanır, `serverInfo`, `Mcp-Session-Id` yankısı |
| `test_mcp_initialize_accepts_newest_and_falls_back` | `2026-07-28` kabul; bilinmeyen sürüm → `2025-06-18` |
| `test_mcp_initialized_notification_returns_202` | Bildirim → **202**, gövde boş |
| `test_mcp_tools_list` | 45 araç, `ps_send.inputSchema.required=["script"]`, Türkçe açıklama |
| `test_mcp_tools_call_text_result` | `content[].text` + `structuredContent.output` |
| `test_mcp_tools_call_image_content` | `type:"image"`, PNG, 64x48 (Pillow ile çözüldü) |
| `test_mcp_tools_call_is_error_flag` | `isError:true` + `structuredContent.error=invalid_arguments` |
| `test_mcp_batch_request`, `test_mcp_notification_only_batch_is_202` | Batch yanıt dizisi; yalnız bildirim → 202 |
| `test_mcp_unknown_method_returns_jsonrpc_error` | `-32601`, `-32700`, `-32600`, `-32602` |
| `test_mcp_get_is_405_no_sse` | `GET /mcp` → 405 + `Allow: POST` (SSE yok, bilinçli) |
| `test_mcp_2026_style_headers_are_tolerated` | `MCP-Protocol-Version`/`Mcp-Method`/`Mcp-Name` ile çağrı çalışır |
| `test_large_file_roundtrip_base64` | ~3 MB rastgele ikili dosya base64 yaz/oku — bayt bayt aynı |
| `test_body_over_limit_is_rejected` | `max_body_mb` aşılırsa 413 (gövde boşaltılır, yanıt okunabilir) |
| `test_audit_log_records_calls_without_secrets` | JSONL denetim: `tool/ts/duration_ms/source`; token yok; `base64` maskeli |
| `test_audit_rotation_keeps_file_bounded` | 20 MB (testte 0) aşımında `.1`'e rotasyon |
| `test_deepcore_unhandled_route_does_not_crash_server` | Hatalı argümanlardan sonra sunucu ayakta |

### 2.2 Araç mantığı (`test_unit.py`, mock masaüstü)
| Test | Kanıtladığı |
|---|---|
| `test_registry_exposes_expected_tool_groups` | 45 aracın varlığı, her şemanın `type:object` + JSON serileştirilebilir |
| `test_screenshot_mock_returns_png_image` | 1920x1080 PNG, `Image` bloğu MCP içeriğine gömülür |
| `test_screenshot_region_and_pixel` | Bölge boyutu istenenle aynı; `pixel_get` çoklu nokta; `pixel_avg` |
| `test_pixel_find_locates_known_rectangle` | 50x50 kırmızı dikdörtgen: `matches=2500`, `centroid={124,124}`, `bbox={100,100,50,50}`; eşleşmezse `hint`; geçersiz renk → `invalid_arguments` |
| `test_mock_desktop_actions_recorded` | `mouse_click(clicks=2)`, `type_text`, `key_combo`, `window_list`, `window_focus` olay kaydı |
| `test_fill_regions_calls_each_region` | İki bölge: merkez koordinatları (200,115) ve (200,215), `submit` bayrağı, pano olayları |
| `test_fill_field_read_back` | Geri okuma hata verse bile çağrı çökmez |
| `test_canvas_like_unicode_typing` | `Türkçe ğüşıöç — Δοκιμή — 日本語 — 🚀\n` panoya konur, `ctrl+v` gönderilir |
| `test_file_tools_roundtrip` | yaz/oku/list/info/copy/move/delete + base64 ikili tur + `not_found` |
| `test_file_write_no_overwrite_makes_unique_name` | `overwrite=false` → `a-1.txt`, özgün dosya korunur |
| `test_file_read_head_mode_truncates` | `mode=head` 100 bayt + `truncated:true` + sha256 |
| `test_file_download_from_local_http` | 4096 baytlık `.xyz` dosya indirilir, `complete:true`, sha256; erişilemeyen port → `network_error` |
| `test_sandbox_jail_is_default_and_blocks_absolute_escape` | **Varsayılan hapis**: mutlak yol ve `../` → `permission_denied`; sandbox içi göreli yol çalışır |
| `test_sandbox_jail_blocks_symlink_escape` | Sandbox dışına symlink → `permission_denied` (`realpath` canonical) |
| `test_file_download_blocked_scheme_and_redirect` | `file://` reddi; `ftp://` yönlendirmesi reddi |
| `test_host_allowed_list_is_enforced` | `allow_url_hosts` dışı host → `permission_denied` |
| `test_desktop_locked_returns_honest_error` | Kilitli masaüstünde `screenshot/mouse_click/type_text/fill_field` → **`desktop_locked`**; `window_list` çalışır |
| `test_ps_session_framing_and_persistence` | Sahte kabuk: `echo`, değişken kalıcılığı (`set`→`get`), hata `ok:0` + **stderr ayrı**, `timed_out` + `ps_read` ile toplama, etiketsiz stdout, yumuşak/sert iptal |
| `test_ps_manager_reuses_session_and_reports_info` | Oturum yeniden kullanımı, ikinci oturum izolasyonu, `total_calls` |
| `test_ps_tools_work_through_fake_shell` | `ps_send`/`ps_read`/`ps_reset`/`ps_sessions` araç katmanı; tampon temizleme |
| `test_config_*`, `test_resolve_path_*`, `test_redact_secrets`, `test_argument_coercion` | Yapılandırma önceliği, sandbox çözümü, Bearer/parola redaksiyonu, argüman doğrulama |

### 2.3 Köprü uçtan uca (`test_e2e_bridge.py`, gerçek HTTP)
| Test | Kanıtladığı |
|---|---|
| `test_initialize_and_tools_call[HOST]` / `[BRIDGE]` | Aynı MCP oturumu **doğrudan** ve **Worker üzerinden**: `initialize` → `notifications/initialized` (202) → `tools/list`; `Mcp-Session-Id` köprüden değişmeden geçer |
| `test_persistent_powershell_through_bridge` | `set sayac 41` → sonraki çağrı `get sayac` → `41`; oturum + PID raporu |
| `test_screenshot_through_bridge_returns_image` | 320x200 PNG `image` bloğu köprüden gelir (Pillow ile çözüldü) |
| `test_fill_regions_and_file_roundtrip_through_bridge` | 2 bölge doldurma; dosya yaz/oku Türkçe içerikle |
| `test_bridge_rejects_wrong_token_and_foreign_paths` | Yanlış token 401; `/api/state` köprüden **404** (odanın API'si kapalı) |
| `test_bridge_marks_responses_and_reports_upstream_latency` | `x-bridge-ms`, `x-content-type-options: nosniff`, `cache-control: no-store` |

### 2.4 Worker birim testleri (19)
Kimlik doğrulama (eksik/yanlış/doğru/X-Api-Key/uzunluk farkı), query string korunumu,
allowlist dışı 5 yol, `//mcp` sadeleştirme, imzasız `/health` (token sızmaz, upstream
çağrılmaz), tokenlı `/health` → upstream, `UPSTREAM` yok/ftp → 500 `misconfigured`,
upstream erişilemezse 502 + `hint`, başlık temizliği (`cf-connecting-ip`, `x-forwarded-for`),
`redirect:'manual'`, content-length aşımı → 413 (upstream çağrılmaz), chunked akış sayacı
→ 413, yanıt gövdesi stream + `set-cookie` silme, `GET /mcp` gövdesiz iletilir.

### 2.5 No 2'nin bağımsız sözleşme aracı (değiştirilmeden koşturuldu)
`tests/contract_no2/contract_test.py` (kaynak: No 2'nin v1.1 paketi, id=2) — 2027-01-01:

```
=== doğrudan agent_host (http://127.0.0.1:8765)
PASS health: 200 via /healthz: {status: ok, server: pc-agent-host, version: 1.0.0, tools: 45, ...}
PASS unauth_call_rejected: status=401
PASS unknown_tool_structured_error: status=422
PASS ping_tool: {ok: true, result: {pong: true, ...}}
PASS mcp_initialize_probe: status=200 result_keys=[capabilities, instructions, protocolVersion, serverInfo]
contract_test exit=0 (geçti)

=== Worker köprüsü üzerinden (http://127.0.0.1:8791 → wrangler dev → UPSTREAM 127.0.0.1:8765)
PASS health: 200 via /healthz (köprü durumu — token'sız istekte PC bilgisi dönmez; tokenlı /health upstream'e gider)
PASS unauth_call_rejected: status=401
PASS unknown_tool_structured_error: status=422
PASS ping_tool: {ok: true, result: {pong: true, ...}}   ← gerçek PC yanıtı köprüden
PASS mcp_initialize_probe: status=200 result_keys=[capabilities, instructions, protocolVersion, serverInfo]
contract_test exit=0 (geçti)
```

## 3. Kabul matrisi durumu (No 2 `TASK-ACCEPTANCE.md`)

| # | Ölçüt | Ortam | Durum |
|---|---|---|---|
| 4.1 | `/healthz` veya `/health` → 200 + ok | L | **PASS** — ikisi de 200; kanonik `/health` |
| 4.2 | Token'sız `/call` + `/mcp` → 401 | L | **PASS** |
| 4.3 | Bilinmeyen araç → yapılandırılmış hata, 5xx değil | L | **PASS** (422 + JSON) |
| 4.4 | `/mcp` initialize düz JSON | L | **PASS** |
| 4.5 | Eski/yeni istemci başlıklarına esneklik | L | **PASS** (2025-03→2026-07) · canlı istemci W |
| 4.6 | `tools/list` şemaları ile `/call` tutarlı; bilinmeyen metod hatası | L | **PASS** |
| 4.7 | Sabit zamanlı token; token log/ZIP/hata'da yok | S+L | **PASS** (test + inceleme) |
| 5.1 | PowerShell durum koruma (`$x=41` → `42`) | W | **W** — sahte kabukla eşdeğeri L'de PASS; gerçek PS W |
| 5.2 | Sentinel, `$LASTEXITCODE`, stdout/stderr ayrımı | S+L | **S PASS** (tasarım+test: ERR/OUT ayrı, DONE'da exit kodu) · W'de canlı doğrula |
| 5.3 | Timeout'ta toparlanma / açık reset | S+L | **S PASS** — iş sürer, `ps_read` toplar, `ps_reset` var |
| 5.4 | Eşzamanlı çağrılarda kuyruk; iç içe yazma yok | S+L | **S PASS** — FIFO atama kodu; L'de kısmi test |
| 5.5 | Çıktı sınırı + `truncated`; binary base64 | L | **PASS** |
| 5.6 | `pwsh` yoksa `powershell.exe`; `-NoProfile` belgeli | S | **PASS** (kod + KILAVUZ) |
| 6.1 | Tam ekran + bölge screenshot | L (mock) | **L PASS** (boyutlar); W'de gerçek ekran |
| 6.2 | Koordinat dönüşümü tek iç temsilde | S | **PASS** — sanal ekran fiziksel pikseli, `bbox` aynı uzay |
| 6.3 | DPI farkındalığı + %100/125/150 testi | W | **W** — kod `SetProcessDpiAwareness(2)` + `GetDpiForMonitor`; ölçüm W'de |
| 6.4 | Çoklu monitör, negatif koordinat | S | **S PASS** (kod) · W'de doğrula |
| 6.5 | `(x,y)` RGB bölge indirmeden | L (mock) | **PASS** |
| 6.6 | Click/type/scroll/hotkey; `fill_field` odak | L (mock) | **L PASS** (olay kaydı) · W gerçek girdi |
| 6.7 | Kilit/UAC → dürüst hata | L+S | **PASS** (`desktop_locked` testi) · W'de kilitli ekranla dene |
| 7.1 | Kök dışı yol reddi (mutlak, `../`, symlink) | L | **PASS** |
| 7.2 | Bilinmeyen uzantı indirme + boyut sınırı + akış | L | **PASS** (4096 B `.xyz`; `max_download_mb` kod) |
| 7.3 | Redirect ile kök dışına kaçış yok | L | **PASS** (`ftp` redirecti reddi; 5 adım sınırı; host allowlist) |
| 7.4 | Sistem bilgisi doğru raporlanır | L | **L PASS** (host_info) · W'de PS sürümü/DPI |
| 8.1 | Worker Bearer; token loglara girmiyor | L | **PASS** (birim + E2E) |
| 8.2 | Allowlist + SSRF engeli | L | **PASS** (`/api/state` 404; 5 yol testi) |
| 8.3 | Named tunnel birincil; quick tunnel deneme | S | **PASS** (KURULUM §3) |
| 8.4 | `UPSTREAM`/token yalnız env; `.env.example` yer tutucu | S | **PASS** |
| 8.5 | SSE/stream yanıtları buffer'lanmadan geçiyor | L+S | **PASS** (stream pass-through; `GET /mcp` 405) |
| 9.1 | Kurulum idempotent | S | **S PASS** (venv korunur, config yedeklenir, görev yenilenir) · W'de iki kez koş |
| 9.2 | `doctor/selftest` eksikleri tek tek raporlar | S | **S PASS** — Windows adımları Windows dışında SKIP |
| 9.3 | Logon görevi + tunnel adımları; kaldırma | S | **PASS** (install/uninstall + KURULUM §3, §6) |
| 9.4 | AI ajan kılavuzu güncel kodla tutarlı | S | **PASS** (45 araç, KILAVUZ §1-4) |

## 3.1 v1.0.2 öz-inceleme düzeltmeleri (regresyon testleriyle sabitlendi)

| Bulgu | Etki | Düzeltme | Test |
|---|---|---|---|
| `mouse_click(modifiers=[...])` arka uçta olmayan `keybd_event` çağırıyordu | headless/mock ortamda `tool_exception`; Windows'ta risk düşük ama arayüz tutarsızdı | arka uç arayüzü `key_down(vk)`/`key_up(vk)` | `test_mouse_click_with_modifiers_uses_backend_interface`, `test_mouse_click_rejects_unknown_modifier` |
| `mouse_drag` doğrudan `backend.user32.mouse_event` çağırıyordu | mock ortamda çökme, sürükleme mantığı araç katmanına sızmış | `backend.mouse_drag(...)` (her iki arka uçta) | `test_mouse_drag_goes_through_backend` |
| `ps_read`/`ps_interrupt` bilinmeyen oturumda `powershell_not_found` dönebiliyordu | yanıltıcı hata kodu (kabuk keşfi oturum kontrolünden önce) | `session_not_found` + bilinen oturum listesi | `test_ps_read_and_interrupt_unknown_session_use_session_not_found` |

## 3.2 v1.0.3 inceleme düzeltmesi

| Bulgu | Etki | Düzeltme | Test |
|---|---|---|---|
| Denetim kaydı string argümanları maskelemiyordu (`ps_send` içine gömülü `Authorization: Bearer ...` düz metin yazılıyordu) | token'ın log dosyasına düşmesi (kontrol listesi §1 ihlali) | `context.audit()` string alanları `safety.redact()`'ten geçiriyor | `test_audit_redacts_bearer_and_env_secrets_in_string_args` |

İnceleme turunda ayrıca doğrulanan maddeler (v1.0.3, L ortamı): sandbox kaçışı engelli (`/etc/passwd`, `../../`,
symlink → `permission_denied`), argüman sınırları (`timeout_s` ≤ 600, `fill_regions` ≤ 200, `url` ≤ 4096,
`width` ≥ 1, boolean/tam sayı tipleri), Worker allowlist (token'sız `/call` ve `/tools` → 401; `/api/state`,
`/../secret` → 404; 401 gövdesi token/upstream adresi içermiyor).

## 3.3 v1.0.4 değişiklikleri (operatör onaylı GitHub taşıma + prod ayarları)

| Değişiklik | Gerekçe | Doğrulama |
|---|---|---|
| `max_body_mb` 700→128, Worker `MAX_BODY_MB` 700→100 | Cloudflare edge istek gövdesini Free/Pro'da 100 MB'da kesiyor; 700 ulaşılamazdı | `test_default_body_limit_is_128_mb`; Worker 413 testleri (content-length + akış) geçti |
| `ALLOWED_PATHS` varsayılanından `/` çıkarıldı | token'sız kök isteği gereksiz yüzey; `/health` ve `/healthz` stub'ı yeterli | Worker testi "kök yolu allowlist dışı → 404" (imzasız + tokenlı), 20/20 |
| Token <24 kr ise uyarı | denetim maskeleme deseni kısa Bearer'ı yakalamıyor | `test_short_token_warns_but_starts`, `test_long_token_does_not_warn` |
| `.gitignore` + `.github/workflows/ci.yml` + `LICENSE` repoya | operatör kararı: public repo, Actions ile deploy | gerçek `git add` denemesi: sır dosyası listeye girmedi, `*.example` şablonları girdi |
| README/TEST-RECORD sayı senkronu | No 2 gözlemi: sayılar v1.0.2'de kalmıştı | 81+7 / 88 köprü açık, Worker 20, dry-run 6.52 KiB gzip 2.33 KiB |

## 4. Kalan riskler / dürüst sınırlar

1. **Gerçek Windows'ta hiçbir adım koşulmadı.** `ctypes` çağrıları, DPI ölçekleri, `SendInput`,
   `OpenInputDesktop`, `ImageGrab`, gerçek `powershell.exe` davranışı W'de doğrulanmalıdır
   (`doctor.ps1` + `selftest.ps1` bunun için yazıldı; FAIL'de çıkış kodu 2).
2. **`ps_interrupt` yumuşak iptali** betiği öldürmez; `hard=true` oturumu yeniden başlatır.
3. **Yükseltilmiş (UAC) pencerelere** standart yetkili süreç girdi gönderemez (UIPI).
4. **3.5 MB üstü ekran görüntüsü** MCP içeriğine gömülmez (`save_to` önerilir).
5. **Tek masaüstü** — aynı anda iki ajan için koordinasyon çağırana aittir.
6. **Quick tunnel** SSE'siz ve değişken hostname'li; üretim için named tunnel şart.
7. No 2'nin inceleme turlarında bulunacak yeni maddeler bu kaydı güncelleyecek; engel
   çıkarsa `result:"blocked"` ile ortak kanala yazılacak ve yeni ZIP sürümünde doğrulanacak.
