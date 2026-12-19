# 書き込み済みバイナリ置き場 / Prebuilt firmware images

GUIの「ファームを書き込む」ボタンは、GUIで選択したボード
（ESP32-S3 / ESP32-S2 Mini）に対応するバイナリをここから探し、
esptool（exe版は同梱、ソース版はpipで自動インストール）で
書き込みます。

- ESP32-S3: `bedrop-firmware-0.2.0-bedrop.bin`（統合イメージ、
  0x0へ書き込み。またはビルド成果物3点、下記B）
- ESP32-S3 Super Mini（Ignacioさん（@ignacio8ule）の
  実機で動作確認済み）:
  `bedrop-firmware-s3-supermini-0.2.0-bedrop.bin`（統合イメージ
  のみ、0x0へ書き込み。CIビルドで生成・同梱）
- ESP32-S2 Mini（LOLIN S2 Mini）:
  `bedrop-firmware-s2-0.2.0-bedrop.bin`（統合イメージのみ、
  0x0へ書き込み）

ESP32-S2 Mini対応は Alberto Antonio Mariscal さんのS2 Mini移植
（https://github.com/amariscalc/bedropldn-windows-esp32）を基に
しています。バイナリはフォークのものではなく、このリポジトリの
GitHub Actions（`.github/workflows/build-exe.yml`）がESP-IDFで
S3/S2両方をビルドして同梱します。

exe版では、exeの隣の `firmware/bin/` → exe内蔵
（`sys._MEIPASS`）→ ソースツリーの順に探します。

The GUI's "Flash firmware" button looks here for the binary
matching the board selected in the GUI (ESP32-S3 /
ESP32-S2 Mini) and writes it via esptool (bundled in the exe
form, auto-installed with pip in the source form).

- ESP32-S3: `bedrop-firmware-0.2.0-bedrop.bin` (merged image,
  written at 0x0; or the three build outputs, option B below)
- ESP32-S3 Super Mini (verified on real hardware by Ignacio
  (@ignacio8ule)):
  `bedrop-firmware-s3-supermini-0.2.0-bedrop.bin` (merged image
  only, written at 0x0; built and bundled by CI)
- ESP32-S2 Mini (LOLIN S2 Mini):
  `bedrop-firmware-s2-0.2.0-bedrop.bin` (merged image only,
  written at 0x0)

ESP32-S2 Mini support is based on Alberto Antonio Mariscal's
S2 Mini port
(https://github.com/amariscalc/bedropldn-windows-esp32). The
binaries are not taken from the fork: this repo's GitHub Actions
(`.github/workflows/build-exe.yml`) builds both the S3 and S2
images with ESP-IDF and bundles them.

In exe form the search order is `firmware/bin/` next to the exe,
then inside the exe bundle (`sys._MEIPASS`), then the source tree.

## 現在の状態 / Status

**S3バイナリ同梱済みです。** 統合イメージ
`bedrop-firmware-0.2.0-bedrop.bin`（bootloader 0x0 /
partition-table 0x8000 / app 0x10000、NVS領域は消去済み）と
元の3点（`bootloader.bin` / `partition-table.bin` /
`bedrop_esp32_radio.bin`）が入っています。
S2 Mini用イメージはCIビルド（exe配布物）で生成・同梱されます。
ソースツリーに無い場合は、GUIがその旨を表示します。

**The S3 binaries are bundled**: the merged image
`bedrop-firmware-0.2.0-bedrop.bin` (bootloader 0x0 /
partition-table 0x8000 / app 0x10000, NVS erased) plus the
original trio. The S2 Mini image is built and bundled by CI
(the exe distribution); if it is absent from a source tree, the
GUI says so.

## 再生成（開発者向け）/ Regenerating (developers)

- ESP-IDF v6.1.xでターゲット別にビルドして統合イメージを作る。
  ターゲット別sdkconfig（`sdkconfig.defaults.esp32s3` /
  `sdkconfig.defaults.esp32s2`）は自動適用されます。

- Build per target with ESP-IDF v6.1.x and make the merged
  image. The per-target sdkconfig files
  (`sdkconfig.defaults.esp32s3` / `sdkconfig.defaults.esp32s2`)
  are applied automatically.

ESP32-S3:

```
cd firmware
idf.py set-target esp32s3
idf.py build
python -m esptool --chip esp32s3 merge_bin -o bin\bedrop-firmware-0.2.0-bedrop.bin --flash_mode dio --flash_freq 80m --flash_size 16MB 0x0 build\bootloader\bootloader.bin 0x8000 build\partition_table\partition-table.bin 0x10000 build\bedrop_esp32_radio.bin
```

ESP32-S2 Mini:

```
cd firmware
idf.py set-target esp32s2
idf.py build
python -m esptool --chip esp32s2 merge_bin -o bin\bedrop-firmware-s2-0.2.0-bedrop.bin --flash_size 4MB 0x0 build\bootloader\bootloader.bin 0x8000 build\partition_table\partition-table.bin 0x10000 build\bedrop_esp32_radio.bin
```

ESP32-S3 Super Mini / Super Mini (same esp32s3
target, so its defaults file must be passed explicitly):

```
cd firmware
idf.py -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.esp32s3-supermini" set-target esp32s3
idf.py build
python -m esptool --chip esp32s3 merge_bin -o bin\bedrop-firmware-s3-supermini-0.2.0-bedrop.bin --flash_size 4MB 0x0 build\bootloader\bootloader.bin 0x8000 build\partition_table\partition-table.bin 0x10000 build\bedrop_esp32_radio.bin
```

（esptoolのバージョンにより `merge_bin` / `merge-bin` の表記が
異なる場合があります。）

## 置き方B: ビルド成果物3点（S3のみ）/ Option B: the three build outputs (S3 only)

S3ビルド後の次の3ファイルをそのままこのフォルダへコピーする:

- `build\bootloader\bootloader.bin` → `bootloader.bin`（0x0）
- `build\partition_table\partition-table.bin` → `partition-table.bin`（0x8000）
- `build\bedrop_esp32_radio.bin` → `bedrop_esp32_radio.bin`（0x10000）

両方ある場合は統合イメージ（A）が優先されます。
S2 Miniは統合イメージのみ対応です（3点の汎用ファイル名で
S3/S2を取り違えないため）。

## 書き込み時の注意 / Flashing notes

- GUIの「ボード」選択を実物に合わせてください。
- S3は**ネイティブUSB側ソケット**、S2 MiniはUSB-Cで接続し、
  GUIでそのCOMポートを選択してください。
  S2 Miniは書き込み前（ブートローダ、303a:0002）と書き込み後
  （TinyUSB CDC、303a:4001）でCOMポートが変わる場合があります。
- 書き込みに失敗する場合は、BOOTボタンを押しながら接続して
  再試行してください。
- ファームウェアに秘密情報は含まれません（鍵はホストから
  セッションごとに受け取りRAMのみ）。
