# MouseKontrol

[English](README.md) | **Türkçe**

Fareyi web kamerası üzerinden elinizle kontrol edin. MediaPipe eli izler. Linux'ta sanal bir
işaretçi (`evdev`/`uinput`) imleci oynatır, bu sayede hem X11'de hem Wayland'de çalışır;
Windows'ta `SendInput` kullanılır. Kamera görüntüsü
bilgisayarınızda işlenir, hiçbir yere kaydedilmez ya da gönderilmez.

> **Durum:** MouseKontrol Linux'ta kullanılıyor ve denendi. **Windows'ta gerçek kamera ve elle
> henüz denenmedi;** orada yalnızca kurulum ve otomatik testler geçti.

## Hareketler

| Hareket | Etki |
|---|---|
| Eli oynatmak | İmleci oynatır |
| İşaret parmağı ve başparmak çimdiği | Sol tık; basılı tutunca sürükleme |
| Yüzük parmağı ve başparmak çimdiği | Sağ tık |
| İşaret ve orta parmak bitişik, yüzük ve serçe kapalı; el yukarı ya da aşağı | Kaydırma |

## Gereksinimler

- Linux ya da Windows 10/11, Python 3.12 ya da üstü, web kamerası
- Linux: `/dev/uinput` için yazma izni (aşağıdaki 2. adım)
- Linux, isteğe bağlı: `v4l-utils`; kameranın loş ışıkta FPS düşürmesini engellemek için kullanılır

macOS desteklenmiyor.

## Linux'ta kurulum

1. Kodu indirip kurun:

   ```bash
   git clone https://github.com/salihogz/MouseKontrol.git
   cd MouseKontrol
   python3 -m venv .venv
   .venv/bin/pip install -e .
   ```

2. Sanal fareye izin verin (bir kez):

   ```bash
   sudo cp udev/60-mousekontrol-uinput.rules /etc/udev/rules.d/
   sudo modprobe uinput
   sudo udevadm control --reload-rules
   sudo udevadm trigger /dev/uinput
   ```

   `test -w /dev/uinput && echo OK` komutu `OK` yazmıyorsa oturumu kapatıp açın.

3. Uygulama menüsüne ekleyin (isteğe bağlı):

   ```bash
   scripts/install_desktop.sh      # geri almak için: --remove
   ```

## Windows'ta kurulum (gerçek kamerayla denenmedi)

PowerShell'de, indirilen MouseKontrol klasörünün içinde:

```powershell
py -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\mousekontrol-gui
```

Windows, yönetici olarak çalışan programların üzerinde MouseKontrol'ü yok sayar; bunun için
MouseKontrol'ün de yönetici olarak çalışması gerekir. Arka plan servisi ve `mousekontrolctl`
yalnızca Linux'ta vardır.

## Kullanım

MouseKontrol'ü menüden açın ya da `.venv/bin/mousekontrol-gui` çalıştırın, sonra
**Etkinleştir**'e basın.

- **Durum:** kamera önizlemesi ve Etkinleştir/Duraklat düğmesi
- **Hareketler**, **Kamera ve imleç:** ayarlar. Değişiklikler hemen uygulanır; `↻` işaretli
  olanlar **Uygula ve yeniden başlat** ister. **Kaydet** bunları kalıcı yapar.
- **Tanı:** ölçülen değerleri eşikleriyle canlı gösterir; hareketleri ayarlarken işe yarar

Pencere İngilizce ve Türkçe kullanılabilir; dil sol alttan seçilir.

### Pencere olmadan (Linux)

```bash
scripts/install_service.sh                      # geri almak için: --remove
systemctl --user enable --now mousekontrol
.venv/bin/mousekontrolctl activate              # ayrıca: deactivate, toggle, status, shutdown
```

**Etkin başlat** açık değilse duraklatılmış başlar (**Kamera ve imleç** sekmesi ya da ayar
dosyasında `daemon.start_active`).
Pencere ve servis aynı anda çalışamaz.

Ayar dosyası: `~/.config/mousekontrol/config.yaml`. Log: `~/.local/state/mousekontrol/`.
Windows'ta: `%APPDATA%\mousekontrol\config.yaml` ve `%LOCALAPPDATA%\mousekontrol\`.

## Sorun giderme

- **Sanal fare aygıtına erişilemiyor:** Linux kurulumunun 2. adımını yineleyin.
- **`libGLESv2.so.2` bulunamadı (Linux):** kurun; Debian ve Ubuntu'da: `sudo apt install libgles2`.
- **FPS 15 civarında kalıyor:** `v4l-utils` kurun ve ortamı aydınlatın.
- **Kamera sürekli kopuyor:** nedeni çoğunlukla USB güç tasarrufudur. MouseKontrol kendiliğinden
  yeniden bağlanır; kalıcı çözüm: [`docs/faz3_camera_autosuspend.md`](docs/faz3_camera_autosuspend.md).
- **Bir hareket algılanmıyor:** değerlerini **Tanı** sekmesinde izleyip eşikleri ayarlayın.

## Geliştirme

```bash
.venv/bin/python -m unittest discover -s tests/unit
```

- Yeni hareket, `src/mousekontrol/gestures/` altında tek bir modüldür; kendiliğinden bulunur.
- Arayüz metinleri kodda İngilizcedir, Türkçeleri `src/mousekontrol/i18n_tr.py` dosyasındadır.
- Log mesajları ASCII olmalı: MediaPipe C yerel ayarı ister (`tr_TR.UTF-8` altında çalışmaz).

Tasarım notları ve test raporları `docs/` altındadır.

## Lisans

[MIT](LICENSE).

`src/mousekontrol/data/hand_landmarker.task`, Google'ın MediaPipe Hand Landmarker modelidir
([Apache License 2.0](src/mousekontrol/data/hand_landmarker.LICENSE)).
