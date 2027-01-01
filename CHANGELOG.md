# Değişiklik Kaydı

## 1.0.4 — 2027-01-01

Operatör onaylı GitHub taşıma + Cloudflare prod kararları uygulandı (Plan #13, Görev #14).
Kod sahibi No 1; göç dosyaları No 2'nin paket 8'i.

### Eklenen
- `.gitignore` — sır/çıktı dosyaları (`config.json`, `config.local.json`, `.env`, `.dev.vars`, `logs/`, `sandbox/`, `audit.jsonl*`, `*.zip`, `node_modules/`, `.wrangler/`) dışarıda; `*.example` şablonları içeride. Gerçek `git add` ile doğrulandı.
- `.github/workflows/ci.yml` — python matrisi (3.10/3.12/3.13) + Worker testleri + `wrangler deploy --dry-run` (token'sız) + gitleaks + windows `ps-parse` (6 dosya sayımı + UTF-8 BOM + `$parseErrors`) + `deploy` job'ı (yalnız main push / workflow_dispatch, `environment: production`, concurrency kilidi).
- `LICENSE` (MIT).

### Değişen
- **Gövde limiti**: `max_body_mb` 700 → **128** (PC; base64 ~%33 şişirme payı) ve Worker `MAX_BODY_MB` 700 → **100** (Cloudflare edge sınırı Free/Pro 100 MB — 700 pratikte ulaşılamazdı). `config.example.json`, `docs/KURULUM.md`, `docs/KILAVUZ.md` senkron.
- **Worker `ALLOWED_PATHS`**: kök yolu (`/`) varsayılandan çıkarıldı → token'sız ve tokenlı `/` artık **404**; `/health` ve `/healthz` köprü stub'ı olarak kaldı. `DEFAULT_ALLOWED`, `wrangler.toml`, `docs/KURULUM.md` §174, `docs/RESEARCH.md` senkron.
- **Token uzunluk uyarısı**: `load_config` 24 karakterden kısa token'da `logging.warning` yazar (ret yok; kurulum 64 hex üretir). Gerekçe: denetim maskeleme deseni <12 karakterli Bearer'ı yakalamaz.
- **Doküman sayıları**: README/TEST-RECORD → 88 Python testi (81 + köprü açıkken 7 E2E), `test_unit` 41, `test_http` 40, Worker **20**, dry-run 6.52 KiB / gzip 2.33 KiB.
- **KILAVUZ**: `file_write` dosyanın tamamını yazar (append/parça yok); 96 MB üstü için `file_download`/`ps_send` yönlendirmesi.

### Testler
- `test_short_token_warns_but_starts`, `test_long_token_does_not_warn`, `test_default_body_limit_is_128_mb` (yeni, `tests/test_unit.py`).
- Worker: `kök yolu allowlist dışı → 404` (yeni); sağlık stub testi `/` beklentisinden arındırıldı → 20 test.
- Toplam: 81 passed / 7 skipped (köprü kapalı), **88 passed** (köprü açık), Worker **20**, `wrangler deploy --dry-run` exit 0.

## 1.0.3 — 2027-01-01

Bağımsız inceleme kontrol listesi §1 turundan çıkan düzeltme (v1.0.2 üzerine).

### Düzeltmeler
- **Denetim kaydı maskelemeyi string argümanlara da uygula** (`context.py`): `Bearer ...` başlığı,
  `token=`/`password=` gibi atamalar içeren `script`/`note` metinleri artık `safety.redact()` ile
  `***REDACTED***` olarak yazılıyor. Öncesinde `ps_send` çağrısına gömülü bir `Authorization: Bearer ...`
  başlığı oturum token'ını düz metin olarak `audit.jsonl`a yazabiliyordu (kontrol listesi §1 ihlali).
- Audit şeması değişmedi (ts, ms, tool, ok, duration_ms, source, args, error).

### Testler
- Yeni regresyon testi `test_audit_redacts_bearer_and_env_secrets_in_string_args`
  (Bearer, `password=`, çıplak `token=` üçü de maskeli; satırda `***REDACTED***` var).

### Doğrulama
- `pytest tests/ -q`: 78 passed / 7 skipped (köprü kapalı), 85 passed (köprü açık); Worker 19/19.

# Değişiklik kaydı

## 1.0.2 — 2027-01-01
Öz-inceleme turunda bulunan 3 gerçek hata düzeltildi (mock masaüstünde üretilebilen hatalar):
- `mouse_click` `modifiers` verildiğinde arka uçta `keybd_event` çağırıyordu; `HeadlessBackend`de bu yöntem yoktu → `tool_exception`. Artık arka uç arayüzü `key_down(vk)` / `key_up(vk)` kullanılıyor (her iki arka uçta tanımlı).
- `mouse_drag` doğrudan `backend.user32.mouse_event` çağırıyordu → mock/headless ortamda çöküyordu. Sürükleme mantığı `backend.mouse_drag(...)` yöntemine taşındı (Windows: gerçek sürükleme; headless: olay kaydı).
- `ps_read`/`ps_interrupt` bilinmeyen oturumda `powershell_not_found` dönebiliyordu (kabuk keşfi oturum kontrolünden önce çalışıyordu) → artık `session_not_found` + bilinen oturum listesi.
Ayrıca `mouse_move` konumu izliyor (`_pos`), `key_combo`/`key_down`/`key_up` her iki arka uçta aynı imzada.
4 yeni regresyon testi eklendi (toplam 84 test: 37 birim + 40 HTTP/MCP + 7 köprü E2E).


## 1.0.1 — 2027-01-01
- `install.ps1`: Python keşfi `cmd /c` sarmalamasından çıkarıldı (PowerShell 5.1 tırnak/boşluk sorunu); `py -3` öneki argüman dizisi olarak geçiriliyor, bilinen kurulum yollarına yedek arama eklendi.
- `install.ps1`: venv oluşturma artık `& $python @args` ile doğrudan çağrılıyor; dizin kopyalama `Copy-Item <kaynak\*> → hedef` biçimine çevrildi (iç içe klasör oluşması engellendi); kaynak = hedef ise kopyalama atlanıyor (yerinde kurulum); betik `InstallDir\scripts` içinden çalıştırıldığında kök dizin doğru bulunuyor.
- `run-server.ps1`: QUICK_TUNNEL modunda yeniden başlatma dalı da `--url` ile tüneli geri getiriyor (önceden yalnızca token modu yeniden başlatılıyordu).
- Gövde/sürüm değişikliği yok; tüm testler aynı (80 Python + 19 Worker).

## 1.0.0 — 2027-01-01
- İlk sürüm: 45 araçlı MCP + REST sunucusu, Cloudflare Worker köprüsü, kurulum/tanılama scriptleri, dokümanlar, testler.
