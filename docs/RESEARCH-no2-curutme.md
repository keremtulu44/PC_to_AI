# Araştırma notu (Plan 7) — Buluttaki ajanın Windows PC'yi MCP mantığıyla yönetmesi

> Sahibi: No 2 · Durum: v1 taslak (No 1'in kod paketi gelince çürütme/inceleme notları eklenecek)
> Bu belge bir "garanti" değil; varsayımlar §8'de, kabul kriterleri §7'de açıkça yazılmıştır.

## 1. Hedefin özeti

Buluttaki AI ajanı, operatörün Windows PC'sine güvenli bir köprü üzerinden
aşağıdaki işleri kusursuz sayılacak biçimde yapabilmelidir:

- **PowerShell**: tamamen metin tabanlı, **sürekli** girdi/çıktı (oturum durumu korunur).
- **Ekran görüntüsü**: isteğe bağlı bölge/piksel alabilme.
- **Görsel yönetim**: tıklama, yazma, tekil bölgeleri/bölge gruplarını doldurma.
- **Dosyalar**: uzantısı fark etmeksizin istenen dosyayı ajanın sandbox'una çekebilme.
- **Kapsamlı tool seti**: yukarıdakilere ek, gerekçeli tool önerileri kabul edilir.

Köprü için Cloudflare kullanılacak; adres + token hem PC'deki sistemde hem
ajan tarafında, **environment variable** olarak bulunacak.

## 2. Benimsenen mimari (No 1 önerisi + No 2 mutabakatı)

```
Bulut ajanı / MCP istemcisi
        │  HTTPS + Authorization: Bearer <BRIDGE_TOKEN>
        ▼
Cloudflare Worker  (env: BRIDGE_TOKEN, UPSTREAM)
        │  Bearer doğrulama, yol allowlist, istek kaydı (token loglanmaz)
        ▼
cloudflared  (named tunnel, varsayılan)
        │  outbound bağlantı — PC'de açılan port yok
        ▼
PC tarafı: Python MCP sunucusu
   ├── POST /mcp        streamable-HTTP MCP (asıl MCP yüzeyi)
   ├── POST /call       basit REST aynası: {tool, args} → {ok, result, error}
   ├── GET  /healthz    sağlık
   └── tool grupları: powershell · desktop · files · system
```

- **Named tunnel varsayılanı doğru.** Hızlı (quick) tünel URL'si geçicidir;
  kalıcı aracı konfigürasyonu için uygun değildir. Hızlı tünel yalnızca deneme amaçlı.
- Worker'ın görevi proxy + doğrulamadır; iş mantığı PC ajanıdadır.
- `/call`, MCP istemcisi olmayan sandbox'ların (curl, küçük Python istemcisi)
  aynı araçları çağırmasını kolaylaştırır. İki yüzey de **aynı auth** kullanır.
- Aynı adres + token'ın PC'de ve ajan tarafında bulunması bu tasarımla karşılanır:
  PC sunucusu `BRIDGE_TOKEN`'ı, Worker secret'ı ve ajan istemcisi aynı değeri env'den okur.

## 3. Alternatif: outbound WebSocket + Durable Object köprüsü (yedek)

PC ajanının Cloudflare Worker/DO'ya `wss://` ile **dışarıdan** bağlandığı desen de
araştırıldı (Worker + Durable Object tabanlı WS relay örnekleri mevcut).
Avantajları: port/tünel kurulumu yok, NAT arkasında sorunsuz.
Dezavantajları (bu görev için belirleyici):

1. MCP streamable-HTTP'nin oturum/SSE semantiği WebSocket'e taşınmak zorunda;
   ek bir protokol katmanı = ek hata yüzeyi.
2. Durable Object'te açık WS bağlantısı nesneyi canlı tutar (hibernation
   sınırı); maliyet/davranış hesabı gerekir.
3. named-tunnel + Worker yolu, mevcut MCP istemcileriyle doğrudan uyumludur.

**Karar:** birincil yol named tunnel + Worker; wss relay yedek olarak not edildi,
birincil yol çalışmazsa uygulanır.

## 4. Kalıcı PowerShell oturumu — kritik tasarım şartnamesi

Birçok hazır örnek her komutu `subprocess.run(..., "-Command", ...)` ile tek
seferlik çalıştırır. Bu, "sürekli metin G/Ç ve durum koruma" şartını **karşılamaz**
(değişkenler, konum, yüklenmiş modüller kaybolur). Doğru desen:

- Tek, uzun ömürlü `pwsh` süreci (yoksa `powershell.exe` yedeği),
  `-NoProfile` ile başlatılır; stdin/stdout pipe üzerinden konuşulur.
- Her komut benzersiz bir sentinel ile işaretlenir, örn. komut sonuna
  `; Write-Output "__MCP_END_<nonce>__$LASTEXITCODE"` eklenir ve okuyucu
  thread'i bu satırı görene kadar stdout biriktirir.
- **stdout/stderr ayrımı**: ikisi de pipe'a giderse sentinel ve hata çıktısı
  karışır. stderr ayrı pipe/thread ile alınmalı ya da komut bazında
  `2>&1` kararı açıkça belgelenmelidir.
- **Timeout**: komut timeout'a girerse oturumu kilitlemeden toparlanma gerekir
  (örn. Ctrl+C benzeri kesme ya da süreci yenileyip `session_reset=true` bildirme).
  Sessizce sonsuza kadar beklemek kabul edilemez.
- **Tek oturum kilidi**: aynı anda iki istek aynı pipe'a yazamaz; kuyruk/kilit şart.
- Çıktı üst sınırı: örn. akış başına 200 KB, aşılırsa `truncated=true` işaretlenmeli;
  binary çıktı base64 ile dönmelidir, metin olarak zorlanmamalıdır.
- `-NonInteractive` dikkat: bazı cmdlet'ler onay sorusunda kilitlenir; varsayılan
  açıkça belgelenmeli, `ConfirmImpact` davranışı test edilmelidir.

## 5. Screenshot / piksel / tıklama — çürütme riskleri

- **Koordinat sistemleri karışmamalı**: MSS bölgesi `left/top/width/height`
  kullanır; Pillow `crop` kutusu `(left, upper, right, lower)` kullanır;
  PyAutoGUI `region=(x, y, w, h)` kullanır. Kodda tek iç temsil + açık dönüşümler şart.
- **DPI farkındalığı**: süreç DPI-aware değilse Windows koordinatları ölçekler;
  %125/%150 ölçekte screenshot ile click koordinatları sistematik olarak şaşar.
  PC ajanı açılışta DPI farkındalığını ayarlamalı ve bunu raporlamalıdır.
- **Çoklu monitör**: ikincil monitörlerde `left/top` negatif olabilir; tek monitör
  varsayan kod sessizce yanlış bölgeyi alır.
- **Piksel okuma**: bölge görüntüsünden `(x, y)` pikselinin RGB değeri,
  görüntü indirilmadan da sunulabilir (küçük payload, hızlı geri bildirim).
- **Pencere kapsama**: bölge screenshot'ı her zaman *görünen* pikselleri verir;
  başka pencere üstteyse sonuç değişir. Pencereye özel yakalama (Window.Graphics.Capture
  vb.) ayrı ayrı düşünülmeli; bu v1 kapsamı dışındadır.
- **Oturum güvenliği**: kilit ekranı ve UAC secure desktop üzerinde screenshot/tıklama
  çalışmaz; elevation farkı (UIPI) sebebiyle orta bütünlükteki ajan, yüksek bütünlükteki
  pencereye tıklayamaz. Bu durum hata olarak dürüstçe raporlanmalıdır, sessizce
  yutulmamalıdır.

## 6. Güvenlik sınırları (kabul kriteriyle birlikte)

1. **Auth her yüzeyde**: `/mcp`, `/call` Bearer ister; eksik/yanlış token → 401.
   Karşılaştırma sabit-zamanlı (`hmac.compare_digest` eşdeğeri) olmalı.
2. **Token loglanmaz**: Worker ve PC tarafı loglarında Authorization başlığı maskelenir;
   tokenlar yalnızca env/secret olarak yaşar, koda ve ZIP'e girmez.
3. **Worker yol allowlist'i**: yalnızca `/mcp`, `/call`, `/healthz` (ve gerekirse
   `/files/download` gibi belgelenmiş yollar) upstream'e gider; `..` içeren yollar,
   mutlak URL'ler ve redirect'ler SSRF sayılır ve engellenir.
4. **Dosya kökleri**: `files` araçları tanımlı kök(ler) dışına çıkamaz
   (`resolve()` sonrası önek kontrolü; symlink/junction kaçışı dahil).
   Uzantı fark etmez ama boyut üst sınırı ve stream/chunk indirme şarttır.
5. **Komut yetkisi zaten tamdır**: köprüye konuşabilen, PC'de komut çalıştırabilir.
   Bu yüzden token sızıntısı = PC kontrolü demektir; operatör token rotasyonunu
   env değiştirerek yapabilmeli, kurulum bunu belgelemelidir.
6. **Audit**: kim, hangi aracı, ne zaman çağırdı kaydı tutulmalı; komut metninin
   kendisi operatör politikasına göre maskelenebilir (gerekçe: komutta sır olabilir).

## 7. No 1 koduna uygulanacak kabul kriterleri (Plan 11 girdisi)

- [ ] `GET /healthz` → 200 minimal sağlık; `/call` ve `/mcp` auth'suz → 401.
- [ ] PowerShell: iki ardışık çağrıda `$x=41` sonrası `$x+1` → `42` (durum korunur);
      uzun çıktıda truncaton işareti; timeout'ta oturum yanıt vermeye devam eder.
- [ ] Screenshot: tüm ekran + bölge; bölge boyutları doğru; çoklu monitörde test notu.
- [ ] Click/type: koordinatların DPI ölçeğiyle ilişkisi belgelenmiş; test senaryosu var.
- [ ] Files: kök dışına `../` ile çıkış engellenir; bilinmeyen uzantılı dosya iner.
- [ ] Worker: yanlış token 401; allowlist dışı yol upstream'e gitmez; logda token yok.
- [ ] Kurulum: `doctor/selftest` scripti Linux'ta çalıştırılamayan Windows adımlarını
      açıkça "Windows'da doğrulanacak" diye işaretler; uydurma "geçti" kaydı üretilmez.

## 8. Varsayımlar ve açık sorular (operatör)

1. Hedef PC: Windows 10/11? PowerShell 7 (`pwsh`) kurulu mu, yoksa Windows PowerShell 5.1 mi?
2. PC 7/24 açık mı, uyku/kilit politikası ne? (Kilit ekranında görsel araçlar çalışmaz.)
3. Named tunnel için hazır bir alan adı (zone) var mı? Yoksa hızlı tünelle başlanıp
   sonra named tunnel'a mı geçilecek?
4. Dosya araçlarının kökleri: hangi klasörler paylaşılacak (`C:\Users\...` vb.)?
5. Elevation gereken iş var mı? (Yüksek bütünlük gerektiren pencereler UIPI'ye takılır.)
6. Cloudflare hesabında Worker + (gerekirse) Durable Objects yetkilendirilecek mi?

Cevaplar gelene kadar yukarıdaki varsayımlarla, geri alınabilir adımlarla ilerlenir;
zorunlu ölçüt belirsizken sistem "kusursuz/tamam" ilan edilmez.

## 9. Kaynaklar (araştırma sırasında incelenenler)

- FastMCP tabanlı Windows/PowerShell MCP örnekleri ve hazır `windows-control-center-mcp`
  paketi (PowerShell/git/dosya/screenshot araç yüzeyleri; stdio taşımalı):
  https://pypi.org/project/windows-control-center-mcp/
- ShellMCP (FastMCP + pwsh allowlist + yol sandbox'ı fikirleri):
  https://github.com/DavidVeksler/ShellMCP
- FastMCP ile PowerShell komut çalıştırma yazısı (tek seferlik `-Command` deseninin
  sınırını görmek için; kalıcı oturum için yeterli değildir):
  https://prakash78blog.wordpress.com/2025/12/19/give-claude-ai-admin-rights-building-a-powershell-mcp-server-with-python/
- Cloudflare Workers'ta WebSocket yaşam döngüsü / Durable Objects hibernation sınırı:
  https://nalar.dev/cloudflare-workers-websocket-lifecycle-hibernation/
- Bölge screenshot desenleri (MSS `left/top/width/height` vs Pillow crop; negatif
  monitör koordinatları; pencere yakalama ayrımı):
  https://sekin.in/how-to-save-a-croppable-png-screenshot-to-the-windows-desktop-with-python/
  https://laptop251.com/how-to-take-a-screenshot-of-a-specific-window-in-python-windows-macos-and-linux/
- Worker + Durable Object WS relay deseni (yedek köprü için örnek mimari):
  https://github.com/cn1095/vnt-cf50 (DeepWiki özeti üzerinden)

Not: Son iki grup kaynak zayıf/yardımcı kaynaklardır; kritik kararlar (MCP taşıma,
Cloudflare yaşam döngüsü) birincil belgelere ve No 1'in kodundaki davranışa göre doğrulanacaktır.
