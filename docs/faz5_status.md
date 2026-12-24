# Faz 5-6 durum notu (2026-10-03)

- Faz 5 (gesture auto-discovery) tamam, canlı doğrulandı.
- Faz 6: `right_click` (yüzük+başparmak çimdik) ve `scroll` (işaret+orta parmak birleşik, yüzük+serçe kapalı,
  el yukarı/aşağı = scroll, `invert: true`) gesture'ları eklendi ve gerçek elle ayarlandı.
- Scroll pose özellikleri açıdan bağımsız (PIP eklem açıları, uç/boğum oranı) + `max_tilt_deg`/`max_roll_deg`
  yön sınırları. Eşikler log'daki `[DIAG]` satırlarından ayarlandı (`src/mousekontrol/data/default_config.yaml`).
- Scroll sonrası imleç, el geri gelene (reengage_radius) ya da reengage_timeout dolana kadar sabit kalıyor.
- Sıradaki fikirler: scroll sonrası imleci ani sıçratmak yerine glide, right_click'te açı kaynaklı bozulma.

## GUI (2026-10-03)
- Kullanim: `docs/gui_setup.md`. Sirada: paketleme + Windows.
- Gercek donanim kabulu (kullanici) henuz yapilmadi; yapilmadan GUI "tamam" sayilmaz.
