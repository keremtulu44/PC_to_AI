# pc-agent-host

**Buluttaki bir AI ajanının, Windows PC'yi MCP (Model Context Protocol) üzerinden yönetmesini sağlar.**

- 🔁 **Kalıcı PowerShell**: metin gir, metin al — değişkenler, `cd`, fonksiyonlar, modüller çağrılar arasında korunur
- 🖥 **Ekran görüntüsü + piksel**: tam ekran / bölge / monitör; tek nokta RGB, renk arama (`pixel_find` → centroid), bölge ortalaması, koşul bekleme
- 🖱 **Görsel yönetim**: tıkla, çift tıkla, sürükle, kaydır, tuş birleşimi, Unicode yazma, panoyla yapıştırma, pencere yönetimi
- 🧩 **Bölge doldurma**: `fill_field` (tek alan, doğrulamalı) ve `fill_regions` (çok bölge, tek çağrı)
- 📁 **Dosyalar**: her uzantıda yazma/okuma (metin veya base64), URL'den akışlı indirme (`file_download`), sandbox hapsi
- ☁️ **Cloudflare köprüsü**: Worker (Bearer + allowlist + stream pass-through) → named tunnel (`cloudflared run --token`) → `127.0.0.1:8765`
- 🧪 **Kanıtlı**: 88 Python testi (81 + köprü açıkken 7 E2E) + 20 Worker birim testi; Worker köprüsü üzerinden gerçek MCP oturumu doğrulandı

```
Bulut ajanı ──HTTPS + Bearer──► Cloudflare Worker ──tünel──► PC: agent_host :8765
                                  (köprü, allowlist)          ├─ POST /mcp   MCP JSON-RPC 2.0
                                                              ├─ POST /call  REST kolay yolu
                                                              ├─ GET  /tools · /health
                                                              └─ 45 araç · kalıcı PowerShell · masaüstü · dosya
```

---

## Hızlı başlangıç

**PC'de (Windows 11, yönetici gerekmez):**

```powershell
cd pc-agent
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1            # venv + token + config + görev
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\pc-agent\scripts\doctor.ps1"
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\pc-agent\scripts\selftest.ps1"
```

**Cloudflare:**

```powershell
# 1) named tunnel (Dashboard → Networking → Tunnels → token) → .env:TUNNEL_TOKEN
# 2) Worker köprüsü
cd cloudflare\worker
npx wrangler deploy
npx wrangler secret put BRIDGE_TOKEN    # = AGENT_TOKEN
npx wrangler secret put UPSTREAM        # = https://agent.ornek-alan.com
```

**Ajanın ilk çağrısı:**

```bash
curl -s https://<worker>/health -H "Authorization: Bearer $AGENT_TOKEN"
curl -s -X POST https://<worker>/call -H "Authorization: Bearer $AGENT_TOKEN" \
     -H 'Content-Type: application/json' -d '{"tool":"host_info"}'
```

Ayrıntılı belgeler: [`docs/KILAVUZ.md`](docs/KILAVUZ.md) (araçlar + ajan tarifi) ·
[`docs/KURULUM.md`](docs/KURULUM.md) (kurulum + sorun giderme) ·
[`docs/RESEARCH.md`](docs/RESEARCH.md) (mimari kararlar) ·
[`docs/TEST-RECORD.md`](docs/TEST-RECORD.md) (test kanıtları) ·
[`docs/TASK-ACCEPTANCE.md`](docs/TASK-ACCEPTANCE.md) (kabul matrisi).

---

## Araç seti (45 araç)

| Grup | Araçlar |
|---|---|
| `system` (3) | `ping`, `host_info`, `sleep` |
| `powershell` (5) | `ps_send`, `ps_read`, `ps_interrupt`, `ps_reset`, `ps_sessions` |
| `desktop` (27) | `screen_list`, `screenshot`, `screenshot_region`, `pixel_get`, `pixel_find`, `pixel_avg`, `mouse_move`, `mouse_click`, `mouse_scroll`, `mouse_drag`, `mouse_position`, `key_press`, `key_combo`, `type_text`, `paste_text`, `clipboard_get`, `clipboard_set`, `window_list`, `window_get`, `window_focus`, `window_state`, `window_resize`, `wait_pixel`, `wait_stable`, `wait_window`, `fill_field`, `fill_regions` |
| `files` (10) | `file_read`, `file_write`, `file_list`, `file_info`, `file_mkdir`, `file_copy`, `file_move`, `file_delete`, `file_download`, `file_upload_to` |

Her araç JSON Schema ile ilan edilir (`tools/list`), Türkçe açıklama ve örnek içerir.

---

## Depo yapısı

```
pc-agent/
├─ agent_host/                 # MCP + REST sunucusu (saf Python stdlib + Pillow)
│  ├─ __main__.py              # CLI: --config, --check, --print-config
│  ├─ server.py                # HTTP: /mcp, /call, /tools, /health; auth; audit
│  ├─ context.py, config.py    # yapılandırma, denetim kaydı, platform bilgisi
│  ├─ ps_session.py/.ps1       # kalıcı PowerShell oturumu (PCHOST| satır protokolü)
│  ├─ desktop.py               # WindowsBackend (ctypes+Pillow) / HeadlessBackend (test)
│  ├─ safety.py, errors.py     # sandbox hapsi, redaksiyon, argüman doğrulama, hata modeli
│  └─ tools/                   # registry + system / ps / desktop / files grupları
├─ cloudflare/worker/          # Worker köprüsü (wrangler.toml, src/worker.js, test/)
├─ scripts/                    # install / doctor / selftest / run-server / uninstall (.ps1)
├─ tests/                      # 88 test (41 birim + 40 HTTP/MCP + 7 köprü E2E)
├─ docs/                       # KILAVUZ, KURULUM, RESEARCH, TASK-ACCEPTANCE, TEST-RECORD
├─ config.example.json · .env.example · requirements.txt
```

## Geliştirme

```bash
pip install pytest pillow
python -m pytest tests/ -q                      # 77 test (köprü kapalıyken 7 E2E atlanır)
node cloudflare/worker/test/worker.test.mjs     # 20 Worker birim testi

# köprü E2E (wrangler dev + agent_host açıkken)
AGENT_MOCK_DESKTOP=1 python -m agent_host --config config.json
cd cloudflare/worker && npx wrangler dev --port 8788 --local
E2E_TOKEN=<token> python -m pytest tests/test_e2e_bridge.py -q
```

Windows dışında sunucu **mock masaüstü** (`AGENT_MOCK_DESKTOP=1`) ve sahte PowerShell
(`tests/fake_shell.py`) ile çalışır; gerçek girdi çağrıları `unsupported_platform` ile
reddedilir. Windows'a özgü davranışlar hedef makinede `doctor.ps1` / `selftest.ps1` ile
doğrulanır (bkz. `docs/TEST-RECORD.md`).

## Güvenlik

- Tek paylaşılan Bearer sır (PC + Worker), sabit zamanlı karşılaştırma; token loglara/ZIP'e/yanıta girmez
- Sunucu `127.0.0.1`e bağlanır; dışarıya yalnız Cloudflare tüneli + Worker allowlist'i çıkar
- Dosya araçları sandbox'a hapis (symlink/junction kaçışı reddedilir); indirmede http/https + 5 redirect + host allowlist
- Masaüstü kilitliyken `desktop_locked` döner (sessiz siyah kare yok)
- JSONL denetim kaydı (araç, zaman, sonuç, maskeli argümanlar), 20 MB'ta rotasyon

## Sürüm

`1.0.3` — bkz. `VERSION`, `CHANGELOG.md`, `docs/TEST-RECORD.md`
