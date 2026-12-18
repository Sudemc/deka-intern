# Deka Gerber Viewer — Şirket Sunucusu ve Portal Entegrasyon Rehberi

Bu rehber, **Deka Gerber Viewer** uygulamasını şirket sunucusunda kalıcı bir servis olarak ayağa kaldırmak ve şirket portalına güvenli şekilde entegre etmek için gereken tüm adımları özetler.

---

## 1. Sunucu Gereksinimleri

- **Python:** 3.10 veya üzeri (3.12 önerilir)
- **Python paketleri:**
  ```bash
  pip install -r requirements.txt
  pip install orjson   # Büyük Gerber JSON yanıtlarında belirgin hız artışı sağlar (opsiyonel ama önerilir)
  ```
- **`.rar` arşivi desteği (opsiyonel):** Sunucuda `7z` / `7zz` (7-Zip) veya `unrar` kurulu olmalıdır (`.zip`, `.tgz`, `.tar.gz` için haricî araç gerekmez).
- **Linux / Docker Türkçe PDF fontu:** `fonts-dejavu-core`, `fonts-liberation` veya `fonts-noto-core` paketlerinden biri kurulmalıdır (özel yol gerekiyorsa `ARDENIX_PDF_FONT_DIR` kullanılabilir).
- **Disk alanı:** Geçici iş dosyaları uygulama dizinindeki `jobs_alpha36/` klasörüne yazılır; servis kullanıcısının bu klasöre yazma izni olmalıdır. Eski işler TTL ve sayı sınırına göre otomatik temizlenir.

---

## 2. Üretim Ortam Değişkenleri

Uygulama varsayılan olarak yerel masaüstü kullanımına ayarlıdır. Şirket sunucusunda **mutlaka `ARDENIX_CLOUD_MODE=1`** ile başlatılmalıdır.

| Değişken | Varsayılan | Üretim Önerisi | Açıklama |
|---|---|---|---|
| `PORT` | `8090` | `8090` | Dinlenecek TCP portu |
| `ARDENIX_HOST` | `127.0.0.1` | `127.0.0.1` | Reverse proxy arkasında yalnız yerel arayüzden dinleyin |
| `ARDENIX_CLOUD_MODE` | `0` | **`1`** | Sunucu masaüstüne PDF yazımını, `/test-setup` test arayüzünü ve yerel IP sızıntısını kapatır |
| `ARDENIX_BASE_PATH` | *(boş)* | *(boş)* veya `/cam-viewer` | Uygulama alt dizin (subpath) üzerinden sunulacaksa prefix (örn. `/cam-viewer`). Subdomain (`cam.deka.local`) için boş bırakın |
| `ARDENIX_FRAME_ANCESTORS` | *(boş)* | `https://portal.deka.local` | Portal başka origin/porttan `<iframe>` ile gömecekse izinli üst origin listesi (virgül/boşlukla ayrılmış). Doluysa `X-Frame-Options: SAMEORIGIN` yerine `CSP: frame-ancestors 'self' ...` ve `CORP: cross-origin` gönderilir |
| `ARDENIX_ALLOWED_ORIGINS` | *(boş)* | `https://portal.deka.local` | Cross-origin API çağrısı olacaksa izinli origin listesi (virgülle ayrılmış) |
| `ARDENIX_MAX_UPLOAD_MB` | `256` | `256`–`512` | Tek yükleme üst sınırı (MB). Reverse proxy limiti ile eşleştirin |
| `ARDENIX_MAX_STORED_JOBS` | `30` | `150`–`300` | Diskte saklanacak eşzamanlı iş sayısı (çok kullanıcılı ortamda artırın) |
| `ARDENIX_JOB_TTL_SECONDS` | `86400` | `43200`–`86400` | Geçici iş dosyalarının saklanma süresi (saniye) |
| `ARDENIX_MAX_CONCURRENT_JOBS` | `min(4, cpu)` | `2`–`4` | Aynı anda parse edilecek iş sayısı (CPU/RAM koruması) |
| `ARDENIX_MAX_OBJECTS_PER_LAYER` | `600000` | `600000` | Tek katmandaki maksimum render objesi güvenlik sınırı |
| `ARDENIX_PUBLIC_BASE_URL` | *(boş)* | `https://cam.deka.local` | Opsiyonel QR/mobil paylaşım link tabanı |
| `ARDENIX_PDF_FONT_DIR` | *(boş)* | *(opsiyonel)* | Özel TTF font klasörü |

---

## 3. Servis Olarak Çalıştırma

### Linux (`systemd`) Örneği

```ini
[Unit]
Description=Deka Gerber Viewer
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/deka-camviewer
Environment=PORT=8090
Environment=ARDENIX_HOST=127.0.0.1
Environment=ARDENIX_CLOUD_MODE=1
Environment=ARDENIX_BASE_PATH=/cam-viewer
Environment=ARDENIX_FRAME_ANCESTORS=https://portal.deka.local
Environment=ARDENIX_ALLOWED_ORIGINS=https://portal.deka.local
Environment=ARDENIX_MAX_UPLOAD_MB=256
Environment=ARDENIX_MAX_STORED_JOBS=200
ExecStart=/opt/deka-camviewer/.venv/bin/python /opt/deka-camviewer/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

### Windows Servisi (NSSM / Task Scheduler)

Aynı ortam değişkenleriyle `python.exe server.py` komutunu `CamViewer` çalışma dizininde arka plan servisi olarak başlatın.

---

## 4. Reverse Proxy, HTTPS ve Kimlik Doğrulama (Kritik)

- `server.py` içinde kullanıcı oturum/yetki kontrolü yoktur. **8090 portunu şirket ağına doğrudan açmayın.**
- Uygulamayı portalın mevcut **HTTPS (TLS)** reverse proxy'si (Nginx / IIS / Apache / Portal Backend) arkasına koyun ve **portal oturum doğrulamasını (SSO / cookie / JWT)** bu katmanda zorunlu kılın.
- **HTTPS neden önemli?** `localhost` dışındaki düz `http://` adreslerinde tarayıcılar `SharedArrayBuffer` (çok çekirdekli render havuzu), `showSaveFilePicker`, pano kopyalama ve WebXR/AR özelliklerini kısıtlar.

### Nginx Örneği — Alt Dizin (`/cam-viewer/`)

```nginx
location = /cam-viewer {
    return 301 /cam-viewer/;
}

location /cam-viewer/ {
    # Portal oturum doğrulaması (ör. auth_request / SSO) burada uygulanır
    proxy_pass http://127.0.0.1:8090/cam-viewer/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    # Büyük Gerber arşivleri için zorunlu limitler
    client_max_body_size 256m;
    proxy_read_timeout 180s;
    proxy_send_timeout 180s;
    proxy_request_buffering off;
}
```

### Nginx Örneği — Ayrı Subdomain (`cam.deka.local`)

`ARDENIX_BASE_PATH` boş bırakılır; `location /` bloğunda `proxy_pass http://127.0.0.1:8090;`, `client_max_body_size 256m;` ve `proxy_read_timeout 180s;` verilir.

### IIS (ARR) Notları

- `requestLimits maxAllowedContentLength="268435456"` (256 MB) ayarlayın.
- ARR proxy timeout değerini en az `180` saniye yapın.
- `server.py` yanıtları büyük dosyaları önceden gzip'leyerek gönderdiği için IIS'in dinamik sıkıştırmayla çakışmamasına dikkat edin.

---

## 5. Sağlık Kontrolü (Healthcheck)

`GET /api/health` (veya alt dizinde `GET /cam-viewer/api/health`) şu JSON'u döner:

```json
{
  "ok": true,
  "version": "1.0.0-alpha.5.2.6",
  "service": "Deka Gerber Viewer",
  "cloudMode": true,
  "basePath": "/cam-viewer",
  "frameAncestorsEnabled": true,
  "maxUploadMb": 256,
  "maxObjectsPerLayer": 600000
}
```

---

## 6. Büyük Gerber Dosyaları — Kapasite ve Koruma Mekanizmaları

- **Akışlı Bellek Yönetimi:** `server.py` yüklenen Gerber katmanlarını tek tek parse edip `cam_view.json` ve `render_geometry.bin` (`ARXGEO3`) olarak diske yazar; tüm projeyi Python RAM'inde tutmaz.
- **Akışlı Gzip Önbelleği:** 2 MB – 512 MB arası büyük `cam_view.json` ve `render_geometry.bin` dosyaları 1 MB'lık parçalarla (sabit ~2 MB RAM kullanarak) `.gz` önbelleğine sıkıştırılıp gönderilir; ağ trafiği ~4×–10× küçülür.
- **GPU Render Motoru (WebGL2 V2):** Tek kaynaklı ve çoklu kaynaklı projeler doğrudan binary geometriden GPU'da çizilir. Çoklu kaynakta güvenlik sınırı 4 kaynak / 500.000 obje / 12 MP maske boyutudur; sınır aşımı veya GPU context kaybında uygulama çökmeden güvenli uyumluluk motoruna (Legacy) döner.

---

## 7. Canlıya Alım Kontrol Listesi (Smoke Test)

1. Oturum kapalı tarayıcıda CamViewer URL'sine erişilemediğini doğrulayın.
2. `GET <url>/api/health` yanıtında `"ok": true` ve `"cloudMode": true` gördüğünüzü doğrulayın.
3. Portal içinden açıldığında (yeni sekme veya `<iframe>`) tarayıcı konsolunda CSP / `X-Frame-Options` / 404 hatası olmadığını doğrulayın.
4. Örnek bir `.zip`, bir `.rar` ve büyük çok katmanlı bir Gerber paneli yükleyip 2D görünüm, ölçüm, 3D önizleme ve Türkçe karakterli PDF çıktısını test edin.
