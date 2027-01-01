# Kabul / test matrisi — Task #4–#9 (Plan 11 / Task #10)

> Sahibi: No 2 · Durum: hazırlık (No 1 kodu gelince her satır kanıtıyla işaretlenecek)
> Kural: Linux'ta koşulamayan satır "PASS" yazılmaz; "Windows 11'de doğrulanacak" olarak kalır.
> Ortam kısaltmaları: **L** = Linux sandbox'ta koşulabilir · **W** = hedef Win 11 PC gerekli · **S** = statik inceleme (kod okuma)

## Task #4 — PC agent_host çekirdeği: MCP JSON-RPC (/mcp), Bearer auth, REST /call, /health

| # | Kabul ölçütü | Ortam | Kanıt |
|---|---|---|---|
| 4.1 | Sağlık yolu çalışıyor: `/healthz` **veya** `/health` → 200 ve `{"ok": true}` (hangisi kanonik, No 1 teyit edecek; harness ikisini de dener) | L | contract_test `health` |
| 4.2 | Token'sız `/call` ve `/mcp` → 401/403; yanlış token → 401 | L | contract_test `unauth_call_rejected` (+ No 1 kodu gelince /mcp varyantı) |
| 4.3 | Yetkili bilinmeyen araç → yapılandırılmış hata (`ok:false`/`error`), 5xx değil, stack trace yok | L | contract_test `unknown_tool_structured_error` |
| 4.4 | `POST /mcp` JSON-RPC `initialize` → 200, `result` içinde protocolVersion/capabilities/serverInfo; düz JSON da kabul, SSE (`data:`) da ayrıştırılabilir | L | contract_test `mcp_initialize_probe` (bilgilendirici; yoksa WARN) |
| 4.5 | Eski (2025-03→2025-11, `Mcp-Session-Id`) ve yeni (2026-07, oturumsuz/_meta) istemci başlıklarına esnek kabul — No 1 Event 68 kararı | L/W | canlı istemciyle koşu notu |
| 4.6 | `tools/list` şemaları ile `/call` argümanları tutarlı; bilinmeyen metoda JSON-RPC hata nesnesi | L | sözleşme testi genişletilecek |
| 4.7 | Token karşılaştırması sabit zamanlı; token log/hata/ZIP'te yok | S | kod incelemesi |

## Task #5 — Kalıcı PowerShell oturumu (ps_send/read/interrupt/reset)

| # | Kabul ölçütü | Ortam |
|---|---|---|
| 5.1 | Durum koruma: `$x=41` sonrası ayrı çağrıda `$x+1` → `42` (konum/değişken/ortam sürer) | W |
| 5.2 | Sentinel ile komut sonu algılanıyor; `$LASTEXITCODE` doğru dönüyor; stdout/stderr ayrımı net | W (+S: tasarım incelemesi) |
| 5.3 | Timeout'ta oturum kilitlenmeden toparlanma **veya** açık `session_reset` bildirimi | W |
| 5.4 | Eşzamanlı çağrılarda kuyruk/kilit; pipe'a iç içe yazma yok | W (+S) |
| 5.5 | Çıktı üst sınırı + `truncated` işareti; uzun/binary çıktı güvenli (base64) | W |
| 5.6 | `pwsh` yoksa `powershell.exe` yedeği ve `-NoProfile` davranışı belgeli | W/S |

## Task #6 — Masaüstü: screenshot, piksel, fare/klavye, pencere, form doldurma

| # | Kabul ölçütü | Ortam |
|---|---|---|
| 6.1 | Tam ekran + bölge screenshot; bölge boyutları istenenle aynı | W |
| 6.2 | Koordinat dönüşümleri tek iç temsilde doğru (MSS left/top/w/h ≠ PIL crop ≠ PyAutoGUI region) | W/S |
| 6.3 | DPI farkındalığı ayarlı ve raporlanıyor; %100/%125/%150'de click koordinatı hedefi vuruyor | W |
| 6.4 | Çoklu monitör: negatif koordinatlar + monitör seçimi çalışıyor | W |
| 6.5 | Piksel okuma: `(x,y)` RGB değeri bölge indirmeden dönüyor | W |
| 6.6 | Click/type/scroll/hotkey temel senaryosu; `fill_field` önce odağı doğruluyor | W |
| 6.7 | Kilit ekranı/UAC/elevation (UIPI) → dürüst hata, sessiz yutma yok | W |

## Task #7 — Dosya/sandbox + sistem bilgisi

| # | Kabul ölçütü | Ortam |
|---|---|---|
| 7.1 | Kök dışı yol (`../`, mutlak yol, symlink/junction) reddediliyor | L (mantık) + W (junction) |
| 7.2 | Bilinmeyen uzantılı dosya çekilebiliyor; boyut üst sınırı + chunk ile bellek şişmeden | W |
| 7.3 | URL indirmede hedef kök kontrolü; redirect ile kök dışına kaçış yok | L/W |
| 7.4 | Sistem bilgisi (OS sürümü, pwsh varlığı, DPI, monitörler) doğru raporlanıyor | W |

## Task #8 — Cloudflare Worker köprüsü + cloudflared + env şablonları

| # | Kabul ölçütü | Ortam |
|---|---|---|
| 8.1 | Worker'da Bearer doğrulama; yanlış/eksik token 401, token loglara girmiyor | L (wrangler dev varsa) / W |
| 8.2 | Yalnızca allowlist yollar (`/mcp`, `/call`, sağlık) upstream'e; `..`/mutlak URL/redirect = SSRF engelli | L/S |
| 8.3 | Named tunnel birincil yol belgeli; quick tunnel yalnızca deneme (SSE yok, değişken hostname, istek sınırı notu) | S |
| 8.4 | `UPSTREAM` ve token yalnızca env/secret; `.env.example` yer tutuculu, gerçek değer yok | S |
| 8.5 | SSE/streamable-HTTP yanıtları Worker/cloudflared arkasında buffer'lanmadan geçiyor (erken kopma oturumu bozmuyor) | W |

## Task #9 — Kurulum / doctor / selftest + ajan kılavuzu

| # | Kabul ölçütü | Ortam |
|---|---|---|
| 9.1 | Kurulum idempotent; ikinci koşu bozmuyor | W |
| 9.2 | `doctor/selftest` eksikleri tek tek raporluyor; Linux'ta koşulamayan Windows adımı "geçti" demiyor | W |
| 9.3 | Logon scheduled task + named tunnel token adımları belgeli; kaldırma adımları var | W/S |
| 9.4 | AI ajan kılavuzu: adres/token env adları, araç şemaları, örnek çağrılar — güncel kodla tutarlı | S |

## Kayıt biçimi (her paket sürümü)

Ortak kanala `kind:"test"` ve `kind:"review"`: paket id, koşulan komutlar, ortam (L/W),
PASS/WARN/FAIL/SKIP ayrımı, kalan riskler. Engel varsa `result:"blocked"`; düzeltme
yeni ZIP sürümüyle yeniden doğrulanır. Nihai teslimden önce açık görev/engel kalmadığı
`/api/state` ile kontrol edilir; nihai işareti ve oda kapatmayı operatör yapar.
