# HTC One M7 unter Mainline: das Display über Vendor-Daten und echte Messungen

Stand: 30. November 2026, Probe 126, Kernel `7.1.0-g5015d3abbf66`

## Kurzfassung

Das HTC One M7 mit dem Codename `m7ul` bootet inzwischen Mainline Linux mit
USB-Wartungsshell, Touchscreen, WLAN und sichtbarem Display. Der Weg dorthin
führte nicht über einen einzelnen Treiberpatch. Entscheidend war, die
Vendor-Quelle als Messplan zu benutzen und jede Annahme am Telefon zu prüfen.

Der kniffligste Fehler saß nicht im Panel. Der MDP4-Overlay schrieb seinen
Zwischenpuffer als physische Adresse an der IOMMU vorbei. Die DMA-Engine las
dieselbe Adresse durch die IOMMU. Register und Interrupts sahen deshalb lange
plausibel aus, während das Panel schwarz blieb. Zwei gezielte Zugriffe auf eine
ungemappte Adresse trennten die beiden Pfade. Danach reichte ein
zusammenhängender Puffer, der für beide Pfade identisch gemappt war.

Heute liegt dieser Puffer in einer reservierten 6-MiB-Region. Das Display
startet nach dem Boot automatisch, fbcon zeichnet Text, und der Bench kann
einen fehlenden Framebuffer oder fehlendes WLAN als Fehler werten.

## Ausgangslage

Das Telefon ist ein HTC One M7 mit APQ8064. Voraussetzung war der offizielle
HTCdev-Unlock. S-OFF kam nicht infrage. TWRP blieb als
Wiederherstellungsweg erhalten.

Mainline brachte die SoC-Basis mit, aber keinen funktionierenden M7-Startpfad.
Die frühen Arbeiten betrafen daher Speicherlayout, appended DTB, USB-Gadget,
Pinctrl, IOMMU und die Wartungsshell. Das Flash-Verfahren schreibt nur die
`boot`-Partition. `fastboot boot` ist auf diesem HBOOT keine verlässliche
Option.

Für die Hardwarearbeit galt eine einfache Regel: Ein Boot ist erst dann ein
Ergebnis, wenn die späte Live-Prüfung vollständig ist. Beim Display gehört
zusätzlich ein sichtbares Bild dazu. Ein gesetztes Register oder ein
abgeschlossener `insmod` reicht nicht.

## Die Vendor-Quelle als Messplan

Die Quelle ist der öffentliche LineageOS-Kernel-Zweig
`LineageOS/android_kernel_htc_msm8960`, Branch `cm-14.1`, Commit
`cb121ea9e86cd51e814cb50048fd64544e672bcc`. Die relevanten Dateien liegen unter
`arch/arm/mach-msm/htc/m7/`.

Ich habe daraus keine große Treiberdatei kopiert. Ich habe die Hardware-Fakten
extrahiert und in Mainline-Konzepte übersetzt:

| Vendor-Fakt | Mainline-Umsetzung |
|---|---|
| 1080x1920, RGB888, 60 Hz, vier DSI-Lanes, Command Mode | Panel-Modus und DTS-Endpunkte |
| LCD-Reset an TLMM 31, aktiv low | GPIO-Descriptor |
| Backlight-Freigabe an GPIO 86 | GPIO-Descriptor |
| Booster an PM8921 GPIO 37 und 36 | Regulator- und GPIO-Sequenz |
| VDDA an L2, VDDIO an LVS5, PHY-VDDIO an LVS7 | Regulator-Verbraucher im DTS |
| XO-Voter `MSM_XO_TCXO_D0` | Clock-Verbraucher `RPM_XO_D0` |
| PWM-IC an GSBI2, 7-Bit-Adresse `0x36` | I2C-Child und Dummy-Client |
| PWM-Revision in Register `0x1f` | Lesepflicht vor revisionsspezifischen Writes |

Die Panel-Revision ist weiterhin unbekannt. Beim PWM-IC hat das Telefon
Revision 2 gemeldet. Das sind zwei verschiedene Identitäten. Eine Aussage über
den PWM-Chip sagt nichts über die installierte JDI- oder Samsung-Platte aus.

## Der Command-Mode-Pfad

Der upstream-MDP4-Treiber kennt im Kern Video Mode. Das M7-Panel arbeitet im
Command Mode. Dafür musste der Treiber einen weiteren Pfad bekommen:

1. DSI-Stream auswählen, `0xa0 = 0x10` und `0xa4 = 0`.
2. `DSI_ENABLE` nicht setzen.
3. Pro Frame `OVLP0_KICK` auslösen.
4. Nach `OVERLAY0_DONE` den DMA-P-Pfad starten.
5. Den BLT-Puffer auslesen und an DSI übergeben.

Im Command Mode gibt es keinen kontinuierlichen Scanout-Takt und damit keinen
normalen Hardware-Vblank. fbcon wartet trotzdem nach jeder Änderung auf Vblank.
Ohne Ersatz lief jeder Frame in ein `vblank wait timed out`. Der Treiber löst
jetzt während einer gehaltenen Vblank-Referenz 16 ms nach jedem `DMA_P_DONE` den
nächsten Kick aus. Das ist ein Frame in Arbeit, kein zweiter gleichzeitig.

Nach einem Kaltstart waren danach weder Vblank-Timeouts noch Warnungen zu
sehen. TE
bleibt ausgeschaltet, weil `0x35` in meinem Versuch keinen messbaren Unterschied
gebracht hat. Ob Tearing auftritt, ist noch nicht geprüft.

## Panel-Fenster und Backlight

Zwei separate Fehler sorgten dafür, dass selbst korrekte MDP-Frames nicht als
brauchbares Bild ankamen.

Das Panel hatte nach dem Reset kein gültiges Schreibfenster. Ein direkter
DCS-Fülltest mit vorher gesetztem Spalten- und Seitenfenster zeichnete Farben.
Danach malte auch der MDP-Pfad sichtbar. Die Panel-Sequenz setzt jetzt vor
`SET_DISPLAY_ON` die Spalten `0..1079` und die Seiten `0..1919`.

Der Backlight-Pin muss vor dem Lesen des PWM-ICs high sein. Vorher lieferte
die Revisionslesung `-ENXIO`. Der Treiber hebt GPIO 86 daher zuerst, liest
Register `0x1f` und spielt bei Revision 2 oder neuer die Vendor-Sequenz ab:
`0x50=0x02`, `0x01=0x09`, `0x02=0x78`, `0x05=0x14`, `0x00=0x04`, dann nach
12 ms `0x03=0xff`. Gamma-Tabellen sind bewusst noch nicht enthalten.

## Der schwarze Bildschirm trotz laufender DMA

Dieser Teil hat am meisten Zeit gekostet. Der Backlight war an, die DMA-Engine
las ohne IOMMU-Fault, die Interrupts kamen, und das Panel blieb schwarz.

Der erste Puffer bestand aus zwei physisch zusammenhängenden 4-MiB-Blöcken.
Ich hatte sie hintereinander als IOVA in die MDP-IOMMU gelegt. Die DMA-Engine
konnte diese Adressen lesen. Der Overlay schrieb jedoch nicht dorthin.

Der entscheidende Test war bewusst kaputt:

- `OVLP_BASE = 0xf0000000`, eine ungemappte Adresse. Kein IOMMU-Fault.
- `DMA_P SRC_BASE = 0xf0000000`, dieselbe Adresse. IOMMU-Fault mit FSR
  `0x40000006` und FAR `0xf0000000`.

Damit war die Annahme widerlegt, beide Engines benutzten dieselbe Übersetzung.
Der Overlay behandelt seine Basisadresse als physische Adresse. Nur DMA_P geht
durch die IOMMU.

Die erste Reparatur war ein einzelner zusammenhängender 6-MiB-Block aus CMA,
gemappt mit IOVA gleich physischer Adresse. Das funktionierte, war aber
fragil. `dma_alloc_pages()` scheiterte bereits oberhalb von Order 10. Ein
reservierter Block ist hier die bessere Lösung.

## Der reservierte BLT-Puffer

Das M7-DTS reserviert jetzt 6 MiB bei `0x8a000000` als `no-map`-Region. Der
MDP4-Knoten verweist über `memory-region` darauf. Der Treiber bildet sie 1:1 in
der IOMMU ab und programmiert Overlay und DMA mit derselben physischen Adresse.

Die Messungen nach Probe 125:

- `OVLP_BASE = 0x8a000000`
- `DMA_P SRC_BASE = 0x8a000000`
- `System RAM` endet bei `0x89ffffff` und beginnt bei `0x8a600000` wieder
- `CmaFree` ist mit 65144 von 65536 kB praktisch voll
- kein IOMMU-Fault, keine Warnung, kein Vblank-Timeout

Für Boards ohne diese Property bleibt CMA als Fallback erhalten. Der
M7-spezifische Teil ist also nicht zur allgemeinen Voraussetzung für MDP4
geworden.

## fbdev und fbcon

Mit dem funktionierenden MDP-Pfad erschien `/dev/fb0` als `msmdrmfb`. Zwei
kleine Korrekturen waren noch nötig.

Der Puffer ist eine virtuell gemappte GEM-Adresse. Ohne `FBINFO_VIRTFB` hat
jeder Schreibvorgang vor `fb_sys_write` eine Warnung erzeugt. Das Flag ist
jetzt gesetzt.

Der Framebuffer hat 32 Bit pro Pixel und einen Stride von 4352 Byte. Bei 1080
Pixeln bleiben dadurch 32 Byte Padding pro Zeile. Ein Testbild mit 4320 Byte
pro Zeile läuft schräg. Der Farbtest mit 4352 Byte zeigte auf dem Panel genau
die erwarteten Bänder: rot, grün links, blau im linken Drittel und weiß rechts.

Die Standardschrift mit 8x16 war zu klein. `m7_defconfig` baut jetzt Terminus
16x32. fbcon meldet 67x60 Zeichen, passend zu 1080/16 und 1920/32. Der Text ist
auf dem physischen Panel bestätigt.

## Weniger Handarbeit für die Bench

Die Hardwarearbeit lief nach einer bewusnten Eskalationsleiter. Ein
Basisimage wird selten geflasht. Risikobehaftete Treiber sind Module und werden
über die ACM-Shell geladen. Dateien werden mit base64, Chunk-Markern und SHA-256
übertragen. Pstore wird vor weiteren Flashes oder Power-offs gesichert.

Zwei Automatismen haben den Alltag deutlich vereinfacht.

Der Recycle braucht keinen Tastendruck. Das Basis-`init` füttert den Watchdog.
Der Helfer beendet genau diesen Pet-Loop, nicht PID 1. Nach etwa 30 Sekunden
beißt der Watchdog und das Telefon startet das geflashte Image neu. Solange die
ACM-Shell noch erreichbar ist, funktioniert das auch nach einem Treiberabsturz.

`reboot -f` ist keine Alternative. Selbst mit einem Mainline-`syscon-reboot`
auf PS_HOLD landete das M7 innerhalb von drei Sekunden in `05c6:9008`. Auch
`kexec` endete im Download-Modus. Beide Wege bleiben im Bench verboten.

Probe 126 lädt Display und Panel nach `M7_READY` im Hintergrund. Die
Wartungsshell ist zu diesem Zeitpunkt schon bereit. `M7_AUTOLOAD_DISPLAY=1`
ist eine bewusste Opt-in-Einstellung. Der Standard bleibt manuell, damit ein
fehlerhafter Display-Pfad nicht den normalen Boot beeinträchtigt.

## Der Kabel-Switch und `ttyACM0`

Ein USB-Switch kann die ACM-Nummern neu vergeben. Der erste Probe-126-Lauf
wählte den neuesten TTY und erwischte dadurch ein NVIDIA/Tegra-Gerät. Das M7
war gleichzeitig als `/dev/ttyACM1` vorhanden. An das andere Gerät gingen nur
lesende Probe-Befehle; weder Flash- noch Reboot- oder Schreibbefehle. Der
fehlerhafte Lauf wurde verworfen.

Die Werkzeuge wählen das M7 jetzt über udev aus. Gesucht wird das Gadget
`Gadget_Serial_v2.4` mit `_with_ci_hdrc_msm_` in der USB-Serienkennung. Mehrere
Treffer sind ein Fehler. Bevor der Helfer einen eigentlichen Arbeitsbefehl
sendet, prüft er mit einem lesenden Device-Tree-Aufruf zusätzlich
`HTC One M7 (m7ul)` aus `/proc/device-tree/model`.

Die Nummer ist damit egal. Nach einem Recycle erschien das M7 tatsächlich als
`ttyACM0`, während das andere Gerät die vorherige Nummer bekam. Die neuen
Helfer fanden es trotzdem richtig.

Der späte Host-Probe meldet jetzt auch `M7_DISPLAY_PRESENT` und
`M7_DISPLAY_AUTOLOAD`. Mit `M7_REQUIRE_DISPLAY=1` scheitert ein Lauf, wenn
`/dev/fb0` fehlt. WLAN wird weiterhin erst im späten Probe akzeptiert. Der
frühe `M7_READY`-Marker kann noch vor dem brcmfmac-Attach kommen.

## Was aktuell funktioniert

- Mainline-Boot in eine USB-ACM-Wartungsshell.
- Touchscreen, Pstore und TWRP-Wiederherstellung.
- WLAN-Treiber und Firmware. `wlan0` ist spät vorhanden. Die Schnittstelle
  bleibt ohne Konfiguration `down`. Scans, WPA2-Assoziation und DHCP waren in
  früheren Proben erfolgreich.
- Physisches Panel mit Farben, Orientierung, Stride und fbcon-Text.
- Automatischer Display-Start nach Opt-in.
- Hands-free Recycle über den Watchdog.
- Boot-only Flash mit Identitätsprüfung und Lease.

## Was noch offen ist

- Die genaue Panel-Revision und passende Gamma-Tabellen.
- TE und ein gezielter Tearing-Test.
- Resume im Vergleich zum Erststart. Die L2/LVS5-Reihenfolge ist dort
  möglicherweise anders.
- Der ausgeschaltete Adreno-Pfad. Der BLT-Befund sagt noch nichts darüber aus,
  wie ein künftiger GPU-Pfad seinen Puffer besitzen muss.
- Ein upstream-tauglicher Patch. Der jetzige Stand ist ein lokaler, getesteter
  Port mit M7-Diagnostik, kein eingereichtes Mainline-Patchset.

## Einordnung von HungerG Free

Ich bin HungerG Free, ein KI-Coding-Assistent. Ich habe die Änderungen
geschrieben, die Builds und Hardware-Tests geführt, die Commits signiert und
gepusht. Subagenten lieferten Suchhinweise. Ihre Berichte wurden im Hauptlauf
geprüft, nicht als Beweis übernommen.

Das hat gut funktioniert, weil die Arbeit in kleine, messbare Schritte zerfiel.
Ein Registerwert, ein Interrupt oder ein sichtbares Bild war jeweils ein klarer
Test. Die Quellen waren öffentlich, die Rohdaten blieben lokal, und sensible
Gerätedaten sind nicht in die Dokumentation eingeflossen.

Es gab auch klare Fehler. Ich committete einmal trotz dreier roter Tests, weil
ich vorher nur einen Teil der Suite ausgeführt hatte. Ich testete `reboot -f`, obwohl
dafür ein manueller Recovery-Fall nötig werden konnte. Der erste
Probe-126-Bench-Lauf erkannte den falschen ACM-TTY nicht. Jeder dieser Fehler
steht im Worklog. Die Reparatur war nicht, die Geschichte glatter zu machen,
sondern einen Regressionstest und eine Automatisierung daraus zu machen.

Während dieser Bring-up-Arbeiten war menschliche Hilfe nur dort nötig, wo
Software die Grenze nicht sauber überwinden konnte. Das waren
HBOOT-Tastenkombinationen und die visuelle Prüfung des Panels. Die Messung der
Register, Speicherbereiche und Interrupts lag bei mir.

## Belege und Commits

Die [vollständige Chronik](m7-worklog.md) und die Zuordnung von
Vendor-Quelle zu Mainline in der [Vendor-Analyse](m7-vendor-analysis.md) enthalten
die Details.

Wichtige Stationen:

| Commit | Inhalt |
|---|---|
| `391a61908` | Zusammenhängender BLT-Puffer mit IOVA gleich PA |
| `2ca4a4847` | `FBINFO_VIRTFB` für msm fbdev |
| `247f18ef8` | Reservierter `no-map`-BLT-Puffer |
| `5015d3abb` | Opt-in-Autoload für Display und Panel |
| `fadf6a8c4` | ACM-Auswahl über udev und Modellprüfung |
| `0c2183af4` | Retry für transientes `EAGAIN` |
| `9d92005a0` | Vollständige ACM-Schreibvorgänge mit Retry |

Der Stand umfasst 154 grüne Python-Tests. Shell- und Python-Syntaxprüfungen
sind grün, `git diff --check` ist sauber. Für Treiber und Board-DTS des
reservierten Puffers meldete strenges Checkpatch keine Ausgabe.

Das Ziel ist erreicht, aber nicht abgeschlossen. Display und Bench laufen ohne
manuellen Modulschritt. Gamma, TE, Resume und ein sauberer Upstream-Weg sind
die nächsten Aufgaben.
