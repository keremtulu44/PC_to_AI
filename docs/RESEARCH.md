# Mimari kararlar — pc-agent-host (No 1 araştırma notu)

> Bu dosya **kararları ve gerekçelerini** tutar. No 2'nin bağımsız araştırma/çürütme notu
> `docs/RESEARCH-no2-curutme.md` dosyasındadır (PowerShell sentinel, DPI, güvenlik,
> kabul kriterleri başlıkları) ve bu belgeyle çelişmez; ek kaynaktır.
> Kaynaklar: MCP Streamable HTTP şartnamesi (2025-03-26, 2025-06-18, 2025-11-25, 2026-07-28
> revizyonları), Cloudflare Tunnel / Quick Tunnel dokümanları, workers-sdk (wrangler 4.86).

## K1 — Taşıma: MCP Streamable HTTP, tek uç nokta, **düz JSON yanıt**

**Karar:** `POST /mcp` JSON-RPC 2.0 uç noktası; her istek tek HTTP POST; yanıt her zaman
`Content-Type: application/json`; SSE akışı sunulmuyor (`GET /mcp` → `405` + `Allow: POST`).

**Gerekçe:**
- Şartname (2025-03-26+) sunucunun istek başına ya düz JSON ya da SSE dönebileceğini
  söyler; istemciler ikisini de desteklemek zorundadır. Düz JSON geçerli bir uygulamadır.
- Cloudflare **Quick Tunnel'ları SSE desteklemiyor** ve hostname her açılışta değişiyor.
  Düz JSON seçimi, quick tunnel ile deneme yapılabilsin diye taşıma riskini sıfırlar.
- Sunucu **durumsuzdur**: `Mcp-Session-Id` gönderilirse yankılanır, gönderilmezse çalışır.
  Bu, 2026-07 revizyonundaki "oturumsuz, `_meta` tabanlı" modele de uyar.

**Sürüm uyumu:** `initialize` istemcinin gönderdiği `protocolVersion` desteklenen
listede (`2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26`) ise aynen yankılanır,
değilse `2025-06-18`e düşülür. Yeni revizyonun başlıkları (`MCP-Protocol-Version`,
`Mcp-Method`, `Mcp-Name`) kabul edilip yok sayılır; başlık-gövde çelişkisi 400 döndürmez
çünkü eski istemciler bu başlıkları göndermez ve gövde tek doğruluk kaynağıdır.

## K2 — Kimlik doğrulama: tek paylaşılan Bearer sır, iki katmanda

**Karar:** `AGENT_TOKEN` (PC, `config.json`/`.env`) = `BRIDGE_TOKEN` (Worker sırrı).
Her istekte `Authorization: Bearer …` (ya da `X-Api-Key`); sabit zamanlı karşılaştırma
(`hmac.compare_digest` / elle yazılmış XOR döngüsü). Token loglara, hata metinlerine,
`.zip` içine, `/health` ve `/` yanıtına girmez. `redact()` hata çıktılarında Bearer ve
parola desenlerini maskeler.

**Gerekçe:** Kullanıcı isteğindeki "hem PC'de hem ajanda aynı token" şartı. İki katman:
Worker isteği PC'ye iletmeden doğrular (PC'yi tarama trafiğinden korur), PC de kendi
tarafında doğrular (Worker yanlış yapılandırılmış olsa bile kapı açılmaz).
`allow_unauthenticated` yalnızca yerel test içindir ve varsayılan kapalıdır.

## K3 — PowerShell: tek uzun ömürlü süreç, satır protokolü, ayrı stdout/stderr

**Karar:** Oturum başına bir `powershell.exe`/`pwsh` süreci (`-NoLogo -NonInteractive
-ExecutionPolicy Bypass -NoProfile -File ps_session.ps1`). Python tarafı stdin'e
`PCHOST|CMD|<callId>|<base64 betik>` yazar. Betik `Invoke-Expression` ile **aynı kapsamda**
çalışır. Süreç stdout'a `PCHOST|OUT|<callId>|<b64>`, `PCHOST|ERR|<callId>|<b64>`,
`PCHOST|DONE|<callId>|<ok>|<exit>` yazar. Ayırıcı `|` seçildi: etiketlerde, call id'de ve
base64 alfabesinde bulunmaz; `String.Split([char]'|')` PowerShell 5.1 ve 7'de aynı
davranır (`###` ayırıcısı `String.Split('###')` ile **her `#` karakterinden** bölünüyordu —
geliştirme sırasında yakalanan gerçek hata, birim testle sabitlendi).

**Gerekçe ve ayrıntılar:**
- Kalıcılık: `cd`, `$degisken`, fonksiyonlar, modüller aynı kapsamda kaldığı için sürer
  (`$global:` değişkenler yeni çağrıda okunur). Kabul ölçütü 5.1 bu şekilde karşılanır.
- `ErrorRecord` nesneleri `2>&1` ile akarken **ERR** kanalına, başarılı nesneler **OUT**
  kanalına gider → `output` ve `stderr` ayrı alanlar (ölçüt 5.2). `$LASTEXITCODE` DONE
  satırında taşınır; ayrıca `$Error` sayacı arttıysa hata satırları ERR'a eklenir.
- **Eşzamanlılık (ölçüt 5.4):** PowerShell komutları FIFO işler. Python tarafı `_current`
  işaretçisini DONE geldiğinde sıradaki bekleyen çağrıya kaydırır; etiketsiz stdout
  (Write-Host, yerel programlar) o an çalışan çağrıya atfedilir. Pipe'a iç içe yazma yoktur.
- **Zaman aşımı (ölçüt 5.3):** `timeout_s` dolunca çağrı `timed_out:true` + `call_id`
  döner, iş süreçte sürmeye devam eder, `ps_read(call_id, wait_s)` çıktıyı toplar.
  Yumuşak `ps_interrupt` çıktı toplamayı durdurur; `hard=true` ya da `ps_reset` oturumu
  yeniden başlatır (değişkenler sıfırlanır, bu açıkça bildirilir).
- **Tampon (ölçüt 5.5):** 200 000 karakter; aşılırsa en eski satırlar düşürülür,
  `truncated:true` işaretlenir. İkili veri `file_*` base64 araçlarıyla taşınır.
- **Kabuk seçimi (ölçüt 5.6):** `ps.shell` → `pwsh.exe` → `powershell.exe` → mutlak yollar;
  `-NoProfile` varsayılan, `-ExecutionPolicy Bypass` her çağrıda verilir.

## K4 — Masaüstü: ctypes + Pillow, per-monitor DPI, dürüst hata

**Karar:** Ekran görüntüsü `PIL.ImageGrab` (`all_screens=True`, `bbox=`), girdi `user32`
(`SetCursorPos`, `mouse_event`, `keybd_event`, `SendInput` + `KEYEVENTF_UNICODE`),
pencere `EnumWindows`/`SetForegroundWindow`/`ShowWindow`/`MoveWindow`. Başlangıçta
`shcore.SetProcessDpiAwareness(2)`; `screen_list` her monitör için `GetDpiForMonitor`
ölçeğini verir. Koordinat uzayı **tek**: sanal ekranın fiziksel pikseli
(`GetSystemMetrics(76..79)`), `bbox` kırpma penceresi ile aynı uzayda.

**Gerekçe:**
- `SendInput` + `KEYEVENTF_UNICODE` klavye düzeninden bağımsızdır: Türkçe karakter,
  emoji, CJK doğrudan yazılır; `keybd_event` yalnızca kısayol tuşları için kullanılır.
- Uzun metinlerde pano + `Ctrl+V` (`paste_text`, `fill_field`) çok daha hızlı ve güvenilir;
  `restore_clipboard` önceki içeriği geri koyar.
- **Kilitli ekran (ölçüt 6.7):** `OpenInputDesktop` + `GetUserObjectInformationW` ile
  etkin masaüstü adı okunur (`Winlogon`, `Screen-saver` → kilitli). Kilitliyken girdi ve
  ekran görüntüsü araçları `desktop_locked` döndürür (siyah kare ya da boşa tıklama yok);
  `window_list` gibi okuma araçları çalışmaya devam eder. Sonuç 1 sn önbelleklenir.
- **Çoklu monitör (ölçüt 6.4):** `screenshot(monitor=i)` ve `screen_list` negatif
  koordinatları raporlar; `bbox` negatif x/y kabul eder.
- **Hedef bulma:** `pixel_find` renk + toleransla eşleşen piksellerin sayısını, sınırlayıcı
  kutuyu, ağırlık merkezini ve ilk noktaları döndürür; `pixel_get` tek/çoklu nokta okur;
  `pixel_avg` bölge ortalaması verir; `wait_pixel`/`wait_stable` koşul bekler.
- **Bölge doldurma:** `fill_regions` her bölgenin merkezine tıklar, `clear_mode`
  (`ctrl_a`/`triple_click`/`end_shift_home`/`none`) ile temizler, yapıştırır ya da tuş
  tuş yazar, istenirse `Enter` ve `read_back` (`Ctrl+A`/`Ctrl+C` → panodan doğrulama) yapar.
- **Windows dışı:** `HeadlessBackend` 1920x1080 deterministik sahte ekran üretir; gerçek
  girdi çağrıları `unsupported_platform` ile reddedilir (`AGENT_MOCK_DESKTOP=1` yalnızca
  kuru çalıştırma içindir). Bu, DPI/kırpma/piksel mantığının Linux'ta test edilebilmesini
  sağlar; Windows gerektiren davranışlar test kaydında ayrıca işaretlenir.

## K5 — Dosya/sandbox: varsayılan hapis, akışlı indirme

**Karar:** `files.allow_outside_sandbox` **varsayılan false**. Yollar `os.path.realpath`
ile canonical hale getirilir; symlink/junction ile dışarı çıkma `permission_denied`dır
(ölçüt 7.1). `file_download` akış halinde yazar (bellek şişmez), `max_download_mb` sınırı
uygular, yalnız `http/https`, en çok 5 yönlendirme, her yönlendirmede şema ve izinli host
kontrolü, farklı hosta `Authorization` taşımaz (ölçüt 7.2, 7.3). `file_write` `text` ya da
`base64` alır — uzantı ne olursa olsun yazar; `overwrite=false` benzersiz ad üretir.

**Gerekçe:** Ajan PC'de güçlü yetkilere sahip; varsayılan olarak yazma/okuma alanını
sınırlamak yanlış yapılandırmanın etkisini azaltır. Kullanıcı isterse `config.json`dan
gevşetir; `file_info`/`file_read` hâlâ canonical yol döndürür.

## K6 — Cloudflare: Worker önde, named tunnel arkada

**Karar:**
```
ajan → https://<worker>/mcp  (Bearer)  → Worker: allowlist + 413 + stream pass-through
                                        → UPSTREAM (tünel hostname'i, https)
                                        → cloudflared named tunnel (token ile)
                                        → http://127.0.0.1:8765/mcp
```
Worker `ALLOWED_PATHS` varsayılanı `/mcp,/call,/tools,/health,/healthz` (v1.0.4'te kök yolu çıkarıldı); `..`, `%2e`,
`\`, çift eğik çizgi reddedilir; odanın `/api/*` yolları köprüden **404**'tür (SSRF kapalı,
ölçüt 8.2). İmzasız `/health` yalnızca köprü durumunu söyler, PC bilgisi sızdırmaz.
`content-length` varsa hemen 413, yoksa gövde akışı sayılarak kesilir. Yanıt gövdesi
`new Response(upstream.body)` ile buffer'lanmaz (ölçüt 8.5), `set-cookie` silinir,
`x-bridge-ms` eklenir, `redirect: 'manual'`. `fetch` 2xx–5xx dışı status döndürürse
(ör. gövde kesintisinde status 0) 502 + yapılandırılmış hata döner — Response kurucusunun
status aralığı hatasına düşülmez.

**Named tunnel birincil (ölçüt 8.3):** Dashboard → Tunnels → token → `.env:TUNNEL_TOKEN`,
`run-server.ps1` `cloudflared tunnel --no-autoupdate run --token …` ile başlatır; public
hostname → `http://127.0.0.1:8765`. Quick tunnel yalnızca `-QuickTunnel` ile, açık uyarıyla.

**Sırlar (ölçüt 8.4):** `wrangler secret put BRIDGE_TOKEN` / `UPSTREAM`; depoda yalnız
`.env.example` ve `.dev.vars.example` yer tutucuları var. `wrangler.toml` içinde sır yok.

## K7 — Kurulum ve tanılama: idempotent, dürüst

**Karar:** `install.ps1` (venv + bağımlılık + token üretimi + `config.json` yedekli yazım +
`.env` ACL kısıtı + `PCAgentHost` zamanlanmış görevi), `doctor.ps1` (14 kontrol; JSON
çıktısı; FAIL'de çıkış kodu 2), `selftest.ps1` (gerçek çağrılarla uçtan uca test; Windows
dışında Windows'a özgü adımlar **SKIP**, asla PASS değil), `run-server.ps1` (iki süreç
gözetimi + log rotasyonu), `uninstall.ps1` (`-RemoveFiles`, `-KeepSandbox`).
Tüm `.ps1` dosyaları **UTF-8 BOM** ile yazılır (Windows PowerShell 5.1 BOM'suz dosyada
Türkçe karakterleri bozar).

## K8 — Gözlemlenebilirlik ve hata sözleşmesi

- `GET /health` (takma adlar `/healthz`, `/api/health`, `/api/healthz`): sürüm, araç sayısı,
  platform, `desktop_status`, PS oturum sayısı, `canonical_health_path`. Token **yok**.
- Hatalar `{error, message, hint?, details?}`; `/call` araç hatasında HTTP 422 döner ama
  gövde her zaman JSON'dur; `/mcp` araç hatasını `result.isError=true` +
  `structuredContent` olarak taşır (JSON-RPC hatası yalnızca protokol hatalarında).
- `Server:` başlığı sürümü söyler; `Cache-Control: no-store`; `X-Content-Type-Options: nosniff`.
- Bilinmeyen araç `unknown_tool`; beklenmeyen istisna `tool_exception` + kısa trace (log
  tarafında tam trace). İstek gövdesi sınırı aşılırsa bağlantı `413` + `Connection: close`
  ile kapatılır; gövde sınırlı (96 MB) miktarda boşaltılır ki istemci yanıtı okuyabilsin.

## K9 — Açık kalan riskler (dürüst liste)

1. **Gerçek Windows'ta doğrulanmadı.** Bu sandbox Linux; PowerShell protokolü sahte kabukla,
   masaüstü mantığı `HeadlessBackend` ile doğrulandı. `ctypes` çağrıları, DPI ölçekleri,
   UIPI/yükseltilmiş pencereler, çoklu monitör ve `SendInput` davranışı hedef Win 11'de
   `doctor.ps1` + `selftest.ps1` ile doğrulanmalıdır (matriste W satırları).
2. **`ps_interrupt` yumuşak iptali betiği durdurmaz** (boru üzerinden Ctrl+C iletilemez);
   gerçek durdurma `hard=true` ile oturum yeniden başlatmaktır. Kılavuzda açıkça yazılıdır.
3. **UAC/yükseltilmiş pencereler:** yükseltilmiş bir pencereye `SendInput` gönderilemez
   (UIPI). Sunucu yönetici olarak çalıştırılırsa bu sınır kalkar; belgelenmiştir.
4. **Ekran görüntüsü 3.5 MB'ı aşarsa** MCP içeriğine gömülmez, `save_to` ile dosyaya
   yazılması önerilir (yanıtta `note` döner).
5. **Tek masaüstü:** aynı anda iki ajan masaüstü araçlarını kullanırsa koordinasyon çağırana
   aittir (PowerShell oturumları ayrıdır, ekran tektir).
6. **Quick tunnel** üretim için uygun değil (SSE yok, hostname değişken, 200 eşzamanlı istek).
