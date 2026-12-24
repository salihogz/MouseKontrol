# Faz 3: Kameranın USB Autosuspend'ini Kapatma (opsiyonel, tek seferlik)

Bu makinenin dahili webcam'i (`Chicony USB2.0 Camera`, `04f2:b729`, `/dev/video0`) kernel
tarafından **2 saniye boşta kalınca otomatik olarak USB autosuspend'e alınıyor**
(`/sys/bus/usb/devices/1-8/power/control` = `auto`, `autosuspend_delay_ms=2000`). Bir soak
testinde bunun art arda birkaç `errno=19 (No such device)` kopmasına yol açtığı gözlemlendi
(bkz. `capture.py`'nin RECONNECTING logları) -- daemon bunları sorunsuz kurtardı (Faz 3'ün
tasarım amacı tam da bu), ama kaynağını ortadan kaldırmak "her zaman çalışan arka plan
daemon'u" deneyimini iyileştirir.

Hiçbir adım otomatik çalıştırılmadı -- `sudo` gerektiriyorlar, kendiniz çalıştırmalısınız
(bkz. `docs/faz2_setup.md`'nin aynı deseni).

## 1. Anlık test (reboot'a kadar kalıcı, hemen etkili)

```bash
echo on | sudo tee /sys/bus/usb/devices/1-8/power/control
```

Doğrulama:
```bash
cat /sys/bus/usb/devices/1-8/power/control   # "on" yazmalı, "auto" değil
```

**Not**: `1-8` bu makinedeki USB yolu -- eğer bir sonraki önyüklemede/farklı bir USB
portunda kamera farklı bir yola (`1-9` gibi) düşerse bu yol değişebilir. Kalıcı çözüm
(aşağıdaki udev kuralı) vendor/product ID ile eşleştiği için buna karşı bağışıktır.

## 2. Kalıcı udev kuralı (reboot/replug sonrası da kalıcı olsun isterseniz)

```bash
sudo tee /etc/udev/rules.d/99-mousekontrol-camera-noautosuspend.rules <<'EOF'
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="04f2", ATTR{idProduct}=="b729", TEST=="power/control", ATTR{power/control}="on"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Bu kural, `04f2:b729` (Chicony USB2.0 Camera) her USB'ye takıldığında/algılandığında
`power/control`'ünü otomatik olarak `on`'a çeker -- her açılışta manuel `echo on` komutunu
tekrar çalıştırmanıza gerek kalmaz.

## 3. Doğrulama

```bash
cat /sys/bus/usb/devices/1-8/power/control      # "on"
cat /sys/bus/usb/devices/1-8/power/runtime_status  # "active" (artık "suspended" olmamalı)
```

Bu uygulandıktan sonra `./baslat_final.sh`'ı normal çalıştırıp uzun bir süre (10+ dk) boyunca
`[capture]` loglarında beklenmedik bir `RUNNING -> DEGRADED` geçişi olmadığını gözlemleyerek
doğrulayabilirsiniz.
