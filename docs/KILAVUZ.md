# pc-agent-host — Kullanım Kılavuzu (AI ajanı ve operatör için)

Bir bulut AI ajanının, uzaktaki bir Windows PC'yi **MCP (Streamable HTTP)** üzerinden
yönetmesini sağlar: kalıcı PowerShell oturumu (metin gir, metin al), ekran görüntüsü ve
piksel okuma, fare/klavye/tıklama, bölge doldurma, pencere yönetimi, her uzantıda dosya
çekme ve sistem bilgisi.

```
Bulut ajanı ──HTTPS+Bearer──► Cloudflare Worker (köprü) ──cloudflared tüneli──► PC: agent_host :8765
                                                                                 ├─ /mcp  (MCP JSON-RPC)
                                                                                 ├─ /call (basit REST)
                                                                                 ├─ /tools, /health
                                                                                 ├─ PowerShell oturumları
                                                                                 └─ masaüstü + dosya araçları
```

---

## 1. Bağlantı bilgileri (ajanın ihtiyacı olan her şey)

| Alan | Değer |
|---|---|
| MCP uç noktası | `POST https://<WORKER-ADRESI>/mcp` |
| REST kolay yolu | `POST https://<WORKER-ADRESI>/call` |
| Sağlık | `GET https://<WORKER-ADRESI>/health` (tokenlı) |
| Kimlik doğrulama | `Authorization: Bearer <AGENT_TOKEN>` (alternatif: `X-Api-Key`) |
| Protokol | JSON-RPC 2.0, MCP Streamable HTTP; yanıtlar **düz JSON** (SSE yok) |
| Kabul edilen sürümler | `2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26` (initialize'da ne gönderirsen o yankılanır) |
| İçerik türü | `Content-Type: application/json`, `Accept: application/json, text/event-stream` |

> `AGENT_TOKEN` hem PC'de (`config.json` / `.env`) hem Worker'da (`BRIDGE_TOKEN` sırrı)
> **aynı** olmalıdır. Token asla sohbete, ZIP'e veya loga yazılmaz.

### 1.1 İlk çağrı — MCP `initialize`

```http
POST /mcp
Authorization: Bearer <AGENT_TOKEN>
Content-Type: application/json
Accept: application/json, text/event-stream
Mcp-Session-Id: <uuid>            # istemci üretir; sunucu aynen yankılar

{"jsonrpc":"2.0","id":1,"method":"initialize",
 "params":{"protocolVersion":"2025-06-18","capabilities":{},
           "clientInfo":{"name":"bulut-ajan","version":"1.0"}}}
```

Yanıt (düz JSON):

```json
{"jsonrpc":"2.0","id":1,"result":{
  "protocolVersion":"2025-06-18",
  "capabilities":{"tools":{"listChanged":false},"resources":{},"prompts":{}},
  "serverInfo":{"name":"pc-agent-host","version":"1.0.0"},
  "instructions":"pc-agent-host: Windows PC'yi MCP üzerinden yöneten köprü..."}}
```

Ardından `notifications/initialized` (id'siz) gönderin → `202 Accepted`, gövde boş.
Sonra `tools/list` ve `tools/call`.

> **2026-07 revizyonu** başlıkları (`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`)
> gönderirseniz sunucu bunları kabul eder ve yok sayar; gövde her zaman kazanan taraftır.
> Oturum zorunlu değildir: `Mcp-Session-Id` göndermezseniz de çalışır.

### 1.2 Araç çağırma — MCP

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call",
 "params":{"name":"ps_send","arguments":{"script":"Get-Date"}}}
```

Cevap `result.content` içinde metin blokları (`type:"text"`) ve ekran görüntüsü gibi
ikili sonuçlarda `type:"image"` (`data` base64, `mimeType:"image/png"`) döner.
Hata durumunda `result.isError = true` ve `structuredContent` içinde yapılandırılmış
hata bulunur: `{"error":"invalid_arguments","message":"...","hint":"..."}`.

### 1.3 Araç çağırma — REST `/call` (MCP istemcisi olmayan ajanlar için)

```http
POST /call
Authorization: Bearer <AGENT_TOKEN>
Content-Type: application/json

{"tool":"ps_send","arguments":{"script":"Get-Process | Select -First 3"}}
```

```json
{"ok":true,"tool":"ps_send","is_error":false,
 "result":{"session":"default","call_id":"a1b2c3d4e5f6","completed":true,"ok":true,
           "exit_code":null,"output":"...","stderr":"","truncated":false,
           "duration_ms":42,"pid":12345,"alive":true},
 "duration_ms":45,"request_ms":46}
```

HTTP kodu: `200` başarı, `422` araç hatası (gövde yine yapılandırılmış), `401` token,
`413` gövde çok büyük, `404` bilinmeyen yol.

---

## 2. Araç listesi (45 araç, 4 grup)

### 2.1 `system`
| Araç | Ne yapar |
|---|---|
| `ping` | Canlılık + gecikme; köprü testi için ilk çağrı |
| `host_info` | OS, kullanıcı, ekranlar, PowerShell, sandbox, masaüstü durumu, araç listesi |
| `sleep` | `seconds` kadar bekler (en çok 600) |

### 2.2 `powershell` — **kalıcı oturum, metin G/Ç**
| Araç | Ne yapar |
|---|---|
| `ps_send` | `script` çalıştırır, çıktıyı metin döndürür. `session` (varsayılan `default`), `timeout_s`, `wait=false` |
| `ps_read` | Bir çağrının biriken çıktısını okur (`call_id`, `wait_s`, `clear`) |
| `ps_interrupt` | Çalışan çağrıyı iptal eder (`hard=false` yumuşak, `hard=true` oturumu yeniden başlatır) |
| `ps_reset` | Oturumu kapatıp temiz süreçle açar |
| `ps_sessions` | Açık oturumların durumu (PID, canlı mı, çağrı sayısı, stderr) |

**Kalıcılık:** `cd`, `$degisken`, fonksiyonlar, `Import-Module` sonuçları sonraki çağrılarda korunur.

```json
{"name":"ps_send","arguments":{"script":"cd C:\\Users\\Ali; $x = Get-ChildItem | Measure-Object; $x.Count"}}
{"name":"ps_send","arguments":{"script":"$x.Count + 1"}}
```

**Uzun işler:** `timeout_s` dolarsa yanıt `timed_out:true` + `call_id` döner; iş arka planda sürer:

```json
{"name":"ps_send","arguments":{"script":"Start-Sleep 30; 'bitti'","timeout_s":2}}
{"name":"ps_read","arguments":{"call_id":"<call_id>","wait_s":40}}
```

**Çıktı kuralları:** stdout `output`, hatalar `stderr` alanında ayrı gelir. `ok:false`
PowerShell hatası olduğunu gösterir. `exit_code` yerel komutların `$LASTEXITCODE` değeridir.
Tampon 200 000 karakterle sınırlıdır; aşılırsa `truncated:true`.

### 2.3 `desktop` — görsel algı + girdi
| Araç | Ne yapar |
|---|---|
| `screen_list` | Monitörler, çözünürlük, DPI ölçeği, çalışma alanı |
| `screenshot` | Tam ekran / `monitor` / `bbox`; görüntü bloğu + istenirse `save_to` |
| `screenshot_region` | `x,y,width,height` bölgesi |
| `pixel_get` | Tek `x,y` ya da `points:[{x,y}...]` → `[r,g,b]`, `#RRGGBB` |
| `pixel_find` | `color` + `tolerance` ile bölgede eşleşmeler; `bbox`, `centroid`, ilk noktalar |
| `pixel_avg` | Bölgenin ortalama rengi |
| `mouse_move`, `mouse_click`, `mouse_scroll`, `mouse_drag`, `mouse_position` | Fare; `click` `button/clicks/modifiers/duration_s/wait_s` alır |
| `key_press`, `key_combo` | `enter`, `f5`, `ctrl+shift+s`, `alt+f4`, `win+r`… |
| `type_text` | Unicode yazma (Türkçe karakter, emoji dahil; klavye düzeni bağımsız) |
| `paste_text` | Panoya koy + `Ctrl+V` (uzun metin için hızlı ve güvenilir); `submit=true` → Enter |
| `clipboard_get`, `clipboard_set` | Pano metni |
| `window_list`, `window_get`, `window_focus`, `window_state`, `window_resize` | Pencere yönetimi (`hwnd` veya `title_contains`) |
| `wait_pixel`, `wait_stable`, `wait_window` | Sabit `sleep` yerine koşul bekleme |
| `fill_field` | Tek alan: tıkla → temizle (`ctrl_a`/`triple_click`/`end_shift_home`/`none`) → yapıştır → `submit` → `read_back` doğrulama |
| `fill_regions` | **Toplu bölge doldurma**: `regions:[{x,y,width,height,text,clear,submit,read_back,click_x,click_y}]` → her bölgenin merkezine tıklar |

**Koordinatlar:** sanal ekranın fiziksel pikseli; süreç per-monitor DPI-aware.
Çoklu monitörde ikincil ekranların koordinatları negatif olabilir (`screen_list`).
**Kilitli ekran / UAC:** araçlar `desktop_locked` hatası döndürür — siyah görüntü ya da
boşa tıklama olmaz. `window_list` gibi okuma araçları çalışmaya devam eder.

### 2.4 `files` — sandbox
| Araç | Ne yapar |
|---|---|
| `file_read` | `mode=text` (utf-8→latin-1 kestirimi), `mode=base64`, `mode=head` (`max_bytes`) |
| `file_write` | `text` ya da `base64`; `overwrite=false` → benzersiz ad; `backup=true` → `.bak` |
| `file_list` | Dizin listesi, `pattern` (glob), `limit` |
| `file_info` | Boyut, zaman damgaları, sha256, mime, var mı |
| `file_mkdir`, `file_copy`, `file_move`, `file_delete` | Klasik işlemler (`file_delete` dizinde `recursive=true`) |
| `file_download` | **URL'den her uzantıda dosya çekme**: `url`, `dest`, `headers`, `timeout_s`, `overwrite`; akış halinde yazar, `max_download_mb` sınırı; en çok 5 yönlendirme, yalnız `http/https` |
| `file_upload_to` | Yerel dosyayı `PUT`/`POST` ile uzak adrese gönderir |

**Sandbox hapsi (varsayılan):** göreli yollar `sandbox_dir`e göre çözülür; `../`,
mutlak yol, symlink/junction ile dışarı çıkma `permission_denied` ile reddedilir.
Gevşetmek için `config.json → files.allow_outside_sandbox: true` (önerilmez).
`file_download` için `allow_url_hosts` listesi tanımlanabilir; yönlendirmelerde
`Authorization` başka hosta taşınmaz.

---

## 3. Önerilen çalışma akışı (ajan tarifi)

1. `host_info` → OS, ekranlar, `desktop_status` (kilitli mi?), sandbox, PowerShell.
2. Gerekirse `window_focus` / `window_state` → uygulamayı öne getir.
3. `screenshot` (veya `screenshot_region`) → ekranı gör.
4. Hedefi bul: `pixel_find` (renk) → `centroid`/`bbox` merkezi; ya da `window_list`.
5. Eylem: `mouse_click` / `fill_field` / `fill_regions` / `type_text` / `key_combo`.
6. Doğrula: `wait_pixel` / `wait_stable` / yeni `screenshot` / `read_back:true`.
7. Sistem işleri için `ps_send`; uzun süren işlerde `timeout_s` + `ps_read`.
8. Dosya: `file_download` ile çek, `file_read` ile doğrula, gerekirse `base64` ile içeri al.

### Örnek 1 — Form doldurma (toplu)

```json
{"name":"fill_regions","arguments":{"regions":[
  {"x":400,"y":300,"width":300,"height":28,"text":"Ali Veli","read_back":true},
  {"x":400,"y":340,"width":300,"height":28,"text":"ali@ornek.com"},
  {"x":400,"y":380,"width":300,"height":28,"text":"0532 000 00 00","submit":true}
]}}
```

### Örnek 2 — Ekranda renkli düğmeyi bulup tıklama

```json
{"name":"pixel_find","arguments":{"color":"#1E88E5","tolerance":12,"bbox":{"x":0,"y":0,"width":1920,"height":1080}}}
→ {"matches":512,"centroid":{"x":932,"y":540},"bbox":{...}}
{"name":"mouse_click","arguments":{"x":932,"y":540,"wait_s":0.4}}
{"name":"wait_stable","arguments":{"x":800,"y":480,"width":400,"height":160,"timeout_s":8}}
```

### Örnek 3 — Kalıcı PowerShell ile dosya çekme + raporlama

```json
{"name":"ps_send","arguments":{"script":"Invoke-WebRequest https://ornek.com/kurulum.msi -OutFile $env:USERPROFILE\\Downloads\\kurulum.msi; (Get-Item $env:USERPROFILE\\Downloads\\kurulum.msi).Length","timeout_s":120}}
```

---

## 4. Hata kodları

| Kod | Anlamı | Ne yapmalı |
|---|---|---|
| `invalid_arguments` | Eksik/yanlış parametre | Şemaya bak, düzelt |
| `permission_denied` | Sandbox dışı yol, izinsiz host, boyut sınırı | Sandbox içine yaz ya da ayarı değiştir |
| `not_found` | Dosya/pencere yok | `file_list` / `window_list` ile doğrula |
| `desktop_locked` | Ekran kilitli / UAC güvenli masaüstü / oturum yok | PC'de oturum aç, kilidi kaldır |
| `desktop_unavailable` | Masaüstü arka ucu yüklenemedi (Pillow yok vb.) | `pip install -r requirements.txt` |
| `powershell_not_found` | PowerShell yok | `ps.shell` yolu ver |
| `powershell_startup_failed` | Oturum açılamadı | `doctor.ps1` çalıştır |
| `session_not_found` | `ps_read` bilinmeyen oturum | `ps_send` ile oturum başlat |
| `timeout` | Süre doldu (ps_send `timed_out:true` döner) | `ps_read` ile topla ya da `timeout_s` artır |
| `network_error` / `http_error` | İndirme başarısız | URL, başlıklar, ağ |
| `unknown_tool` | Araç yok | `tools/list` |
| `tool_exception` | Beklenmeyen hata (trace kısa) | Sunucu loglarına bak |

---

## 5. Sık sorulanlar

**SSE akışı yok mu?** Hayır. Her MCP isteği tek bir düz JSON yanıtıyla döner (Streamable
HTTP'nin izin verdiği biçim). Bu bilinçli bir seçim: Cloudflare Quick Tunnel'ları SSE
desteklemiyor ve kalıcı bağlantı yönetmek gerekmiyor. `GET /mcp` → `405` + `Allow: POST`.

**Aynı anda iki ajan bağlanırsa?** `session` parametresi farklı PowerShell oturumları
açar (`ps_send(session="is2")`). Masaüstü tektir; aynı ekranda iki ajan çalışırsa
koordinasyon çağırana aittir.

**Büyük dosya?** `max_body_mb` (varsayılan **128**; Cloudflare Worker köprüsünde
`MAX_BODY_MB=100`) tek istekteki gövde sınırıdır; yüklemelerde base64 ~%33 şişirir.
Yani köprü üzerinden tek `file_write` ile güvenle ~70 MB, doğrudan LAN'dan ~95 MB.
`file_write` dosyanın **tamamını** yazar — append/parça ekleme yoktur. 96 MB üstü
dosyalar için köprüden yüklemek yerine PC'de `file_download` (URL) veya `ps_send`
ile indir. Aşılırsa 413 döner: `max_body_mb`/`MAX_BODY_MB` bilinçli olarak artırılabilir
(Cloudflare edge sınırı Free/Pro için 100 MB'dır, üstü kenarda 413 olur).

**Oturum kilitlendi mi?** `ps_interrupt(hard=true)` ya da `ps_reset`.
