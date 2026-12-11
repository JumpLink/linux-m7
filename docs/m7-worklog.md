# HTC One M7 mainline worklog

This file records the port from its initial import to the current hardware
checkpoint. It contains no serial numbers, credentials or user data.

## Starting point

The port began with the public APQ8064 mainline tree at upstream commit
`15fbd13fe2475cf77fca0006b618bb5c929025bd`. The test device is an HTC One M7
(`m7ul`) with 2 GiB RAM, no A/B slots and HBOOT 1.61. The official HTCdev unlock
and TWRP `3.7.0_9-0-m7univ` were verified before Mainline work started.

The initial tree had the imported SoC basis, but no working M7 boot path. The
known constraints were:

- Mainline must use an appended DTB and an Android `boot.img`.
- The kernel loads at `0x80608000`; the ramdisk must not overlap it.
- HBOOT does not reliably execute `fastboot boot`, even for a known-good image.
- Diagnostics must not write to eMMC.
- S-OFF and third-party unlock services are out of scope.

## Milestones

### 2026-11-25 to 2026-11-26: board import and first boot path

- `40942a8a5` imported the APQ8064 Mainline basis.
- `ce3e2dc4c` added the first M7 board description, defconfig, build script and
  USB maintenance initramfs.
- `cb8305da2` documented the source map and HBOOT transport limits.
- `c3e57998b` recorded the locked-bootloader result before the official unlock.
- `a09e523b2` corrected M7 memory and the USB console setup.
- `4cb3fdc92` added guarded boot flashing and benchmark manifests.

The first working layout used `CONFIG_PHYS_OFFSET=0x80600000`,
`CONFIG_AUTO_ZRELADDR=n`, a ramdisk at `0x84600000` and 2048-byte pages. The
Downstream ramdisk offset `0x01800000` overlaps the decompressed Mainline
kernel and corrupts the initramfs.

### IOMMU, pinctrl and USB bring-up

`4e61789a0` collected the fixes that turned an early crash into a USB shell:

- `drivers/iommu/msm_iommu.c`: resolve each IOMMU master by device node and
  IOMMU instead of using a global client list. The old code could dereference
  NULL for a second client.
- `drivers/pinctrl/qcom/pinctrl-msm.c`: enable pinctrl before registering the
  GPIO chip so inherited `gpio-ranges` can resolve the provider.
- `drivers/pinctrl/qcom/pinctrl-apq8064.c` and `pinctrl-msm.h`: mark the APQ8064
  `gpio` mux function with `PINCTRL_GPIO_PINFUNCTION`.
- `drivers/usb/chipidea/ci_hdrc_msm.c`: keep the controller in peripheral mode,
  disable OTG session detection and force VBUS active.
- The M7 USB node uses separate RPM fabric, `USB_HS1_H_CLK` and
  `USB_HS1_XCVR_CLK` clocks.
- The defconfig builds only `g_serial`; `g_ether` previously claimed the sole
  UDC before the console gadget.

The host then enumerated `0525:a4a7` as `/dev/ttyACM0`, and the benchmark
reported `ready=true` with UDC state `configured`.

### Pstore and automatic recovery

The port reserves 1 MiB at `0x86000000` for Pstore/Ramoops. HTC's reboot reason
lives at `IMEM + 0xF00`, or `0x2A03FF00`, not at the initially guessed offset.
The diagnostic DTB maps panic and emergency restart to TWRP. An early zImage
patch writes the recovery magic before decompression so failures before driver
probe still return to Recovery.

`dump-pstore.sh` reads the region through a freestanding ARM reader, verifies
that `/tmp` is tmpfs and never mounts or writes eMMC. `parse_pstore.py` handles
the five dmesg slots, console, pmsg and ftrace zones, including a displaced
console header. It reports invalid fixed zones and keeps console banners
separate from historical crash-slot banners. A displaced console ring without a
banner is still decoded, but its missing banner is not replaced by an old
`dmesg-0` banner.

### 2026-11-26: touchscreen

`7ecf21ed8` enabled the Synaptics S3202 touchscreen:

- GSBI3 I2C, address `0x20`
- interrupt GPIO 34, falling edge
- reset GPIO 85, driven high through pinctrl
- PM8921 LDO 15 as `vdd`

The first attempt left the controller in reset and produced a level-low
interrupt storm with `Failed to read irqs, code=-6`. Driving the reset pin high
and using a falling-edge interrupt fixed it. The kernel reports
`manufacturer: Synaptics, product: s3202` and creates the touch input device
without IRQ errors.

`546a83366` documented the result. A clean build from that commit produced:

- kernel `7.1.0-g546a83366530`
- `ready=true`
- `M7_TOUCH_DRIVER=rmi4_i2c`
- `M7_INPUT_NAMES` containing `Synaptics s3202`
- zero touch IRQ errors in the serial log

### 2026-11-26: BCM4335 WLAN checkpoint

Public HTC and LineageOS sources identify the WLAN chip as Broadcom BCM4335 on
SDCC3. `WL_REG_ON` is PM8921 GPIO 16, host wake is GPIO 38 and the card power
range is 2.8 to 2.9 V. The 32 kHz define exists in the Downstream board header
but has no software consumer in the published M7 sources.

The current work adds:

- SDCC3 with PM8921 L6 card power, L7 IO power and `mmc-pwrseq-simple`
- a 120 ms post-power delay and 1 ms power-off delay
- SDC3 clock, command and data groups with 12 mA drive strength
- the Downstream `WL_REG_ON` electrical configuration on PM8921 GPIO 16
- BCM4335 SDIO function 1 and host-wake IRQ
- optional `M7_FIRMWARE_DIR` packaging for `brcmfmac4335-sdio.bin` and NVRAM
- WLAN, SDCC3, MMC-host and deferred-probe benchmark markers

The MMC trace proved that the chip responds to CMD5, CMD3, CMD7 and common CIS
reads. Standard FBR access fails. A late `brcm,bcm4335-fmac` fixup marks the
card `MMC_QUIRK_NONSTD_SDIO`; the MMC core skips per-function FBR/CIS probing
and FBR block-size writes. The first checkpoint also skipped CCCR function
enable, which let brcmfmac reach the Function 1 ChipClkCSR access. That access
timed out, so `wlan0` did not exist. A PM8921 GPIO 43 `func2` experiment did not
change the failure and was reverted.

### 2026-11-26: Function 1 enable diagnosis

The published bcmdhd path enables F1 through the host claim and the standard
`sdio_enable_func()` path. Its low-level SDMMC code special-cases F2 enable and
disable, but it does not mark F1 as already enabled. The local
`sdio_enable_func()` bypass was therefore incorrect and has been removed.

A quoted `dyndbg=` parameter in the boot-image command line made HBOOT 1.61
report `Active cmdline overflow! (1047 Bytes)`. That run never started Mainline
and is not a WLAN result. Repackaging with the previous 136-byte command line
booted normally.

The valid follow-up runs measured:

- standard `sdio_enable_func()`: `CCCR_IOEx` read returns `-110`
- tagged MMC instrumentation: the controller reports command timeout on that
  read, not CRC or response-decoding failure
- direct `CCCR_IOEx` write: the write also returns `-110`

At this point F1 was still inactive. USB, eMMC and touchscreen remained
functional.

The SSBI PMIC GPIO binding uses one-based GPIO cells. The Mainline driver
subtracts `PM8XXX_GPIO_PHYSICAL_OFFSET` from GPIO and IRQ offsets, so the M7
values 16 for `WL_REG_ON` and 38 for host wake are correct. A temporary test
with GPIO cell 15 prevented SDIO initialization and was reverted.

### 2026-11-26: Function 1 online

The Downstream board code supplied the missing electrical details:

- SDCC3 uses PM8921 L6 at 2.95 V for card power and L7 at 1.8 V for IO.
- `WL_REG_ON` is a CMOS output on S4 with no pull-up.
- SDC3 uses 12 mA drive strength and pull-ups on command and data.
- The old MSM controller enables `FLOWENA` but not `SELECT_IN_FBCLK`.

Several plausible changes were measured and rejected. Four-bit mode failed
before brcmfmac started. A 1 ms reset-assert delay, three 1 ms write retries,
SD high-speed, 10 MHz with feedback-clock selection, GPIO 43 `func2` and an
explicit push-pull setting did not fix F1. The push-pull property also
overlapped the drive-strength encoding and was reverted.

Removing `SELECT_IN_FBCLK` changed the 25 MHz failure from command timeout to
an invalid `0xffffffff` R5 response. At 10 MHz the response was still invalid.
At 400 kHz the same controller path returned a valid response. The standard
MMC enable sequence then wrote `IOEx`, read `IORx = 0x02` and brcmfmac selected
`brcm/brcmfmac4335-sdio` for BCM4335/1.

Commit `604513c5e` contains the clean result: 1 bit, 400 kHz, no QCOM
feedback-clock selection, L6/L7 regulators, the Downstream `WL_REG_ON` pin
configuration and the standard `sdio_enable_func()` path. The temporary
direct-write, CRC and logging experiments are removed. A clean rerun reached
firmware selection again.

The earlier `HT Avail timeout` was a cleanup path: without an NVRAM file the
firmware request failed before the code download started.

### 2026-11-26: firmware download checkpoint

A generic LibreELEC BCM4335 NVRAM was downloaded only to
`/tmp/opencode/m7-wlan-firmware/` for testing. It is not M7 calibration and is
not committed. With that file present, brcmfmac started downloading
`brcmfmac4335-sdio.bin`.

At 400 kHz the first 32 KiB CMD53 block exceeded the one-second SDIO data
timeout. Restoring the standard FBR block-size writes fixed the immediate
failure. Smaller 4 KiB transfers then succeeded, but a block ending exactly at
the 32 KiB backplane-window boundary stalled. A 63-block split passed that
boundary. PIO was worse, and 4-bit mode did not complete the download either.

Commit `901cb4ac7` keeps the standard FBR writes and uses byte mode for SDIO
extended transfers whenever the host clock is at most 1 MHz. This avoids both
the oversized block timeout and the window-boundary block. The firmware
download then progresses through many successful 512-byte commands. The device
still resets silently before completion. Ramoops contains no new panic, only an
older IOMMU crash.

A QCOM-specific dummy CMD52 after each CMD53 write was also tested. It matched
the old MSM driver and returned success, but did not prevent the reset, so it
was removed.

### 2026-11-26: low-speed download is not a FIFO or clock-bit problem

Probes 63 to 74 tested the remaining small controller hypotheses. None completed
the download:

- `datactrl_first` for QCOM: immediate CRC failure `-84`.
- 63-block byte-mode limit at 400 kHz: first 4 KiB transfer stopped after 259
  bytes.
- `MMC_QUIRK_BLKSZ_FOR_BYTE_MODE` (64-byte CMD53): brcmfmac reached firmware
  selection but the first transfer did not start.
- 32-byte FIFO bursts with 64-byte and 32-byte blocks: no completed transfer.
- Leaving `MMCIMASK1` enabled for QCOM until `DATAEND`: no completed transfer.
- `MCI_QCOM_CLK_SELECT_IN_FBCLK` alone and together with bit 24: no completed
  transfer; the 32-byte run stopped after 5 bytes.
- 500 ms `WL_REG_ON` post-power-on delay: no completed transfer.
- HTC `fw_bcm4335_b0.bin` from the public LineageOS M7 vendor repository:
  same first-transfer stall, so the generic firmware blob is not the cause.

The best observed run remains 32-byte blocks with the normal 64-byte FIFO
bursts: 259 bytes moved, then the TX FIFO was full, `MMCIMASK1` was zero and
`MMCIDATACNT` still held the remaining byte count. The later 64-byte and
clock-bit variants were worse. All temporary controller changes were reverted;
the tree is clean at `4b63372ef` plus the documentation update.

Two infrastructure changes landed and were pushed:

- `c3ac95599` refuses every fastboot target whose `product` is not `m7_ul`.
- `4b63372ef` adds `/bin/reboot-bootloader`, a small static ARM helper that
  calls the Linux reboot syscall with `bootloader`, and uses it for the
  diagnostic no-console reboot.

The helper reaches the HBOOT menu, but the M7 USB port does not always
re-enumerate fastboot without a power keypress. The product guard and lease
remain mandatory for every write.

### 2026-11-26: DMA, PIO and transfer-size variants

Probes 75 to 79 tested the remaining host-controller and transfer-size
hypotheses. None completed the download:

- Data-first plus 32-byte FIFO bursts: immediate CRC failure `-84`.
- PIO with 64-byte FIFO and 32-byte blocks: 27 bytes, then the FIFO stayed
  full and `MMCIMASK1` was zero.
- 16-word QCOM DMA bursts: the DMA setup fell back to PIO and transferred 0
  bytes.
- Capping `brcmf_sdiod_ramrw()` transfers at 256 bytes: 18 bytes, then the
  same full-FIFO/zero-mask state.
- `MCI_DPSM_QCOM_DATA_PEND` for SDIO writes: the kernel did not reach the USB
  console at all; no ACM and no fastboot. This variant is reverted.

The best observed run is still the normal QCOM DMA path with 32-byte blocks:
259 bytes moved, then the TX FIFO stayed full, `MMCIMASK1` was zero and
`MMCIDATACNT` still held the remaining byte count. The 259-byte boundary is
`256 + 3`, but the 256-byte cap made the result worse, so it is not a simple
CMD53-size limit.

All temporary controller and brcmfmac changes are reverted. The tree is clean
at `f7a70bc4b` plus this documentation update.

### 2026-11-26: the download completes; the reset is after the reset vector

A temporary `brcmf_err()` trace in `brcmf_sdiod_ramrw()` showed that the
firmware transfer was never stuck at 259 bytes. The earlier monitor sampled at
3.6 s and the USB gadget re-enumerated at 25.8 s, which made a slow transfer
look like a stall. With a sample at 20 s the trace showed:

- 17 transfers of 32768 bytes from `0x00180000` through `0x001f8000`
- a final 12235-byte transfer at `0x00200000`
- the 1832-byte NVRAM transfer at `0x0023f8d8`
- the 4-byte reset vector write at address 0
- about 1.07 s per 32 KiB chunk at 400 kHz

The download therefore completes in about 19.7 s. The failure moved to the
post-reset path: `brcmf_chip_cm3_set_active()` releases the CM3 core, then the
USB ACM connection disappears at about 25.8 s and `wlan0` never appears. The
20 s register dump still shows `brcmf_wdog` in `brcmf_sdio_watchdog_thread`,
`MMCIDATACNT` at zero and no new pstore panic in the live dump.

The trace patch is kept outside the tree at
`/tmp/opencode/m7-ramrw-trace.patch`; the committed tree stays clean. The next
step is a post-reset pstore capture and a check of the CM3 reset/clock path,
not another controller-size experiment.

### 2026-11-27: stock firmware reaches the same post-reset timeout

Probe 82 replaced the generic LibreELEC image with HTC's stock
`fw_bcm4335_b0.bin` and kept the NVRAM and SDIO path unchanged. The stock image
is firmware 6.37.35.0; the generic image is 6.30.171.24. The code areas differ,
so this was a real firmware test rather than a header-only swap.

The stock image completed 17 transfers of 32768 bytes, a final 31221-byte
transfer, the 1832-byte NVRAM transfer and the 4-byte reset-vector write. At
23.04 s the first control receive timed out:

- `brcmf_sdio_bus_rxctl: resumed on timeout`
- `brcmf_bus_started: failed: -110`
- `brcmf_attach: dongle is not responding: err=-110`

The ACM connection disappeared at 25.82 s and `wlan0` never appeared. There
was no new pstore panic. The firmware choice is therefore not the immediate
cause.

The reset-vector write also settles the core type. Mainline takes the CR4 path,
which writes the vector to address zero and releases reset with CPUHALT clear.
Public BCM4335 enumeration logs report ARM CR4 core ID `0x83e`, matching this
path. The older HTC brcmfmac source's CM3 reset calls do not describe this
hardware. The next probe reads the downloaded firmware and NVRAM back from
Dongle RAM and compares every byte before reset; the normal non-debug build
currently skips that verification.

### 2026-11-27: the silent reboot is a hidden apps watchdog

Probes 83 to 85 exposed a separate failure. USB stayed available for about
26 s, then the phone reset and booted the same image again. Pstore contained
no panic. Disabling `PANIC_ON_OOPS` and the panic timeout did not change the
cycle, so this was not a kernel panic.

The APQ8064 watchdog enable registers read as zero for both WDT0 and WDT1.
Enabling the mainline QCOM watchdog driver did not stop the reset either.
HTC's downstream watchdog defaults explain the timing: a 22 s bark and a
bite three seconds later. A direct userspace experiment wrote `1` to WDT0's
reset register at `0x0208a038` once per second. The same boot then passed
60 s uptime, confirming that HBOOT leaves a watchdog running whose enable
bit is not visible to Linux.

The first-boot initramfs now has an opt-in `M7_WATCHDOG_PET=1` mode. It starts
the WDT0 reset-register pet loop immediately after devtmpfs is mounted. The
build manifest records the mode as `watchdog_pet`.

### 2026-11-27: complete RAM verification and local M7 NVRAM

Probe 86 combined the watchdog petter with a full read-back of the stock
firmware and NVRAM. USB stayed available for the complete 75 s capture. The
firmware comparison covered all 588277 bytes and the NVRAM comparison all
1832 bytes; both returned success. The dongle still timed out after the reset
vector at 39.91 s with `err=-110`. SDIO write corruption is therefore ruled
out.

The same probe enabled `CONFIG_ATAGS_PROC` to look for HTC's
`ATAG_MSM_WIFI`. Mainline reported `No ATAGs?` because this HBOOT path boots a
DTB. The diagnostic KEXEC/ATAGS config was removed again.

A read-only TWRP scan found text NVRAM in partitions 6 and 14. Partition 6
contains 45 keys; partition 14 contains 150 keys and has different boardrev
and MAC data. Both candidates stay under
`/tmp/opencode/m7-wlan-firmware-m7/` and are not committed or sent to public
subagents.

Probe 87 used that 2212-byte M7 NVRAM with the stock firmware. The watchdog
petter kept the device stable for 75 s, but `wlan0` still did not appear and
the log stopped after the firmware request. Probe 88 adds targeted callback,
clock and first-transfer markers to locate that earlier stall.

Probe 88 showed that the request and clock path are healthy. The callback
received the 588277-byte stock firmware and a 2220-byte prepared NVRAM block.
All 17 32 KiB firmware writes, the final 31221-byte write, the 2220-byte NVRAM
write and the 4-byte reset-vector write completed. Unlike the generic NVRAM
runs, no `dongle is not responding` error appeared during the following
60 s. `wlan0` still did not appear, so the remaining problem is after the
reset vector but before the cfg80211 device is registered.

The p14 extractor included adjacent radio-partition strings, partial keys and
duplicate `ccode` entries, so p14 is no longer the active input. The confirmed
p6 range is 815 bytes with 45 CRLF key/value lines and a trailing NUL. Probe 89
uses that raw p6 block.

The serial monitor now prefers a complete live host probe over the earlier
initramfs snapshot. It interrupts a stale foreground `/proc/kmsg` reader,
requests one delimited `dmesg` block after the live probe and bounds the final
CDC ACM close. Flushing pending TTY output removed a 32-second
`tty_wait_until_sent` delay; a real two-second capture now closes in 2.004 s.
The initramfs no longer writes its own extra `dmesg` block. Marker-order
regression tests reject an incomplete or reversed `dmesg` block.

Probe 89 adds temporary `M7_WLAN_TRACE` markers at the CR4 reset release, the
first post-reset F1 read, F2 and interrupt setup, control transmit/receive waits,
attach and bus start. The markers report stages, lengths and error codes only;
they do not log firmware, NVRAM, control packets, MAC addresses or device
identifiers. They will be removed after the failing stage is identified.

Probe 89 is built from `04de87aae` as kernel `7.1.0-g04de87aae3b2`. Its
`boot.img` SHA-256 is
`803cb873f536ca6b57adbeec960caf6cae9f7fb8aac7ca001eaf8f79ee86ea94`, and the
artifacts are staged under `/tmp/opencode/m7-wlan-probe-89/`. The embedded stock
firmware and p6 NVRAM hashes match the selected inputs.

### 2026-11-27: probe 89 reaches the first control-response timeout

A physical FASTBOOT transition allowed the lease-guarded `boot` flash. Fastboot
reported `OKAY` for both the write and reboot. The phone booted
`7.1.0-g04de87aae3b2`, and the watchdog petter kept ACM available for the live
read-only diagnostics.

The trace shows a successful firmware callback, all code and NVRAM writes, CR4
reset release, post-reset F1 access, F2 enable, OOB IRQ registration and the
first 36-byte control transmit. The first receive then waits 2.568 s without a
control response:

- `ctrl_wait_enter condition=0` at 20.712151 s
- `ctrl_wait_done condition=0 timeout=0 pending=0` at 23.279985 s
- `rxctl_done rxlen=0`
- `bus_preinit ret=-110`

No `oob_irq_seen` marker appeared. Live GPIO 38 reads high, but `/proc/interrupts`
has no IRQ 57 entry. After the failed attach, a read-only dump of SDCC3
`0x12180000..0x12180048` returned zero, while debugfs still reports `mmc0`
powered on at 400 kHz in 1-bit legacy mode.

The first capture falsely accepted the echoed shell command as a live probe and
dmesg block. The parser now requires standalone marker lines. Three regression
tests cover the echoed probe, echoed dmesg command and snapshot fallback.
Replaying the actual Probe 89 `serial.log` returns `ready=false`, an empty probe,
`source=None` and `dmesg_captured=false`; the old run manifest is not a valid
success record.

### 2026-11-27: probe 90 captures the timeout state

Probe 90 keeps the Probe 89 firmware, p6 NVRAM, diagnostic DTB, 400 kHz 1-bit
SDCC3 setup and watchdog pet. It adds a temporary `M7_WLAN_TRACE` snapshot only
when the control wait ends without a condition, signal or remaining timeout.
The snapshot runs before brcmfmac starts recovery.

It records the driver's receive and interrupt counters, CCCR interrupt enables,
F1 interrupt masks and status, the host/device mailbox pair, frame length and
clock state, the OOB GPIO line level, and raw SDCC3 power, clock, command, data,
status, mask and FIFO registers. The MMCI callback is registered for all hosts
but returns immediately unless the QCOM DML variant is active. It changes no
controller register.

The snapshot separates four predictions:

1. If the CR4 is stopped or stuck, the device mailbox and frame state stay empty
   after the reset-vector write.
2. If only OOB delivery is broken, the device reports a pending response while
   the brcmfmac interrupt counter stays at zero.
3. If the SDCC3 receive path is stuck, the device or controller reports data
   while the driver still has `rxlen=0`.
4. If firmware, NVRAM or the first control frame is wrong, every receive
   indicator stays empty while the write and clock readbacks remain clean.

The staged build is kernel `7.1.0-g17664778f3fa-dirty`. Its manifest records
source commit `17664778f` with `dirty=true` because the Probe 90 changes were
still uncommitted at build time. The `boot.img` SHA-256 is
`567b1076300b4b6dde6372851b5c502fe4403928e36113f8c3bd02e4a4fc09f0`, and the
`zImage-dtb` SHA-256 is
`19e55ceb92918c5127fee0912389b11be2faa58620256900096fd4534acfcacf`.
Artifacts are staged under `/tmp/opencode/m7-wlan-probe-90/`. The firmware and
NVRAM hashes read back from the packaged initramfs match the selected inputs.
A physical FASTBOOT transition then allowed a lease-guarded `boot` flash. Fastboot
reported `OKAY` for the write and reboot.

The phone reached the initramfs shell and the watchdog kept it alive. The first
capture is invalid. The old tool sent its 1.4 KiB probe before `M7_READY_END`, so
the input interleaved with the initramfs output. BusyBox ash also truncated the
long command line. The original run manifest therefore remains a failure record,
not a successful live probe.

A later capture saved a complete 25,158-byte dmesg block in `live-dmesg.log`. It
ends with `M7_DMESG_END` and a fresh `/ #` prompt. The kernel trace confirms the
firmware and p6 NVRAM writes, CR4 reset release, F1/F2 setup, OOB registration and
the first 36-byte control transmit. The receive wait runs from 20.690121 s to
23.199949 s with `condition=0`, `pending=0` and `rxlen=0`.

The timeout snapshot separates device activity from host delivery:

- `intrcount=0`, `pollcnt=0`, `f1=0` and `f2rxh=0`: brcmfmac saw no receive event.
- `oob_irq=57`, `oob_line=0`, `oob_err=0`: the OOB request succeeded, but the
  nested IRQ was not observed.
- `intstatus=208000c0`, `hostintmask=200000f0`, `intmask=c701ff0f` and
  `funcintmask=1`: interrupt state is present on the device side.
- `tosbmailbox=0`, `tohostmailbox=4`, `tohostdata=00040008`: the response-side
  mailbox is populated. This weakens a stopped-CR4 explanation but does not by
  itself prove that a complete control response was written.
- `rframebc=0`, `framectrl=0`, `clkcsr=c2`: no host frame count is visible and the
  clock request is active.
- SDCC3 remains at 400 kHz in 1-bit mode. The controller has no active command or
  data transfer, an empty FIFO and `datacnt=0`.

The OOB line value comes from `irq_get_irqchip_state()` with
`IRQCHIP_STATE_LINE_LEVEL`. It is not a direct PM8921 GPIO register read, so it
must not be treated as proof that the physical pin is low.

The capture tool now sends 21 standalone probe commands, at most 113 bytes each.
It waits for `M7_READY_END` or a fresh `/ #` prompt before sending them. The first
interrupt is Ctrl-C followed by a newline, because Ctrl-C alone does not redraw an
idle BusyBox prompt. The parser strips repeated `/ # ` prefixes before matching
markers and keys. It still rejects echoed commands. The dmesg command now ends
with a real newline and waits for a fresh prompt after the host probe.

Tests cover incomplete ready output, a complete marker block, a fresh prompt,
prompt-prefixed probe and dmesg blocks, the per-command size limit and the real
dmesg newline. The original Probe 90 dmesg is valid evidence; the original run
manifest is not evidence of a complete live host probe.

Run `20261127T133051Z` completed the corrected live capture on the same image. Its
25,887-byte serial log reports `ready=true`, `probe_source=host`,
`M7_WLAN_PRESENT=no`, `dmesg_captured=true` and a final shell prompt. The extracted
dmesg block is 24,777 bytes. This satisfies the live-probe capture requirement but
not the WLAN success criterion.

### 2026-11-27: live PMIC diagnostics and active-high OOB candidate

Run `20261127T134056Z` added read-only GPIO, pinctrl and IRQ diagnostics without
flashing or rebooting. It reports `ready=true`, `probe_source=host`,
`dmesg_captured=true`, `tty_closed=true` and `M7_WLAN_PRESENT=no` after 2160.58 s
of uptime. The 6,834-byte diagnostic block separates two different GPIO 38 pins:

- APQ TLMM GPIO 38 is unrelated to WLAN and reads high with a pull-up.
- The WLAN host-wake pin is PM8921 GPIO 38. It is an input in normal mode with
  VIN2, a 10 uA pull-down and push-pull buffer settings.
- The pinctrl driver's `VIN2` label is the numeric encoding for PM8921 S4, so the
  voltage source already matches Downstream. The pull does not: Downstream uses
  `PM_GPIO_PULL_NO` while WLAN is on and a pull-down only while it is off.

IRQ 57 does not appear in the post-failure `/proc/interrupts` dump because the
failed brcmfmac probe frees its handler. That absence is not an interrupt count
and does not prove that no IRQ arrived during the 2.568 s control wait.

The source trace gives the next single-variable test. Downstream defines
`HW_OOB=1` and requests `IORESOURCE_IRQ_HIGHLEVEL`. brcmfmac also describes its
OOB path as level-triggered. The M7 DTS used `IRQ_TYPE_EDGE_FALLING`, which makes
`pm8xxx_irq_set_type()` enable only the falling edge. brcmfmac consequently
writes `SEPINT=0x03`, with active-low polarity. Probe 90 confirms that read-back.

Commit `74bb395f0` changes only the M7 host-wake type to `IRQ_TYPE_LEVEL_HIGH`.
This selects the PMIC rising-level source and makes brcmfmac write `SEPINT=0x07`.
It leaves the GPIO pull, SDIO clock, bus width, firmware and NVRAM unchanged. The
PMIC's `handle_level_irq` path is compatible with this source because its
mask/ack operation latches and clears the event before dispatch.

Probe 91 packages that DTB with the unchanged Probe 90 kernel payload. Its
`boot.img` SHA-256 is
`30cca25340f9e1a2d4da4d6cf2c9d5a74b641d12a64055cfe5a3cb8d248bdf74`, its
`zImage-dtb` SHA-256 is
`029770f5074988c04badcdaeda46f146a1fe9620ce5589488d2c305cde9fe8ee`, and its
DTB SHA-256 is
`904b2822ea863d52c80fe4084d64d6779c143ca36c4866d0533f2b68c71fc7f8`. The
packaged firmware and p6 NVRAM match the confirmed Probe 90 hashes. The kernel
release remains `7.1.0-g17664778f3fa-dirty` because only the DTB changed.

Run `20261127T155624Z` flashed only `boot` through the lease and product guard,
then rebooted successfully. The initial probe was too early; a later read-only
probe at 186.38 s captured the complete trace. `SEPINT=0x07` proves that the
active-high selection reached the chip. The control wait still ended with
`condition=0`, `pending=0`, `rxlen=0`, `oob_line=0`, `intrcount=0` and
`bus_preinit ret=-110`. A complete live probe reports `M7_WLAN_PRESENT=no`.

### 2026-11-27: Probe 92 removes the host-wake pull

Commit `c92801c4f` adds only `bias-disable` to PM8921 GPIO 38. Probe 92 reuses the
Probe 91 kernel payload and the confirmed firmware and p6 NVRAM. Its `boot.img`
SHA-256 is
`21383c2bba5f20a56c1bb6b5b0bc690a2a37dddc66dcb41e58e96c851f381096`.

Run `20261127T160424Z` again used the guarded `boot`-only flash path. The complete
late probe at 102.38 s confirms `gpio38: in normal VIN2 no pull`. The chip still
reports `SEPINT=0x07`, but `oob_line=0`, `intrcount=0`, `rxlen=0` and
`bus_preinit ret=-110`. The complete live probe reports `M7_WLAN_PRESENT=no`.
The pull-down is therefore not the cause of the missing OOB interrupt.

Both Probes 91 and 92 leave `intstatus=0x208000c0`, `hostintmask=0x200000f0`,
`tohostmailbox=4` and `tohostdata=0x00040008` at the timeout. Response-side data
is pending, but no host interrupt consumes it. Probe 93 will remove only the OOB
interrupt entry so the MMC core polls `SDIO_CCCR_INTx`. If that consumes the
pending status, the fault is in OOB delivery rather than the SDIO control frame.

Probe 93 reuses the same kernel, firmware, p6 NVRAM, 400 kHz clock, 1-bit bus and
GPIO configuration. Its `boot.img` SHA-256 is
`70ce4cce4b547282c1ded1406e41aa4a5b155f05b2071b4038069cdb49dc929f`.
An attempted automatic `reboot-bootloader` transition from Probe 92 enumerated
as Qualcomm `QHSUSB_DLOAD` instead of Fastboot. No EDL write was attempted. A
physical power cycle and manual Fastboot selection restored the guarded path.

Run `20261127T162002Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. The first capture returned before brcmfmac finished, so it
did not count as validation. A later read-only capture at 114.86 s completed the
live probe and the full dmesg block. It reports `M7_WLAN_PRESENT=yes` and
`M7_WLAN_STATE=down`.

The trace now shows `irq_register_enter oob=0`. The first control response arrives
in about 4 ms, `bus_preinit ret=0`, and `attach_done err=0`. This proves that the
firmware control path works. The QCOM MMCI variant does not advertise in-band
SDIO IRQ support, so the MMC core polls `SDIO_CCCR_INTx` and dispatches the SDIO
function handler. OOB delivery remains broken on this board, but polling is a
working fallback.

### 2026-11-27: Probe 94 fails at 1 MHz

Probe 94 changes only `max-frequency` from 400 kHz to 1 MHz. The kernel payload,
firmware, p6 NVRAM and extracted initramfs contents are identical to Probe 93.
Its `boot.img` SHA-256 is
`edaf2ffd3da2815a20e513e7cd91f76e65ca6325405c8eff2106b2a138cd909f`.

Run `20261127T165849Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted successfully. The complete late probe at 80.97 s reports
`M7_WLAN_PRESENT=no`. The full dmesg block shows that SDCC3 still enumerates the
card, but all brcmfmac SDIO functions fail with `-84` before firmware download.
No firmware or control-frame trace runs. This isolates an early SDIO transfer
failure at 1 MHz. The DTS returns to the proven 400 kHz setting; Probe 95 will
test 500 kHz as the next single-variable clock step.

### 2026-11-27: Probe 95 fails at 500 kHz

Probe 95 changes only `max-frequency` from 400 kHz to 500 kHz. The kernel payload,
firmware, p6 NVRAM and extracted initramfs contents are identical to Probe 93.
Its `boot.img` SHA-256 is
`6dd145cd9316e230bafee664edfd992e75187245ece7d1b703f2ed7b4d9ad58e`.

Run `20261127T172904Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. The complete late probe at 78.05 s reports
`M7_WLAN_PRESENT=no`. SDCC3 still creates the SDIO card, but Functions 1, 2 and 3
all fail with `-84` at 0.748 s. No firmware or control-frame trace runs. This is
the same early failure as Probe 94, now at 500 kHz.

The DTS returns to the proven 400 kHz setting. Probe 96 will test 450 kHz to
narrow the clock boundary without changing bus width, transfer mode or pins.

### 2026-11-27: Probe 96 fails at 450 kHz

Probe 96 changes only `max-frequency` from 400 kHz to 450 kHz. The kernel payload,
firmware, p6 NVRAM and extracted initramfs contents are identical to Probe 93.
Its `boot.img` SHA-256 is
`1039079242ff8687603cf12622aad54ee466ab135576b0e0d26856ec1ca4759e`.

Run `20261127T173748Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. The complete late probe at 83.39 s reports
`M7_WLAN_PRESENT=no`. SDCC3 again creates the card, but Functions 1, 2 and 3 all
fail with `-84` at 0.835 s. No firmware or control-frame trace runs.

Three clock points now fail with the same early error: 450 kHz, 500 kHz and
1 MHz. Another clock-only run would not identify the failing transfer. The DTS
returns to 400 kHz. Probe 97 will keep 450 kHz and add temporary MMCI command and
data error logs to distinguish command CRC, data CRC and timeout paths. The
instrumentation will be removed after the trace is captured.

### 2026-11-27: Probe 97 identifies 16 MHz clock rounding

Probe 97 keeps 450 kHz in the DTS and adds temporary MMCI command, data and IOS
error logs. Firmware, p6 NVRAM and extracted initramfs contents remain identical
to Probe 93. Its `boot.img` SHA-256 is
`168a5b3aa2480f82c368f5f1a2e0e479c78bac9bb174d95e89ec7a72843fd7ea`.

Run `20261127T180408Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. The complete late probe at 75.00 s reports
`M7_WLAN_PRESENT=no`. SDCC3 first enumerates at 400 kHz. When the MMC core raises
the clock to the requested 450 kHz, the trace reports
`M7DBG ios clock=450000 actual=16000000 mclk=16000000`. The next CMD52 to F1
fails with `status=0x00000001`, the command CRC bit, and Functions 1, 2 and 3
return `-84`.

The MSM8960 SDC table has 400 kHz and 16 MHz but no entry between them.
`qcom_find_freq()` selects the first entry at or above the request, so Probes 94,
95 and 96 all ran at 16 MHz. They did not measure 1 MHz, 500 kHz or 450 kHz.

### 2026-11-27: Probe 98 reaches WLAN at 450 kHz

Commit `4eb6d13b9` adds exact 450 kHz, 500 kHz and 1 MHz entries to the shared
MSM8960 SDC clock table. A new source-table regression test checks selection,
rate arithmetic, ordering and counter widths. Probe 98 changes only the DTS to
450 kHz and keeps the temporary MMCI instrumentation. Its `boot.img` SHA-256 is
`e7517e7db83097886729aba1b00834174fa58d40c347157b1a3a9fabbc2cef04`.

Run `20261127T181819Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. The early probe at 2.37 s is not validation because firmware
download is still running. The trace confirms
`clock=450000 actual=450000 mclk=450000`, then completes firmware at 18.508 s,
p6 NVRAM at 18.532 s, CR4 activation and all control exchanges. A complete late
live probe at 52.74 s reports `M7_WLAN_PRESENT=yes` and `M7_WLAN_STATE=down`.
The complete dmesg block has no command CRC or data error. One CMD52 timeout
appears at 19.812 s after `attach_done`, during SDIO interrupt polling, without
preventing initialization.

The early `-84` failures were a clock-table rounding bug, not a BCM4335 limit at
450 kHz. The command and data debug logs are removed. The IOS clock log remains
temporarily for the 500 kHz and 1 MHz steps.

### 2026-11-27: Probe 99 reaches WLAN at the requested 500 kHz setting

Probe 99 changes only the DTS from 450 kHz to 500 kHz. Firmware, p6 NVRAM and
extracted initramfs contents remain identical to Probe 93. Its `boot.img` SHA-256
is `f9556b4374f11e5beed7203b53cc5a5b91c95a0c4d8f4c688b42d4dd31857bdc`.

Run `20261127T183711Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. Firmware completes at 16.906 s, p6 NVRAM at 16.928 s and
brcmfmac attachment at 18.243 s without `-84`. The complete late probe at
153.25 s reports `M7_WLAN_PRESENT=yes` and `M7_WLAN_STATE=down`.

The temporary IOS log still checked MMC index 0. SDCC3 is `mmc1` in this run, so
the trace contains no SDCC3 clock line. This run proves initialization but does
not prove the actual 500 kHz rate. Probe 100 corrects the temporary filter and
repeats the same rate.

### 2026-11-27: Probe 100 validates an actual 500 kHz clock

Probe 100 changes only the temporary IOS log filter from MMC index 0 to physical
address `0x12180000`. The DTS stays at 500 kHz, and firmware, p6 NVRAM and
extracted initramfs contents remain unchanged. Its `boot.img` SHA-256 is
`f1d942e88c1149ea19a97aa4f58e3d281d4bb3bc703be897e67db47fc7899494`.

Run `20261127T184621Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. SDCC3 first enumerates at 400 kHz, then reports
`clock=500000 actual=500000 mclk=500000 width=0 timing=0`. Firmware completes at
16.870 s, p6 NVRAM at 16.892 s, CR4 starts and `attach_done` follows at 18.053 s.
The complete late probe at 49.23 s reports `M7_WLAN_PRESENT=yes` and
`M7_WLAN_STATE=down`. The single complete dmesg block has 735 lines and contains
no SDCC3 command, data or timeout error.

### 2026-11-27: Probe 101 validates an actual 1 MHz clock

Probe 101 changes only the DTS from 500 kHz to 1 MHz. The temporary physical-
address IOS log, firmware, p6 NVRAM and extracted initramfs contents remain
unchanged. Its `boot.img` SHA-256 is
`a87375df1ea68d25d4c5530c5d4fa29d5566dbfb9ae6e7b8ab85e8463b23d487`.

Run `20261127T185319Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. After 400 kHz enumeration, SDCC3 reports
`clock=1000000 actual=1000000 mclk=1000000 width=0 timing=0`. Firmware completes
at 9.385 s, p6 NVRAM at 9.396 s, CR4 starts and `attach_done` follows at 10.536 s.
The complete late probe at 78.38 s reports `M7_WLAN_PRESENT=yes` and
`M7_WLAN_STATE=down`. The single complete dmesg block has 726 lines and contains
no SDCC3 command, data or timeout error.

### 2026-11-27: Probe 102 confirms the clean 1 MHz image

Probe 102 removes the temporary `M7DBG` IOS log from MMCI and keeps the 1 MHz
DTS. Firmware, p6 NVRAM and extracted initramfs contents remain unchanged. The
built kernel contains no `M7DBG` string. Its `boot.img` SHA-256 is
`a9cc01651ed26d144f1d1d1695ca79b52f0254ec26c083371efcee68538a5324`.

Run `20261127T190159Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. Firmware completes at 9.376 s, p6 NVRAM at 9.388 s and
`attach_done` at 10.532 s. The complete late probe at 52.40 s reports
`M7_WLAN_PRESENT=yes` and `M7_WLAN_STATE=down`. The single complete dmesg block
has 715 lines, zero `M7DBG` lines and no SDCC3 command, data or timeout error.

### 2026-11-27: Probe 103 keeps the 1-bit SDIO bus

Probe 103 changes only the DTS bus width from 1 bit to 4 bits. The clock stays at
1 MHz, and firmware, p6 NVRAM and extracted initramfs contents remain unchanged.
Its `boot.img` SHA-256 is
`2c288675f9366172e2778d5e63588d53e1c656aefc5c799ed702551ce1f73b11`.

Run `20261127T191135Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. The complete late probe at 53.28 s reports
`M7_WLAN_PRESENT=yes` and `M7_WLAN_STATE=down`. A read of `MMCICLOCK` at physical
address `0x12180000` returns `0x00000001`; bits 10:9 are zero, so the controller
still uses 1 bit. The complete dmesg block has 715 lines and no SDCC3 command,
data or timeout error.

The two early `mmc1: switch to bus width ... failed` messages belong to eMMC at
`0x12400000`. In this run SDCC3 is `mmc0` at `0x12180000`; host numbering is not
stable. `sdio_enable_wide()` skips the width change without an error when the
host lacks 4-bit capability or when CCCR advertises low speed without 4-bit
block mode. The DTS enables host 4-bit capability, and SDIO initialization
completes without an error while the controller remains at 1 bit. The remaining
path is the BCM4335 CCCR capability check. This matches the earlier 2026-11-26
4-bit failure. The DTS returns to the proven 1-bit setting.

### 2026-11-27: Probe 104 validates SD high-speed timing

Probe 104 changes only the DTS from deleting `cap-sd-highspeed` to enabling it.
The clock stays at 1 MHz, the bus stays at 1 bit, and firmware, p6 NVRAM and
extracted initramfs contents remain unchanged. Its `boot.img` SHA-256 is
`e6d7d15710ef68a03fea28ceb88e6f16231e83bec25d9ca23c95dc0e2f9ae327`.

Run `20261127T192434Z` verified `product: m7_ul`, flashed only `boot` through the
lease, and rebooted. SDCC3 is `mmc0` at `0x12180000` and reports
`new high speed SDIO card at address 0001`. Firmware completes at 9.342 s, p6
NVRAM at 9.354 s, CR4 starts and `attach_done` follows at 10.491 s. The complete
late probe at 54.09 s reports `M7_WLAN_PRESENT=yes` and `M7_WLAN_STATE=down`.
A read of `MMCICLOCK` returns `0x00000001`, so the controller still uses 1 bit.
The complete dmesg block has 737 lines and no SDCC3 command, data or timeout
error. The early `mmc1` hardware-reset error belongs to eMMC at `0x12400000`.

### 2026-11-27: Optional WLAN tools build reproducibly

The diagnostic image can now carry static ARMv7 `wpa_supplicant` 2.11,
`wpa_cli` and `iw` 5.19. `tools/m7/build-wifi-tools.sh` builds them in a pinned
Debian bookworm container from SHA-256-pinned source archives. Two consecutive
builds produced identical binaries:

- `iw`: `4a1cc0c4a91ecf162a0f142e06cf4094daffc7a7d188530cdd3f1174dfbd61cf`
- `wpa_cli`: `9e02de817364eefe821d6d48597956f2573b3cb3018f5b207da72266e26adff9`
- `wpa_supplicant`: `69628963f4e1039bc4699b52487784c0057b08b21921dab86407a350131abb5d`

`tools/m7/wifi_tools.py` rejects missing, non-ARM, non-executable and
dynamically linked binaries before packaging. It installs a supplied WPA
configuration as mode-0600 `/etc/wpa_supplicant.conf`; the build manifest records
only its presence, never its path, hash or contents. Credential-bearing builds
are accepted only outside the checkout or under `build/`.

The initramfs also exposes the BusyBox `ip`, `ifconfig`, `route`, `udhcpc`,
`ping`, `wget` and `nc` applets, and it ships
`/usr/share/udhcpc/default.script` so a `udhcpc` lease applies the address,
the default route and `resolv.conf`. No association was attempted at that point.

### 2026-11-27: Probe 105 scans from the clean tools build

Probe 105 builds from clean commit `1a9dcb0ed` with the validated 1 MHz, 1-bit,
high-speed DTS, the diagnostic reboot and the watchdog pet. The image is
15,122,432 bytes with SHA-256
`1066f4c2bdd24014de60d6e968153c1aed8266a8616211d112a1c5e62f5137f0`.

- The guarded flash of `boot` and the following reboot returned `OKAY`.
- A complete late `M7_HOST_PROBE` at 97.86 s reports `M7_WLAN_PRESENT=yes`,
  `M7_SDCC3_PRESENT=yes` and `M7_WLAN_STATE=down`.
- brcmfmac attach completes at 10.43 s with `attach_done err=0`.
- `ip link set wlan0 up` returns 0, and `iw dev wlan0 info` reports a managed
  interface on channel 1. Netlink works over the polling SDIO path.
- `iw dev wlan0 scan` returns three BSS on 2.4 GHz and 5 GHz (channel 116).
- After the scan the data path logs two `brcmf_sdio_hdparse: HW header checksum
  error` lines; the driver terminates those frames and keeps running.
- Association and DHCP remain untested because the image carries no credentials.

The scan output stays outside the repository because it contains neighbouring
SSIDs and device addresses.

### 2026-11-27: Probe 106 associates and reaches the network

Probe 106 uses the same kernel and DTB as Probe 105; only the initramfs adds a
credential-bearing `/etc/wpa_supplicant.conf` built from the host's existing
NetworkManager profile outside the repository. The image is 15,122,432 bytes
with SHA-256
`b4499394bc5f004055dac7720895ddfdf7f09226069ea13acc20934c21d4fc6f`, and the
manifest records only `wpa_supplicant_config: true`.

- The guarded flash of `boot` and the following reboot returned `OKAY`.
- A complete late `M7_HOST_PROBE` at 101.43 s reports `M7_WLAN_PRESENT=yes`.
- `wpa_supplicant` 2.11 associates and reports `wpa_state=COMPLETED`,
  `key_mgmt=WPA2-PSK` and `pairwise_cipher=CCMP` on channel 1.
- `udhcpc` obtains a lease, sets the address and the default route, and writes
  `resolv.conf` from the lease.
- `ping` reaches the gateway and the internet with 0 % loss, and `wget`
  fetches a page over HTTP.
- The SDIO receive path logs 8 `HW header checksum error` lines over the run;
  the driver terminates or aborts those frames and keeps running.
- After a long transfer burst the first ARP resolution failed. A
  `wpa_cli reassociate` restored the link and 4/4 pings and `wget` succeeded
  again, so the failure is recoverable rather than fatal.
- `iw dev wlan0 link` reports 1.0 Mbit/s rates at -71 dBm.

### 2026-11-27: Probes 107 and 108 locate the receive corruption

Probe 107 adds a probe-only trace to `brcmf_sdio_hdparse` that logs the raw
header bytes and the live host state whenever the SDPCM header check fails.
Probe 108 adds `M7_MMC_TRACE` to `mmci_start_data` to record whether each SDIO
transfer used DMA or PIO.

- Probe 107 returned `OKAY` from flash and reboot. A scan produced two bad
  headers. The first carried `raw=86 7a 88 52` with `clock=1000000 width=0`.
  Those bytes are the device MAC `84:7a:88:52:93:56` shifted by one, so the
  read returns a stale buffer offset by a byte, not a device fault.
- Probe 108 returned `OKAY` from flash and reboot. Every SDIO transfer logged
  `clock=1000000 width=0`. The `dma=yes`/`dma=no` pair per transfer shows
  `mmci_dma_start` failing and every transfer falling back to PIO. A scan
  produced three bad headers, all at 1 MHz and one bit, with the first again
  carrying the MAC bytes and `rxhdr` far ahead of `rxdata`.

The receive corruption is therefore a PIO FIFO alignment problem at 1 MHz byte
mode, not firmware, NVRAM or the regulatory database. The recoverable checksum
errors and the post-burst stall that needed a reassociate share this cause.

### 2026-11-27: DMA is disabled by design for these transfers

Reading the running device's `/sys/kernel/debug/dmaengine/summary` shows the BAM
channels are assigned (`dma0chan1 = 12180000.mmc:rx`, `dma0chan2 = tx`), so
`use_dma` is true. The DMA start still fails because
`_mmci_dmae_prep_data` returns `-EINVAL` for any transfer not larger than the
variant FIFO size:

```c
/* If less than or equal to the fifo size, don't bother with DMA */
if (data->blksz * data->blocks <= variant->fifosize)
    return -EINVAL;
```

Every SDIO transfer at 1 MHz is 4 to 32 bytes, far below the 64-byte FIFO, so
DMA never engages and PIO is the intended path. The `dma=yes`/`dma=no` trace
pair therefore labels the PIO fallback, not a recoverable DMA fault. Fixing the
receive path means fixing PIO, not enabling DMA.

The bad header `86 7a 88 52` is the device MAC `84:7a:88:52:93:56` with bit 1
set in the first byte, i.e. the tail of a previous frame that the FIFO still
held. With `rxhdr` far ahead of `rxdata`, most header reads return stale FIFO
contents instead of a real header. The next focused experiment is a PIO
FIFO-drain check at the frame boundary, not a clock or DMA change.

### 2026-11-28: Probe 109 disproves the FIFO-drain theory

Probe 109 logs `MMCIFIFOCNT` after every PIO read and at every SDIO DATAEND.

- All 267 `pio_read` calls end with `fifocnt=0`, and no `dataend` shows a FIFO
  remainder. The PIO path drains cleanly; there is no stale tail.
- A scan triggers six short reads (`got=4 remain=12/8/4`) at 122 to 125 s. Their
  status `0x004c2c00` has `RXFIFOEMPTY` (bit 19) and `RXACTIVE` (bit 13) but
  not `RXDATAAVLBL` (bit 21). Normal reads carry `RXDATAAVLBL` (`0x0066a400`).
- So the FIFO is empty, not stale: at 1 MHz the card delivers data slowly enough
  that `RXDATAAVLBL` drops between words while the frame is still active on the
  bus, and the PIO loop exits with `remain > 0` before the rest arrives.

The corruption is therefore a clock-too-slow delivery race at 1 MHz, not a PIO
drain bug and not DMA. The `86 7a 88 52` bytes are genuinely in the FIFO and
read out cleanly; they are a frame the host sampled mid-delivery. The next
experiment is a higher SDCC3 clock, which was always a separate open test.

### Probes 124-: command-mode frames reach DSI (module bisection)

Method: the base image stays flashed; only `msm.ko` is rebuilt, uploaded over
the ACM shell and loaded with diagnostic parameters (`m7_blt*`, `m7_kick`,
`m7_dsi_no_te`, `m7_blt_map`). A hard hang is recovered without a key press by
killing the init's watchdog pet loop (HBOOT's watchdog bites after ~30 s).

Findings, in the order they were established:

1. **MDP4 command mode needs more than the video path.** DSI stream select
   (`0xa0=0x10`, `0xa4=0`), no `DSI_ENABLE`, an overlay kick per flush
   (`OVLP0_KICK`), `OVERLAY0_DONE` -> `DMA_P_KICK`, and the overlay output in a
   BLT buffer that DMA_P reads (downstream `mdp4_overlay_dsi_cmd.c`).
2. **The stall was the IOMMU, not DSI or TE.** Earlier hypotheses (TE bit in
   `DSI_TRIG_CTRL`, missing `0x35` TE-on, vsync clock/GPIO) were each tested and
   changed nothing; `m7_dsi_no_te=1` and `mdp_vsync_clk` enabled still left
   `DISP_STATUS=4`. The decisive read was ctx0 of `mdp_port0`:
   `FSR=0x40000006 FAR=0xE0400000`, i.e. a translation fault exactly at the end
   of the mapped window. Both engines go through the MDP IOMMU, a context fault
   stalls the access (`CFCFG=1`) and the overlay/DMA never completes. A physical
   address as BLT base is therefore wrong: the buffer must sit at a mapped IOVA.
3. **Register offsets of `msm_iommu`:** context bank N is at `base + (N << 12)`
   (`SCTLR 0x0, TTBR0 0x10, FSR 0x20, FAR 0x28, FSYNR0 0x2c`); the global block
   is at `base + 0xFF000` (`M2VCBR_N`) and `0xFFF80` (`CR, EAR, ESR, ESYNR0/1`).
   Earlier dumps at `+0x1000`/`+0x4c` read ctx1 and an unrelated register.
4. **First flip never completed.** The first atomic flush runs before the
   encoder calls `mdp4_crtc_set_intf()`, so `cmd_mode` is still false and no
   kick happens; the flip only finished after the 10 s `flip_done` timeout forced
   another commit. `mdp4_crtc_set_intf()` now kicks once after setting up the
   buffer. Result: `OVERLAY_DONE` and `DMA_P_DONE` at the first commit, no
   `vblank time out`, no `flip_done` timeout, `FSR=0`, `DISP_STATUS=0`.

Working configuration for the test: two 4 MB physically contiguous chunks,
`iommu_map()`ed back to back at IOVA `0xe0000000` (1 MB sections), full
1080x1920 ROI.

Open: the GEM-backed buffer (`msm_gem_kernel_new`, 4 KB pages, IOVA
`0x7fd000`) still hangs the bus as soon as the overlay writes more than a few
pages, although a read of the page tables shows complete, valid L1/L2 entries.
Until that is understood the sections workaround stays in as a diagnostic
(`m7_blt_phys`, `m7_blt_map`). The panel is still dark: the backlight is off
(GPIO 86 low, PWM revision read returns `-6`), so visible output is not proven.

### Probe 124 result: first MDP pixels on the physical panel

The command-mode frames of the MDP now reach the panel; verified by eye.

Isolation steps, in order:

1. Backlight: `BL_HW_EN` (TLMM 86, devmem `0x801564 = 0x2`) plus the vendor
   PWM IC sequence (`0x50=02 01=09 02=78 05=14 00=04`, then `03=ff`, revision 2
   at register `0x1f`) turns the backlight on. It is lost on every cold boot.
2. MDP frames showed white colour noise (the panel's undefined GRAM), with
   `DMA_P_DONE` firing and no DSI `CMD_MDP_DONE`; `DSI_CMD_DMA_CTRL` low-power
   bit and `PACK_ALIGN_MSB` made no difference.
3. A diagnostic `m7_dcs` parameter in `panel-htc-m7ul` talks to the panel over
   the software DSI DMA path: `get_power_mode` = `0x1c`, `get_pixel_format` =
   `0x77` (the panel is up); `0x23` (all pixels on) gave no white; a DCS
   `write_memory_start/continue` fill (1920 long writes) showed red/green/blue
   thirds. So panel, lanes and backlight were fine; only the MDP stream was lost.
4. The fill had first set column/page address (`0x2a`/`0x2b`). Kicking the MDP
   DMA afterwards painted the BLT buffer on the panel (white above the 4 MB
   chunk, black below). The panel has no valid write window after reset and
   drops the stream until it gets one.

Fix: `m7ul_panel_enable()` sets column `0..1079` and page `0..1919` before
display-on. Confirmed from a cold boot without the software fill.

Still open: the GEM-backed BLT buffer, backlight/PWM in the panel driver
(currently by hand), TE (`0x35`), cleanup of the `m7_*` diagnostics.

### Probe 124 result: backlight from the panel driver

`m7ul_panel_enable()` now raises BL_HW_EN, reads the PWM IC revision (2) and
writes HTC's revision >= 2 sequence (`50=02 01=09 02=78 05=14 00=04`, 12 ms,
`03=ff`); older revisions use HTC's other table (untested). The pin has to go
high first: before that the revision read fails with -ENXIO. From a cold boot
the registers read back as the vendor values (`io86=0x3 r00=04 r03=ff r50=02`).

### Probe 124 result: software vblank for command mode

fbcon's damage worker waits one vblank after every update. A command-mode
panel has no scanout clock, so DMA_P_DONE only follows a kick and the wait
timed out every second (`vblank wait timed out on crtc 0`, a WARN each time).

`mdp4_crtc` now keeps a refresh loop: while the drm vblank refcount is held,
each DMA_P_DONE schedules the next kick 16 ms later (one frame in flight at a
time; a kick during a frame is replayed after its DONE, a lost DONE blocks
for at most 100 ms). Result from a cold boot: 0 vblank timeouts, 0 warnings,
579 DONE interrupts in the first 30 s, and the DSI interrupt counter moves
(588, it stayed at 4 before) because `CMD_MDP_DONE` now arrives.

Without TE (`0x35`) the loop is not synchronised to the panel's refresh;
that is the next thing to add.

### Probe 124 result: diagnostics folded into the driver

The `m7_blt*`, `m7_kick`, `m7_early_kick` and `m7_vsync_clk` parameters and the
per-frame `pr_emerg` lines are gone. The command-mode path is now fixed:
the overlay blends into two 4 MiB chunks that `mdp4_crtc_alloc_blt()` maps back
to back at IOVA `0xe0000000` in the MDP IOMMU (4 KiB GEM pages still hang the
bus on a full-frame overlay write), the DMA engine reads the same address, and
the overlay size is the full mode. `m7_dsi_no_te` stays as a module parameter
but now defaults to "no TE" until `0x35` is verified on the panel.

Cold boot with no `m7_*` parameter: 0 vblank timeouts, 0 warnings, no IOMMU
fault, `DMA_P` source `0xE0000000`, DSI interrupt counter 588 -> 628 in 2 s.
Not yet seen on the panel: a real fbcon/DRM image (the last visual check was
the white/black test buffer).

### Probe 124 result: the overlay writes physical addresses

With the 4 MiB chunks at IOVA `0xe0000000` the panel stayed black although the
backlight was on: the BLT chunks in RAM never changed, while the DMA engine
read from the IOVA without a fault. Forcing an unmapped address into `DMA_P`
raised an IOMMU fault (FSR `0x40000006`), the same into `OVLP0` did not. So the
overlay processor writes `OVLP_BASE` around the IOMMU, as a physical address;
only the DMA engine reads through it. The earlier white/black test worked
because the test wrote the physical chunk by hand.

The BLT buffer is now one contiguous 6 MiB block from `alloc_contig_pages()`
(CMA; `dma_alloc_pages()` fails above order 10), mapped IOVA == PA in the MDP
IOMMU, so one address is right for both paths. Cold boot: `OVLP_BASE` and
`DMA_P` source both `0x84000000`; after filling `/dev/fb0` the top third of the
buffer is `0xFFFFFFFF`, the rest zero; 0 warnings, 0 vblank timeouts, no fault,
DSI interrupts keep counting. Visual check on the panel: the top third of
the screen is white, the rest black, as filled through `/dev/fb0`. The
fbdev -> overlay -> BLT -> DMA -> DSI -> panel path works.

The ACM helpers (`put.py`, `ser.py`, `recycle.sh`, `stage.sh`, `run.sh`,
`pstore.py`, `dload.py`) now live in `tools/m7/acm/`.

### fbdev flag and colour test

`msm_fbdev` now sets `FBINFO_VIRTFB`; the `fb0: ... not in virtual address
space` warning on every write is gone (0 hits after a cold boot). The fbdev is
32 bpp, 1080x1920, stride 4352 bytes (32 bytes of padding per line, so test
images must be written with that stride).

Colour test written through `/dev/fb0`, four bands of 480 lines, top to bottom:
red full width; green left half; blue left third; white right third. Expected
on the panel: red/green/blue/white in that order, the partial bands at the left
(green) and left (blue) and right (white) edge. Result from the user: the panel shows exactly this, colours, orientation and stride are right.

fbcon text: after clearing the framebuffer and writing 20 lines to `/dev/tty0`,
`/dev/fb0` holds about 100 KB of non-zero bytes (0 before), so the console
draws through the same path. The user sees the text on the panel. The 8x16
font is small on 1080x1920, so `m7_defconfig` now builds Terminus 16x32, which
`get_default_font()` prefers on this resolution (Probe 124, together with the
PS_HOLD restart handler that Probe 123 did not contain).

### Probe 124 result: the PS_HOLD restart still ends in download mode

Probe 124 (`988277001`: `POWER_RESET_SYSCON`, the `syscon-reboot` node on
PS_HOLD `0x800820`, Terminus 16x32) flashed cleanly and booted
(`7.1.0-g9882770013ec`, ACM shell up). `reboot -f` from the ACM shell ended in
`05c6:9008` within 3 s and stayed there; no ACM, no HBOOT, no Pstore.

So a PS_HOLD de-assert (PMIC power cycle) is no better than the warm reset
before it: the boot ROM enters Qualcomm download mode instead of loading HBOOT.
The watchdog bite is the only reset found that returns to the flashed image
(`tools/m7/acm/recycle.sh` kills the pet loop). Do not use `reboot` as a bench
step; keep the recycle trick. The restart handler stays in the tree because it
is the right mainline description of the hardware, but nothing may depend on it.

### Probe 124: console font

With the Probe 124 modules loaded on a cold boot, fbcon reports `switching to
colour frame buffer device 67x60`, which is 1080/16 by 1920/32: Terminus 16x32
is in use. 0 warnings, 0 oopses, 0 vblank timeouts. Five test lines were
written to `/dev/tty0`; the visual check of the larger text is with the user.

### Probe 125 result: a reserved no-map BLT region

Probe 125 flashed at commit `d35d660fd97f` and booted
(`7.1.0-gd35d660fd97f`). After loading the modules, `OVLP_BASE` and the DMA_P
source are both `0x8a000000`. `/proc/iomem` shows System RAM ending at
`0x89ffffff` and resuming at `0x8a600000`: exactly the 6 MiB no-map region.
`CmaFree` is 65144 of 65536 kB, so the BLT buffer is not consuming CMA.
The colour test written through `/dev/fb0` appears exactly as expected
(red, green-left, blue-left-third, white-right-third); 0 warnings, 0 vblank
timeouts, no IOMMU fault. The reserved region replaces the fragile CMA path;
CMA remains the fallback when no memory-region is present.

### Probe 126 result: background display autoload

Probe 126 (`5015d3abbf66`, `M7_AUTOLOAD_DISPLAY=1`) flashed and booted. The
initramfs reported the autoload request, started `m7-modules-load` in the
background after `M7_READY`, and `/dev/fb0` existed without a manual
`stage.sh`. A corrected late host probe reports `M7_DISPLAY_PRESENT=yes`,
`M7_DISPLAY_AUTOLOAD=yes`, framebuffer size `1080,1920`, and
`M7_WLAN_PRESENT=yes` (interface state `down`, as before association). The
user confirmed the physical panel shows the expected four-band colour test
after the automatic load, with no manual module step.

The first Probe 126 bench capture was invalid: a USB switch assigned
`/dev/ttyACM0` to an NVIDIA/Tegra device while the M7 was `/dev/ttyACM1`.
The runner chose the newest ACM node and captured the wrong shell. No flash
or reboot was sent to that device; only read-only probe commands reached it.
The ACM helpers now select the M7 by udev (`Gadget_Serial_v2.4` plus
`_with_ci_hdrc_msm_`), reject ambiguous matches, and verify
`HTC One M7 (m7ul)` from `/proc/device-tree/model` before shell commands.
The late probe also supports `--require-display` / `M7_REQUIRE_DISPLAY=1`.

The identity-aware `recycle.sh` also passed: it selected the M7, stopped the
pet loop, waited for disconnect/reconnect without a key press, and the phone
came back as `/dev/ttyACM0` after the switch changed the numbering. The first
post-recycle capture hit a transient `EAGAIN` on write; `capture_serial.py` now
treats it as retryable. The next live probe reports ready, display, WLAN,
autoload and framebuffer size all good.

## Current result

The port boots Mainline Linux to a USB CDC ACM shell, detects eMMC, preserves
Pstore across failed boots, returns automatically to TWRP and runs the
Synaptics touchscreen. BCM4335 Function 1, firmware download, confirmed p6 NVRAM
and CR4 startup work. Probe 93 completes brcmfmac initialization over MMC SDIO
interrupt polling and a complete live `M7_HOST_PROBE` reports
`M7_WLAN_PRESENT=yes`. The interface remains down. Optional static
`wpa_supplicant`, `wpa_cli` and `iw` are packaged reproducibly, and Probe 105
scans three BSS on 2.4 GHz and 5 GHz from the live shell. Probe 106 associates
over WPA2-PSK, gets a DHCP lease and reaches the internet with ping and wget;
the SDIO receive path logs recoverable HW header checksum errors. Active-high
OOB and no-pull
tests both failed before polling succeeded, so the remaining OOB fault is in
signal delivery rather than the control frame. The bus now runs at 1 MHz
and 1 bit with SD high-speed timing. Probe 101 proves the actual clock, clean
Probe 102 confirms full WLAN initialization after all temporary `M7DBG` MMCI
logging is removed, Probe 103 shows that offering 4 bits does not change the
controller width, and Probe 104 validates high-speed timing. The DTS keeps the
proven 1-bit bus.

## Validation

- All 43 M7 Python unit tests pass, including the SDC clock-table and WLAN tool
  installer regressions.
- Two independent WLAN tool builds produced identical ARM binaries.
- Shell, Python syntax and `git diff --check` pass.
- The Probe 90 kernel and DTB build passed without warnings.
- The Probe 91, 92 and 93 DTBs compile, and `checkpatch --strict` reports no
  errors, warnings or checks for their source diffs.
- All three probes reuse the byte-identical kernel payload and the confirmed
  firmware and p6 NVRAM contents.
- Hardware validation uses the guarded `boot`-only flash path on HBOOT 1.61.
- Probes 91 and 92 reached the ACM shell, returned `OKAY` from flash and reboot,
  and produced complete dmesg blocks. Both report `M7_WLAN_PRESENT=no`.
- Probe 93 returned `OKAY` from flash and reboot. A later complete live probe and
  dmesg capture report `M7_WLAN_PRESENT=yes`. The early capture before brcmfmac
  completion is not used as validation.
- Probe 94 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture report `M7_WLAN_PRESENT=no` and an early `-84` brcmfmac failure.
- Probe 95 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture report `M7_WLAN_PRESENT=no` and the same early `-84` failure.
- Probe 96 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture report `M7_WLAN_PRESENT=no` and the same early `-84` failure.
- Probe 97 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture show that the requested 450 kHz became 16 MHz and CMD52 failed
  with command CRC.
- Probe 98 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture confirm an actual 450 kHz clock and `M7_WLAN_PRESENT=yes`.
- Probe 99 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture report `M7_WLAN_PRESENT=yes`, but the temporary IOS filter misses
  SDCC3 as `mmc1`, so the run does not prove the actual clock.
- Probe 100 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture confirm an actual 500 kHz clock, no SDCC3 error and
  `M7_WLAN_PRESENT=yes`.
- Probe 101 returned `OKAY` from flash and reboot. Its complete late probe and
  dmesg capture confirm an actual 1 MHz clock, no SDCC3 error and
  `M7_WLAN_PRESENT=yes`.
- Probe 102 returned `OKAY` from flash and reboot with all temporary MMCI
  `M7DBG` logging removed. Its complete late probe and dmesg capture contain no
  `M7DBG` line or SDCC3 error and report `M7_WLAN_PRESENT=yes`.
- Probe 103 returned `OKAY` from flash and reboot with the host offering 4 bits.
  Its complete late probe and dmesg capture report `M7_WLAN_PRESENT=yes` and no
  SDCC3 error. `MMCICLOCK` remains at 1 bit, so 4-bit mode is not accepted.
- Probe 104 returned `OKAY` from flash and reboot with SD high-speed enabled.
  Its complete late probe and dmesg capture report `new high speed SDIO card`,
  `M7_WLAN_PRESENT=yes` and no SDCC3 error. `MMCICLOCK` remains at 1 bit.
- Probe 105 returned `OKAY` from flash and reboot from clean commit
  `1a9dcb0ed`. Its complete late probe reports `M7_WLAN_PRESENT=yes`, and
  `iw dev wlan0 scan` returns three BSS on 2.4 GHz and 5 GHz. The scan adds two
  recovered HW header checksum errors to the data path.
- Probe 106 returned `OKAY` from flash and reboot from clean commit
  `e0a0278de`. A late probe reports `M7_WLAN_PRESENT=yes`, `wpa_supplicant`
  reaches `wpa_state=COMPLETED` over WPA2-PSK, `udhcpc` obtains a lease and
  `ping` and `wget` reach the internet. A post-burst ARP failure recovers after
  `wpa_cli reassociate`.
- Probe 107 returned `OKAY` from flash and reboot from clean commit
  `04749843d`. A scan logged `badhdr raw=86 7a 88 52` at `clock=1000000
  width=0`, the device MAC shifted by one byte.
- Probe 108 returned `OKAY` from flash and reboot from clean commit
  `41e22ade2`. Every SDIO transfer logged `clock=1000000 width=0` and fell back
  to PIO; a scan logged three bad headers, the first again carrying the MAC
  bytes with `rxhdr` far ahead of `rxdata`.
- Probe 109 returned `OKAY` from flash and reboot from clean commit
  `7a1063a5c`. All 267 PIO reads drained to `fifocnt=0` and no DATAEND showed a
  FIFO remainder, disproving the drain theory. A scan produced six short reads
  whose status has `RXFIFOEMPTY` and `RXACTIVE` but not `RXDATAAVLBL`, so the
  frame is still active on the bus when the PIO loop exits at 1 MHz.

## Next steps

1. Test a higher SDCC3 clock. Probe 109 shows the 1 MHz receive corruption is a
   delivery race: `RXDATAAVLBL` drops between words while the frame is still
   active, so the PIO loop exits early. DMA and PIO drain are both ruled out.
2. Keep the FIFO-drain and bad-header traces in place to confirm the higher
   clock removes the short reads.
3. Investigate OOB routing and MMCI SDIO IRQ support after the stable polling
   path is recorded.
4. Continue with display, audio, Bluetooth and modem as separate milestones.

### Display bringup plan (start here next)

Display is the next milestone and needs several kernel rebuilds, so it does not
fit a single fastboot window. The facts gathered from the kernel and the HTC
Android tree:

- The SoC has a mainline-supported MDP4 controller: `mdp:
  display-controller@5100000` with `compatible = "qcom,mdp4"` in
  `qcom-apq8064.dtsi`, and `dsi0`/`dsi0_phy` are present but `disabled`. The
  mainline `drivers/gpu/drm/msm/disp/mdp4/` driver exists, so this is upstream
  display, not a new driver.
- `CONFIG_DRM_MSM` is not set in the defconfig. Enabling it (plus
  `CONFIG_DRM_PANEL`, `CONFIG_BACKLIGHT_*`) is the first build.
- The M7 panel is a JDI/Samsung 1080x1920 MIPI-DSI command-mode panel, 4 data
  lanes, RGB888, 60 Hz. The HTC tree
  `arch/arm/mach-msm/htc/m7/display/mipi_m7_1080p_pt.c` has the timings
  (h_back_porch 27, h_front_porch 38, h_pulse 10, v_back 4, v_front 4,
  v_pulse 2) and `mipi_m7.c` has the DCS init tables.
- A command-mode panel needs a DSI panel driver carrying the exit-sleep and
  gamma init sequences. Mainline has no m7 panel driver yet, so the first probe
  should aim for the panel to at least exit sleep and show a solid fill, not a
  full desktop.

Ordered sub-steps, each its own probe:

1. Enable `CONFIG_DRM_MSM` and friends, build, and confirm the msm DRM device
   probes over the existing DSI/MDP4 nodes without a panel.
2. Add a minimal DSI panel node with the JDI timings and a panel driver that
   sends only exit-sleep, so the panel turns on.
3. Add the full init gamma sequence and a backlight (PM8921 PWM or the panel
   backlight command), then a solid-color test pattern from `/dev/fb0` or
   `modetest`.
4. Only after a stable image, wire the Synaptics touch to the display as a
   separate step.

The panel init tables stay derived from the HTC Android source and are not
committed verbatim; only a minimal mainline-style panel driver is added.

### 2026-11-28: Probe 110 shows DRM_MSM hangs at boot

Step 1 enabled `CONFIG_DRM_MSM=y` and built Probe 110. The kernel reaches the
initramfs init but never brings up `ttyGS0`, and the device ends in a watchdog
reset loop. A second build with `M7_DIAGNOSTIC_REBOOT=0` still loops, so this
is a hard kernel hang, not the init diagnostic reboot. The only change was
`CONFIG_DRM_MSM=y`; the SoC `mdp`/`dsi0` nodes are still `disabled`.

The revert is commit `c770402ae`. Before re-enabling DRM_MSM, the hang must be
isolated to a sub-driver (MDP4 vs DSI vs GPU) with targeted `CONFIG_DRM_MSM_*`
options, offline, without risking the device again. The known-good Probe 109
image was restored to recover the device.

### 2026-11-28: Ramoops pinpoints the DRM_MSM hang to the GPU bind

Probe 111 enabled DRM_MSM with the diagnostic reboot and watchdog pet, then the
watchdog reset preserved the kernel log in Ramoops. Read back over pstore, the
last lines before the hang are:

```
adreno 4300000.gpu: Too many stream IDs for IOMMU master
adreno 4300000.gpu: supply vdd not found, using dummy regulator
adreno 4300000.gpu: [drm:msm_devfreq_init] ERROR Couldn't initialize GPU devfreq
mdp4 5100000.display-controller: failed to load adreno gpu
mdp4 5100000.display-controller: failed to bind 4300000.gpu (ops a3xx_ops): -19
mdp4 5100000.display-controller: adev bind failed: -19
Call trace: msm_iommu_identity_attach -> arm_v7s_free_pgtable (oops)
```

The enabled `adreno-320.2` GPU node has ten `gfx3d` stream IDs and no `vdd`
regulator. The MDP4 display controller tries to bind the GPU, the bind fails
with `-19`, and the cleanup oopses in `msm_iommu_identity_attach`, which the
watchdog turns into a reset loop. The display path does not need the GPU, so the
next probe disables `&gpu` and keeps MDP4/DSI.

### 2026-11-28: Probe 112 exposes an empty component-match crash

Probe 112 was built from clean commit `2572b7b80` with the diagnostic reboot and
watchdog pet enabled. Its `boot.img` is 15,665,152 bytes with SHA-256
`d20b5e90c790644b665ba1faf69afa3ac9a4d3feb5ff2d5c827d5a2b74aa69ed`. Ramoops
shows a dummy `vdd` regulator warning, followed by:

```
Unable to handle kernel NULL pointer dereference at virtual address 00000004
PC is at component_master_add_with_match+0x10/0xf4
LR is at msm_drv_probe+0x150/0x1f4
r0: 00000000 r2: 00000000
```

The regulator warning is incidental. With the GPU disabled and no available
remote endpoint registered as a component, `match` remains NULL. The component
core dereferences that pointer while adding the aggregate master. The fix stays
local to `msm_drv_probe()`: reject an empty match with `-ENODEV` and propagate a
component-match error pointer before calling the core. The generic core API is
unchanged, and a source regression test covers both paths.

### 2026-11-28: Wire the M7 MDP4 controller to DSI0

The M7 downstream display path assigns L2 to DSI VDDA, LVS5 to DSI VDDIO and
LVS7 to PHY VDDIO. It has no separate DSI AVDD consumer; L11 belongs to MHL.
The board DTS therefore connects `mdp_dsi1_out` and `dsi0_in` reciprocally,
enables `dsi0` and `dsi0_phy`, and declares only the supplies used downstream.
AVDD stays unconnected instead of copying another board's rail assignment.

Mainline obtains the DSI host supplies with `devm_regulator_bulk_get_const()`.
That uses `NORMAL_GET`, so under full constraints a missing AVDD receives a
dummy regulator rather than failing the host probe. A dummy-supply diagnostic
is therefore expected for this panel-less probe, but it must not prevent the
MDP4/DSI host from probing. Board tests guard the endpoints, status, supply
assignment, voltage constraints and the disabled GPU.

### 2026-11-28: Probe 113 boots the MDP4/DSI host path

Probe 113 was built from clean commit `7c746fea3`. Its 15,663,104-byte `boot.img`
has SHA-256 `0d03b2adefaa33ba5e604dabeeea0a576e3bef63e48c5c5a93f4933dd4c6e6b6`.
The ARMv7 build completed without compiler warnings or errors, all 50 Python
tests passed, and the compiled DTB verified the reciprocal endpoints, enabled
DSI0/PHY, L2/LVS5/LVS7 supplies, absent AVDD and disabled GPU.

The lease-protected flash wrote only `boot` and rebooted successfully. The ACM
shell was ready at uptime 2.57 seconds and the device remained stable beyond
160 seconds. The first host probe reported `M7_WLAN_PRESENT=no`; live diagnostics
showed `wlan0` and all three SDIO functions bound to `brcmfmac` shortly afterward.
A repeated complete late host probe at uptime 160.76 reported
`M7_WLAN_PRESENT=yes`, so the WLAN criterion is met.

`4700000.dsi`, `4700200.phy` and `5100000.display-controller` are bound to
`msm_dsi`, `msm_dsi_phy` and `mdp4`. There is still no DRM `card*` or
`/sys/kernel/debug/dri/0`: `dsi_bind()` requires a panel or bridge on the DSI
output port, so the panel-less aggregate cannot finish binding. The next probe
adds the minimal JDI panel node and driver; the host/PHY bring-up itself no
longer crashes.

### 2026-11-28: Prepare Probe 114 with the M7 command-mode panel

Probe 114 adds the first panel above the working MDP4/DSI0 host path. The MDP4
encoder now selects `INTF_DSI_CMD` when DSI0 is in command mode and keeps video
mode as the default. A dedicated `htc,m7ul-panel` driver carries the 1080x1920
JDI/Samsung timings, four-lane RGB888 setup, reset, boost, XO pulse and the
minimal DCS sequence. The first sequence sends exit-sleep, waits 120 ms, enables
the DCS brightness block at `0xff`, then sends display-on. Gamma tables remain
out of this probe.

The board uses L2 and LVS5 for the panel, LVS7 for PHY VDDIO, TLMM GPIO 31 for
active-low reset and TLMM GPIO 86 for `BL_HW_EN`. HTC's downstream constants map
positive boost to PM8921 GPIO 37 and negative boost to GPIO 36. The first draft
had those two PMIC pins swapped; the compiled DTB now matches downstream.

The generic LM3630A driver is not used in Probe 114. HTC reads revision register
`0x1f` and programs different boost, current and control values for each PWM IC
revision. Mainline's generic probe writes its own values before the panel has
established the HWEN state. Probe 114 therefore leaves GSBI2 disabled and holds
GPIO 86 low. A revision-aware backlight driver is the next display step after
the DSI command path is proven.

Final validation before the hardware run: 68 Python tests pass, strict
checkpatch reports no errors or warnings, the panel binding example validates,
and both normal and diagnostic DTBs compile. The compiled panel node has the
reciprocal DSI0 endpoint, XO clock, GPIO 31/86, GPIO 37/36 and L2/LVS5 supplies.
GSBI2 and its I2C child stay disabled, and no LM3630A consumer exists. The
binding check still prints existing meta-schema warnings from unrelated
bindings. The new driver and binding now have a MAINTAINERS entry.

The final clean build is `e6141baf1effad630367e60dab3482c6a8b94123`, release
`7.1.0-ge6141baf1eff`. Its 15,663,104-byte `boot.img` has SHA-256
`1b0ad8db314ce7f99e61bae375251e6f9e86d308ba600a4f3d3cf71cf6b8acd3`. The
appended `zImage-dtb` hash is
`5e6d9bb6bb0b93ff293ddefb56357828ae8ab911c5d6011d0b22e5e950b1ba28`, the
selected diagnostic DTB hash is
`1507929161ee860da54c69dac9bf17f0b29f48d98b6b53e64de8e157dc91cbe6`, and the
`vmlinux` hash is
`764a62db7603f32c845de822c7373a9411f49b5e1b2d4cbbc4bdab5562e1798a`.

The build manifest records `source.dirty=false`, the diagnostic DTB,
`M7_DIAGNOSTIC_REBOOT=1` and `M7_WATCHDOG_PET=1`. The packaged firmware hash is
`c30bb8e8e764d910ff1c9e94db7c4492f7d698a024510b614f6d8926e47dd34d`; the p6
NVRAM is installed under the generic Broadcom filename with hash
`4301bbe80d045d89200fecef61ba76e0280441a071a3e1d473483b3f390ec922`.
The static `iw`, `wpa_cli` and `wpa_supplicant` binaries match Probe 113. The
initramfs contains no WPA configuration.

### 2026-11-28: Diagnose Probe 114 and prepare Probe 115

The lease-protected Probe 114 run wrote only `boot` and rebooted, but the phone
never produced serial output. Restoring known-good Probe 109 returned a stable
ACM shell. Reading Pstore directly from that shell recovered the failed boot.

The saved log shows DSI0 bound to MDP4 and `MDP4 version v4.4` at 0.878596. At
0.895967, `msm_kms_init_vm()` failed and DRM reported `failed to load kms`. The
old error path did not print the errno, so the underlying VM failure is still
unknown.

The failure path then destroyed the MDP4 KMS object twice. `mdp4_kms_init()`
called `mdp4_destroy()`, and the DRM core called `msm_drm_kms_uninit()` through
`msm_drm_uninit()`. Pstore records repeated `destroy_workqueue()` warnings and
a NULL-pointer write at address `0x122` in `destroy_workqueue()`. Commit
`d94db5cd9` leaves failed KMS teardown to the DRM core and prints the VM errno.
A source regression test guards both the single-owner cleanup and the new
diagnostic.

The serial monitor also failed on stale ACM nodes and USB disconnect `EIO`.
Commit `d0396bb1b` retries transient open, termios, select, read and flush
errors. Each reconnect clears the old probe acceptance state, so only a fresh,
complete late `M7_HOST_PROBE` can satisfy `M7_REQUIRE_WLAN=1`. The byte count
still covers the whole serial log. Focused tests cover stale nodes, read and
termios `EIO`, final flush `EIO`, non-transient errors and bounded close.

The new capture ran against the restored Probe 109 and returned a complete
host probe, `M7_WLAN_PRESENT=yes`, a complete dmesg block and a clean ACM
close. This confirms the reconnect changes on hardware without changing the
running kernel.

Probe 115 builds from clean commit
`d0396bb1b778f32a57d5950b8050825c20981b80`, release
`7.1.0-gd0396bb1b778`. The 15,665,152-byte `boot.img` has SHA-256
`34ec4e618462fe56f28d058c48b84a05a67e447ee72fe91be6cc79e77862bab6`.
The appended `zImage-dtb` hash is
`47b8d2378837e06fb57183721bbce1cac12bc23848a1147edc27316c7b2da30b`, and the
`vmlinux` hash is
`6935c2ffce8b0f842f6c30bbe6396538032ca377e6925fd2213c923d643be147`.

The build manifest records `source.dirty=false`, the unchanged diagnostic DTB
`1507929161ee860da54c69dac9bf17f0b29f48d98b6b53e64de8e157dc91cbe6`, the
watchdog pet and the diagnostic reboot flag. Firmware, p6 NVRAM and static WLAN
tools match Probe 114. The image contains no WPA configuration. All 74 Python
tests pass, Python compilation succeeds, strict checkpatch reports no errors
or warnings, and `git diff --check` is clean.

### 2026-11-28: Validate Probe 115 and prepare Probe 116

The lease-protected Probe 115 run lasted 214 seconds and wrote only `boot`.
Fastboot, reboot and serial capture returned zero. A complete late host probe
at uptime 13.45 reported `M7_WLAN_PRESENT=yes`; `wlan0` remained down. USB,
eMMC and the Synaptics touchscreen stayed available.

`4700000.dsi`, `4700200.phy` and `5100000.display-controller` were bound, but
there was no DRM card, connector or `/sys/kernel/debug/dri/0`. The panel device
`4700000.dsi.0` existed with `htc,m7ul-panel`, had no driver and was not deferred.
A manual bind returned `-EBUSY`. Fresh dmesg identified the primary failure:
`mdp4_kms_init()` reported `failed to initialize VM: -16`, followed by
`failed to load kms` and `adev bind failed: -16`. The panel's failed DSI attach
was downstream of that VM failure. GPIO 31/36/37/86 stayed low, and the panel
regulators had no enabled consumers.

The live display controller belonged to IOMMU group 0. Its sysfs type was
`identity`, which describes the default domain rather than the currently
attached DMA domain. With `CONFIG_ARM_DMA_USE_IOMMU`, the ARM DMA glue had
already attached a paging domain during device setup. The IOMMU core rejects a
second direct attach while that non-default domain owns the group, returning
`-EBUSY` before the MSM context is programmed.

Commit `ca7f54998` releases the legacy ARM DMA mapping before attaching the
MSM-managed domain, following the existing Tegra/Host1x ownership-transfer
pattern. A regression source guard checks the detach/release order and the
attach errno diagnostic. All 76 Python tests pass, strict checkpatch is clean,
and the changed driver object builds with GCC 16. Probe 116 will test this fix
on hardware; visible physical-panel output remains the display acceptance
criterion.

### 2026-11-28: Preserve Probe 116 Pstore and fix DMA teardown

The lease-protected Probe 116 run built from clean `e6d140215`, wrote only
`boot`, and completed fastboot flash and reboot. The phone never produced serial
bytes and disappeared from USB. The run manifest records `ready=false`,
`capture_returncode=1` and an empty probe.

After a physical HBOOT/TWRP selection, TWRP was reachable but its kernel rejected
the RAM reader. Restoring known-good Probe 109 returned a stable ACM shell with a
complete late host probe and `M7_WLAN_PRESENT=yes`. The fixed 1 MiB reader was
then uploaded over that shell. The dump at `0x86000000` transferred completely
and matched its device-side SHA-256,
`08581b1ca6bd2d8b7dd48e977db603458ee2a2eb168e38228c56d47b5a25fc81`.
Pstore contains one valid zlib `dmesg-0` zone from `7.1.0-ge6d140215eac`.

The log reaches `MDP4 version v4.4` at 0.717423. At 0.734000,
`__arm_v7s_unmap()` warns about an invalid PTE. At 0.737516 the kernel oopses in
`__bitmap_clear()`. The call trace is:

```text
__bitmap_clear
arm_iommu_unmap_phys
dma_unmap_phys
__arm_v7s_free_table
arm_v7s_free_pgtable
msm_iommu_identity_attach
__iommu_group_set_domain_internal
iommu_detach_device
arm_iommu_detach_device
msm_iommu_new
```

`arm_iommu_detach_device()` detached the legacy paging domain while the device
still had the legacy IOMMU DMA ops and `archdata.mapping` pointed at that same
domain. Freeing an old page table calls `dma_unmap_single()` with its physical
address. The legacy IOMMU ops interpreted that physical address as an IOVA and
recursively unmapped it from the domain being destroyed. The recursive unmap
consumed an invalid PTE and then indexed a bitmap that had never been allocated.

The follow-up fix selects the architecture's direct DMA ops before calling
`arm_iommu_detach_device()`. Page-table cleanup therefore uses the physical
address directly and never re-enters the old IOMMU domain. The existing MDP4 test
module now guards the include and the DMA-ops-before-detach order. All 77 Python
tests pass, strict checkpatch reports no errors or warnings, and the changed
driver object builds with GCC 16. Probe 117 must validate this on hardware before
any further display conclusion; visible physical-panel output remains required.

### 2026-11-28: Probe 117 fails before console and Pstore attribution is corrected

The lease-protected Probe 117 run used clean `8f78d9cc2` from 11:47:17 to
11:48:12 UTC. Its `boot.img` SHA-256 was
`b44662c7a386b89dcbfda31f8e3b4ba1b4425cf888f4312be21b58f745a55231`.
Fastboot flash and reboot returned zero, but serial capture returned one after
40 seconds with zero bytes and no ACM device. The run therefore did not validate
the DMA cleanup fix. Probe 117 must not be reflashed unchanged.

A physical HBOOT/TWRP selection followed by a lease-protected restore of Probe
109 returned a stable ACM shell. Its complete late host probe at uptime 12.71
reported `M7_WLAN_PRESENT=yes`. The fixed 1 MiB reader then transferred Probe
117's RAM over that shell with matching device and host SHA-256,
`0ee0ea6fa8b7647638866f11852c11c3cfae371df217493ef843ddd9b46f3921`.

The dump contains no Probe 117-specific record. The valid fixed `dmesg-0` slot
still belongs to Probe 116 and carries `7.1.0-ge6d140215eac`. The valid console
header is displaced to `0xafffa`; its full 131,060-byte ring contains Probe 109
recovery output, not Probe 116 or Probe 117. This corrects the earlier reading
of the same displaced region as Probe 116's console. Seven fixed zones have
invalid signatures and are not valid records.

`parse_pstore.py` now reports those invalid zones, discovers a displaced
plaintext console ring without requiring a banner, writes `console.bin`, and
separates console banners from historical `dmesg-*` banners. A bannerless
console ring leaves `current_boot.kernel_banner` null rather than attributing
Probe 116's old banner to Probe 117. Synthetic regressions cover all three
cases. All 80 Python tests pass, Python compilation succeeds and
`git diff --check` is clean. The parser was also checked against the real dump.

A non-panicking pre-`/init` hang still has no reliable fresh persistent console
record. The next probe needs evidence-backed MDP4/DSI/IOMMU diagnostics and
persistent early milestones before another hardware run.

### 2026-11-28: Prepare Probe 118 with checked startup paths

Probe 118 bundles the evidence-backed changes that the previous checklist
deferred. Nothing here is hardware-validated yet.

MDP4/IOMMU:

- `mdp4_enable()` checks every clock enable, unwinds earlier clocks in reverse
  order and logs `M7_MDP4_CLOCKS_BEGIN/FAIL/DONE`.
- `msm_iommu_iova_to_phys()` skips unattached `-1` contexts instead of
  trusting that the first IOMMU owns the stored client.
- The IOMMU repairs from the earlier audit stay in: checked domain
  configuration, domain-owned page-table cleanup, context-0 validity,
  client-only identity detach, old-domain list removal, clock ordering and
  attach-error unwind.

DSI/panel startup tracing (all `pr_emerg`, so they reach the Pstore console):

- `dsi_mgr_bridge_power_on()`: `M7_DSI_PHY_ENABLE_*`,
  `M7_DSI_HOST_POWER_ON_*`, `M7_DSI_HOST_IRQ_ENABLE_*`.
- `dsi_mgr_bridge_pre_enable()`: `M7_DSI_PRE_ENABLE_*`,
  `M7_DSI_BRIDGE_POWER_ON_*`, `M7_DSI_HOST_ENABLE_*`. The callback is still
  void, so a failure is logged but not propagated to the DRM core.
- `msm_dsi_host_power_on()` now checks `pm_runtime_get_sync()` and logs
  `M7_DSI_HOST_PM/LINK_CLK/PINCTRL/MMIO_*`.
- `msm_dsi_phy_enable()` logs `M7_DSI_PHY_PM/REGULATOR/PROGRAM/PLL_RESTORE_*`.
- The panel logs `M7_PANEL_PREPARE_*`, `M7_PANEL_VDDIO/VDD/BOOST/RESET/XO_*`
  and `M7_PANEL_ENABLE_BEGIN/DONE`.

PWM revision, read-only:

- GSBI2 and `gsbi2_i2c` are enabled at 400 kHz (vendor `clk_freq`).
- The panel node gains `pwm-i2c-bus = <&gsbi2_i2c>`; the binding documents it.
- The driver resolves the adapter with `of_get_i2c_adapter_by_node()` plus a
  devm action, creates a dummy client at `0x36` and reads register `0x1f`
  after the panel prepare sequence. The result is logged as
  `M7_PANEL_PWM_REVISION <n>`; a missing bus or read error is non-fatal and
  leaves the backlight off. GPIO 86 stays low, no revision-specific writes.

Validation: 40 Python tests pass, `git diff --check` is clean, strict
checkpatch reports no new warnings, the YAML binding parses, both DTBs compile
with GSBI2 at 400 kHz and the panel phandle, and all seven changed C objects
build with GCC 16. Probe 118 must show a complete late `M7_HOST_PROBE` with
`M7_WLAN_PRESENT=yes`, the new startup milestones and a
`M7_PANEL_PWM_REVISION` line; visible physical-panel output remains required.

### 2026-11-30: Probe 127 adds the local panel console

Probe 127 built from clean commit `1b9be182e22cebf9cc5a260e8c0669f08c5071a5`,
release `7.1.0-g1b9be182e22c`. Its 15,560,704-byte `boot.img` has SHA-256
`aa100aff812c751e2244ef871d03413aea65302ec17b6dbbc726324ab9b92df2`.
The lease-protected run wrote only `boot`, verified `product: m7_ul` and
rebooted successfully.

The command line now registers `console=tty0` before `console=ttyGS0`. The
initramfs waits for `/dev/fb0`, starts the panel shell on `tty0` in the
background and keeps the USB ACM shell independent. The physical panel showed
boot logs, fbcon text and a `/ #` prompt. Live `/proc` data confirmed separate
shells: one process had all standard descriptors on `/dev/ttyGS0`, the other on
`/dev/tty0`. This rejects the earlier `cttyhack` root-cause hypothesis.

The first capture reported display ready at uptime 39.34 but no WLAN. A later
probe at uptime 143.27 still reported no WLAN. A subsequent good boot reached
`net_attach ret=0` at 12.536764 and `attach_done err=0` at 12.536824; its complete
late host probe at uptime 1489.85 reported WLAN and display present. Eight
consecutive capture-plus-`dmesg` runs and minimal ACM commands passed without a
DSR response. The intermittent ACM hang did not reproduce.

The slow boot's retained dmesg contained only `M7_MMC_TRACE` lines from
104.028324 to 115.852479, with repeated 32-byte writes about every 16 ms. That
trace flood delayed later output and overwrote the original WLAN stage in the
ring buffer. Probe 128 therefore rate-limits the SDIO trace.

### 2026-11-30: Probe 128 confirms two unchanged boots

Probe 128 built from clean commit `8987429e6f390a2665a3cb5c6e0829b1ce34f50e`,
release `7.1.0-g8987429e6f39`. Its 15,562,752-byte `boot.img` has SHA-256
`c32c11054ace360638d6dba919793ca176813872c053811e9e59a3218b39d3e4`.
The lease-protected run from 11:40:38 to 11:44:53 UTC wrote only `boot`, verified
`product: m7_ul` and rebooted successfully.

The complete late host probe at uptime 16.13 reported `M7_WLAN_PRESENT=yes`,
`M7_DISPLAY_PRESENT=yes`, `M7_DISPLAY_AUTOLOAD=yes`, framebuffer size `1080,1920`
and UDC state `configured`. A hands-free watchdog recycle of the unchanged image
produced the same result at uptime 16.14. Late dmesg shows `net_attach ret=0` at
15.760188, `bus_start_ready` at 15.767636 and `attach_done err=0` at 15.775073.
The ACM close was clean in both runs. Trace flooding did not recur in these two
boots, so the earlier 143-second WLAN absence remains unexplained rather than
ruled out.

The physical panel first showed late WLAN logs and a cursor. Live process
inspection found the panel shell alive on `/dev/tty0` and the ACM shell on
`/dev/ttyGS0`. Reloading only the panel shell with SIGHUP made `/ #` visible
again, which confirms that later boot logs had scrolled the original prompt
upward. The panel shell remained independent of ACM.

Two diagnostics remained too coarse. `capture_serial.py` requested dmesg after
the first incomplete probe, so the later attach milestones were missing. The
MMCI rate limit was consumed by early four-byte register reads before firmware
upload. Commits `c9b4cb828`, `deab8fc58` and `53676c6dc` capture dmesg only after
the required host probe passes, restrict CMD53 address snapshots to 32-byte
writes, and exercise panel/ACM independence against separate pseudo terminals.
All 163 tests, syntax checks and strict checkpatch pass.

### 2026-11-30: Probe 129 validates accepted captures and the panel prompt

Probe 129 built from clean commit `53676c6dca2cfef7bc37d61776d67a00fd1a49ec`,
release `7.1.0-g53676c6dca2c`. Its 15,562,752-byte `boot.img` has SHA-256
`d3d6da61e4317515739733bdb0f4bc4346eff909507ed029176a5326ecc594fa`.
The lease-protected run from 13:31:30 to 13:35:45 UTC wrote only `boot`, verified
`product: m7_ul` and rebooted successfully.

The complete late host probe at uptime 15.68 reported WLAN and display present,
display autoload enabled, framebuffer size `1080,1920` and UDC state
`configured`. The single dmesg block contains 895 lines through 14.522425 s.
The corrected CMD53 filter records 30 firmware writes instead of the previous
10 early register reads. Firmware upload starts at 1.328323 s, finishes at
9.638020 s, and p6 NVRAM completes at 9.655243 s. `net_attach ret=0` follows at
14.501529 s and `attach_done err=0` at 14.515496 s. The recorded write addresses
advance through the firmware and NVRAM windows in 32-byte steps. CMD53 uses byte
mode with a 32-byte count, not block mode.

The physical panel initially showed boot logs without a prompt, matching the
known late-log scroll. Live `/proc` inspection found PID 124 with descriptors
on `/dev/ttyGS0` and PID 182 with descriptors on `/dev/tty0`; only the latter
was reloaded with SIGHUP. The panel then showed `/ #`, and the user confirmed
that it remained visible while an ACM command ran successfully. This completes
the panel-persistence check and further rejects the `cttyhack` hypothesis.

Eight consecutive capture-plus-`dmesg` runs at uptimes 396.69 through 457.40
seconds each completed the late host probe, captured dmesg, closed the ACM TTY
cleanly and passed an immediately reopened minimal ACM command. The
intermittent ACM hang did not reproduce. A hands-free watchdog recycle of the
unchanged image then reached a complete late probe at uptime 15.61; firmware
completed at 9.704120 s and `attach_done` at 14.625708 s. The rare 143-second
WLAN delay did not reproduce.

The WLAN control-path diagnostics still emit 380 lines for 76 control packets.
They are useful for this run but must be narrowed before the next image because
they add avoidable console traffic and can obscure a delayed attach.

### 2026-11-30: Probe 130 validates bounded WLAN traces

Commit `93e488644` moves the four per-packet transmit/wait details to `pr_debug`
and rate-limits the control-response summary. Firmware, NVRAM, CR4, attach and
failure milestones remain at `pr_info`. A source regression checks both the
bounded detail path and the retained milestones.

Commit `7f7acdeed` closes a capture gap: if the required WLAN or display probe
never passes, `capture_serial.py` now requests dmesg near the deadline and allows
a bounded final drain. Accepted runs still request dmesg immediately after the
complete live probe. A pseudo-terminal regression covers the failed path.

Probe 130 built from clean commit `b40925f85073dda19a9ddfaa24eac059181d9ddc`,
release `7.1.0-gb40925f85073`. Its 15,562,752-byte `boot.img` has SHA-256
`e737a6b3bf3dde07cbb497a492adf5f23a31a7cb1eaf004c0fead7f1a9ca3c73`.
The lease-protected run from 14:02:18 to 14:06:33 UTC wrote only `boot`, verified
`product: m7_ul` and rebooted successfully.

The complete late host probe at uptime 11.20 reported WLAN and display present,
display autoload enabled, framebuffer size `1080,1920` and UDC state
`configured`. The single dmesg block contains 500 lines through 11.070663 s.
The control summary is bounded to 10 lines, and the CMD53 filter records 20
firmware writes. Firmware completes at 9.664443 s, p6 NVRAM at 9.681659 s and
`attach_done` at 11.063658 s. The ACM close was clean.

Eight consecutive capture-plus-`dmesg` runs at uptimes 336.79 through 397.52
seconds each passed the late host probe, captured dmesg, closed the ACM TTY and
passed an immediately reopened minimal ACM command. A hands-free watchdog
recycle of the unchanged image reached a complete late probe at uptime 11.20;
its 505-line dmesg retains 20 CMD53 writes and 10 rate-limited control summaries.
Firmware completed at 9.712659 s and `attach_done` at 11.107872 s. The rare
143-second WLAN delay did not reproduce.

Three further unchanged watchdog recycles completed late probes at 11.22, 11.20
and 11.97 seconds. Their dmesg blocks contain 513, 508 and 516 lines, each with
20 CMD53 writes and 10 rate-limited control summaries. `attach_done` occurs at
11.077489, 11.087521 and 11.136205 seconds. All ACM closes are clean.

The retained Probe 127 block contains 1,579 lines from 104.028324 to
115.852479 s, about 134 lines per second. Its 126,314 bytes over 11.824 seconds
are close to the 115200-baud serial link's usable throughput. Three trace lines
per 32-byte SDIO write could therefore synchronously saturate the console and
stall firmware upload. Probe 130 removes that amplifier; the trigger for the
original PIO-fallback trace storm remains unproven.

All 166 Python tests, Python compilation, `git diff --check` and strict
checkpatch for the changed lines pass. The signed commits are pushed to
`origin/m7`.

See also:

- `docs/m7-upstream-candidates.md`
- `docs/m7-agent-log.md`

### 2026-12-01: Probe 138 makes the shell independent of the export

Probes 131 through 137 tried to hand PID 1 over to a Debian trixie armhf root
served over USB NCM and NFSv3 (`tools/m7/netroot/`, `docs/m7-netroot.md`).
Probe 131 proved the mount on hardware: `M7_NETROOT_USB0=yes`, `ADDR=10.7.0.2/24`,
`CARRIER=1`, `MOUNT=ok`, `OSRELEASE=Debian GNU/Linux 13 (trixie)`, `READ=0`,
`CHROOT=0`, `FB0=yes`.

Probes 132 and 133 mounted the export and rebooted ~17 times in 300 s before a
single `M7_SWITCH_*` line. The pstore of that boot ends with
`Kernel panic - not syncing: Attempted to kill init! exitcode=0x00007f00` and
`Comm: init`. `0x7f00` is exit 127, and `/bin` carries no `switch_root` link, so
ash resolves the applet through `/proc/self/exe` — which the handover moves into
the new root first. The earlier explanation (systemd 257 skipping `argv[0]` in
`getopt()`) is withdrawn: `getopt()` never reads `argv[0]`, every Debian boots
through the `/sbin/init` symlink, and the string `required argument missing`
exists in no binary of the rootfs or the BusyBox.

Probe 136 lost the console instead: the probe ran inside the banner block, the
export stopped answering in the mount, and PID 1 sat there. The gadget
enumerated and the console echoed keystrokes but executed nothing, and neither
`reboot -f` nor `reboot-bootloader` could reach the device. Probe 137's
`/sbin/init` wrapper was withdrawn with it: it wrote into the shared export, was
not idempotent, and would have hit the same exit 127.

Commit `cec43bf3e` bounds the path: the probe runs after `M7_READY_END` in the
background, PID 1 waits at most 60 s, every network call has a `timeout`, the
probe writes nothing into the export, mount options default to `soft`, and the
handover calls `/bin/busybox switch_root` with `ttyGS0` and `/dev/kmsg` fds
opened before the `/dev` move. The dead `m7-netroot-boot` marker is gone; the
switch marker is the only handover opt-in.

Probe 138 is the same kernel with `M7_NETROOT=0`: a maintenance shell that never
touches the network. Its 15,562,752-byte `boot.img` has SHA-256
`a485903ab73d4caea9d065df4065eab963ad2679bf8718652323497a8db064bf`. Probe 139
carries `M7_NETROOT=1 M7_NETROOT_SWITCH=1` and SHA-256
`35a1625c5fe4bf4fb5a00e9a22990c0f0d167d4037268b8a8677e3c9fdbb837a`.

All 200 Python tests, `sh -n`/`bash -n` and `git diff --check` pass; the signed
commit is pushed to `origin/m7`.

### 2026-12-02: Probes 139/140 — the reset loop was my own stub

Probe 139 called `/bin/busybox switch_root` by path. The applet still refused:
this root is `/dev/ram0`, an initrd ramdisk, and BusyBox's `switch_root` dies on
anything that is not ramfs or tmpfs (`root filesystem is not ramfs/tmpfs`);
its own notes say not to use it from an initrd. Commit `b00ddae2e` replaced it
with `mount --bind` for `proc`, `sys` and `dev` plus
`chroot /newroot /sbin/init` — bind, not move, so a failed handover keeps the
initramfs console.

Probe 140 (SHA-256 `12bb9d29…`) proved the mechanics in pstore:
`M7_SWITCH_BIND_proc=0`, `_sys=0`, `_dev=0`, then silence and a reset every
~100 s. The cause was in the volume, not in the code: `/lib/systemd/systemd`
still carried the 50-byte shell stub of the withdrawn probe 137,

```
#!/bin/sh
exec /lib/systemd/systemd --system "$@"
```

which execs itself forever. The handover ran it as a child of PID 1, that child
spun in an exec loop, and on a single CPU the watchdog pet loop stopped being
scheduled, so the watchdog reset the phone after ~100 s. The chroot smoke test had shown it two probes earlier —
`M7_NETROOT_CHROOT=143`, `systemd --version` killed by `timeout` — and that was
misread as "systemd cannot run in a chroot". The stub is restored from
`localhost/m7-rootfs:probe132` (132,832 bytes, SHA-256
`223f59eb789ffca35fb9a4ef6244e4d5a28652bd5d97a216f0f763b2b60b7b59`), the 137
leftovers in `var/log` and `/console.log` are removed, and
`m7-kms-selftest.service` is unlinked for the next boot so a DRM oops cannot be
confused with a handover failure. Verified by hand on the running probe 140
shell: `chroot /newroot /lib/systemd/systemd --version` prints
`systemd 257 (257.13-1~deb13u1)` and `chroot /newroot /bin/sh` prints `13.8`.

The probe now asks the init binary and refuses the handover unless it answers
like systemd (`M7_NETROOT_SYSTEMD`, `M7_NETROOT_INIT_OK`), so a broken
`/sbin/init` costs a shell prompt instead of a reboot loop. 203 Python tests,
`sh -n` and `git diff --check` pass.

### 2026-12-02: Probe 142 — only exec reaches PID 1

Probe 142 (SHA-256 `293a8d92…`) booted and measured the handover precisely:
`M7_NETROOT_INIT_OK=yes`, three bind mounts at 0, then `M7_SWITCH_FAILED=1`
after 0.2 s. Two measurements on that boot explain it:

```
SHELL_PID=241    CHILD_PID=537     a shell runs chroot as a child
BUSYBOX_PID=1028 FORKED_PID=1028   chroot itself does not fork
chroot /newroot /sbin/init → init: required argument missing.  rc=1
```

The message is `src/systemctl/systemctl-compat-telinit.c`: systemd runs in
telinit compatibility mode when it is called as `init` but is not PID 1, and
telinit wants a runlevel argument. The binary was fine, the chroot was fine —
the new init simply never became PID 1, because ash forks for every external
command inside a script.

The handover now ends with `exec /bin/m7-chroot-exec /newroot /sbin/init`
(`tools/m7/chroot_exec.c`, freestanding like `m7-rootmount`: chroot(2),
chdir("/"), execve(2), raw errno on stderr and on the kmsg fd). Measured on
the device through the whole chain: `before=1124 after=1124` (the PID only — see
probe 143 for what that test missed). After the exec
there is no shell to fall back to, so the probe's `M7_NETROOT_INIT_OK` gate
carries the checks that must happen first.

Same probe: HBOOT refused probe 141 with `Active cmdline overflow! (1079
Bytes)` — the base cmdline already measures 1010 of its 1024 bytes, so the
three `systemd.*` arguments went into the rootfs
(`/etc/systemd/system.conf.d/m7-bringup.conf`, `LogTarget=kmsg`) instead.
205 Python tests, `sh -n` and `git diff --check` pass.

### 2026-12-02: Probe 143 — chroot was syscall 23, which is setuid16

Probe 143 (SHA-256 `7cfe2174…`) reached the exec and panicked 15 ms later:
`m7-chroot-exec: exec failed: -`, then `Attempted to kill init! exitcode=0x100`
with `UID: 36749 PID: 1 Comm: m7-chroot-exec`. PID 1 running as UID 36749 gave
it away: `chroot_exec.c` defined chroot as 23, which on ARM is `setuid16`
(chroot is 61). The helper set its UID to the low bits of the path pointer,
kept the initramfs root and could not exec `/sbin/init` there. The child test
from probe 142 had checked only the PID, so it passed without a chroot.

The panic restart (`panic=5`) booted Linux again every ~20 s — unlike every
other reset path on this phone. Stopping the NFS export on the host broke the
loop: the probe's mount failed, the gate kept the initramfs shell, and the
pstore (`console-ramoops-0`, `dmesg-ramoops-0`, both hash-checked over ACM)
held the crashed boot. The errno digits were missing there because
`/dev/kmsg` rate-limits user writes and they came in a second write.

Fixed: chroot is 61, the failure line is one write, and `SyscallNumberTest`
compares every `NR_*` in `tools/m7/*.c` with `arch/arm/tools/syscall.tbl` (red
with 23, green with 61). Verified on the device with a mini root holding only
`bin/busybox`: `IN_UID=0`, `IN_ROOT=bin`, `before=856 after=856 root=bin`,
errors `chroot failed: -2`, `exec failed: -2`, usage `-22`. A cold start needs
a long Power press; a short one does not start the phone. 206 Python tests,
`sh -n` and `git diff --check` pass.

### 2026-12-02: Probe 144 — systemd runs as PID 1 on the network root

Probe 144 (SHA-256 `4af3cf52…`, chroot helper `1973cef8…`) completed the
handover: `M7_SWITCH_EXEC`, then `systemd 257.13-1~deb13u1 running in system
mode` as PID 1 on the NFS root, `multi-user.target` with `serial-getty@ttyGS0`
(autologin root), `getty@tty1` and `ssh`.

It crashed at 244 s: `INFO: task (udev-worker):368 blocked for more than 123
seconds` in `mmc_blk_rw_wait`, then `Kernel panic - not syncing: hung_task:
blocked tasks`. udev's blkid scan read the eMMC (`mmcblk1`, PIO, the 8- and
4-bit switches fail, an `I/O error ... sector 300991` already at 1.5 s) and one
read never completed. The slow userspace (199 s to multi-user, NetworkManager
and networkd killed by timeouts) was the same hang seen from the outside.

The rootfs now sets `UDEV_DISABLE_PERSISTENT_STORAGE_RULES_FLAG` for
`mmcblk1*` (59) and `nowatch` after `60-block.rules` (61), both in
`Containerfile.rootfs` and in the volume. The next boot: `Startup finished in
7.958s (kernel) + 25.812s (userspace) = 33.771s`, `systemctl
is-system-running` = `running`, no failed units, no blocked tasks after 300 s,
`/dev/dri/card0` and `renderD128` present, 1.8 GiB of 1.9 GiB free.

That boot was started without a key press: `echo c > /proc/sysrq-trigger` in
the initramfs shell panics, `panic=5` restarts, and Linux is back on USB 14 s
later — the first warm reboot path on this phone that does not end in QDL.
The HBOOT menu "REBOOT" also booted Linux once today; `fastboot continue` is
refused. The host's ModemManager holds every new `ttyACM*` for ~30 s (`EBUSY`,
stray `^C` in the shell); a host udev rule with `ID_MM_DEVICE_IGNORE` fixes it.
208 Python tests pass.

### 2026-12-02: The bench runs over MCP, and a second eMMC crash

werkstatt's phone-bench MCP server now drives the M7 (`m7_status`,
`m7_console`, `m7_restart`, `m7_pstore`, `m7_netroot`, `m7_flash_boot`, all
under the `m7` lease). The first round trip through it: `m7_restart crash` from
a `running` systemd at 635 s, Linux back on USB after 12 s, systemd `running`
again, and `m7_pstore` copied the records hash-checked. After the handover
they come from `/var/lib/systemd/pstore`: `systemd-pstore.service` moves them
out of the pstore at boot (Unlink=yes), so `/sys/fs/pstore` is empty there.

That copy held an older record besides the SysRq crash: `Unable to handle
kernel paging request at virtual address 00001000 when execute`, `PC is at
0x1000`, `LR is at mmci_dmae_start+0x28/0x64`, Comm `(udev-worker)` at 25 s,
right after `mmci-pl18x 12400000.mmc: error during DMA transfer!` and `I/O
error, dev mmcblk1, sector 1`. So the eMMC's DMA path calls a broken pointer,
besides the PIO reads that hang. It matches the ~40 s crash loop seen before
the udev rules went in, and has not come back in the two boots since (306 s
and 635 s). Open: the eMMC host (`12400000.mmc`, ADM DMA) needs its own pass
before anything on the phone may read the eMMC.

### 2026-12-03: Probes 145–149 — the panel shows a picture, modesets repeat

The network root now carries the flashed kernel's modules and firmware
(`rootfs.sh modules|firmware`, `00dc3c1cb`). The KMS selftest sets the panel
mode instead of only listing it (`795bd6b32`), and `modetest -M msm -s
46:1080x1920` put the SMPTE test pattern on the physical panel, confirmed by
eye. This is the first picture mainline has drawn on this phone.

Repeating that was the harder part. A command-mode panel keeps its last frame
in its own memory, so a picture that stays visible proves nothing about the
modesets after it. On the kernel side every second modeset hung with
`flip_done timed out` and a flat MDP interrupt counter. It took four fixes:

- `fc5ef2876`: stop the per-frame kick before the encoder lets go of the DSI
  host. That made stopping the pattern clean, but probe 146 still hung on the
  next modeset.
- Probe 146, drm.debug: closing modetest removes its framebuffer (RMFB), which
  disables the only plane. `crtc_flush` then flushed only the mixer
  (`flush=00000001`). An overlay kicked with nothing staged never reports done,
  so neither DMA_P_DONE nor the flip event came. `3e247492c` completed such
  frames in software.
- Probe 147: completing them at once also marked the frame still in flight as
  done, and the next kick hit a streaming DMA. `a29496ce2` queues empty frames
  behind the one in flight. Probe 148 still hung, two runs out of twelve.
- Probe 149 moved the display modules into the network root (`12e77189e`, see
  below). With kick tracing, probes 150/151 showed the real hang: a refresh
  kick between the state swap and `atomic_flush`. `crtc->state` already
  showed the new plane, but the latched registers still pointed at modetest's
  framebuffer, which had been freed 90 ms earlier. `70156ac9d` holds back the
  flush of an empty command frame, tracks in `hw_empty` that the latched
  registers are stale, completes frames in software until a plane is flushed
  again, and allows no kick between `atomic_begin` and `atomic_flush`.

Result with `70156ac9d`: 10/10 modesets under drm.debug, 20/20 without it,
the KMS selftest at `M7_KMS_MODESET_RC=0`, and no timeout or WARNING in
dmesg. A different pattern (`-F tiles`) then replaced the SMPTE picture on
the panel, so the new modeset reached the glass. 213 Python tests pass.

### 2026-12-03: Display fixes no longer need HBOOT

Before the handover the initramfs loaded its own `msm.ko`, so a fix in the
volume had no effect (found in probe 146). Every driver iteration cost a flash
plus a key press on the phone. Since `12e77189e` the initramfs skips its
module load when the new root has `modules.dep` for the running kernel, and
udev there loads `msm` and the panel through their OF aliases
(`M7_NETROOT_MODULES=newroot`). Probes 150–152 were only a module swap in the
volume plus a SysRq restart, without HBOOT. The loop is in
`docs/m7-netroot.md`.

Side notes from the day:

- The phone felt warm. CPU0 read 50 °C right after boot and 37–49 °C under
  the modeset loops; the trip points are 75/110 °C. There is no cpufreq,
  cooling device or battery driver yet, so nothing would throttle.
- `m7_restart crash` twice reported "the phone did not go down after the
  SysRq crash", while `echo c > /proc/sysrq-trigger` through `m7_console`
  restarted it as expected. Cause: the bench sent `sync; echo c`, and `sync`
  blocks on the NFS root while the export is slow or gone. Reproduced with
  the export stopped. werkstatt `62c9c63e2d` runs `sync` in the background
  and sends the crash as a line of shell builtins. With the export stopped,
  the restart now takes 11 s.
- The blocked `sync` from that reproduction finished only after the export
  came back, and the crash it released kept the phone off USB for about
  three minutes before Linux came back.
- After a SysRq restart the phone can stay off USB for more than a minute
  before Linux reappears; the bench has to wait longer than 120 status polls.

### 2026-12-03: Phosh, touch, four CPUs and fastboot from Linux

Phosh runs on the netroot with `WLR_RENDERER=pixman` (no GPU). It needed a
user 1000 in `video,render,input,audio`, `gnome-session-bin`,
`gnome-session-common`, `gnome-settings-daemon`, `kbd` (for `chvt`) and
`phosh-mobile-tweaks`, which `--no-install-recommends` had left out.
`upower.service` fails with `PrivateUsers=yes` on this kernel and needs a
`PrivateUsers=no` drop-in. logind powered the phone off on a short Power
press; `HandlePowerKey=ignore` stops that while bringing up. The panel
showed Phosh, but touch was dead.

Touch: the Synaptics s3202 sat on L15 at 1.8 V, because the DT range
1800000–2950000 gave the regulator core no reason to raise it. The
controller sent one or two reports, reset on the first finger
(`Failed to read irqs, code=-6`) and held its edge interrupt low. A test
module that raised L15 to 2.95 V made touch work (125 interrupts, 118 F11
reports). `c3ed32982` pins L15 at 2.95 V; downstream allows up to 3.0 V.

Probe 150 (`c3ed32982`, boot sha `c72eb4c6…`) ships that fix and drops
`nr_cpus=1` from the command line, a leftover from the stub hunt of probes
139/140. All four Krait cores come up (`smp: Brought up 1 node, 4 CPUs`).
There is still no cpufreq.

Fastboot without a key press: a panic restart skips the reboot notifiers,
so a reboot reason written to IMEM before the crash survives.
`busybox devmem 0x2A03FF00 32 0x77665500` followed by
`echo c > /proc/sysrq-trigger` lands in HBOOT fastboot (4–90 s), and
`fastboot reboot` returns to Linux in 14–16 s; HBOOT resets the reason to
`0x77665501` itself. werkstatt `51445a73f8` adds this as
`m7_restart how=bootloader`. A flash now needs no hands while Linux runs.

### 2026-12-03: Krait CPU frequency scaling

Phosh with Pixman felt as slow on four CPUs as on one. `perf stat` showed
why: without cpufreq CPU0 ran at the 1512 MHz HBOOT left on hfpll0 and
CPU1–3 at about 533 MHz. md5 over a pipe managed 91 MB/s on CPU0 and 43
on CPU1.

The efuse word at `0x007000C0` decodes to speed bin 1, PVS bin 2, which
selects HTC's `tbl_PVS2_1700MHz` in `acpuclock-8064.c`. The OPP table uses
those voltages plus the default 25 mV `boost_uv` and stops at 1458 MHz.
`971ee43de` drops a division by the unset `uV_step` from the SPM regulator
registration. `7bcb42478` adds `kraitcc`, the PVS cell, the OPP table,
per-CPU clocks, SAW supplies and cooling maps. The clock, SAW and cpufreq
drivers are modules so a probe that hangs a core cannot hang every boot.

Probe 151 loaded them one at a time from a blacklist. The SAWs went to
1.3 V, then krait-cc found L2 and CPU1–3 at unreadable rates and forced
them to 384 MHz. cpufreq came up on all four CPUs, but CPU0 dropped to
45 MB/s: the L2 stayed at 384 MHz. `27ce06be0` assigns the L2 its
downstream top rate of 1134 MHz and pins vdd_dig (S3) and vdd_mem (L24)
at the 1.15 V that level requires.

Probe 152 (`27ce06be0`, boot sha `07e9b61c…`):

| | CPU0 | CPU1 | CPU2 | CPU3 |
|---|---|---|---|---|
| md5 before (MB/s) | 91 | 43 | 43 | 43 |
| md5 probe 152 (MB/s) | 75 | 81 | 81 | 89 |

60 s of md5 on all four cores at 1458 MHz peaked at 57 °C. The passive
trip is at 75 °C. SAW VCTL follows the OPP: `0xA0` (1.10 V) at 1458 MHz,
`0x94` (0.95 V) when schedutil drops a core. spm, kpss_xcc and krait_cc
load by modalias. qcom_cpufreq_nvmem only checks the machine compatible,
so `5ce969636` loads it from `modules-load.d`. After a crash restart all
four policies come up on their own and Phosh stays active.

Open points:
- The L2 does not follow the CPUs, and S3 and L24 stay at 1.15 V even at
  idle.
- Above 1458 MHz downstream raises the core voltage further, so those
  steps stay out.
- Idle states for the SAW (`ARM_QCOM_SPM_CPUIDLE`) are not enabled yet.

### 2026-12-03: The Adreno 320 renders Phosh

Phosh ran on pixman because the GPU node was disabled. Enabling it
(`769cb3dbe`) took four kernel fixes; each has a source guard in
`tools/m7/`. The bring-up loaded `msm` by hand from a netroot blacklist, with
images packaged with `M7_AUTOLOAD_DISPLAY=0`, so a hang cost a crash restart
instead of a boot loop.

- **Stream IDs** (`58877ae3a`, probe 153): the 64 gfx3d stream IDs overflowed
  `MAX_NUM_MIDS` on a retried probe and the bind failed with `-19`.
  `insert_iommu_master` now checks for a duplicate first. The a300 PM4/PFP
  microcode comes from Debian's `firmware-qcom-soc` (`673ba9fc9`).
- **CPU0 spun with interrupts off** (`c50e5e045`, probe 154): `modprobe msm`
  stalled RCU and hung_task panicked 200 s later. kprobes on the map path
  showed the cause: io-pgtable maps each new table with
  `dma_map_single(cfg->iommu_dev)`, and msm_iommu passed the first master.
  The GPU bind allocates a GEM object through MDP4's ARM DMA mapping before
  `mdp4_kms_init` replaces it, so the table went through
  `arm_iommu_map_page()` back into `msm_iommu_map()` and spun on `pgtlock`.
  The tables are now mapped for the IOMMU's own device.
- **Silent IOMMU faults** (`ba524a7b1`, probe 155): only the secure
  interrupt was requested, which TrustZone keeps, and a stalled transaction
  was never resumed. Both interrupts are requested now, and the handler
  terminates a stalled transaction and returns `IRQ_HANDLED`.
- **First `CP_ME_INIT` timed out** (`8e8b1cd7a`, probe 156): the devcoredump
  showed the CP stopped at rptr 16 of the 18-dword ME_INIT with
  `RBBM_STATUS 0x80004001`. Hangcheck recovery fixed it, and every later
  hw_init worked. Recovery pulses `RBBM_SW_RESET_CMD` first; downstream
  pulsed the core reset in the GFX3D footswitch, and there is no power
  domain driver here. `a3xx_hw_init` now starts with the same soft reset.

Probe 156 (`8e8b1cd7a`, boot sha `150c0d2f…`): `eglinfo -p gbm` reports
`FD320`, phoc logs `Creating GLES2 renderer` on `/dev/dri/card0 (msm)`, and
the fence counter ran past its wrap with no hangcheck or IOMMU fault. The
UI is much smoother than with pixman. The pixman drop-in is gone from the
rootfs.

Open points:
- `vdd` and `vddcx` are dummy regulators; the GPU rail is whatever the
  bootloader left on.
- Moving from the bootloader route into fastboot failed twice while the GPU
  had hung; a crash restart first, then the bootloader route, worked.

### 2026-12-04: GPU frequency scaling

The GPU stayed at 450 MHz. Three causes, one after the other:

- **No devfreq** (`4bc82f030`, probe 158): `Couldn't initialize GPU devfreq`
  was the stub of an unset `CONFIG_PM_DEVFREQ`. The SoC OPP table had only
  450 and 27 MHz; the board adds HTC's 320, 200 and 128 MHz levels from
  `board-m7-gpu.c` (`4c38dbdd8`).
- **Busy counter wrapped** (`18d29b054`, probe 158): every boost hit
  `WARN_ON(busy_time > ~0LU)` in `msm_devfreq_get_dev_status`. Resume
  samples the busy counter before the first submit runs `hw_init`, whose
  soft reset clears it; the next sample subtracted across the reset.
  `msm_gpu_hw_init` now takes a new baseline.
- **Load was always 100 %** (`baab12ff4`, probe 159): the `devfreq_monitor`
  tracepoint showed `load=100` under es2gears. `a3xx_gpu_busy` read
  `RBBM_PERFCTR_RBBM_1`, whose select register nobody programs; its reset
  countable is `RBBM_ALAWYS_ON`. Reading the counters through `/dev/mem`
  while the GPU was active: `RBBM_1` and `PWR_0` both advanced 225 M cycles
  per 0.5 s, `PWR_1` about 35 M (15 %). Downstream reads `PWR_1`, which
  `hw_init` already enables through `RBBM_RBBM_CTL`; so does a3xx now.

Probe 160 (`baab12ff4`, boot sha `464be979…`): 282 transitions across all
five levels in the first minutes of the Phosh session, most time at 27 and
128 MHz, no warning, hangcheck or IOMMU fault.

Bench notes: Phosh starts locked and blanks the panel after about two
minutes idle; a locked session gets no frame callbacks, so a Wayland load
test renders nothing. As uid 1000, `org.gnome.ScreenSaver.SetActive false`
unlocks, and setting `org.gnome.Mutter.DisplayConfig.PowerSaveMode` to 0
turns the panel back on. Register reads through `/dev/mem` are only safe
while `power/runtime_status` is `active`.

### The network root restarts itself

On 2026-12-04 the host ran out of memory and its OOM killer stopped the
`m7-unfsd` container; twenty minutes later the host rebooted. The phone
stayed up, but every process waited on `nfs: server 10.7.0.1 not
responding` and the panel stayed black until the export was started by hand.

`export.sh install` now writes the systemd user service `m7-netroot`. It waits
for the gadget, gives the link `10.7.0.1/24`, and runs unfsd in the
foreground with `Restart=always`; `start` and `stop` go through it. Test:
`podman kill -s KILL m7-unfsd` — the service brought the export back within
seconds, and `check.py` answered `netroot-export-ok` again.

The first start under systemd died once with unfsd's `euid/egid switching
failed, aborting`, the only time in seven days of journal, while the phone
reconnected its stale mount. The rootfs has no id outside the user
namespace's mapping; the cause is open, the service covers it.

### Release m7-phosh-1

`tools/m7/release.sh` builds the published boot image from a clean tree,
without Wi-Fi firmware, NVRAM or tools. The first build was wrong: the tree
changed while the kernel compiled, so the kernel linked as `…-dirty` and the
modules carried another release string, and `msm` never loaded (no
`/dev/dri`). The build must not run while the tree changes; the second build
matched (`7.1.0-g5251ae3cf221`, `dirty: false`), booted to systemd `running`
with phoc, phosh and squeekboard, and was published as tag `m7-phosh-1` with
`boot.img`, `SHA256SUMS` and the build manifest.

### 2026-12-09: An image prune, the USB console and the battery

A `podman image prune` at 21:48 removed `localhost/m7-rootfs:*` and the
kernel builder. The export no longer needs the rootfs image: the volume is
served by the unfs3 image, and `rootfs.sh` edits it with that image and
`podman unshare` (`869683bb9`). `tools/m7/Containerfile.builder` rebuilds the
builder (GCC 16.2.1).

After that boot the getty on `ttyGS0` never started: `getty.target` asked for
it once, the journal only says `Expecting device dev-ttyGS0.device`, and
`m7_console` timed out until `systemctl start serial-getty@ttyGS0` over SSH.
A udev rule now wants the getty whenever the port appears (`82ffac835`).

Battery. The M7 charges through the PM8921 itself; the SMB349 in the HTC board
file is disabled in HTC's defconfig. Mainline has no driver for the PM8921
charger or its coulomb counter, so the first step is the XOADC:

- With `CONFIG_QCOM_PM8XXX_XOADC` every channel read the same code, ~49630.
  `pm8xxx_chan_info.amux_ip_rsv` is never assigned, so every conversion used
  RSV0 (XO_IN). Upstream master has the same bug (`dc1e4fcd5`); a candidate
  for a patch Pascal sends himself.
- Then the 0.625 V reference read 62151: a 15-bit code below zero, which HTC's
  driver sign-extends. The absolute slope came out negative. Codes now carry a
  0x4000 bias (`2116e92fa`).
- Processed voltages were microvolts; iio-hwmon and adc-battery expect
  millivolts (`3d861b09b`).

Result on the bench, on USB: VBAT 3738 mV, VPH_PWR 3741 mV, USB_VBUS 4654 mV,
references 625.0 and 1249.9 mV, battery and die 26–27 °C. Batt-ID reads
136 mV, HTC's range for cell id 2; the DTS carries the id 1 tables, which HTC
also uses for unknown cells and which differ from id 2 by at most 33 mV at
20 °C.

`generic-adc-battery` now estimates the capacity from the OCV tables of the
monitored battery (`017d15f57`). The DTS describes the BJ83100 cell (2300 mAh,
3.2–4.34 V, seven OCV tables from `board-m7.c`), `CABLE_IN_N` on PM8921 GPIO 32
as a `gpio-charger`, and the `fuel-gauge` on VBAT (`7b90b23ef`). upower
reports `charging`, 26 %, the charger `online`.

Phosh drew every status icon as a missing image: Adwaita 48 has only SVG
symbolic icons and the rootfs lacked gdk-pixbuf's SVG loader
(`librsvg2-common`). Installed by `dpkg -i` into the volume and added to the
Containerfile (`25bfbceca`); the lock screen now shows the charging battery.

Open: the estimate reads the loaded terminal voltage, not the OCV; the charger
state machine (CHG_CNTRL registers, termination, temperature limits) is still
HBOOT's; CHG_TEMP (609 °C) and MUXOFF (125 °C) lack the right scaling, while
batt_therm reads a plausible 26 °C but is not yet wired to the fuel gauge.

### 2026-12-10: Battery temperature, motion sensors and the speakers

Battery temperature. `gab_read_channel()` multiplied every processed value by
1000, right for millivolts but 10000 times too large for the temperature,
which IIO gives in millicelsius and the power supply class wants in tenths of
a degree (`c74dd12fa`, in the same form as the fix in mainline master). The
fuel gauge now reads batt_therm, XOADC channel 8, and picks the OCV table for
the cell temperature instead of a fixed 25 °C (`762f66f6e`).

Motion sensors. Chip ids read over i2c on GSBI2: BMA250E accelerometer at
0x18 (0xf9), AK8963 magnetometer at 0x0d (0x48), L3GD20-compatible gyro at
0x68 (0xd4), HTC's `gy_type 2` set. The accelerometer interrupt is
G_SENSOR_INT, MSM GPIO 65 (`c5d518abc`). Only the gyro carries a mount
matrix, from HTC's platform data (axis_map 1 0 2, negate_z); accelerometer
and magnetometer stay identity until a bench measurement in known poses
(lying flat reads z ≈ -126 raw). iio-sensor-proxy needs polkitd for its
claims (`02ca174de`).

Speakers. The two TFA9887 amplifiers sit on GSBI1 (AUD_I2C), which mainline
had off; enabling it moves the bus numbers: i2c-0 is now GSBI1, i2c-1 the
sensors, i2c-2 the touch controller (`8b2b98739`). Both amplifiers answer at
0x34 and 0x35 with revision 0x12, the TFA9895 value, and NXP's tfa9887 init
writes the TFA9895 sequence, so `tfa989x` takes the new compatible with the
TFA9895 data (`91d70aa3f`, `3f440c583`). They run with the DSP bypassed: no
speaker protection, so test tones stay at a few percent of full scale.

The application processor drives the LPASS MI2S port itself, without the
ADSP. The LPAIF block matches IPQ806x except for the I2S control words, which
start at 0x0004 in the order codec speaker, codec mic, MI2S, secondary
speaker, secondary mic (HTC's `audio_dma_msm8k.h`, and five identical reset
values at 0x04..0x14 on the bench). MI2S is therefore the word at 0x000c, and
DMACTL AUDIO_INTF 4 selects it. New driver `lpass-apq8064` with only that port
(`7282fd2ad`, `3e03d9b27`), the controller node (`3e2de7f9e`), MI2S on GPIO
27, 28 and 32 (GPIO 31 also muxes to MI2S but is the panel reset here).

Two bugs on the way:

- 2 s of 48 kHz audio took 5.9 s. The LCC rate-gates the MI2S OSR source and
  lpass-cpu enables the OSR clock in startup, so the card's later set_sysclk
  cannot change it; it stayed at the 512 kHz reset rate. The devicetree now
  assigns 12.288 MHz (`c1e05d639`), and the DAI offers only 32, 48 and 96 kHz
  at 16 or 32 bits, which the bit divider (1..16) reaches from there
  (`f1bc4a41b`). After the fix: OSR 12.288 MHz, bit clock 1.536 MHz, 2.23 s.
- simple-audio-card bound only the first codec of a `sound-dai` list, so the
  TFA9887L at 0x35 stayed off. The card is now an audio-graph-card2 with one
  MI2S link fanning out to both amplifiers (`b8db14c79` skips the graph port
  in lpass-cpu's DAI parsing; `e3801248c`). Mixer: `Speaker Left Amp Input`
  and `Speaker Right Amp Input`; the right one must be set to `Right`.

Bench result on `7.1.0-ge3801248c2fc`: 440 Hz left, 660 Hz right, audible from
both speakers. `snd_soc_lpass_apq8064` is still blacklisted in the netroot
(`/etc/modprobe.d/m7-audio.conf`) and loaded by hand.

Open: two boots after `8b2b98739` fell into QDL after ~18 minutes idle
(00:17→00:36 and 01:09→01:28); older kernels ran past 80 minutes. A cold start
clears pstore, so the next run captures `dmesg -w` over SSH on the host. No
UCM profile yet, no volume control besides the PCM data, WCD9310 (earpiece,
headset, mics) untouched.

### 2026-12-11: A boot loop from the eMMC, and GNOME Shell's memory

The phone restarted in a loop after the netroot had let it suspend once
(the volume still lacked `AllowSuspend=no`, which only the image had). pstore
held the cause: at 15.8 s `(udev-worker)` read the eMMC through libblkid
(`force_page_cache_ra` only runs for `POSIX_FADV_RANDOM`, which libblkid
sets), the read went through the DMA path and wrote to a NULL pointer in
`vchan_tx_submit`; `panic=5` restarted, and the next boot could do the same.
In a boot that survived, all 41 block nodes of `mmcblk1` carried
`UDEV_DISABLE_PERSISTENT_STORAGE_RULES_FLAG`, so the reader is a race, most
likely rules read over an NFS root that stalled on the nearly full host disk.
The eMMC host is now off in the M7 devicetree until it gets its own pass
(`8cd284de0`): the bus-width switches fail, PIO reads hang, and DMA oopses.
The next boot reached `running` in 22 s; WLAN on `mmc0` is unaffected.

The netroot journal had grown to 1.1 GB and its writes stalled unfsd on the
busy host disk, so one boot took six minutes to reach Phosh. It is capped at
64 MB (`e46cc814e`) and the volume was vacuumed.

GNOME Shell for Atoll. Debian trixie's `gnome-shell` 48.7 (armhf) runs on the
M7 as the compositor, started from a bench-only unit in the volume that
replaces `phosh.service`. Stock GNOME Shell has no phone layout, but it
measures the base cost of gjs and mutter: `gnome-shell` takes 129 MB PSS,
phoc and phosh together 154 MB; 1.58 GB of 1.94 GB stay available. Memory
does not stop a port. Frame rates are not measured yet.

A first frame-rate run under GNOME Shell cut the USB network after a few
minutes; the phone kept running but its NFS root timed out. The SysRq crash
that followed left the cause in pstore: from about 480 s the GPU IOMMU
(`7c00000.iommu`) interrupted ~53000 times a second. The fault had set only
`FSR.SL`, and the handler cleared FSR with the fixed mask `0x4000000F`, so the
bit stayed set and the level interrupt fired again at once. FSR is
write-1-to-clear; the handler now writes back what it read (`603c39295`).

With that kernel the same run completes and the network stays up.
`weston-simple-egl -f`, 16 s each:

| Compositor | fps | CPU busy | IOMMU IRQs |
|---|---|---|---|
| Phosh (phoc) | 19 | 48 % | 24743 |
| GNOME Shell 48.7 | 23 | 13 % | 0 |
| GNOME Shell, animations off | 28 | 19 % | 135868 |

GNOME Shell's start added 100654 IOMMU interrupts. The faults are real GPU
translation faults (`FSR = 4001000e [TF AFF APF SL SS]`, spread addresses such
as `030a7000` and `07f20a40`), seen under both compositors, so they belong to
the GPU path, not to GNOME. They are bursts now, not a storm; their cause is
open, and the low frame rate of a trivial client is common to both
compositors too.

Result for Atoll: GNOME Shell costs less memory than phoc and phosh together
(129 MB PSS against 154 MB) and renders no slower. Porting Atoll as is fits;
a lite mode (animations and blur off) remains a per-device override, not a
precondition.

Desktop prerequisites. `m7_defconfig` now enables `NAMESPACES`, `USER_NS` and
`TMPFS_POSIX_ACL` (`f28a55b11`); `CONFIG_EXPERT` had left namespaces off. With
that kernel the ACLs work (`/dev/dri/renderD128` carries `user:m7:rw-`), but
`unshare -U` still failed with `EPERM`, even for root: the netroot handover
only chrooted into `/newroot`, and the kernel refuses user namespaces to a
chrooted process (`current_chrooted()`). `m7-chroot-exec` now moves the NFS
mount onto `/` before the chroot, as util-linux `switch_root` does, and falls
back to the plain chroot if the move fails (`da421459d`). On the device:
`unshare -Ur id` works as root and as `m7`, and `bwrap --unshare-user` runs.

### 2026-12-11: The panel goes dark, and Atoll for armhf

The panel went black about 97 s after a boot although nothing had crashed:
phoc had switched DSI-1 off (DPMS). What asked for it is still open; the
session's settings had `idle-delay 0`, but `sleep-inactive-*-type` and
`power-button-action` were still `suspend`. Setting `PowerSaveMode` to 0
through `org.gnome.Mutter.DisplayConfig` over D-Bus turned the panel on again
without errors, and DPMS reads `On`. Whether the panel shows the UI after such
a wake has not been seen on the device yet; earlier wakes had logged
`ENTER_SLEEP_MODE failed: -110`, `frame still in flight at stop` and
`vblank time out`.

Atoll runs on the phones as GNOME Shell Mobile 51 on Debian sid, built for
arm64 only. For the M7 it needs armhf, built on this PC under qemu-user:

- VibeOS's build chroot and packaging take the architecture from the chroot
  (`build-chroot.sh ARCH=armhf`, `build-mobile-deb.sh`). mutter-mobile and
  gnome-shell-mobile 51.1.mobile.22 build for armhf in 9 minutes with 16 jobs,
  all patches applying.
- Atoll's `atoll/mobile-shell/build.sh` already reads the architecture from
  its container: `atoll-mobile-shell_51.2.mobile.8-0+atoll4_armhf.deb` came out
  of an armhf `debian:sid` container unchanged, in 22 minutes.
- VibeOS's own source package could not be built at all on armhf: Vibe links
  llama.cpp, and Debian builds `libllama-dev` for the 64-bit architectures
  alone. Vibe is now built only where llama.cpp is.

The changes to VibeOS go to its maintainer as one pull request. Here,
`Containerfile.rootfs` takes the Debian suite as a build argument
(`DEBIAN_SUITE=sid` for Atoll's GNOME 51; the bench image stays on trixie).

### 2026-12-11: Atoll on the panel

`Containerfile.atoll` layers Atoll's session, `atoll-mobile-shell` and the
VibeOS packages it needs, all built for armhf, on the sid rootfs. The volume
`m7atoll` was populated from it and given the SSH key, the modules of the
running kernel, the Wi-Fi and GPU firmware and the audio blacklist from
`m7root`; `m7root` stays as the Phosh fallback, and the export is switched
with `M7_ROOTFS_VOLUME=m7atoll export.sh install`.

Three things stood between the image and a usable session:

- The initramfs asks the new root's systemd for its version before the
  handover. systemd 263 (sid) failed `--version` with "Function not
  implemented" when /proc was missing, so the probe refused a good root and
  the phone stayed in the initramfs. With /proc mounted for the question, the
  same probe printed `systemd 263 (263~rc2-1)` on the device, and the root
  reached `running` with no failed units.
- `atoll-mobile-shell` depends on its ELF libraries alone. The typelibs
  Debian's gnome-shell would bring (ModemManager, GSound, GStreamer, Manette)
  are now named in the layer; without ModemManager's the quick settings never
  came up.
- Started by a unit as m7 on tty7 without a display manager, gnome-shell ran
  (`--mode=atoll`) but logged "no lock screen to start on (no GDM?): the stage
  stays hidden", and the panel stayed black. Atoll starts on GNOME's lock
  screen, which exists only with GDM. The layer now logs m7 in as the phones
  do: GDM's automatic login, and `Session=atoll` in AccountsService.
- A volume populated fresh from the image has no machine-id, so systemd
  applies the presets on its first boot, and Debian's enable every unit:
  `phosh.service` came back, took the panel, and GDM's Atoll session ended
  after 35 s. A preset in the layer (`10-m7-atoll.preset`) keeps it off; with
  it, a first boot ("Applying preset policy") left Phosh inactive and Atoll on
  seat0.

With that, GDM is active, m7 has a session on seat0, DSI-1 reads `On`, and
the maintainer used Atoll on the panel by touch: usable, if somewhat slow. The
repository moved to the atoll-os organisation the same day, with the
M7 as one of Atoll's devices.
