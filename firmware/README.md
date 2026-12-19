# ESP32-S3 / ESP32-S2 Mini ファームウェア（bedROP LDN ホスト）

ESP32-S2 Mini（LOLIN S2 Mini）対応は Alberto Antonio Mariscal さんの
S2 Mini 移植（https://github.com/amariscalc/bedropldn-windows-esp32）
を基にしています。S2 は USB Serial/JTAG が無いため TinyUSB CDC-ACM で
ホストと通信します（フレーミングは共通）。S3 は従来通り USB
Serial/JTAG です。

NX2 ファームウェア（かずま作）を土台に、UDP 中継を追加したもの。
LDN 広告送出・SoftAP・静的 CCMP 鍵は NX2 からコピー（各ファイル
冒頭に出典コメント）。新規は `udp_relay.{c,h}` と `mc_ldn.h`、
proto の UDP コマンド追加。

## 構成

```
firmware/
├── CMakeLists.txt          ESP-IDF v6.1.x 固定（NX2 と同じ理由）
├── sdkconfig.defaults      共通設定（Wi-Fi / lwIP 等）
├── sdkconfig.defaults.esp32s3  S3: 16MB / 8MB octal PSRAM
├── sdkconfig.defaults.esp32s3-supermini  S3 Super Mini（ベータ）: 4MB / 2MB quad PSRAM
├── sdkconfig.defaults.esp32s2  S2 Mini: 4MB / 2MB quad PSRAM / TinyUSB
└── main/
    ├── app_main.c          コマンドディスパッチ（NX2 ベース、UDP 追加）
    ├── proto.{c,h}         COBS+CRC32 フレーミング（NX2 コピー+UDP 追加）
    ├── usb_link.{c,h}      USB CDC（S3: Serial/JTAG、S2: TinyUSB）
    ├── radio_ap.{c,h}      SoftAP＋広告送出（NX2 コピー）
    ├── promisc.{c,h}       promiscuous 捕捉（NX2 コピー）
    ├── static_key.{c,h}    静的 CCMP 鍵（NX2 コピー）
    ├── mc_ldn.h            Minecraft LDN 定数（新規）
    ├── udp_relay.{c,h}     lwIP UDP 終端＋USB 中継（新規）
    └── tcp_relay.{c,h}     オフライン常駐化送信のTCP中継（新規）
```

peer ARP 登録は NX2 tcp_relay_set_peer から udp_relay へ移植した。
tcp_relay は NX2 のものではなく、オフライン常駐化送信専用の
単一接続リレー（下記）。

## UDP 中継プロトコル（ESP32 ⇔ PC）

- `CMD_UDP_BIND 0x11`: payload `port:u16 LE`。UDP ソケットを
  bind し RX/TX タスク開始（Minecraft は 19132）
- `CMD_UDP_DATA 0x12`: payload `dst_ip[4], dst_port:u16 LE, data[]`。
  ACK なし。浅いキュー（64 スロット）経由で送信、溢れたら最古破棄
- `CMD_UDP_STOP 0x13`: 停止
- `EVT_UDP_DATA 0x8B`: payload `src_ip[4], src_port:u16 LE, data[]`

データグラム境界は保持する。最大データグラム 2048 バイト。

## オフライン常駐化送信（0.2.0-bedrop、要再書き込み）

本体をインターネットに繋がずに bedropFS-kaihen の persist
ペイロードを runner（TCP 9026）へ送るためのモード。LDN AP と
排他で、通常の可視 WPA2 AP（SSID `bedrop-offline`、DHCP、
NATなし・上流なし）を立てる。LDN 用の細工（隠しSSID、静的鍵、
EAPOL抑止、手動assoc、広告）はこのモードでは無効。

- `CMD_OFFLINE_AP_START 0x14`: payload `channel:u8, ssid_len:u8,
  ssid[], pass_len:u8, password[], ap_ip[4]`
- `CMD_OFFLINE_AP_STOP 0x15`: 停止
- `CMD_TCP_CONNECT 0x16`: payload `dst_ip[4], dst_port:u16 LE`。
  接続試行後（最大約10秒）に ACK
- `CMD_TCP_DATA 0x17`: payload `data[]`。ACK なし
- `CMD_TCP_SHUTDOWN_WR 0x18`: 書き込み側を半閉鎖
- `CMD_TCP_CLOSE 0x19`: 切断
- `EVT_TCP_DATA 0x8C`: payload `data[]`（runner 出力）
- `EVT_TCP_RELAY_CLOSED 0x8D`: payload `status:i32 LE`（0=正常EOF）
- `EVT_STA_IP 0x8E`: payload `mac[6], ip[4]`（DHCP割当通知）

実機完走は未確認（かずま本体では対象機＋フレンドキャッシュの
組み合わせが無いため）。

## ビルド・書き込み（ESP-IDF 導入前提）

この開発環境には ESP-IDF が無いため、実ビルドは未実施
（udp_relay.c / proto.c はスタブヘッダで構文チェック済み、
proto.c はホスト gcc で実行し Python 実装と出力一致を確認済み）。
Windows PC 側で:

1. ESP-IDF v6.1.x を導入する（内部 Wi-Fi API の ABI 固定のため）
2. ボードを接続する（S3 は**ネイティブ USB 側ソケット**、
   S2 Mini は USB-C）
3. ビルドと書き込み（ターゲット別 sdkconfig は自動適用）:

   ```
   idf.py set-target esp32s3   (S2 Mini は esp32s2)
   idf.py build
   idf.py -p COMx flash
   ```

## 未検証事項

- ESP-IDF 実ビルド（コンパイルエラー・リンクの可能性）
- 実機での LDN 参加〜RakNet 往復、パック配信バースト時の
  スループット／キュー挙動
- ホスト側 LDN セッション層（広告フレーム構築・join 認証・鍵導出）は
  実装済み（host/bedrop_host/session.py、NX2 自前実装を土台）。
  Minecraft がその流れを受け付けるかは実機未検証
- ファームウェアに秘密情報は含めない。data_key はホストから
  セッションごとに受け取り RAM のみに置く（NX2 と同じ）
