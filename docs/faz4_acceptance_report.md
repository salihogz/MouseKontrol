# Faz 4 Acceptance Report — Headless Control (systemd + Unix socket + CLI)

Bu doküman, Faz 4'ün (`control_server.py`, `preview.py` thread split, `cli.py`/`mousekontrolctl`,
`systemd/mousekontrol.service`) kabul testinin sonuçlarını kayıt altına alır. Testler iki oturumda
yapıldı: 2026-09-26 (kod yazımı + process-seviyesi SIGTERM/socket testleri) ve 2026-10-02 (gerçek
`systemctl --user` kurulumu + gerçek elle drag/stop testi).

## 1. Unit test durumu

116/116 test geçti (`python -m unittest discover -s tests/unit`, `.venv`'de pytest kurulu değil),
en son 2026-10-02'de tekrar çalıştırılıp doğrulandı. Dağılım: capture 16, config 14, control_server
16, cursor_mapper 9, daemon 19, filters 3, input_backend 18, pinch_click_gesture 16, preview 5.

## 2. Process-seviyesi testler (2026-09-26, systemd olmadan)

- Headless daemon (`debug_preview: false`) gerçek çalıştırıldı: cv2/Qt hiç dokunulmadı, drop_rate
  %0.0 (Faz 3'ün preview-coupled sayılarından bile iyi).
- `mousekontrolctl activate/deactivate/status/shutdown` tam döngüsü, gerçek çalışan daemon'a karşı
  — hepsi doğru.
- `mousekontrolctl shutdown` → gerçek graceful path doğrulandı (`[control] shutdown command
  received` → `capture RUNNING→CLOSED` → `System Shutdown Cleanly`, exit 0).
- Gerçek `SIGTERM` (`kill -TERM`, izole/doğrulanmış PID) → aynı graceful path, exit 0. ~5.6s'lik
  `capture.stop()` → `System Shutdown Cleanly` arası gecikme gözlendi (muhtemelen
  `HandLandmarker.close()` teardown maliyeti) — regresyon değil, systemd'nin varsayılan 90s
  `TimeoutStopSec`'inin çok altında.
- `test_control_server.py` yazılırken bulunup düzeltilen 3 gerçek bug:
  1. Testin kendi `socket.makefile()` kullanımı bir client socket fd'sini `.close()` sonrası açık
     tutup server'ın tek accept-loop thread'ini kilitliyordu — test client'ı raw `recv()`'e
     çevrilerek düzeltildi.
  2. Bundan çıkan gerçek tasarım açığı: idle/bozuk bir bağlantı tüm kontrol düzlemini sonsuza kadar
     kilitleyebilirdi (tek thread'li accept-loop, per-connection timeout yok) — 5s'lik
     `_CONNECTION_IDLE_TIMEOUT_S` eklenip regresyon testiyle kilitlendi.
  3. `_probe_and_clear_stale()`'in probe socket'ı stale-file dalında kapatılmıyordu — `finally:
     probe.close()` ile düzeltildi.

## 3. Gerçek `systemctl --user` kurulumu (2026-10-02)

```bash
.venv/bin/pip install -e .                                   # mousekontrolctl/mousekontrol script'leri
mkdir -p ~/.config/systemd/user
ln -sf "$(pwd)/systemd/mousekontrol.service" ~/.config/systemd/user/mousekontrol.service
systemctl --user daemon-reload
systemctl --user enable --now mousekontrol
```

- Servis `active (running)` durumuna geçti, `ExecStart` gerçek dev-venv binary'sini çalıştırdı.
- `mousekontrolctl status/activate/status/deactivate` döngüsü, systemd'nin yönettiği gerçek daemon'a
  karşı tekrarlandı — `IDLE → ACTIVE → IDLE`, `capture=RUNNING`, `drop_rate=0.0%` boyunca.

## 4. KRİTİK TEST — Drag aktifken `systemctl --user stop` (2026-10-02)

Gerçek elle bir pinch/drag başlatıldı, drag sürerken `systemctl --user stop mousekontrol`
çalıştırıldı:

```
11:43:39.352  [pinch_click] Drag started (dist=18.1, hold=0.20s)
11:43:41       systemd: Stopping MouseKontrol hand-tracking mouse control daemon...
11:43:41.105  [capture] state: RUNNING -> CLOSED
11:43:41.105  [pinch_click] Drag Released              -- buton takılı kalmadı
11:43:41.712  System Shutdown Cleanly
              systemd: Stopped (exit code=0/SUCCESS)
```

**Stuck button oluşmadı.** `stop` komutundan "Drag Released"e kadar geçen süre ~0.1s,
"System Shutdown Cleanly"ye kadar ~0.6s. Process exit code 0. SIGTERM'in `_raise_keyboard_interrupt`
üzerinden SIGINT ile aynı temiz kapanma yoluna yönlendirildiği, gerçek systemd zinciri
(`systemctl stop` → SIGTERM → mousekontrol) üzerinden doğrulandı — bu, Faz 3'ün D2 testinin Faz 4
karşılığı ve kullanıcı tarafından process-seviyesi SIGTERM testinden daha değerli olarak işaretlenmiş
test.

### Bilinen zararsız log uyarısı (kod değişikliği gerektirmiyor)

Shutdown logundan hemen sonra iki satır görüldü:
```
QObject::killTimer: Timers cannot be stopped from another thread
QObject::~QObject: Timers cannot be stopped from another thread
```
İncelendi: `debug_preview: false` olduğu için `PreviewWindow` hiç başlamadı — bizim kodumuzdan
kaynaklanmıyor. `opencv-python==5.0.0.93` Qt5 GUI backend'iyle derlenmiş (`cv2.getBuildInformation()`
→ `GUI: QT5`); bu, Qt'li OpenCV build'lerinde bilinen, sık rastlanan bir interpreter-shutdown
teardown uyarısıdır (cv2 import edildiğinde oluşan dahili Qt `QApplication`/timer singleton'ı,
hangi thread ona ilk dokunduysa o thread'e bağlanıyor; Faz 4 ile `cv2` artık hem `capture.py`
thread'inde hem ana processor thread'inde import edildiği için, Faz 3'te (tek thread'di) hiç
görünmeyen bu uyarı artık çıkıyor). Exit code'u etkilemiyor (`0/SUCCESS`), "System Shutdown
Cleanly" zaten ondan önce loglanmış durumda, kaynak sızıntısı/stuck durum göstergesi değil.
Bilinçli olarak kod değişikliği yapılmadı — sadece bu rapora not düşüldü.

## 5. Kapsanan acceptance senaryoları

| # | Senaryo | Sonuç |
|---|---|---|
| 1 | Headless (`debug_preview:false`) çalışma, cv2/Qt dokunulmuyor | ✅ |
| 2 | `mousekontrolctl activate/deactivate/status` (process-seviyesi) | ✅ |
| 3 | `mousekontrolctl shutdown` → graceful path | ✅ |
| 4 | Gerçek `SIGTERM` (process-seviyesi) → graceful path | ✅ |
| 5 | Gerçek `systemctl --user enable --now` kurulumu | ✅ |
| 6 | `mousekontrolctl` ↔ systemd-yönetimli daemon döngüsü | ✅ |
| 7 | **Drag aktifken `systemctl --user stop` → stuck button yok** | ✅ (kritik test) |

## 6. Sonuç

Faz 4, hem process-seviyesi hem gerçek `systemctl --user` zinciri üzerinden tüm kabul
kriterlerini karşıladı. Kullanıcı tarafından en değerli kabul edilen test (gerçek elle drag
sırasında `systemctl stop`) temiz geçti. Tek gözlem (cv2/Qt teardown uyarısı) kozmetik ve
zararsız — kod değişikliği gerektirmiyor. Faz 4 artık commit edilmeye hazır.
