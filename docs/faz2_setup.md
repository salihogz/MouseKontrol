# Faz 2 Kurulumu: evdev/uinput Girdi Motoru

MouseKontrol artik fareyi PyAutoGUI/X11 yerine dogrudan kernel input alt sistemine
(`/dev/uinput`) yazarak kontrol ediyor. Bunun icin makinede **tek seferlik** bir izin
kurulumu gerekiyor. Bu adimlarin hicbiri otomatik calistirilmadi -- `sudo` gerektiriyorlar,
kendiniz calistirmalisiniz.

## 1. udev kuralı

```bash
sudo cp udev/60-mousekontrol-uinput.rules /etc/udev/rules.d/
sudo modprobe uinput
sudo udevadm control --reload-rules
sudo udevadm trigger /dev/uinput
```

Kural, bilgisayarın başında oturum açmış kullanıcıya erişim verir (`uaccess`). Önceki
sürümlerdeki `input` grubu yöntemine gerek kalmadı: o grubun üyeleri bütün klavyeleri
okuyabildiği için daha geniş bir izindi.

## 2. Doğrulama

```bash
test -w /dev/uinput && echo "OK" || echo "Erişim yok: oturumu kapatıp açın"
```

## 3. Fiziksel dogrulama (Faz 2'nin asil kabul kriteri)

Kurulum tamamlaninca:

```bash
.venv/bin/python scripts/verify_evdev_backend.py
```

Bu script imleci ekranin 4 kosesine sirayla goturur, ortaya tiklar, kisa bir surukleme
yapar -- hepsini **gozle** dogrulamaniz gerekiyor (bu adim otomatiklestirilemez, GNOME/
libinput'un `INPUT_PROP_POINTER` cihazini gercekten beklenen sekilde yorumladigini teyit
eden tek yol budur). Script'in ciktisindaki adimlari takip edin.
