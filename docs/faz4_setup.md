# Faz 4 Kurulumu: systemd user service + mousekontrolctl

Faz 4 ile MouseKontrol artık bir `systemd --user` servisi olarak arka planda çalışabiliyor ve
`mousekontrolctl` ile (Unix socket üzerinden) kontrol edilebiliyor. Bu adımların hiçbiri
`sudo` **gerektirmiyor** -- hepsi kullanıcı seviyesinde (`systemctl --user`).

## 1. Paketi kurun

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
```

## 2. Servisi kurun

```bash
scripts/install_service.sh
```

Unit dosyası bu deponun `.venv` yoluyla `~/.config/systemd/user/` altına yazılır. Depoyu
taşırsanız betiği yeniden çalıştırın.

## 3. Başlatın ve `enable` edin

```bash
systemctl --user enable --now mousekontrol
systemctl --user status mousekontrol
```

## 4. `mousekontrolctl` ile doğrulayın

```bash
mousekontrolctl status
mousekontrolctl activate
mousekontrolctl status      # ACTIVE görünmeli
mousekontrolctl deactivate
```

Loglar için:
```bash
journalctl --user -u mousekontrol -f
```

## 5. Servis yaşam döngüsü: oturum kapanınca ne olur?

`WantedBy=default.target` seçimi (bkz. plan: `default.target` vs `graphical-session.target`
kararı), servisin **kullanıcı oturumu açıkken** çalışacağı anlamına gelir -- systemd'nin user
manager instance'ı, son oturum kapandığında (logout) varsayılan olarak durur, ve onunla birlikte
bu servis de durur.

Eğer **logout sonrasında da** (örn. sadece SSH ile bağlanılan bir makinede, grafik oturumu hiç
açılmadan) çalışmaya devam etmesini istiyorsanız, `loginctl`'in "lingering" özelliğini
etkinleştirmeniz gerekir:

```bash
loginctl enable-linger $USER
```

Bu, Faz 4'ün varsayılan kapsamına **dahil değil** -- bilinçli olarak isteyen kişi ayrıca
uygular.

## 6. Durdurma / yeniden başlatma

```bash
systemctl --user stop mousekontrol      # SIGTERM gönderir -- bkz. daemon.py'nin main()'i:
                                         # bu, SIGINT/Ctrl+C ile aynı temiz kapanma yoluna
                                         # yönlendiriliyor (İlke #1: stuck button olmamalı)
systemctl --user restart mousekontrol
```

## 7. Kaldırma

```bash
scripts/install_service.sh --remove
```
