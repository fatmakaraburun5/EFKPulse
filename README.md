# EFKPulse — Sistem İzleme, Analiz, Akıllı Temizlik ve Hızlı Bakım

**EFKSoft** çatısı altında geliştirilen; Windows 10/11 üzerinde modern bir WebView arayüzüyle çalışan sistem izleme, süreç analizi, donanım/sıcaklık takibi, akıllı öneri, güvenli temizlik ve hızlı bakım uygulaması.

> **Python gerektirmeyen tek dosya EXE:** `dist\EFKPulse.exe`
> Python, pywebview, psutil, Pillow, ikon çıkarıcı ve tüm arayüz EXE'nin içine gömülüdür. Dosyayı Python kurulu olmayan bir Windows 10/11 (64-bit) bilgisayara kopyalayıp çift tıklamanız yeterlidir.

---

## Hızlı Başlangıç

### Son kullanıcı (Python gerekmez)
1. **`dist\EFKPulse.exe`** dosyasına çift tıkla.
2. EFKSoft logosuyla kurumsal yükleme ekranı görünür, ardından Genel Bakış açılır.
3. Tam erişim (Windows Geçici, Prefetch, güncelleme önbelleği, DNS yenileme, ağ adaptörü yenileme, HKLM başlangıç öğeleri) için EXE'ye sağ tıkla → **Yönetici olarak çalıştır** veya uygulama içindeki **“Yönetici Olarak Başlat”** düğmesini kullan (UAC onayı istenir).

- Kalıcı veriler: **`%LOCALAPPDATA%\EFKPulse`** (`efkpulse.log`, `settings.json`, `test_history.json`, WebView profili, özel logodan üretilen `window_icon.ico`).
- Çalışma zamanında internet gerekmez; telemetri yoktur, hiçbir veri dışarıya gönderilmez.
- Kod imzalı olmadığı için SmartScreen ilk açılışta uyarı gösterebilir: **Diğer bilgiler → Yine de çalıştır**.

### Kaynaktan çalıştırma / geliştirme
Gereksinimler: Windows 10/11 (64-bit), Python 3.10+ (3.12 ile test edildi).

```bat
baslat.bat                                  :: kaynaktan masaüstü penceresi (venv otomatik kurulur)
baslat.bat --debug                          :: ayrıntılı günlük ile
baslat.bat --web --no-browser --port 8765   :: yerel HTTP + tarayıcı modu
baslat_yonetici.bat                         :: UAC ile yönetici başlat
exe_olustur.bat                             :: dist\EFKPulse.exe dosyasını yeniden derle
python tests/test_core.py                   :: çekirdek testleri
python tests/test_cleaner.py                :: temizlik motoru testleri
python tests/test_processes.py              :: süreç ağacı / grup sonlandırma testleri
python tests/test_extended.py               :: ayarlar, öneri motoru, ikon, bakım testleri
python tests/test_thermal.py                :: çok katmanlı sıcaklık sensörü ve tahmini yedek testleri
python tests/test_browser_tabs.py           :: tarayıcı penceresi/sekme listeleme ve kapatma testleri
python tests/test_benchmark.py              :: Total Benchmark motoru testleri (CPU/RAM/disk/ağ/ping)
```

- `exe_olustur.bat` PyInstaller'ı kurar ve `EFKPulse.spec` ile **tek dosya, pencereli** `dist\EFKPulse.exe` üretir.
- Sürüm bilgileri `packaging\version_info.txt`, derleme bağımlılıkları `packaging\requirements-build.txt` içindedir. Uygulama ikonu `assets\efkpulse.ico` dosyasından gelir.

---

## Pastel Tema Sistemi ve `settings.json`

Sağ üstteki **palet düğmesi** dört pastel tema arasında tek tıkla geçiş sağlar; **ay/güneş düğmesi** gündüz/gece modunu değiştirir. Seçim, uyarı eşikleri, bildirim tercihi, pencere konum/boyutu ve test geçmişi **`settings.json`** içinde saklanır.

| Tema | Mod | Karakter |
|---|---|---|
| **Pudra / Blush Pastel** | Gündüz | Yumuşak pudra pembe, krem ve sıcak gri vurgular |
| **Sıcak Bej / Nude Pastel** | Gündüz | Sıcak bej, kum/nude ve yumuşak kahve-adaçayı vurgular |
| **Yumuşak Adaçayı / Sage Pastel** | Gündüz | Dinlendirici pastel adaçayı yeşili ve krem tonları |
| **Koyu Arduvaz / Charcoal Slate Pastel** | Gece | Göz yormayan koyu arduvaz zemin üzerinde pastel gül/şeftali/adaçayı vurguları |

- Ay/güneş düğmesi son seçilen açık tema ile Koyu Arduvaz arasında geçiş yapar.
- Tema, tüm sayfaları, grafikleri, açılış ekranını ve vurgu renklerini anında etkiler; yeniden başlatma gerekmez.
- Pencere kapatılırken konum ve boyut kaydedilir; sonraki açılışta geri yüklenir.

---

## Marka Kimliği ve Logo

- **Resmi EFKSoft markası** (kırmızı/bordo revizyonu) uygulama ikonu, pencere başlık çubuğu, görev çubuğu, açılış ekranı, kenar çubuğu, sol alttaki **`EFKPulse | EFKSoft`** rozeti ve Ayarlar marka kartında kullanılır.
- **Otomatik algılama:** Proje kökü (EXE modunda EXE klasörü) ve alt klasörlerdeki (`assets/`, `images/`, `img/`, `logo/`, `logos/`, `brand/`, `media/`, `static/`, `public/`) `.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`, `.ico` görselleri taranır. Marka adı içeren dosyalar önceliklidir; bu klasörlerdeki herhangi bir görsel de adaydır.
- **Canlı algılama:** EFKPulse klasörleri birkaç saniyede bir yeniden tarar; sonradan eklenen logo otomatik algılanıp arayüze uygulanır (pencere ikonu sonraki açılışta güncellenir).
- Uygun görsel yoksa paketlenmiş EFKPulse rozeti/ikonu kullanılır.

Paketlenmiş varlıklar: `assets/efkpulse.png`, `assets/efkpulse.ico`, `assets/efksoft-mark.png`, `assets/efksoft-logo.png`.

---

## Özellikler

### 1. Genel Bakış
- Dört canlı KPI: **İşlemci, Bellek, Ekran Kartı, Disk Alanı** (halka gösterge + sparkline + sıcaklık özeti)
- **Sistem Nabzı:** son 90 saniyenin CPU + RAM grafiği; **Sağlık Puanı** ve gerekçe kartları
- **En Çok Zorlanan & Isınan Bileşen:** CPU çekirdekleri, GPU, disk meşguliyeti ve RAM adayları arasından bileşik skorla seçilen bileşen; yük/sıcaklık çubukları ve aday kartları
- **Hızlı Bakım:** “Önbellekte Tutulan Verileri Temizle” (tahmini boyutla), Geri Dönüşüm Kutusu boşaltma, DNS yenileme, **Her Şeyi Yeniden Test Et**
- **Önerilen İşlemler:** anlık duruma göre akıllı öneriler ve tek tıkla **Uygula**
- **Hızlı Komut Paneli** ve **Test Geçmişi** (önce/sonra karşılaştırmaları)
- Ağ trafiği, disk birimleri ve öne çıkan 5 uygulama (gerçek uygulama ikonlarıyla)

### 2. Performans ve Sensörler
- CPU toplam/çekirdek başına yük, frekans; RAM halkası; disk G/Ç ve ağ grafikleri
- GPU kullanımı, VRAM ve motor adı (Windows PDH); **disk meşguliyeti %** (`PhysicalDisk(_Total)\% Disk Time`)
- **Çok katmanlı sıcaklık okuyucu:** önce `psutil.sensors_temperatures()`, ardından Windows WMI/CIM (`MSAcpi_ThermalZoneTemperature` Kelvin → °C, termal zone/probe sayaçları, `root\LibreHardwareMonitor` ve `root\OpenHardwareMonitor` WMI ad alanları), PowerShell/CIM fallback, depolama güvenilirlik sıcaklıkları ve NVIDIA `nvidia-smi` GPU sıcaklığı. Sürücü/izin nedeniyle gerçek sensör okunamazsa sistem yüküne dayalı **“Tahmini Yük Isısı”** (`estimated: True`, kaynak “Yük Tahmini”) güvenli yedek olarak açıkça etiketlenerek gösterilir; gerçek sensör varken sentetik değer üretilmez.
- **Uyarı eşikleri:** CPU/GPU/Disk sıcaklığı, RAM, disk doluluğu, disk meşguliyeti ve CPU yükü için ayarlanabilir eşikler. Aşıldığında üst çubukta pastel uyarı rozeti + Genel Bakış’ta uyarı bandı çıkar; bildirimler açıksa Windows masaüstü bildirimi (tepsi balonu) gönderilir.
- **Her Şeyi Yeniden Test Et:** tüm sensörleri, diskleri, önbellekleri ve süreçleri sıfırdan tarar; süreçleri, önerileri ve geçmişi günceller.

### 3. Akıllı Süreç Yönetimi
- **Uygulamalar** görünümü: tarayıcılar (Chrome, Edge, Brave, Firefox, Opera, Vivaldi, Yandex) ve uygulamalar işlem adına göre gruplanır; toplam CPU/RAM, süreç sayısı, **gerçek uygulama ikonu**, **son kullanım** (“Şu an aktif”, “3 dk önce”, “24 dk önce”) ve güvenlik rozeti gösterilir.
- **Tüm Süreçler** görünümü: PID bazlı ayrıntılı tablo, arama, güvenlik filtresi, sıralama ve sayfalama.
- **Güvenlik analizi:** `Korumalı` (svchost, explorer, dwm, csrss, wininit, Defender, lsass vb. – sonlandırılamaz), `Dikkatli` (Windows sistem dosyaları / sistem hesabı – ek onay), `Güvenli` (kullanıcı uygulamaları).
- **Gerçek görev sonlandırma:**
  1. PID adı + başlangıç zamanı doğrulanır (PID yeniden kullanımına karşı).
  2. Uygulama grubunun tüm PID’leri ve `children(recursive=True)` alt süreçleri hedeflenir.
  3. `terminate()` → bekleme → `kill()` → kapanmayanlar için `taskkill /PID <pid> /T /F` fallback çalıştırılır.
  4. Süreçlerin gerçekten kapandığı doğrulanır; liste anında yenilenir.
  5. Başarı mesajı: *“Brave (24 süreç) sonlandırıldı (1,8 GB RAM boşaldı).”* Yetki engelinde net yönetici bilgisi verilir.
- **Yeniden başlatma:** güvenli uygulamalar grup detayından veya Hızlı Komut Paneli’nden gerçekten kapatılıp aynı komut satırıyla yeniden başlatılır.
- **Tarayıcı önbellek boyutları:** Chrome, Edge, Brave, Firefox, Opera, Vivaldi, Yandex için yalnızca `Cache` ve `Code Cache` (Firefox’ta `cache2`) boyutları; Processes sayfası altında ve Akıllı Temizlik kenar panelinde listelenir.

### 4. Akıllı Temizlik
- 11 kategori: kullanıcı geçici dosyaları, Windows geçici dosyaları, **Prefetch (.pf, 24 saatten eski)**, tarayıcı önbellekleri, GPU gölgelendirici önbelleği, küçük resim önbelleği, çökme dökümleri, Windows günlükleri, güncelleme önbelleği, uygulama önbellekleri, Geri Dönüşüm Kutusu
- **Önce tara → seç → onayla** akışı; yalnızca izinli kökler, `realpath + commonpath` doğrulaması, symlink/junction takip etmeme, kökleri asla silmeme, yaş eşiği, kilitli dosyaları atlama
- **Tek tıkla temizlik:** Genel Bakış’taki “Önbellekte Tutulan Verileri Temizle” güvenli kategorileri doğrudan temizler; Geri Dönüşüm Kutusu ve DNS için ayrı tek tuş düğmeleri vardır.
- Tarayıcı çerezleri, geçmiş, yer imleri, oturum verileri ve profil kökleri kapsam dışıdır.
- Geri Dönüşüm Kutusu yalnızca açıkça seçilirse Windows kabuk API’si (`SHEmptyRecycleBinW`) ile boşaltılır.

### 5. Test Geçmişi ve Önce/Sonra Karşılaştırması
- “Her Şeyi Yeniden Test Et” ve her temizlik işlemi `settings.json` + `test_history.json` içindeki geçmişe kaydedilir (son 10 kayıt).
- Temizlik kayıtları: zaman, CPU/RAM/disk boş alan, temizlenen boyut ve **“RAM -420 MB azaldı · Disk +1,35 GB açıldı”** biçiminde önce/sonra farkları.
- Test kayıtları bir önceki teste göre RAM ve disk farkını gösterir.

### 6. Hızlı Komut Paneli
- **DNS Yenile** (`ipconfig /flushdns`; yetki gerekirse yönetici olarak yeniden başlatma seçeneği sunulur)
- **Ağ Adaptörünü Yenile** (`ipconfig /renew`; yetki yoksa net durum mesajı + yükseltme)
- **Log ve Çıktı Klasörünü Aç** (günlükler, ayarlar ve test kayıtları)
- **Uygulamayı Hızlı Yeniden Başlat** (güvenli uygulama seçilir, gerçekten kapatılıp yeniden açılır)

### 7. Başlangıç, Donanım, Ayarlar
- **Başlangıç:** HKCU/HKLM Run (64/32-bit) ve Başlangıç klasörleri; silmeden yedekleyerek devre dışı bırakma/geri alma
- **Donanım:** sistem/OS, anakart, BIOS, CPU, RAM modülleri, GPU, diskler, ağ bağdaştırıcıları, batarya, sensörler
- **Ayarlar:** dört pastel tema, izleme sıklığı (1/2/3 sn), masaüstü bildirim anahtarı, 7 uyarı eşiği kaydırıcısı, logo kaynağı, veri klasörü, yönetici olarak yeniden başlatma, uygulamayı kapatma, overlay widget görünürlüğü ve her zaman üstte modu

### 8. Tarayıcı & Sekme Kontrolü / Kontrol Merkezi
- **Tarayıcı & Sekme Kontrolü:** Brave, Chrome, Edge, Firefox, Opera, Opera GX, Vivaldi, Yandex ve Chromium pencereleri `UI Automation` (sekmeler) + Win32 + psutil ile listelenir. Her pencere `Brave — Pencere #1 (5 sekme)` etiketiyle, sekme başlıklarıyla gösterilir; sahipli dialog pencereleri ve WebView2 atlanır.
- **Tek sekme kapatma:** Her sekmenin yanındaki “Sekmeyi Kapat” doğrudan yalnızca o sekmeyi kapatmayı dener (pencereyi öne getir + sekmeyi seç + `Ctrl+W`, ön plan doğrulaması ve sonuç denetimi). Tek sekmeli pencerede pencereyi kapatmamak için dürüst “tek sekme kuralı” uyarısı döner; erişim kısıtlıysa net durum mesajı verilir.
- **Pencere bazlı toplu kapatma:** “Bu Penceredeki Tüm Sekmeleri Kapat” tıklanınca tespit edilen tüm sekme adlarını tek tek listeleyen açık uyarı gösterir; onaydan sonra sekmeler sırayla kapatılır ve kapatılan/kalan sayıları raporlanır. Pencere kapanırsa bu durum ayrıca belirtilir.
- **Çalışan Uygulama Kontrolü:** aranabilir/filtrelenebilir uygulama listesi; CPU/RAM, son aktiflik, kapatma güvenliği rozeti ve çalışan **Görevi Sonlandır / Yeniden Başlat** düğmeleri.
- **Hızlı Toplu İşlemler & Uyarılar:** tüm tarayıcı sekmelerini onaylı kapatma, tek sekmeli pencereleri kapatma, yeniden tarama, Akıllı Temizliğe geçiş; eşik, erişim, sekme sayısı ve tarayıcı belleği uyarıları.

### 9. Total Benchmark
- Ayrı **Total Benchmark** sekmesinden arka planda çalışan kapsamlı test: CPU tek/çok çekirdek hızı, anlık/tepe yük ve sıcaklık değişimi; RAM toplam/kullanılan/boş, okuma-yazma-kopyalama MB/s ve baskı; tüm sabit disklerde okuma/yazma MB/s, gecikme ve doluluk (geçici test dosyaları iş sonunda silinir); aktif ağ hızı (Mbps), internet indirme hızı, `1.1.1.1`, `8.8.8.8` ve varsayılan ağ geçidi ping min/avg/max ve paket kaybı; süreç/tarayıcı/önbellek/sistem özeti.
- Canlı ilerleme çubuğu ve aşama göstergesi; test sonunda genel skor, harf notu, en çok zorlanan/ısınan bileşen, özet ve önceki testlerle skor karşılaştırması. Geçmiş `benchmark_history.json` içinde tutulur.

### 10. Arka Plan / Oyun Modu Overlay Widget'ı
- Uygulama küçültüldüğünde, arka planda veya oyun açıkken ekranın sol üst köşesinde duran kompakt, sürüklenebilir, çerçevesiz canlı widget: **CPU % + sıcaklık (°C, tahmini etiketiyle)**, **RAM % / GB**, **anlık ağ hızı (Mbps, ↓/↑)** ve **ping (ms)**.
- Ana penceredeki üst çubuk düğmesi tek tıkla açar/kapatır; Ayarlar kartından görünürlük ve **Her zaman üstte (Always on Top)** modu yönetilir. Durum `settings.json` içinde `overlay_enabled` ve `overlay_topmost` olarak saklanır. Overlay üzerindeki × yalnızca widget'ı gizler.
- Tarayıcı yedek modunda ayrı overlay penceresi açılamaz; widget masaüstü uygulamasında kullanılabilir.

---

## Mimari ve Dosya Yapısı

```text
EFKPulse/
├─ dist/EFKPulse.exe          # Python gerektirmeyen tek dosya Windows uygulaması
├─ app.py                     # EFKPulseApi köprüsü, pywebview + HTTP yedek modu, ayar/geçmiş
├─ EFKPulse.spec              # PyInstaller derleme tanımı
├─ exe_olustur.bat            # Tek komutla EXE derleme
├─ baslat.bat / baslat_yonetici.bat
├─ requirements.txt / packaging/{version_info.txt,requirements-build.txt}
├─ assets/                    # EFKPulse ikonu + EFKSoft logo dosyaları
├─ core/
│  ├─ monitor.py              # Saniyelik örnekleme, hotspot, geçmiş, sağlık puanı
│  ├─ thermal.py              # Çok katmanlı sıcaklık okuyucu (psutil/ACPI/LHM/OHM/PowerShell) + tahmini yedek
│  ├─ browser_tabs.py         # UI Automation + Win32 tarayıcı penceresi/sekme listeleme ve kapatma
│  ├─ benchmark.py            # Total Benchmark motoru (CPU/RAM/disk/ağ/ping/sistem) + ping_host
│  ├─ gpu.py                  # PDH GPU sayaçları + disk meşguliyeti
│  ├─ hardware.py             # CIM/WMI envanteri, termal sensörler (ACPI/LHM/NVIDIA), depolama
│  ├─ processes.py            # Win32 hızlı süreç okuma, gruplama, ağaç sonlandırma, restart
│  ├─ icons.py                # ctypes + Pillow ile gerçek exe ikonu çıkarımı
│  ├─ cleaner.py              # Güvenli tarama/temizleme motoru (11 kategori)
│  ├─ maintenance.py          # Tarayıcı önbellek dökümü, DNS flush, ağ yenileme
│  ├─ advisor.py              # Akıllı öneri motoru (TTL önbellekli)
│  ├─ startup.py              # Run anahtarları + Başlangıç klasörleri
│  ├─ settings.py             # settings.json + test_history.json (atomik, doğrulamalı)
│  ├─ notify.py               # Windows tepsi bildirimi (Shell_NotifyIconW)
│  ├─ logo.py                 # Otomatik logo algılama (canlı tarama), ikon üretimi
│  └─ util.py                 # PowerShell tam yolu, günlükleme, ortak yardımcılar
├─ web/                       # index.html, styles.css (4 pastel tema), tabs_center.css, benchmark.css,
│                             # overlay.html/css, js/{core,charts,app,tab_control,benchmark,overlay}.js
├─ tests/                     # test_core, test_cleaner, test_processes, test_extended, test_thermal,
│                             # test_browser_tabs, test_benchmark
└─ data/                      # Yalnızca kaynak modunda çalışma zamanı verisi (otomatik oluşur)
```

### Veri Kaynakları
| Veri | Kaynak |
|---|---|
| CPU, RAM, takas, disk G/Ç, ağ, süreç sayısı, batarya | `psutil` |
| Süreç CPU/bellek/başlangıç zamanı | Win32 `OpenProcess` + `GetProcessTimes` + `GetProcessMemoryInfo` |
| Uygulama ikonları | `shell32.ExtractIconExW` + GDI `GetDIBits` + Pillow |
| GPU kullanımı/VRAM, disk meşguliyeti | Windows PDH (`GPU Engine`, `GPU Adapter Memory`, `PhysicalDisk`) |
| Donanım envanteri, depolama sağlığı | PowerShell CIM/WMI + kayıt defteri + `Get-PhysicalDisk` |
| Sıcaklıklar | ACPI WMI, `Get-StorageReliabilityCounter`, Libre/OpenHardwareMonitor (varsa), NVIDIA SMI (varsa) |
| Başlangıç öğeleri | `winreg` + Başlangıç klasörleri |

---

## Güvenlik ve Sınırlamalar

- **Yönetici izni:** Uygulama standart kullanıcı olarak çalışır. Windows Geçici, Prefetch, güncelleme önbelleği, bazı günlükler, HKLM başlangıç öğeleri, DNS flush/ağ yenileme ve bazı süreçler yönetici ister; erişilemeyen öğeler sessizce atlanır, arayüz net mesaj verir.
- **Sıcaklık sensörleri:** Windows donanım sıcaklığını standart olarak sunmaz. Çok katmanlı okuyucu (psutil, ACPI/WMI, Libre/OpenHardwareMonitor, PowerShell/CIM, NVIDIA SMI, depolama güvenilirlik) gerçek sensör bulamazsa değer uydurulmaz; sistem yüküne dayalı ve açıkça **“Tahmini Yük Isısı”** olarak etiketlenen güvenli tahmin gösterilir.
- **Tarayıcı sekmeleri:** Sekme başlıkları Windows UI Automation erişilebilirlik ağacından okunur; tarayıcı erişilebilirliği kapalıysa veya pencere öne getirilemiyorsa işlem güvenlik için iptal edilir ve dürüst durum mesajı gösterilir. Kapatma işlemleri kaydedilmemiş form verilerini kaybettirebilir.
- **Benchmark:** Ölçümler kısa süreli yük oluşturur; disk testi benzersiz geçici klasörde küçük dosyalarla yapılır ve iş bitiminde silinir. İnternet yoksa ping/ağ sonuçları “erişilemiyor” olarak dürüstçe raporlanır.
- **Son kullanım:** Kesin Windows kullanım geçmişi değil, uygulama açıkken gözlenen CPU etkinliğine dayalı tahmindir.
- **Temizlik:** Onay sonrası geri alınamaz. Geri Dönüşüm Kutusu’nu boşaltmak da kurtarılamaz; bu yüzden ayrı düğme ve açıklama ile sunulur.
- **Başlangıç:** Kayıt defteri/klasör öğeleri silinmez, `%APPDATA%\EFKPulse\DisabledStartup` altına yedeklenir.
- **Platform:** EXE 64-bit Windows 10/11 içindir. WebView2 yoksa uygulama otomatik olarak yerel HTTP + varsayılan tarayıcı moduna düşer; yine Python gerekmez.
- **Dijital imza:** EXE kod imzalı değildir; SmartScreen uyarısı görülebilir.

## Sorun Giderme
- **EXE açılmıyor / pencere görünmüyor:** `%LOCALAPPDATA%\EFKPulse\efkpulse.log` ve `startup_error.log` dosyalarına bakın. Tek dosya EXE ilk açılışta birkaç saniye sürebilir.
- **“Bağlantı kurulamadı” açılış ekranı:** Arayüzü `web/index.html` üzerinden doğrudan açmayın; `EFKPulse.exe` veya `baslat.bat` kullanın.
- **DNS / ağ / süreç işlemi yetki hatası:** Uygulamayı yönetici olarak yeniden başlatın (UAC).
- **Derleme başarısız:** `.venv` klasörünü silip `exe_olustur.bat` dosyasını yeniden çalıştırın.
