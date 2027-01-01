# Kurulum — PC (Windows 11) + Cloudflare köprüsü

Toplam süre: ~15 dakika. Gerekenler: Windows 10/11, Python 3.10+, bir Cloudflare hesabı
ve alan adı (named tunnel için), isteğe bağlı olarak `cloudflared`.

> **İki tünel yolu var.** Birincil ve önerilen yol **named tunnel** (sabit hostname, SSE
> dahil her şey çalışır, kalıcıdır). **Quick Tunnel** (`cloudflared tunnel --url ...`)
> yalnızca hızlı deneme içindir: hostname her açılışta değişir, SSE desteklemez ve
> eşzamanlı 200 istek sınırı vardır. Kalıcı kurulumda kullanmayın.

---

## 0. Özet (5 adım)

1. **PC:** `scripts\install.ps1` → venv, bağımlılıklar, `config.json` (token üretir), `.env`, görev.
2. **PC:** `scripts\doctor.ps1` → her şey yeşil mi?
3. **Cloudflare:** named tunnel oluştur, `cloudflared tunnel run --token ...` (install scripti `.env`den başlatır).
4. **Cloudflare:** Worker'ı `wrangler deploy` ile yayınla, `BRIDGE_TOKEN` ve `UPSTREAM` sırlarını gir.
5. **Doğrula:** `scripts\selftest.ps1 -BaseUrl https://<worker> -Token <AGENT_TOKEN>` → PASS.

---

## 1. PC tarafı — `install.ps1`

PowerShell'i (yönetici gerekmez) açın, paketi bir klasöre çıkarın ve çalıştırın:

```powershell
cd C:\indirilen\pc-agent
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

Script ne yapar (hepsi idempotent — ikinci koşu bozmaz):

| Adım | Yaptığı |
|---|---|
| 1 | Python 3.10+ ve PowerShell sürümünü doğrular |
| 2 | `agent_host`, `cloudflare`, `docs`, `scripts` klasörlerini `%LOCALAPPDATA%\pc-agent` altına kopyalar |
| 3 | `.venv` oluşturur, `requirements.txt` (Pillow) kurar |
| 4 | 64 karakterlik rastgele **token** üretir (varsa korur), `config.json` yazar (eskiyi `.bak` yapar), sandbox dizinini açar |
| 5 | `.env` yazar (token, port, sandbox; tünel verildiyse `TUNNEL_TOKEN`) ve izinlerini kısıtlar |
| 6 | `cloudflared` varsa sürümünü raporlar (`-InstallCloudflared` ile indirir) |
| 7 | `PCAgentHost` zamanlanmış görevini kurar (oturum açılışında 20 sn gecikmeyle, 5 kez yeniden dener) |

Kullanışlı parametreler:

```powershell
# tünel token'ı ile birlikte tek seferde
.\scripts\install.ps1 -TunnelToken "<cloudflare-tunnel-token>" -PublicHostname "agent.ornek-alan.com"

# quick tunnel (YALNIZCA DENEME)
.\scripts\install.ps1 -QuickTunnel

# görev kurmadan, farklı dizin ve port
.\scripts\install.ps1 -InstallDir "D:\pc-agent" -Port 9000 -NoScheduledTask

# token'ı kendin vermek istersen
.\scripts\install.ps1 -Token "<64-karakter-rastgele>"
```

**Token'ı öğrenmek:**
```powershell
(Get-Content "$env:LOCALAPPDATA\pc-agent\config.json" -Raw | ConvertFrom-Json).token
```

**Sunucuyu elle başlatmak:**
```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\pc-agent\scripts\run-server.ps1"
```
`run-server.ps1` hem `agent_host`u hem `cloudflared`ı yönetir, biri çıkarsa diğerini
yeniden başlatır, logları `%LOCALAPPDATA%\pc-agent\logs\` altına yazar (son 20 dosya tutulur).

**Kaldırma:**
```powershell
.\scripts\uninstall.ps1                 # görev + süreçler; dosyalar kalır
.\scripts\uninstall.ps1 -RemoveFiles -KeepSandbox
```

---

## 2. `config.json` alanları

```json
{
  "host": "127.0.0.1",
  "port": 8765,
  "token": "<64 hex>",
  "allow_unauthenticated": false,
  "max_body_mb": 128,
  "log_level": "INFO",
  "log_file": "C:\\Users\\...\\pc-agent\\logs\\agent-host.log",
  "files": {"sandbox_dir": "C:\\Users\\...\\sandbox", "allow_outside_sandbox": false,
            "max_download_mb": 512, "max_read_mb": 32, "download_timeout_s": 300, "allow_url_hosts": null},
  "ps": {"shell": null, "startup_timeout_s": 20, "default_timeout_s": 30, "max_timeout_s": 600, "no_profile": true},
  "desktop": {"enabled": true, "fail_on_mock": true}
}
```

- `host` **127.0.0.1 kalmalı**: dışarıya cloudflared tüneli açar, portu doğrudan internete vermeyin.
- `token` boşsa sunucu başlamaz (`allow_unauthenticated: true` yalnızca yerel test için).
- `files.allow_outside_sandbox` **varsayılan false**: dosya araçları sandbox'a hapsedilir.
- `ps.shell` boşsa sırayla `pwsh.exe` → `powershell.exe` → mutlak yollar aranır.
- `desktop.fail_on_mock: true` → Windows dışı ortamda öz-kontrol hata verir (yanlış güven yok).

Ortam değişkenleri `config.json`u ezer: `AGENT_TOKEN`, `AGENT_PORT`, `AGENT_HOST`,
`AGENT_SANDBOX`, `AGENT_PS_SHELL`, `AGENT_LOG_LEVEL`, `AGENT_ALLOW_OUTSIDE_SANDBOX`,
`AGENT_MOCK_DESKTOP` (test).

---

## 3. Cloudflare named tunnel (birincil yol)

### 3.1 Dashboard ile (önerilen, en kolay)

1. Cloudflare Dashboard → **Networking → Tunnels → Create a tunnel** → *Cloudflared*.
2. Tünele ad verin (örn. `pc-agent`), **Create tunnel**.
3. Setup sayfasında Windows için gösterilen komutu kullanın veya yalnızca **token**'ı kopyalayın.
4. **Public hostname** ekleyin: `agent.ornek-alan.com` → Service: `http://127.0.0.1:8765`.
5. PC'de token'ı `.env` dosyasına yazın (`TUNNEL_TOKEN=...`) ya da yeniden kurun:
   ```powershell
   .\scripts\install.ps1 -TunnelToken "<token>" -PublicHostname "agent.ornek-alan.com"
   ```
6. `run-server.ps1` tüneli otomatik başlatır: `cloudflared tunnel --no-autoupdate run --token ...`

Doğrulama (PC'den):

```powershell
curl.exe -s https://agent.ornek-alan.com/health -H "Authorization: Bearer <AGENT_TOKEN>"
```

### 3.2 CLI ile (alternatif)

```powershell
cloudflared tunnel login
cloudflared tunnel create pc-agent
cloudflared tunnel route dns pc-agent agent.ornek-alan.com
# ~/.cloudflared/config.yml
#   tunnel: <TUNNEL-ID>
#   credentials-file: C:\Users\<kullanici>\.cloudflared\<TUNNEL-ID>.json
#   ingress:
#     - hostname: agent.ornek-alan.com
#       service: http://127.0.0.1:8765
#     - service: http_status:404
cloudflared tunnel ingress validate
cloudflared tunnel run pc-agent
```

### 3.3 Quick tunnel (yalnızca deneme)

```powershell
.\scripts\install.ps1 -QuickTunnel
# ya da:
cloudflared tunnel --no-autoupdate --url http://127.0.0.1:8765
```
Ekrana basılan `https://<rastgele>.trycloudflare.com` adresini `UPSTREAM` olarak
kullanabilirsiniz. **Sınırlar:** hostname her açılışta değişir, SSE yok, 200 eşzamanlı
istek, üretim garantisi yok. Bu yüzden `/mcp` yanıtları düz JSON döner ve köprüde
streaming'e ihtiyaç duyulmaz — ama yine de kalıcı kurulum için named tunnel kullanın.

---

## 4. Cloudflare Worker köprüsü

Köprü, ajanın gördüğü tek genel adrestir: token'ı doğrular, yol allowlist'ini uygular,
isteği tünelin yayınladığı origin'e iletir. **Token iki yerde aynı olmalı.**

```powershell
cd cloudflare\worker
npx wrangler login                       # bir kez
npx wrangler deploy                      # yayınlar: https://pc-agent-bridge.<alt-alan>.workers.dev
npx wrangler secret put BRIDGE_TOKEN     # AGENT_TOKEN ile AYNI değer
npx wrangler secret put UPSTREAM         # https://agent.ornek-alan.com
```

`wrangler.toml` içindeki `ALLOWED_PATHS` varsayılanı: `/mcp,/call,/tools,/health,/healthz`.
Kök yolu (`/`) bilinçli olarak **listeden çıkarıldı** (v1.0.4): token'sız kök isteği 404 döner.
Sağlık yoklaması için `/health` veya `/healthz` kullanılır; ikisi de token'sız yalnızca köprü
durumunu söyler, tokenlı istekte PC'ye (upstream) gider.
Worker'ın yayınladığı adres ajanın kullanacağı **WORKER-ADRESI**'dir.

Kendi alan adınızı köprüye bağlamak (önerilir):

```toml
# wrangler.toml
workers_dev = false
routes = [{ pattern = "mcp.ornek-alan.com/*", custom_domain = true }]
```

Yerel deneme (Cloudflare hesabı olmadan, `agent_host` ile):

```powershell
cd cloudflare\worker
copy .dev.vars.example .dev.vars       # BRIDGE_TOKEN + UPSTREAM=http://127.0.0.1:8765
npx wrangler dev --port 8788 --local
```

Worker'ın yaptığı doğrulamalar (birim testleriyle kanıtlı, bkz. `docs/TEST-RECORD.md`):

- Sabit zamanlı Bearer karşılaştırması; eksik/yanlış token → `401`, upstream'e istek gitmez.
- `..`, `%2e`, `\`, çift eğik çizgi içeren yollar ve allowlist dışı tüm yollar → `404`.
  Odanın `/api/*` yolları bu köprüden **erişilemez**.
- `content-length` yoksa gövde akışı sayılarak `MAX_BODY_MB` sınırı uygulanır (413).
- Yanıt gövdesi buffer'lanmadan aktarılır; `set-cookie` silinir; `x-bridge-ms` eklenir.
- `cf-connecting-ip`, `x-forwarded-for` gibi başlıklar temizlenir.
- Yönlendirmeler izlenmez (`redirect: manual`).
- İmzasız `/health` yalnızca köprü durumunu söyler; PC bilgisi token'sız dönmez.

---

## 5. Doğrulama

### 5.1 PC'de: `doctor.ps1`

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\pc-agent\scripts\doctor.ps1"
# köprü dahil:
.\scripts\doctor.ps1 -PublicUrl "https://<worker-adresi>" -Token "<AGENT_TOKEN>"
```
Çıktı satır satır PASS/WARN/FAIL'dir: venv, Python, Pillow, pywin32, config, token,
sandbox yazma, yerel sağlık, masaüstü oturumu (kilitliyse WARN), PowerShell turu,
ekran görüntüsü, ekranlar, cloudflared, tünel, zamanlanmış görev, port, köprü.
`-Json` makine okunur çıktı verir. FAIL varsa çıkış kodu 2'dir.

### 5.2 Uçtan uca: `selftest.ps1`

```powershell
# yerel
.\scripts\selftest.ps1
# köprü üzerinden (bulut ajanının gördüğü yol)
.\scripts\selftest.ps1 -BaseUrl "https://<worker-adresi>" -Token "<AGENT_TOKEN>"
```
Testler: `health`, yetkisiz reddi (401), `ping`, `host_info`, kalıcı PowerShell
(`$x=41` → sonraki çağrıda `42`), `$LASTEXITCODE`, masaüstü durumu, ekran listesi,
bölge ekran görüntüsü, piksel okuma, dosya yaz/oku (UTF-8 Türkçe), sandbox hapsi.

### 5.3 Python testleri (geliştirme makinesinde)

```bash
python -m pytest tests/ -q            # 78 test: birim + HTTP/MCP + (köprü açıksa) E2E
node cloudflare/worker/test/worker.test.mjs   # 19 Worker birim testi
```

Köprü E2E testleri için: `E2E_HOST`, `E2E_BRIDGE`, `E2E_TOKEN` ortam değişkenleri.

---

## 6. Sorun giderme

| Belirti | Olası neden / çözüm |
|---|---|
| `doctor`: yerel sağlık FAIL | Sunucu çalışmıyor: `run-server.ps1`; log: `logs\agent-host-*.err.log` |
| Köprüden `502 upstream_unreachable` | Tünel bağlı değil ya da `UPSTREAM` yanlış. `cloudflared` loglarına bak, `curl https://agent.../health` dene |
| Köprüden `401` | `BRIDGE_TOKEN` ≠ `AGENT_TOKEN`. `wrangler secret put BRIDGE_TOKEN` tekrar |
| `desktop_locked` | Ekran kilitli / UAC ekranı / RDP oturumu kapalı. Kilidi aç, tekrar dene |
| `powershell_startup_failed` | `ps.shell` yolu yanlış ya da yürütme ilkesi; `doctor.ps1` çalıştır |
| PowerShell'de Türkçe bozuk | Scriptler UTF-8 BOM ile yazıldı; `.ps1` dosyalarını düzenlerken BOM'u koruyun |
| Quick Tunnel adresi kayboldu | Beklenen davranış (hostname değişken) → named tunnel kullanın |
| Zamanlanmış görev çalışmıyor | `Get-ScheduledTask PCAgentHost \| Get-ScheduledTaskInfo`; `-NoScheduledTask` ile kurulmuş olabilir |
| Yüklenen ZIP 413 | Varsayılanlar `max_body_mb=128` (PC) / `MAX_BODY_MB=100` (Worker). 96 MB üstü dosyada köprüden yüklemek yerine `file_download` kullanın; Cloudflare edge sınırı Free/Pro'da 100 MB'dır |

---

## 7. Güvenlik notları

- Token **yalnızca** `config.json`, `.env` ve `wrangler secret` içinde durur; kılavuzda,
  ZIP'te, loglarda ve sohbette yoktur. `server.py` logları token basmaz, `/health` ve
  `/` sayfası token içermez; `redact()` hata metinlerinde Bearer/parola maskeler.
- Sunucu `127.0.0.1`e bağlanır; dış dünyaya yalnızca Cloudflare tüneli + Worker çıkar.
- Worker allowlist'i odanın kendi API'sini (`/api/*`) dışarıya **kapalı** tutar.
- Dosya araçları varsayılan olarak sandbox'a hapistir; symlink/junction ile kaçış engellenir.
- `file_download` yalnızca `http/https`, en çok 5 yönlendirme; `Authorization` farklı hosta geçmez.
- Masaüstü araçları kilitli ekranda sessizce çalışmaz; `desktop_locked` döner.
- Token sızarsa: `config.json` + `.env` + `wrangler secret put BRIDGE_TOKEN` hepsini
  aynı anda değiştirin ve `run-server.ps1`i yeniden başlatın.
