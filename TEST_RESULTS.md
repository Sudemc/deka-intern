# Alpha 5.2.6 — Doğrulama

- Alpha 5.2.5 kaynak ZIP SHA-256 doğrulandı: 34da656fcec3136873495503fe2bd60d12a864b8bd84295787a18eb93ee59dd6.
- Node.js: 32/32 başarılı (eski 31 regresyon dosyası + yeni dil testi); güncellenen GPU testleri otomatik etkinleştirme, gerçek binary worker/tessellator + mock WebGL, kaynak maskeleri, rigid affine retention, geometri doğrulaması ve uyumsuz veride fallback kontrollerini içerir. Eski V10.6.30 statik yorum kontrolü provenance guard kontrolüne güncellendi; eski 5.2.3 opt-in testleri yeni otomatik politika için güncellendi.
- Dil testi: Türkçe/İngilizce/Almanca tam ve dinamik metin geçişi, kullanıcı isimleri/koordinatların korunması, dil anahtarı, checkbox yokluğu; eski dil testi tek DOM taraması ve observer yeniden bağlanmasını kontrol eder.
- Chromium browser testleri yerel ortamda başlatılamadı: /usr/bin/chromium wrapper mevcut ancak /usr/lib/chromium/chromium çalıştırılabilir dosyası yok. Yeni 3-dil browser testi Windows/CI üzerinde çalıştırılabilir. Native WebGL ve 3D/PDF gerçek tarayıcı kabulü yapılmadı.
- Performans: 5.2.5 kullanıcı ekranı 78.404 obje, CPU p95 4,0 ms, çizim sıklığı 44/sn; 5.2.6'da yeni Windows/GPU ölçümü yapılmadı.
- Python: test_alpha1_paste.py ve test_layer_mapping_alpha50.py geçti (41 mapping fixture). Python derleme kontrolü geçti.
- Git yükleyici: yerel geçici bare Git deposunda başarılı push ve yeniden çalıştırma (değişiklik yok) doğrulandı; main SHA aynı kaldı, manifest 127 dosyayla birebir eşleşti. Gerçek GitHub’a bağlantı/push yapılmadı.
