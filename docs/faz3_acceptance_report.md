# Faz 3 Acceptance Report — Threaded Camera Capture / Resilience

Bu doküman, Faz 3'ün (capture.py: threaded camera capture, reconnect state machine, buffer
telemetry, start() lifecycle guard) gerçek donanım üzerinde yapılan kabul testinin sonuçlarını
kayıt altına alır. Tüm testler 2026-09-26'da, gerçek dahili webcam (Chicony USB2.0 Camera,
`04f2:b729`) ve gerçek elle yapıldı.

## 1. Unit test durumu

80/80 test geçti (`python -m unittest discover -s tests/unit`, `.venv`'de pytest kurulu değil).
Bu, önceki 59 (Faz 0-2) + Faz 3'ün capture/daemon testleri + bu turdaki start() lifecycle guard
ve buffer telemetri testlerini kapsıyor.

## 2. Gerçek donanım fault-injection yöntemi

Dahili webcam fiziksel olarak sökülemediği için, gerçek bir USB seviyesi disconnect/reconnect
simüle etmek amacıyla şu sysfs toggle kullanıldı (autosuspend'den daha ağır bir fault — tam
USB unbind/rebind):

```bash
echo 0 | sudo tee /sys/bus/usb/devices/1-8/authorized   # deauthorize (disconnect)
echo 1 | sudo tee /sys/bus/usb/devices/1-8/authorized   # reauthorize (reconnect)
```

## 3. Sonuçlar

### A — Reconnect state machine (3 gerçek cycle)

Üç ayrı deauthorize/reauthorize cycle'ı çalıştırıldı. Üçü de temiz:

```
[capture] state: RUNNING -> DEGRADED
[capture] camera read failing
[capture] 5 consecutive read failures; reconnecting
[capture] state: DEGRADED -> RECONNECTING
[capture] camera open failed; retrying in 1.0s
[processor] no frame from camera (state=RECONNECTING)   -- ~0.5s (stale_frame_timeout_s) icinde
[capture] camera open failed; retrying in 2.0s
[capture] camera open failed; retrying in 5.0s
[capture] camera open failed; retrying in 10.0s
[capture] camera opened (index=0, generation=N+1)
[capture] state: RECONNECTING -> RUNNING
[processor] camera stream resumed; resetting cursor motion state
```

- Backoff schedule (`reconnect_backoff_s: [1.0, 2.0, 5.0, 10.0]`) her cycle'da gerçek zaman
  damgalarıyla ölçüldü, config'le birebir eşleşti.
- `generation` her cycle'da arttı (1→2→3→4), taze bir handle açıldığını doğruladı.
- `stale_frame_timeout_s=0.5` işlediği gibi çalıştı: son kareden ~0.51s sonra "no frame"
  tespiti düştü.
- Üç cycle boyunca FD sayısı **12 → 12, delta=0** (aşağıya bakın) — V4L2 handle sızıntısı yok.
- Hiçbir cycle'da crash olmadı.

### B/C — Pinch/drag aktifken kamera ölmesi (stuck-button + stale-replay regresyonu)

En kritik test. Bir drag aktifken (`is_dragging=True`, `button_down` zaten evdev'e gönderilmiş,
~13 saniye basılı) kamera gerçekten öldürüldü:

```
16:20:38.047  [pinch_click] Drag started (hold=0.26s)      -- ~13sn boyunca release olmadi
16:20:51.456  [capture] state: RUNNING -> DEGRADED          -- kamera gercekten oldu
16:20:51.657  [capture] state: DEGRADED -> RECONNECTING
16:20:51.956  [processor] no frame from camera (state=RECONNECTING)
16:20:51.956  [pinch_click] Drag Released                   -- buton 0.5sn icinde birakildi
```

**Stuck button oluşmadı.** Reconnect sonrası (generation=4) yeni bir pinch/drag başladı:

- Disconnect öncesi son kilit: `Locked at RAW: 1486, 207` (16:20:37.783)
- Reconnect sonrası yeni kilit: `Locked at RAW: 1920, 889` (16:21:49.995)

İki nokta arası ~808px fark — **eski pozisyonun replay'i değil, taze bir kilit**. 47 dakikalık
soak testinde bulunan "stale `click_lock_pos` replay" regresyonunun düzeltmesi gerçek donanımda
doğrulandı.

### D1 — Ctrl+C (SIGINT), kamera sağlıklıyken

```
[capture] state: RUNNING -> CLOSED
System Shutdown Cleanly
```
Process exit code 0.

### D2 — Ctrl+C (SIGINT), kamera RECONNECTING/backoff beklerken

Kamera deauthorize edilip RECONNECTING durumundayken (10s'lik backoff beklemesi ortasında)
SIGINT gönderildi:
```
[capture] camera open failed; retrying in 10.0s
[capture] state: RECONNECTING -> CLOSED    -- 10s'lik bekleme beklenmeden kesildi
System Shutdown Cleanly
```
Process exit code 0. `capture.stop()`'un `_stop_event.wait(delay)` üzerinden backoff beklemesini
anında kesebildiği doğrulandı.

**Metodolojik not (gerçek bug değil):** D1/D2'den önceki bir denemede, daemon `... & disown` ile
başlatıldığında `/proc/pid/status`'ta `SigIgn` maskesinde SIGINT/SIGQUIT set edilmiş bulundu —
bu POSIX shell'lerin arka plan job'larına verdiği standart bir davranış (terminaldeki bir
Ctrl+C'nin arka plan işini yanlışlıkla öldürmemesi için), mousekontrol'ün kendi kusuru değil.
`run_in_background` tek başına (manuel `&`/`disown` olmadan) kullanılınca bu maske temizdi ve
gerçek SIGINT testi yapılabildi. Gerçek kullanıcı senaryosunda (`./baslat_final.sh` doğrudan
interaktif terminalde çalıştırılıp Ctrl+C'ye basılması) bu durum hiç oluşmaz.

### Uzun soak (72 dakika, 857 örnek, `scripts/monitor_resources.sh`)

| Metrik | Sonuç |
|---|---|
| CPU% | min 48.3 / avg 50.6 / max 61.5 |
| RSS (MB) | min 251.5 / avg 266.4 / max 270.1, **delta +15.4MB** (first→last) |
| Threads | 58 → 58 (net stabil; birkaç örnekte geçici 59 blip'i gözlendi, sürmedi) |
| FD count | **12 → 12, delta=0** |

RSS delta 20MB eşiğinin altında ama sıfır değil — bu tek 72 dakikalık pencereden "kesinlikle
sızıntı yok" sonucu çıkarmıyorum; çok daha uzun (çoklu saat/gün) bir soak'ta bu trendin
düzleştiğini görmek gerekir. FD sayacı ise üç gerçek reconnect cycle'ı boyunca net sıfır delta
verdi — bu, capture.py'nin reconnect döngüsünde V4L2 handle'ı gerçekten sızdırmadığının en
kesin kanıtı.

## 4. Kapsanan acceptance senaryoları

| # | Senaryo | Sonuç |
|---|---|---|
| 1 | Normal hand loss → button release + gesture reset | Dolaylı olarak defalarca egzersiz edildi |
| 2 | Kamera tamamen gider → pipeline stalled + release/reset | ✅ |
| 3 | Kamera geri gelir → normal tracking devam | ✅ |
| 4 | Pinch sırasında kamera gider → stuck button olmamalı | ✅ |
| 5 | Drag sırasında kamera gider → stuck button olmamalı | ✅ |
| 6 | Ctrl+C sırasında kamera gider → temiz shutdown | ✅ (D2) |
| 7 | Ağır disconnect kaynaklı reconnect → state bozulmadan toparlanma | ✅ (A) |

## 5. Sonuç

Faz 3, gerçek donanım üzerinde acceptance kriterlerinin tamamını karşıladı. RSS trendinin
uzun-vadeli (çoklu saat/gün) davranışı hâlâ açık bir soru olarak kalıyor — bu, ileride daha uzun
bir soak ile (ör. `scripts/monitor_resources.sh` bir gece boyunca) ayrıca doğrulanabilir, ama
Faz 3'ün commit edilmesini bloklayacak bir bulgu değil.
