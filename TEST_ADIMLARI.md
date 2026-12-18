# Alpha 5.2.6 — Windows kabul testleri

1. Alpha 5.2.5 klasörünü sakla. Eski CMD'yi kapat; yeni ZIP'i ayrı klasöre çıkar ve start-windows.bat çalıştır. Sürüm 5.2.6 olmalı.
2. Açılışta Türkçe → English → Deutsch → Türkçe. Menü, araç ipucu, katman rolü, dosya yükleme ve GPU panelini kontrol et. Bir dil seçip sayfayı yeniden aç; dil korunmalı. Yardım > Dil ile çalışma alanında değiştir.
3. Onay235'i iki kez yeni kaynak olarak aç. Blend aç, GPU paneline bak: deneysel checkbox bulunmamalı, geçerli GPU ve binary ile Source Overlay otomatik açılmalı. Eşleşen bölgeler turuncu, ayrılanlar kırmızı/yeşil. Ölçümü sıfırla ve 5–10 saniye zoom/pan yap; önceki 4 ms CPU p95 referansıyla kıyasla (ekran FPS değildir).
4. Taşı A/B, ilk ve ikinci Snap noktası, Ghost, R/Space, X/Y ve Enter/Esc. Ctrl+Z/Y ile geri/ileri al. Normal renge dön; doğrulanmış editlerde GPU tamponu korunmalı. Önceki geometri/ölçüler ve 3D kontrol edilmeli.
5. English ve Deutsch ile import dialog, katman sağ tık, Rotate/Mirror/Move, ölçüm, rapor, 3D ayarlar, PnP ve hata bildirimlerini kontrol et. Kaynak/katman adı olarak örneğin 'Katman' yaz; dil değiştiğinde isim değiştirilmemeli. Uzun Almanca etiketlerin sığmasına bak. Eski rapor görselleri kaydedildikleri dilde kalır.
6. .arxcam yerel proje, desteklenmeyen görünüm veya GPU hatasında uyumluluk motorunun otomatik devreye girdiğini doğrula. Gerekirse genel GPU (V2) tercihini Legacy yap veya 5.2.5'e dön. Yeni sürümde GPU menüsü bilgi/diagnostics içindir; deneysel seçeneği yok.
7. GitHub Private durumunu kontrol et. GITHUB_YUKLE.bat çalıştır, manifest özetini incele; E ile onayla. Hedef experimental/multi-source-gpu, force push yok; main'e otomatik merge yok.

## Tarihsel testler (eski deneysel checkbox adımları artık geçerli değil)

# Alpha 5.2.5 — Windows kabul testleri (sırayla)

1. 5.2.3 ZIP/klasörünü sakla, eski CMD'yi kapat, 5.2.5 ZIP'i ayrı klasöre çıkart ve start-windows.bat. onay235'i iki defa yeni kaynak olarak aç. GPU paneli > deneysel kapalı. Blend aç, ölçümü sıfırla, 5–10 sn benzer zoom/pan yap ve ekran görüntüsünü al (eski yol).
2. Aynı konum/katmanlarla deneysel GPU'yu aç; hazırlıkta mevcut görüntü kalmalı. Aktif yol `GPU V2 · Source Overlay (deneysel)` olmalı; 78.404 obje, eşleşen bölgeler turuncu. Ölçümü sıfırla, aynı zoom/pan hareketini yap, ekran görüntüsü al. Netlik ve renkler korunmalı. CPU p95 ve çizim çağrısı sıklığı önceki ile kıyaslanır; FPS değildir. Bu ilk kabul olmadan sonraki adımlara geçme.
3. Taşı A: yalnız kırmızı A; delik/pad merkezini yakala. Hedef aşamasında sabit yeşil B + hareketli kırmızı Ghost. R, Space, X/Y, Esc; turuncu geri gelmeli. Taşı B için tersi. Fare hareketinde kamera/maske değişmiyorsa cache hit artmalı.
4. A'yı bilinen noktaya taşı ve uygula. GPU Overlay aktif kalmalı. Ayrılan alanlar kırmızı/yeşil; B konumu değişmemeli. Ctrl+Z / Ctrl+Y. Ardından Rotate/Mirror ile doğruluk, normal renk, ölçüm/Snap ve 3D regresyonu. Deneysel kapatınca eski motor; yeniden açınca doğrulanmış oturum dönüşümleri aynı olmalı.
5. Farklı üretici Gerber/stencil ve WF/Blender. Clear polarity, görünürlük, yüksek zoom, farklı panel dizilimi, uzun süreli RAM/GPU davranışı. Yanlış geometri/renk, boş ekran veya kasma varsa deneysel kutuyu kapat; 5.2.3 referans olarak hazır. 12M cihaz pikseli, 4 kaynak/500k obje ve doğrulanmamış dönüşümler eski yol.
6. GitHub Private kontrolü; GITHUB_YUKLE.bat yalnız experimental/multi-source-gpu. Main'e merge yok. Native WebGL2 kabulü tamamlanmadan varsayılan yapma.

## Önceki kabul adımları

# Alpha 5.2.3 — Windows kabul testleri (tek tek)

1. 5.2.1'i ayrı klasörde sakla. 5.2.3 ZIP'i ayrı aç, start-windows.bat. onay235 yükle. Alt GPU düğmesine bas. Deneysel kutu boş; tek kaynak render yolu ve normal netlik/zoom/pan 5.2.1 ile aynı olmalı.
2. Aynı ZIP'i Yeni kaynak olarak ekle. 2 kaynak/78.404 obje; varsayılan eski yol. 5–10 sn aynı zoom/pan hareketi yap ve GPU teşhis ekran görüntüsünü al.
3. Deneysel kutuyu işaretle. Hazırlıkta mevcut görüntü kalmalı; başarılı olursa GPU V2 · Multi (deneysel) ve 78.404 modellenen obje. İki kaynak farklı renkte/konumda ise her ikisi de görünmeli. Kaynak A ve B görünürlüğünü tek tek kapat/aç. Aynı zoom/pan hareketini tekrar yap. Çizim çağrısı sıklığı/p95 karşılaştır (ekran FPS değildir). Kasma olursa kutuyu kapat.
4. Deneysel açıkken Overlay aç: eski kırmızı/yeşil/turuncu ve hizalama çalışmalı. Overlay kapatınca değişmemiş kaynaklar GPU yoluna dönmeli.
5. Move/Rotate/Mirror commit sonrası güncel geometri eski yoldan çizilmeli. Undo/Redo ve 3D/ölçüm kontrolü. Yeniden açınca deneysel kutu boş olmalı. Herhangi bir yanlış görüntü olursa eski moda dön.
6. V2/GL desteklenmeyen cihaz, eksik binary veya 4 kaynak/500k üzeri: mevcut motor ve açıklama; boş/eksik çizim olmamalı.
7. GitHub: repo Private olduğunu doğrula; GITHUB_YUKLE.bat yalnız experimental/multi-source-gpu dalını güncellemeli. Main'e merge yapma.

## Önceki test adımları

# Alpha 5.2.1 — kullanıcı kabul testleri

Önce eski CMD'yi kapat, ZIP'i ayrı klasöre çıkar, start-windows.bat ile çalıştır; başlık 5.2.1.

1. **İlk aşama:** onay235'i iki kez yeni kaynak olarak yükle. B kaynak Overlay simgesini aç. Taşı A: yalnız kırmızı A görünmeli; B geçici olarak gizlenmeli. A üzerindeki ortak montaj deliğine yaklaş: Snap etiketi A olmalı. Başlıkta renk noktası ve ok ayrık olmalı.
2. **İkinci aşama:** referans deliğine tıkla. A eski konumda çizilmemeli; sadece kırmızı Ghost + yeşil sabit B görünmeli. B hedefi Snap etiketi B olmalı. Fare/zoom akıcı mı? R/Space ve X/Y kontrolü. Yanlış boş noktada normal tıklama işlemi uygulamamalı. Shift bilinçli serbest seçim.
3. **İptal ve uygulama:** Esc ile turuncu Overlay geri gelmeli. Aynı işlemi tekrar yap, B üzerindeki başka hedefe tıkla; yalnız A taşınmalı. Ctrl+Z ile eski konum ve turuncu görüntü geri gelmeli. Taşı B için ters renk ve Snap yönü.
4. **Gerçek üretici farkı:** iki farklı panel veya stencil yükle, karşılaştırılacak katmanları görünür yap. Eşdeğer fiziksel bir pad/deliği referans ve hedef olarak seç; gerekirse R/Space/X/Y. Ölçek veya panel dizilimi otomatik değiştirilmez. Overlay aç/kapat ve zoom/pan akıcılığı, kayıtlı renk/görünürlük kontrolü.
5. **Regresyon:** sayısal X/Y, normal Move/Rotate/Mirror, 3D/ölçüm, kayıt/aç, GitHub BAT. GPU motoru ve Ghost akıcılığı sert kabul şartı. GitHub deposu herkese açık; E onayı ile yalnız manifest yayınlanır.

## Önceki kabul adımları

# Alpha 5.2 — kullanıcı kabul testleri

Eski CMD'yi kapat, ayrı klasöre çıkar, start-windows.bat ile başlat; başlık 5.2. Önceki ZIP yedek kalsın.

1. **İkinci kaynak:** onay235 yükle. Aynı ZIP'i tekrar seç. Yeni kaynak olarak ekle → Yükle. A ve B bağımsız gruplar; A başlığına tıkla, yalnız A'nın katmanları seçili olmalı. İki grup da görünür; ikisi başlangıçta aynı yerde.
2. **Çakıştırma:** B grubunda iki daire simgesi veya üst Blend; aynı görünen geometri turuncu, altta Taşı A/B ve renk açıklaması. Aç/kapat, pan/zoom ile 5.1.5'e kıyasla akıcılık, yeni zoom bölgelerinde ve yüksek zoomda netlik kontrolü. Normal renkler geri dönmeli.
3. **Hizalama:** Overlay açıkken Taşı A; Snap ile referans seç, birkaç mm öteye taşı. B sabit; kırmızı/yeşil ayrışmalı. Taşı A ile aynı pad/delik merkezi üzerinden B'ye hizala. R/Space/X/Y, Ghost, Esc, tek Undo/Redo kontrolü. Yalnız bir kaynak dönüşmeli.
4. **İçe aktarma seçenekleri:** İkinci dosyada mevcut kaynağa katman ekle ve A/B hedefini seç; yeni grup oluşmamalı, ID'ler benzersiz. Stencil olarak yeni kaynak seç; bağımsız grup. İptal ve yeni çalışma alanı uyarısını kontrol et. Dönüştürülmüş veya kilitli kaynak birleştirmeye uygun olmamalı.
5. **Regresyon:** tek kaynak Rotate/Mirror/Move, ölçüm, 3D ve kaydet/aç; Overlay kapalı renk ve görünürlükler, WF/Blender ve yoğun Gerber. GPU akıcılığı sert kabul şartı.
6. **GitHub:** GITHUB_YUKLE.bat, değişiklik özetini incele, E ile onay. Depo herkese açık; yalnız manifest dosyalarını yayınla. Bu sürümde doğrudan push yapılmadı.

## Önceki kabul adımları

# Alpha 5.1.5 — Kullanıcı kabul testleri (tek tek)

Eski CMD'yi kapat, ZIP'i ayrı klasöre çıkar, start-windows.bat; başlık 5.1.5. onay235 yükle. Windows GPU akıcılığı sert kabul şartı.

1. **Rotate:** GTL/GTP seç, Döndür. R → 90° sağa, tekrar R → 180°, 270°, 0°. Space → 90° sola, tekrar Space → 180°, 90°, 0°. Ok düğmeleri aynı. Açı 0° iken Uygula pasif. R ve Space birbirini geri alır. %7000 veya daha yakın zoomda Highlight açık/kapalı, dönmüş padler net. Esc.
2. **Mirror:** Aynala; X iki kez → normal; Y iki kez → normal. X+Y → 180° eşdeğeri; X tekrar → yalnız Y; Y tekrar → normal. X/Y butonları tekrar basılabilir, aktif durum belirgin. Reset. R ardından X iki kez; R konumu geri. Highlight açık/kapalı, netlik ve performans. Enter/Uygula ve Undo/Redo.
3. **Move:** Snap referansı seç, Ghost'u oynat. R sağa, Space sola, X/Y aynala, kısa sağ tık sağa; referans noktası hedefin altında sabit. Pan/Zoom/Ghost akıcılığı 5.1.4 ile kıyaslanır. Esc; tek commit ve Undo. Sayısal X/Y ve dönüşüm ortak kısayolları.
4. **Regresyon:** özel pivot, iki kaynak, tek/çoklu katman, ölçüm ve 3D, .arxcam kaydet/aç, WF/Blender büyük veri. Normal renk/görünürlük ve origin korunmalı.
5. **GitHub:** `GITHUB_YUKLE.bat` ile değişiklik özeti, E onayından sonra normal push; depo herkese açık, yalnız manifest kaynaklarını yükle. Doğrudan yükleme bu paket hazırlığında yapılmadı.
6. Sonraki aşama 5.2 ancak kullanıcı kabulü sonrası.

## Önceki tarihsel adımlar

# Alpha 5.1.4 — Kullanıcı kabul testleri (tek tek)

Eski CMD kapalı, ayrı klasör, start-windows.bat; başlık 5.1.4. onay235 ile başla. Windows GPU akıcılığı sert kabul şartı.

1. **Rotate sade başlangıç:** Tüm katmanlar görünür; GTL ve GTP seç. Döndür ikonuna bas. Açı 0°, sarı ortak merkez, Uygula pasif. Seçili katmanlar orijinal netliğinde ve diğerleri soluk. Çift Ghost olmamalı. Space 90° sağa, Shift+Space geri 0°. Önizlemede yalnız dönmüş seçili katmanlar görünmeli, sabit referans katmanları yerinde kalmalı. Esc ile tüm görünüm geri.
2. **Rotate pivot/commit:** 90° sola ve 180° seç. Nokta seç, Snap ile pad merkezi; pivot belirlenmeden Uygula pasif. Kısa sağ tık 90° sağa, sağ sürükleme pan. Enter veya Uygula; tek Undo/Redo. Tümünü seçip 4×90° ile nötre dön. Diğer katmanlar ve ölçüler korunmalı.
3. **Mirror:** GTL/GTP seç, Aynala. “Yön seçin”, orijinal görüntü, Uygula pasif. X sol-sağ, Y üst-alt, aynı tuş tekrar nötr. Eski görüntü ile ayna üst üste gelmemeli. Enter/Uygula; tek Undo, Esc iptal. Nokta seç ve ortak merkez doğrula.
4. **Highlight ve Move regresyonu:** Rotate/Mirror önizlemesinde Highlight aç/kapat, sabit referansların görünümünü kontrol et; nötre veya Esc ile dön. Move önceki gibi Ghost + Snap, Space, sağ tık, X/Y, X/Y sayısal taşıma, Esc/Undo. Normal zoom/pan ve %7000 netlik. Aşırı zoomdaki dönmüş Ghost raster olabilir; ana görüntü etkilenmemeli. Büyük veri çerçeve fallback etiketi normaldir.
5. **Kalan 5.1.x kabulü:** Shift/Ctrl/rename, iki kaynak, ölçü dönüşümü, 3D ve .arxcam kayıt, WF/Blender performansı. Aşağıdaki önceki adımları kullan. Kabul sonrası 5.2 manuel eşleştirme.

## Tarihsel kabul adımları (5.1.4 öncelikli)

# Alpha 5.1.3 — Kullanıcı kabul testleri (bir seferde bir test)

Eski CMD'yi kapat, ZIP'i ayrı klasöre çıkar, start-windows.bat; başlık 5.1.3. Önce onay235. Native Windows/Edge akıcılığı kabul şartı.

1. **Highlight netliği:** GTL + Ctrl GTP seç, Taşı. Referans seçmeden önce %7000 civarı zoom. Seçili pad/bakır kenarları net, diğerleri soluk. Highlight aç/kapat; aynı netlik, değişen yalnız diğer katmanların görünümü. Esc; eski opacity ve görünürlük dönmeli. Normal pan/zoom ile kıyasla.
2. **Canlı yerleştirme:** aynı iki katman, Move, pad veya delik referansı seç. Ghost'u oynat, Space → 90° sağ; tekrar Space; Shift+Space → 90° sol. Referans noktası imleç hedefinde kalmalı. H/X ve V/Y aynalama; açı dropdown. Hedefe tıklamadan geometri değişmemeli. Esc.
3. **Sağ tık:** Move başlamadan seçili pad üzerinde sağ tık → Buradan taşı. Referans seçimi tekrar gerekmemeli. Ghost aktifken kısa sağ tık 90° sağa; sağ sürüklemede döndürme yok. Orta tuş pan. Esc. Normal sağ tık → Bu nokta etrafında döndür; Uygula öncesi doğru pivot.
4. **Commit:** iki katmanı taşırken Space ile döndür ve hedefe tıkla. Diğer katmanlar sabit, iki katman birlikte. Ctrl+Z bir kez tüm işlem geri; Ctrl+Y ileri. Aynı testi aynalama ile tekrarla. Ölçü bağlantıları korunmalı.
5. **Korunanlar:** Shift ilk dört katman, mavi metin yok, çift tık rename, Snap etiketi, sayısal X/Y, ayrı Rotate/Mirror ve pivotlar. Ghost aşırı zoomda yaklaşık raster olabilir; ana Gerber net olmalı. Akıcılık/3D/kayıt ve diğer kalan kabul adımlarını aşağıdan tamamla.

## Önceki tarihsel testler (5.1.3 davranışı önceliklidir)

# Alpha 5.1.2 — Kullanıcı kabul testleri (tek tek)
Temel Alpha 5.1.1. Ayrı klasöre çıkar, eski CMD kapalı, start-windows.bat. Başlık 5.1.2. Native Windows/Edge akıcılığı sert kabul şartı. Her adımda sonuç; sorun varsa dur.

## Yeni 5.1.2 testleri (önce bunlar)
1. **Highlight:** onay235 aç; 1.gtl ve Ctrl+1.gtp seç. Normal seçimde görüntü değişmez. Taşı ikonuna bas: Ghost cache hazır olunca seçili bakır/pasta belirgin, diğer katmanlar soluk ama görünür. Highlight düğmesiyle aç/kapat. Referans seç, Ghost hareketi akıcı; pan/zoom ile kıyasla. Esc ile tüm eski görünüm geri gelir; checkbox/opacity değişmemeli. Tümünü seçince gereksiz karartma olmamalı. Çok yakın zoomda yaklaşık raster önizleme varsa Highlight kapatılarak gerçek çizim incelenebilir.
2. **Shift:** 1.gtl tıkla, Shift+1.gts; ilk dört satır yeşil, mavi metin yok. Ters yönde aynı, Ctrl ekle/çıkar. Çift tıklama ile isim değiştirme aynen çalışır.
3. **Snap etiketi:** GTL/GTP seçili Move. Referans seçili katmana ait, imleçte katman adı ve nokta türü. Hedefte sabit görünür katman öncelikli; yoksa seçili görünürlerin eski koordinatı snap adayı; Shift serbest. İkinci tıkla commit veya Esc. Gizli katmana snap olmaz. Diğer katmanlar sabit.
4. **Rotate/Mirror:** iki katman seç, önizleme ve Highlight aç/kapat; Uygula/Esc sonrası görünüm otomatik eski durumuna. Undo/Redo tek adım.

## 5.1.1 kalan kabul adımları (öncekiler; 5.1.2 ile yeniden kontrol)
1. **Arayüz ve performans:** onay235 aç. Üstte üç ikon, sol panel Tümünü seç ve seçili sayısı. Mevcut logo/renkler/sağ panel aynı. Hiçbir işlem aktif değilken hızlı zoom, pan, layer visibility, 3D orbit ve 5.1 ile karşılaştır. Kasma yok.
2. **Tek katman Ghost:** 1.d satırını seç (yalnız görünürlük kutusu değil). Taşı ikonuna bas, bir delik merkezine yaklaş ve tıkla. Fareyi oynat; orijinal delikler sabit, renkli yarı saydam delik Ghost'u fareyi takip eder; hedef bakır padinde SNAP. Esc: orijinal veri ve görünürlük aynı, Ghost kaybolur.
3. **Noktadan noktaya Move:** aynı referans ve farklı hedef, ikinci tık commit. Yalnız delik katmanı taşınır; ΔX/Y doğru. Ctrl+Z/Ctrl+Y tek adım. Shift serbest hedef. Kaynak noktası seçili görünür sınırda olmalı. Hedefte sabit görünür katman öncelikli, yoksa seçili görünür eski koordinatları snap adayı; Shift serbest hedef.
4. **Sayısal Move:** Ctrl ile iki katmanı seç. X/Y, +10/-5 mm. Uygula öncesi Ghost; Uygula sonrası yalnız iki katman birlikte taşınır. Tek Undo/Redo. Boş/geçersiz giriş kabul edilmez.
5. **Çoklu seçim:** Ctrl ekle/çıkar, Shift listelenen aralık, Tümünü seç, ×. Görünürlük bağımsız. Gizli seçili katman görüntüde açılmaz, numeric edit dahil edilebilir (uyarı). Kaynak başlığı tüm kaynağı seçer.
6. **Rotate:** 2 katman seç, Döndür 90° sağa, ortak merkez. Önizleme, Uygula; hizalamaları korunur, diğerleri sabit. Esc iptal ve Undo/Redo. Gerber Origin, User Origin, Nokta seç pivotlarını doğrula. 4×90° başlangıca dönüş. Serbest açı desteklenmez.
7. **Mirror:** Sol↔Sağ, Üst↔Alt; önizleme ve Uygula, ikişer tekrar başlangıca. Ortak pivot. View Orientation yalnız görünüm, gerçek Mirror ile karışmasın.
8. **Tüm kaynak / iki kaynak:** ek Gerber yükle. Kaynak başlığını seç; Taşı; hedef diğer kaynağın pad/deliği. Ghost/Space/X/Y ve iptal. Yalnız seçili kaynak taşınır; kaynak matrisi ve reset tutarlı, kilitli kaynak reddedilir. Tüm proje seçilirse bütün geometri ortak pivotta hareket eder. Özel manuel overlay eski yol ayrı test.
9. **Ölçüler ve Undo:** iki farklı katmana bağlı ölçü oluştur; yalnız bir katmanı taşı veya döndür; ilgili uç değişir, diğeri sabit. Toplu transform tek Undo. User Origin koordinat referansı, hareket etmez. 3D kayıtlar tarihsel kalır.
10. **2D/3D ve .arxcam:** tüm kaynak 90° döndür; 3D en/boy değişir, 190 delik korunur. Kaydet/aç; geometri, kaynak matrisi, görünürlük, Origin ve ölçüler korunur. Seçim ve Ghost geçici, projeye yazılmaz. 5.1 geometri menüsü ayrı satırlar korunur.
11. **Büyük veri:** WF ve Blender. WF 77.626 obje / 787 delik; Blender 16 delik. Ghost hazırlama, hover, snap, pan/zoom sırasında takılma/boş görüntü yok. Aşırı veri için çerçeve fallback normal ve açık etiketli. Native GPU karşılaştırması 5.1 ile aynı makinede.
12. **Kabul:** gerçek Windows akıcılığı, multi-source, ölçüler ve 3D sonuçlar onaylanırsa Alpha 5.2 manuel katman eşleştirme. Hata varsa 5.1.x minimal düzeltme; render motorunu yeniden yazma.


## GitHub yükleme kabulü
1. ZIP'i temiz bir klasöre çıkar. GitHub deposunun herkese açık olduğunu dikkate alarak kaynakları kontrol et.
2. GITHUB_YUKLE.bat çalıştır; ilk denemede E dışında bir girişle iptal et. Uzak depo değişmemeli.
3. Tekrar çalıştır, değişiklik özetini kontrol et, E ile onayla. GitHub main dalında güncel README ve 5.1.4 kaynakları görünmeli, eski commit geçmişi korunmalı.
4. Aynı paketi yeniden çalıştır; değişiklik yok mesajı beklenir.
