"""i18n_tr.py — Turkish texts for i18n.py. tests/unit/test_i18n.py fails if a GUI string or a
config label has no entry here."""

NAMES_TR = {
    "pinch_click": "Sol tık ve sürükleme",
    "right_click": "Sağ tık",
    "scroll": "Kaydırma",
    "tracking": "El takibi",
    "motion": "İmleç hareketi",
    "camera": "Kamera",
    "daemon": "Başlangıç",
    "pinch_ratio": "İşaret-başparmak mesafesi",
    "index_nearest": "İşaret, başparmağa ortadan yakın",
    "middle_reach": "Orta parmak uzanması",
    "edge_margin": "Görüntü kenarına uzaklık (yalnız bilgi)",
    "ring_pinch_ratio": "Yüzük-başparmak mesafesi",
    "ring_reach": "Yüzük parmağı uzanması",
    "index_angle": "İşaret parmağı düzlüğü (derece)",
    "middle_angle": "Orta parmak düzlüğü (derece)",
    "ring_angle": "Yüzük parmağı kıvrımı (derece)",
    "pinky_angle": "Serçe parmağı kıvrımı (derece)",
    "together": "İşaret-orta aralığı",
    "spread_deg": "İşaret-orta açısı (derece)",
    "tilt_deg": "Avuç eğimi (derece)",
    "roll_deg": "El yatıklığı (derece)",
}

TR = {
    # Main window
    "Status": "Durum",
    "Gestures": "Hareketler",
    "Camera and cursor": "Kamera ve imleç",
    "Diagnostics": "Tanı",
    "Save": "Kaydet",
    "Revert": "Geri al",
    "Apply and restart": "Uygula ve yeniden başlat",
    "Language:": "Dil:",
    "Automatic": "Otomatik",
    "Could not save": "Kaydedilemedi",
    "MouseKontrol stopped": "MouseKontrol durdu",
    "MouseKontrol stopped: {error}": "MouseKontrol durdu: {error}",
    "MouseKontrol could not start: {error}": "MouseKontrol başlatılamadı: {error}",
    "The previous session did not stop in time. Try again.":
        "Önceki oturum zamanında kapanmadı. Yeniden deneyin.",
    "No access to the virtual mouse device (/dev/uinput). Follow the setup steps in the README. "
    "Details: {error}":
        "Sanal fare aygıtına (/dev/uinput) erişilemiyor. README'deki kurulum adımlarını uygulayın. "
        "Ayrıntı: {error}",
    "The control socket is not available; another MouseKontrol may be running. Details: {error}":
        "Kontrol soketi kullanılamıyor; başka bir MouseKontrol çalışıyor olabilir. Ayrıntı: {error}",
    # Dialogs
    "Invalid settings file": "Geçersiz ayar dosyası",
    "MouseKontrol is already running": "MouseKontrol zaten çalışıyor",
    "Another MouseKontrol is running. Only one can run at a time.":
        "Başka bir MouseKontrol çalışıyor. Aynı anda yalnızca biri çalışabilir.",
    "Stop the service and continue": "Servisi durdur ve devam et",
    "Quit": "Çık",
    "Could not stop it": "Durdurulamadı",
    "MouseKontrol is still running. If another window is open, close it; if you started it in a "
    "terminal, stop it there.":
        "MouseKontrol hâlâ çalışıyor. Başka bir penceresi açıksa kapatın; terminalden "
        "başlattıysanız oradan durdurun.",
    "Unsaved changes": "Kaydedilmemiş değişiklikler",
    "Save your changes before closing?": "Kapatmadan önce değişiklikler kaydedilsin mi?",
    "Don't save": "Kaydetme",
    "Cancel": "Vazgeç",
    # Status tab
    "Waiting for the camera...": "Kamera bekleniyor...",
    "Activate": "Etkinleştir",
    "Pause": "Duraklat",
    "Camera: {state}": "Kamera: {state}",
    "STARTING": "BAŞLATILIYOR",
    "STOPPED": "DURDU",
    "ACTIVE": "ETKİN",
    "IDLE": "BEKLEMEDE",
    "DRAGGING": "SÜRÜKLENİYOR",
    "SCROLLING": "KAYDIRILIYOR",
    "HOLDING...": "BASILI...",
    "NO IMAGE": "GÖRÜNTÜ YOK",
    "closed": "kapalı",
    "connecting": "bağlanıyor",
    "running": "çalışıyor",
    "degraded": "görüntü kesintili",
    "reconnecting": "yeniden bağlanıyor",
    # Settings rows
    "Default": "Varsayılan",
    "Takes effect after a restart": "Bu ayar için yeniden başlatma gerekir",
    "\"{low}\" must be lower than \"{high}\".": "\"{low}\" değeri \"{high}\" değerinden küçük olmalı.",
    # Diagnostics tab
    "Waiting for a hand (values appear here once the camera sees your hand)":
        "El bekleniyor (el kameraya girince değerler burada görünür)",
    "{name}  {value:.2f} (threshold {limit:.2f})": "{name}  {value:.2f} (eşik {limit:.2f})",
    # Config labels and help (config.py, gestures/)
    "Enabled": "Etkin",
    "Start active": "Etkin başlat",
    "On: hand control works as soon as MouseKontrol starts, without pressing Activate":
        "Açık: MouseKontrol açılır açılmaz el kontrolü çalışır, Etkinleştir'e basmak gerekmez",
    "Camera number": "Kamera no",
    "Width": "Genişlik",
    "Height": "Yükseklik",
    "FPS": "FPS",
    "Keep the frame rate in dim light": "Loş ışıkta kare hızını koru",
    "On: the camera keeps its FPS in dim light (the image may be darker or noisier). "
    "Off: the camera's own default. Linux only (v4l2-ctl).":
        "Açık: kamera loş ortamda FPS düşürmez (görüntü daha karanlık ya da gürültülü olabilir). "
        "Kapalı: kameranın kendi varsayılanı. Yalnızca Linux (v4l2-ctl).",
    "Hand roll correction": "El eğimi düzeltmesi",
    "On: the pinch ratio stays the same when the hand is turned sideways. After switching it on, "
    "re-check the thresholds in the Diagnostics tab.":
        "Açık: el yan yatınca çimdik oranı değişmez. Açtıktan sonra eşikleri Tanı sekmesinden "
        "yeniden ayarlayın.",
    "Smoothing in fast motion (beta)": "Hızlı harekette yumuşatma (beta)",
    "Lower = less jitter, more lag": "Küçük = daha az titreme, daha çok gecikme",
    "Base smoothing (min cutoff)": "Taban yumuşatma (min cutoff)",
    "Lower = less jitter when the hand is still": "Küçük = el durgunken daha az titreme",
    "Jump limit": "Sıçrama sınırı",
    "Frames before a jump is accepted": "Sıçramanın kabul edileceği kare sayısı",
    "Horizontal margin": "Yatay kenar boşluğu",
    "Vertical margin": "Dikey kenar boşluğu",
    "Higher = less hand movement covers the whole screen":
        "Büyük = daha az el hareketiyle tüm ekran",
    "Pinch threshold": "Çimdik eşiği",
    "Release threshold": "Bırakma eşiği",
    "Lower = the pinch must be tighter": "Küçük = çimdik daha sıkı olmalı",
    "Must be higher than the pinch threshold": "Çimdik eşiğinden büyük olmalı",
    "Fist / middle finger rejection ratio": "Yumruk / orta parmak reddi oranı",
    "Ratio given to a rejected pinch; must be higher than the release threshold":
        "Reddedilen çimdiğe verilen oran; bırakma eşiğinden büyük olmalı",
    "Hold time before dragging (s)": "Sürükleme bekleme süresi (sn)",
    "Shortest hold for dragging by movement (s)": "Hareketle sürükleme için en az basma (sn)",
    "A shorter pinch counts as a click even if the hand moves":
        "Bundan kısa çimdik, el kaysa bile tık sayılır",
    "Drag distance (px)": "Sürükleme mesafesi (px)",
    "Release delay (frames)": "Bırakma gecikmesi (kare)",
    "Longest hold (s)": "En uzun basma (sn)",
    "A longer pinch cancels the click": "Bundan uzun basılırsa tık iptal olur",
    "Ring finger extension minimum": "Yüzük parmağı uzanma alt sınırı",
    "Below this it counts as the scroll pose, not a right click":
        "Bunun altı kaydırma pozu sayılır, sağ tık değil",
    "Index/middle straightness (deg)": "İşaret/orta düzlüğü (derece)",
    "The finger joint angle must be at least this": "Parmak eklem açısı en az bu kadar olmalı",
    "Ring/little finger curl (deg)": "Yüzük/serçe kıvrımı (derece)",
    "The finger joint angle must be at most this": "Parmak eklem açısı en çok bu kadar olmalı",
    "Finger spacing": "Parmak aralığı",
    "Lower = index and middle fingers must be closer together":
        "Küçük = işaret ve orta parmak daha yakın olmalı",
    "Finger spread angle (deg)": "Parmak ayrılma açısı (derece)",
    "Maximum tilt (deg)": "En fazla eğim (derece)",
    "How far the palm may turn away from the camera": "Avuç kameradan en çok bu kadar dönebilir",
    "Maximum roll (deg)": "En fazla yatıklık (derece)",
    "Fingers must point up; a sideways hand is rejected":
        "Parmaklar yukarı bakmalı, yatay el reddedilir",
    "Frames to start": "Başlama kare sayısı",
    "Frames to stop": "Bitiş kare sayısı",
    "Scroll speed": "Kaydırma hızı",
    "Wheel steps per pixel of hand movement": "El hareketinin pikseli başına kaydırma adımı",
    "Cursor re-engage radius (px)": "İmleç geri bağlanma yarıçapı (px)",
    "Cursor hold time (s)": "İmleç bekleme süresi (sn)",
    "Invert direction": "Yönü ters çevir",
    "On: hand up scrolls down": "Açık: el yukarı = aşağı kaydırma",
}
