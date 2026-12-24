# MouseKontrol arayuzu (mousekontrol-gui)

## Kurulum
Normal yol: paketi kurun; `mousekontrol-gui` `pyproject.toml` icindeki bir giris noktasidir.

    .venv/bin/pip install -e .      # PySide6 ve ruamel.yaml dahil
    mousekontrol-gui

Gelistirme icin kurulumsuz alternatif (depo kokunden, bagimliliklar venv'de yuklu iken):

    .venv/bin/python -m mousekontrol.gui.app

Arka plan servisi (`mousekontrol.service`) calisiyorsa pencere acilmadan once sorar:
"Servisi durdur ve devam et". Ayni anda iki ornek calisamaz (kontrol soketi ve sanal
girdi cihazi tek sahiplidir). Pencereyi kapatinca daemon duzgun kapanir; servisi geri
baslatmak icin `systemctl --user start mousekontrol`. Ayarlar penceresi kapanirken arka plan
servisini kendiliginden BASLATMAZ; kapattiktan sonra servisi elle baslatin.

Baslangicta pencere hemen acilir; daemon (kamera, girdi cihazi, model) arka planda yuklenir
ve durumu Durum sekmesinde gorunur. Daemon baslatilamazsa pencerenin ustunde kirmizi bir
hata seridi cikar (pencere kapanmaz).

## Sekmeler
- **Durum:** canli kamera + iskelet, FPS, kamera durumu, Etkinleştir/Duraklat.
- **Hareketler / Kamera ve imleç:** bu sekmeler config alanlarinin `ui()` meta verisinden
  otomatik uretilir. Kaydiricilar degisiklikleri CANLI uygular. Yaninda `↻` olan ayarlar
  (kamera, yumusatma, gesture acma/kapama) icin **Uygula ve yeniden baslat** gerekir; yeniden
  baslatma sirasinda pencere YENI daemon'un hazir olmasini beklerken donmaz (hazir olunca hata
  seridi temizlenir); ancak ESKI daemon'un kapanmasi GUI is parcacigini kisa sure (birkac saniye,
  en fazla 10 sn) bloke edebilir. Gecersiz degerler
  kirmizi hata ile reddedilir, onceki deger geri yuklenir ve uygulanmaz. **Varsayilan** alan
  bazinda sifirlar.
- **Tanı:** olculen degerler ve esikleri canli (yesil = gecer, kirmizi = gecmez, gri = yalnizca bilgi). Olcumler
  yalnizca bu sekme gorunurken hesaplanir. Tani cubuklari yalnizca GIRIS esiklerini gosterir:
  hepsinin yesil olmasi gesture'in tetiklenecegini garanti etmez (sag tikin isaret/orta parmak
  uzatma kurali ve scroll'un cikis histerezisi gosterilmez).
- **Kaydet:** yalnizca degisen anahtarlari `~/.config/mousekontrol/config.yaml` dosyasina yazar;
  yorumlar korunur. **Geri al** son kaydedilen duruma doner. Kaydetmek daemon'u yeniden
  baslatmaz; yeniden baslatma gerektiren degisiklikler icin ayrica **Uygula ve yeniden
  baslat** kullanin.

- **Dil:** pencerenin sol altından seçilir (Otomatik / English / Türkçe); hemen uygulanır ve
  `gui.language` olarak kaydedilir. "Otomatik" sistem dilini izler.
- Kaydedilmemiş değişiklik varken pencere kapatılırsa kaydetmek isteyip istemediğiniz sorulur.

## Yeni gesture'i arayuze eklemek
Gesture config sinifindaki alana `field(default=..., metadata=ui("English label", min=..., max=...,
step=...))` ekleyin (`mousekontrol/config_ui.py`). Gesture sinifina istege bagli
`diagnostics(frame)` ekleyin. Türkçe karşılıkları
`mousekontrol/i18n_tr.py` dosyasına ekleyin (`test_i18n.py` eksik olanı bildirir). Baska GUI kodu gerekmez.

## Bilinen sinirlar
- Windows: girdi backend'i (`evdev`) yalnizca Linux'ta; Windows destegi paketleme asamasinda.
- Capraz alan kurallari (ornegin cikis esigi > giris esigi) her duzenlemeden sonra kontrol
  edilir; gecici olarak gecersiz olan bir sirayi kaydirici reddeder, once diger esigi degistirin.
- Yalnizca `ui()` ile isaretlenmis alanlar arayuzde gorunur; digerleri icin config dosyasini
  elle duzenleyin.
- Yeniden baslatma, eski daemon 10 sn icinde kapanmazsa hata seridi gosterir ve yeni daemon
  baslatilmaz. Pencereyi kapatmak da daemon'un kapanmasini bekler ve ayni sekilde birkac saniye
  (en fazla 10 sn) surebilir.
- Daemon calisirken cokerse veya kendiliginden cikarsa pencerede "MouseKontrol durdu" seridi gorunur
  ve **Uygula ve yeniden baslat** tekrar deneme yolu olarak etkinlesir.
- Ondalik sayilar sistem yerel ayarindan bagimsiz olarak nokta ile girilir (`0.3`).

## Kamera: dusuk isikta FPS dusmesi
`Kamera ve imlec` sekmesindeki **Loş ışıkta kare hızını koru** (`camera.disable_dynamic_framerate`, varsayilan acik)
kameranin loş ortamda 30 fps'ten 15 fps'e inmesini engeller (`v4l2-ctl`, Linux). Kamera her acildiginda uygulanir;
degisiklik icin **Uygula ve yeniden baslat** gerekir. Kapatirsan kameranin kendi varsayilani geri yuklenir.
`v4l-utils` kurulu degilse uyari loglanir ve kamera kendi ayariyla calisir. Loş ortamda goruntu daha karanlik olabilir;
en iyi cozum ortami aydinlatmaktir.

## Config dogrulamasi (siki)
`config.yaml` degerleri artik tur kontrolunden gecer: `true`/`false` gercek mantiksal deger olmali (`start_active: "false"` artik hata verir,
eskiden dogru sayilip daemon'u aktif baslatirdi), sayilar sonlu olmali, tamsayi alanlar tamsayi beklenir, bolumler `anahtar: deger` listesi olmali.
Gecersiz bir deger acilista acik bir `ConfigError` mesajiyla reddedilir. `control.socket_path` var olan sıradan bir dosyayı
asla silmez; mevcut bir dizin kullanicinin olmali ve grup/herkes tarafindan yazilabilir olmamalidir.

## Eski OpenCV onizleme penceresi kaldirildi
`daemon.debug_preview` ve eski cv2 penceresi (`IDLE ('M')` yazili) kaldirildi; yerini `mousekontrol-gui` aldi. Eski config dosyalarinda
`debug_preview: true` varsa dosya bozulmaz: anahtar kabul edilir, yok sayilir ve Daemon bir uyari loglar. Arka plan servisi
(`mousekontrol.service`) artik hic pencere acmaz; denetim icin `mousekontrolctl` veya `mousekontrol-gui` kullan.
