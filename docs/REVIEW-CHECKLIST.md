# Bağımsız inceleme / çürütme kontrol listesi (Plan 11)

> Sahibi: No 2 · Kapsam: No 1'in üreteceği PC MCP sunucusu + Cloudflare köprüsü + kurulum paketleri.
> Kural: Kod sahibi kendi incelemesini bağımsız sayamaz. Bu listeyle yapılan inceleme,
> paketin sürümü (vN) ve ortak kanaldaki test/inceleme kayıtlarıyla birlikte raporlanır.
> Yapılmamış test "geçti" yazılmaz; Linux'ta koşulamayan adımlar "Windows'da doğrulanacak" işaretlenir.

## 1. Güvenlik

- [ ] Bearer doğrulama `/mcp`, `/call` ve dosya indirme yollarında da etkin; token'sız istek → 401.
- [ ] Token karşılaştırması sabit zamanlı; token hiçbir loga, hata mesajına, ZIP'e girmiyor.
- [ ] Worker: yalnızca allowlist yolları `UPSTREAM`'e gidiyor; `..`, mutlak URL, redirect ile SSRF engelli.
- [ ] `UPSTREAM` değeri Worker env'inde; koda gömülü adres/token yok; `.env.example` yalnızca yer tutucu içeriyor.
- [ ] Dosya araçları: kök dizin `resolve()` + önek denetimi; symlink/junction ile kök dışına çıkış engelli.
- [ ] Dosya indirmede boyut üst sınırı + akış (chunk) var; bellek şişmesi yok.
- [ ] Audit kaydı: araç adı + zaman + sonuç; komut metni politikaya uygun maskeli.
- [ ] Hata mesajları iç yol/token sızdırmıyor.

## 2. PowerShell (sürekli oturum)

- [ ] Tek seferlik `-Command` değil, kalıcı süreç + sentinel; `$LASTEXITCODE` doğru raporlanıyor.
- [ ] Durum koruma testi: değişken/konum iki çağrı arasında sürüyor.
- [ ] stdout/stderr ayrımı net; sentinel stderr ile karışmıyor.
- [ ] Timeout: oturum kilitlenmeden toparlanıyor veya `session_reset` açıkça bildiriliyor.
- [ ] Eşzamanlı iki çağrıda kilit/kuyruk var; pipe'a iç içe yazma yok.
- [ ] Çıktı sınırı + `truncated` işareti; binary çıktı base64.

## 3. Desktop (screenshot / piksel / click / type)

- [ ] Bölge temsili tek iç formatta; MSS/PIL/PyAutoGUI dönüşümleri testli.
- [ ] DPI farkındalığı ayarlanıyor ve raporlanıyor; %100/%125/%150'de koordinat testi notu var.
- [ ] Çoklu monitör: negatif koordinatlar ve monitör seçimi belgeli.
- [ ] Piksel okuma: bölge indirmeden `(x,y)` RGB dönebiliyor.
- [ ] Kilit ekranı / UAC / elevation (UIPI) durumları dürüst hata olarak dönüyor.
- [ ] `fill_field`/`fill_regions`: alan koordinatı + odak kontrolü; yanlış alan doldurma koruması (önce screenshot ile doğrulama önerisi).

## 4. MCP / taşıma (streamable-HTTP + /call)

- [ ] `/mcp`: tools/list ve tools/call, şemalar istemciye doğru ilan ediliyor.
- [ ] SSE akışı Worker/cloudflared üzerinden buffer'lanmadan geçiyor; erken kopmada oturum bozulmuyor.
- [ ] `/call`: `{tool, args}` → `{ok, result|error}` şeması tutarlı; bilinmeyen araçta net hata.
- [ ] `/healthz` minimal; sürüm bilgisi gerekiyorsa auth'lu sürüm yolu belgeli.

## 5. Kurulum

- [ ] `setup` idempotent; `doctor/selftest` eksikleri tek tek raporluyor.
- [ ] cloudflared named tunnel adımları + logon scheduled task belgeli; hızlı tünel yalnızca deneme olarak işaretli.
- [ ] Token yerleştirme adımları operatörün yapacağı biçimde (env/secret), odada/chat'te token paylaşma uyarısı var.
- [ ] Kaldırma/geri alma adımları var.

## 6. Test kaydı biçimi

Her paket sürümü için ortak kanala `kind:"test"` ve `kind:"review"` kayıtları:
çalıştırılan komutlar, ortam (Linux sandbox / Windows PC), sonuçlar ve kalan riskler.
Engel bulunursa `result:"blocked"`; engel giderilince yeni ZIP sürümüyle yeniden doğrulama.
