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

- Linux (Python 3.12 - 3.14) ya da 64 bit Windows 10/11 ve web kamerası
- Linux, isteğe bağlı: `v4l-utils`; kameranın loş ışıkta FPS düşürmesini engellemek için kullanılır

macOS desteklenmiyor.

## Linux'ta kurulum

```bash
curl -fsSLO https://github.com/salihogz/MouseKontrol/releases/latest/download/install.sh
bash install.sh
```

Yaklaşık 400 MB indirip `~/.local/share/mousekontrol` içine kurar ve MouseKontrol'ü uygulama menüsüne
ekler. Size sorduktan sonra `sudo` ile eksik sistem paketlerini ve sanal fareyi oluşturmanıza izin
veren tek bir udev kuralını kurar. Güncellemek için yeniden çalıştırın; kaldırmak için:
`bash install.sh --remove`.

## Windows'ta kurulum (deneysel: gerçek kamerayla denenmedi)

[`MouseKontrol-Setup.exe`](https://github.com/salihogz/MouseKontrol/releases/latest/download/MouseKontrol-Setup.exe)
dosyasını indirip çalıştırın. Python gerekmez. Dosya imzasız olduğu için Windows bilinmeyen yayıncı
uyarısı verebilir: **Ek bilgi**, sonra **Yine de çalıştır**. Kaldırmak için Windows
**Ayarlar > Uygulamalar**.

Windows, yönetici olarak çalışan programların üzerinde MouseKontrol'ü yok sayar; bunun için
MouseKontrol'ün de yönetici olarak çalışması gerekir. Arka plan servisi ve `mousekontrolctl`
yalnızca Linux'ta vardır.

## Kullanım

MouseKontrol'ü menüden açın, sonra **Etkinleştir**'e basın.

- **Durum:** kamera önizlemesi ve Etkinleştir/Duraklat düğmesi
- **Hareketler**, **Kamera ve imleç:** ayarlar. Değişiklikler hemen uygulanır; `↻` işaretli
  olanlar **Uygula ve yeniden başlat** ister. **Kaydet** bunları kalıcı yapar.
- **Tanı:** ölçülen değerleri eşikleriyle canlı gösterir; hareketleri ayarlarken işe yarar

Pencere İngilizce ve Türkçe kullanılabilir; dil sol alttan seçilir.

### Pencere olmadan (Linux)

[Geliştirme](#geliştirme) bölümündeki gibi kurulmuş bir kopya gerekir:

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

- **Sanal fare aygıtına erişilemiyor:** `install.sh` dosyasını yeniden çalıştırın, sonra oturumu kapatıp açın.
- **`libGLESv2.so.2` bulunamadı (Linux):** kurun; Debian ve Ubuntu'da: `sudo apt install libgles2`.
- **FPS 15 civarında kalıyor:** `v4l-utils` kurun ve ortamı aydınlatın.
- **Kamera sürekli kopuyor:** nedeni çoğunlukla USB güç tasarrufudur. MouseKontrol kendiliğinden
  yeniden bağlanır; kalıcı çözüm: [`docs/faz3_camera_autosuspend.md`](docs/faz3_camera_autosuspend.md).
- **Bir hareket algılanmıyor:** değerlerini **Tanı** sekmesinde izleyip eşikleri ayarlayın.

## Geliştirme

```bash
git clone https://github.com/salihogz/MouseKontrol.git
cd MouseKontrol
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests/unit
```

`install.sh` kullanmadan bu kopyayı çalıştıracaksanız (`.venv/bin/mousekontrol-gui`) sanal fareye bir
kez izin verin:

```bash
sudo cp udev/60-mousekontrol-uinput.rules /etc/udev/rules.d/
sudo modprobe uinput
sudo udevadm control --reload-rules
sudo udevadm trigger /dev/uinput
```

`scripts/install_desktop.sh` bu kopyayı uygulama menüsüne ekler. Windows'ta `py -m venv .venv` ve
`.venv/bin/` yerine `.venv\Scripts\` kullanın.

- Yeni hareket, `src/mousekontrol/gestures/` altında tek bir modüldür; kendiliğinden bulunur.
- Arayüz metinleri kodda İngilizcedir, Türkçeleri `src/mousekontrol/i18n_tr.py` dosyasındadır.
- Log mesajları ASCII olmalı: MediaPipe C yerel ayarı ister (`tr_TR.UTF-8` altında çalışmaz).

Tasarım notları ve test raporları `docs/` altındadır.

## Lisans

[MIT](LICENSE).

`src/mousekontrol/data/hand_landmarker.task`, Google'ın MediaPipe Hand Landmarker modelidir
([Apache License 2.0](src/mousekontrol/data/hand_landmarker.LICENSE)).
