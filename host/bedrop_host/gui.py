"""Windows GUI for the bedROP LDN host.

tkinter (Python standard library) so no extra dependency beyond the
pyserial / ldn packages the CLI already needs. The hosting flow itself
is the existing cli.run_host, executed on a worker thread; the stop
button makes the injected wait() raise KeyboardInterrupt, which
run_host already treats as a clean shutdown (BDS stop included).

The NSA ID is held only in the entry widget / in-memory args for the
run and reflected into the guide's CLI command example at the user's
request. It is never written to a file and never logged. Only the
prod.keys / world folder *paths* (and channel) are persisted, in
settings.json under the per-user app-data folder, so they are restored
on the next launch. prod.keys and BDS are user-supplied and not bundled; the
world/packs, bedropFS-kaihen and kaiHEN are not bundled either,
but the download card fetches them from their official GitHub
repos when the user presses its button (see downloads.py); the
kaiHEN SD-card files land in a kaihen-sdcard folder next to the
exe for the user to copy to the SD card root.

UI text lives in the STRINGS dict (ja / en / es / pt) so adding a
language is adding one dict. The startup language follows the OS
locale (Japanese -> ja, Spanish -> es, Portuguese -> pt,
otherwise English), unless a language was saved in settings; the
selector in the header switches every label immediately, and log
lines produced after a switch follow the selected language.

Launch:
    cd host
    python -m bedrop_host.gui
"""

from __future__ import annotations

import argparse
import json
import locale
import os
import logging
import queue
import re
import threading
import unicodedata
import webbrowser
from pathlib import Path

from .advertise import parse_nsa_id
from .cli import CliError, HostDeps, run_host
from .constants import DEFAULT_BDS_VERSION, DEFAULT_PORT
from .downloads import DownloadError, fetch_required_files
from .flash import BOARDS, DEFAULT_BOARD, flash_firmware
from . import __version__ as APP_VERSION
from .logmsg import LocalizedLog, localized
from .persist import (
    OFFLINE_PASSWORD, OFFLINE_SSID, OfflinePersistSession,
    PersistError, run_persist, validate_persist_inputs,
)
from .resources import app_data_dir, is_frozen

CHANNELS = (1, 6, 11)
DEFAULT_LANG = "ja"
LANGUAGES = ("ja", "en", "es", "pt")
LANGUAGE_LABELS = {"ja": "日本語", "en": "English",
                   "es": "Español", "pt": "Português"}

def detect_startup_language(locale_name: str | None = None) -> str:
    """Startup UI language from the OS locale.

    Japanese -> "ja", Spanish -> "es", Portuguese -> "pt",
    anything else -> "en".  On Windows the user UI language
    (GetUserDefaultUILanguage) is consulted first, since
    locale.getlocale() often returns (None, None) there until
    setlocale() is called.  ``locale_name`` overrides detection
    (tests).
    """
    if locale_name is None:
        if os.name == "nt":
            try:
                import ctypes
                lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
                # Primary language ids (any sublang).
                primary = lcid & 0x3FF
                return {0x11: "ja", 0x0A: "es",
                        0x16: "pt"}.get(primary, "en")
            except Exception:
                pass
        for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
            value = os.environ.get(var)
            if value:
                locale_name = value
                break
        if locale_name is None:
            try:
                locale_name = locale.getlocale()[0]
            except Exception:
                locale_name = None
    name = (locale_name or "").strip().lower().replace("-", "_")
    if name.startswith("ja") or "japanese" in name:
        return "ja"
    if name.startswith("es") or "spanish" in name:
        return "es"
    if name.startswith("pt") or "portuguese" in name:
        return "pt"
    return "en"


STRINGS: dict[str, dict[str, str]] = {
    "ja": {
        "title": "bedROP LDN ホスト（Windows + ESP32-S3 / S2 Mini）",
        "subtitle": "Windows + ESP32-S3 / S2 Mini で Minecraft ワールドをホストします",
        "language": "言語",
        "prerequisites_title": "前提条件（必ず確認）",
        "prerequisites": (
            "・Switch 2 の Minecraft は v26.62 ちょうど（上でも下でも不可）\n"
            "・Switch 2 の FW は 23.0.1 以下\n"
            "・本体にキャッシュ済みのフレンドが最低1人必要"
            "（いないとワールドが表示されません）\n"
            "・オンライン更新は禁止（最新版へ行き過ぎて戻せません）\n"
            "・多言語版は表示言語を英語にしてください。"
            "日本国内版など日本語表示のまま使う場合は、"
            "手順ガイドのtexts追加手順を行ってください\n"
            "・prod.keysは自分で用意（同梱しません）。ワールド／パック、"
            "bedropFS-kaihen、kaiHENも同梱しませんが、「必要なファイルを取得」"
            "ボタンで公式GitHubから取得できます。kaiHENのSDカード用"
            "ファイルはexeと同じフォルダのkaihen-sdcardフォルダへ"
            "取得されるので、その中身をSDカードのルートへ"
            "コピーしてください"
        ),
        "settings_title": "設定",
        "port": "ESP32ポート",
        "port_hint": "S3はネイティブUSB側のソケット、S2 MiniはUSB-Cで接続（UART側ではありません）",
        "refresh_ports": "再検出",
        "port_autodetected": "ESP32ポートを自動検出しました: {port}",
        "port_candidates": (
            "ESP32らしいポートが複数あります: {ports}。"
            "手動で選択してください。"
        ),
        "port_not_detected": (
            "ESP32らしいポートが見つかりませんでした。"
            "接続を確認して再検出するか、手動で選択してください。"
        ),
        "prod_keys": "prod.keys",
        "world_dir": "ワールドフォルダ",
        "paths_saved_hint": "prod.keysとワールドフォルダの場所は保存され、次回起動時に自動で読み込まれます",
        "browse": "選択",
        "nsa_id": "フレンドNSA ID",
        "nsa_id_hint": "16桁hex・保存しません",
        "channel": "チャンネル",
        "board": "ボード",
        "board_esp32s3": "ESP32-S3",
        "board_esp32s3_supermini": "ESP32-S3 Super Mini",
        "board_esp32s2": "ESP32-S2 Mini",
        "flash_firmware": "ファームを書き込む",
        "flash_hint": (
            "失敗する場合はBOOTボタンを押しながら再試行"
        ),
        "flash_confirm_title": "ファームウェア書き込み",
        "flash_confirm_body": (
            "選択中のポートへ{board}用ファームウェア（0.2.0-bedrop）を"
            "書き込みます。ボード選択が実物と合っているか確認して"
            "ください（S3はネイティブUSB側のソケット、S2 Miniは"
            "USB-C。UART側ではありません）。書き込み中はケーブルを抜かないで"
            "ください。失敗する場合はBOOTボタンを押しながら"
            "接続して再試行してください。\n\n実行しますか？"
        ),
        "state_flashing": "書き込み中",
        "download_title": "必要なファイルを取得",
        "download_hint": (
            "同梱していないファイルを、ボタンを押した時だけ公式"
            "GitHubから取得して入力欄へ自動反映します。\n"
            "・ワールド（saveフォルダ）: BelopodeさんのbedROPldn "
            "https://github.com/Belopode/bedROPldn\n"
            "・常駐化: kayvzXDさんのbedropFS-kaihen "
            "https://github.com/kayvzXD/bedropFS-kaihen\n"
            "・kaiHEN（SDカード用ファイル）: ouncebrew公式 "
            "https://github.com/ouncebrew/kaihen\n"
            "kaiHENはexeと同じフォルダのkaihen-sdcardフォルダへ"
            "取得されます。その中身をSDカードのルートへ"
            "コピーしてください。再取得すると前回の取得分を"
            "置き換えます。"
        ),
        "download_sd_warning": "⚠ 先にやる：取得後、kaihen-sdcardフォルダの中身をSDカードのルートへコピーしてください。これをしないとkaiHENは起動しません。",
        "download_button": "必要なファイルを取得",
        "state_downloading": "取得中",
        "persist_title": "常駐化（bedropFS-kaihen）",
        "persist_hint": (
            "パック導入後、Playで「Awaiting payload」表示にしてから"
            "実行します。bedropFS-kaihenは同梱しません。「必要な"
            "ファイルを取得」ボタンで取得するか、自分で取得した"
            "フォルダを指定してください。SDカードにはkaiHENの"
            "ファイルが必要です（kaihen-sdcardフォルダの中身を"
            "SDカードのルートへコピーしてください）。一度入れると"
            "次回からはPlayだけでkaiHENまで進みます"
            "（電源を切るとkaiHENは消えます）。"
        ),
        "persist_method": "送信方法",
        "persist_method_offline": "ESP32オフライン（推奨）",
        "persist_method_lan": "通常LAN",
        "offline_ap_start": "オフラインAP開始",
        "offline_ap_stop": "オフラインAP停止",
        "offline_hint": (
            "ESP32が隔離AP（SSID「bedrop-offline」、パスワード"
            "「bedrop1234」）を立て、本体はインターネットに"
            "繋がりません。本体の接続テストで「接続できませんでした」と出るのは正常です（アクセスポイントに✓が付いていればOK）。AP開始→本体をそのSSIDに接続→"
            "MinecraftでPlay→IP自動入力→インストールの順です。"
            "新しいファームウェア（0.2.0-bedrop）の書き込みが"
            "必要です。LDNホスティングとは排他です。"
        ),
        "console_ip": "コンソールIP",
        "console_ip_hint": "Awaiting payload表示のIP",
        "persist_dir": "bedropFS-kaihenフォルダ",
        "persist_install": "常駐化をインストール",
        "persist_uninstall": "常駐化を解除",
        "persist_confirm_title": "常駐化インストール（ブリックリスク）",
        "persist_confirm_body": (
            "bedropFS-kaihenの常駐化をインストールします。\n\n"
            "・対象はFW 23.0.1以下＋Minecraft 26.62ちょうどのみです\n"
            "・ブリックの可能性があります。失敗したwaveはヒープの"
            "未知のアドレスに書き込む場合があり、リスクはゼロでは"
            "ありません（作者の警告）。詳細: "
            "https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n"
            "・ワールド等のバックアップを取ってください\n"
            "・「STATE IS UNSAFE」「STATE IS UNKNOWN」が出たら、"
            "通常再起動せず電源ボタン15秒長押しでハードリブート"
            "してください\n"
            "・対象機での完走はAlberto Antonio Mariscalさんが"
            "確認済みです（FW 23.0.1、参加12/12、常駐化＋kaiHEN＋"
            "hbmenu）。かずまの本体では完走テストができていません"
            "（23.0.1以下機にフレンドキャッシュがなく、"
            "フレンドキャッシュのある機は23.6.0で対象外）\n\n"
            "理解した上で実行しますか？"
        ),
        "persist_uninstall_confirm_title": "常駐化を解除",
        "persist_uninstall_confirm_body": (
            "常駐化を解除して元のPayload runnerに戻します。"
            "Minecraftが「Awaiting payload」表示であることを"
            "確認してください。解除後はMinecraftを通常終了して"
            "開き直してください。\n\n実行しますか？"
        ),
        "state_persisting": "常駐化中",
        "dialog_persist_dir": "bedropFS-kaihenフォルダを選択",
        "start": "ホスティング開始",
        "hosting_hint": "手順は「手順ガイド」タブを見てください。設定を済ませてからホスティング開始を押し、Switch 2のMinecraftで参加します。",
        "stop": "停止",
        "state_label": "状態",
        "state_stopped": "停止",
        "state_preparing": "準備中",
        "state_hosting": "ホスティング中",
        "state_stopping": "停止中",
        "state_error": "エラー",
        "progress_idle": "進捗: 待機中",
        "progress_flashing": "進捗: ファーム書き込み中",
        "progress_hosting": "進捗: ホスティング準備中",
        "progress_persist": "進捗: 常駐化送信中",
        "progress_offline": "進捗: オフラインAP操作中",
        "progress_download": "進捗: ファイル取得中",
        "progress_done": "進捗: 完了",
        "progress_error": "進捗: エラー",
        "progress_done_flashing": "進捗: ファーム書き込み完了 ✓",
        "progress_error_flashing": "進捗: ファーム書き込み失敗 ✗",
        "progress_done_download": "進捗: ファイル取得完了 ✓",
        "progress_error_download": "進捗: ファイル取得失敗 ✗",
        "download_done_title": "取得完了",
        "download_done_body": (
            "必要なファイルを取得し、ワールドフォルダと"
            "bedropFS-kaihenフォルダへ反映しました。"
            "kaiHENのSDカード用ファイルはexeと同じフォルダの"
            "kaihen-sdcardフォルダへ取得しました。その中身を"
            "SDカードのルートへコピーしてください。"),
        "download_failed_title": "取得失敗",
        "download_failed_body": (
            "ファイルの取得に失敗しました。"
            "ログのエラーを確認してください。"),
        "flash_done_title": "書き込み完了",
        "flash_done_body": "ファームウェアの書き込みが完了しました。",
        "flash_failed_title": "書き込み失敗",
        "flash_failed_body": (
            "ファームウェアの書き込みに失敗しました。"
            "ログのエラーを確認してください。"),
        "stats_none": "LDN stats: （まだありません）",
        "log_title": "ログ",
        "credits": (
            "クレジット: Gezine / falsidge / safenut / Belopode / "
            "kinnay・Yannik / kayvzXD / ouncebrew（kaiHEN）/ "
            "Alberto Antonio Mariscal"
            "（S2 Mini移植）（詳細は手順ガイド）"
        ),
        "status_notice": "参加〜パック配信のみ実機確認済み（FW 23.6.0。kaiHENは23.6.0では動きません）。対象機（FW 23.0.1）での完走はAlbertoさんが確認済みです（参加12/12、常駐化＋kaiHEN＋hbmenu）。",
        "tab_host": "ホスティング",
        "tab_guide": "手順ガイド",
        "guide_intro_title": "このツールについて",
        "guide_intro_body": (
            "BelopodeさんのbedROPldn（Linux版）のLDNホスト方式を、"
            "Windows＋ESP32-S3 / S2 Miniで動くようにしたツールです。ESP32が"
            "注入対応Wi-Fiアダプタの代わりをします。\n\n"
            "参加〜パック配信のみ実機確認済みです（FW 23.6.0、kaiHENは動きません。"
            "Minecraft 26.62で参加→パック7.4MBダウンロード→"
            "インストール完了）。\n\n"
            "対象機（FW 23.0.1、Minecraft 26.62、キャッシュ済み"
            "フレンドあり）での完走は、Alberto Antonio Mariscalさんが"
            "ESP32-S2 Miniで確認済みです（参加12/12、常駐化＋"
            "kaiHEN＋hbmenu）。作者の本体では完走テストができて"
            "いません。ESP32オフライン送信は実機未確認です。"
        ),
        "guide_prepare_title": "1. 準備するもの",
        "guide_prepare_body": (
            "・Windows PC（exe版はPython不要）\n"
            "・ESP32-S3ボード（ネイティブUSB側のソケットに接続。UART側ではありません）"
            "またはESP32-S2 Mini（LOLIN S2 Mini、USB-C接続）\n"
            "・Switch 2：FW 23.0.1以下、Minecraft（Switch 1版）"
            "v26.62ちょうど\n"
            "・本体にキャッシュ済みのフレンド最低1人\n"
            "・自分のSwitch 1から用意したprod.keys\n"
            "・bedROPldnのsaveフォルダ（ワールド＋パック）\n"
            "・キャッシュ済みフレンドのNSA ID（16桁hex）\n"
            "・多言語版は表示言語を英語にしてください。"
            "日本国内版など日本語表示のまま使う場合は、"
            "2章のtexts追加手順を行ってください（行わないと"
            "インストール後に「リソースパックの読み込みに"
            "失敗しました」となり、Payload runnerパックが"
            "読み込めません）\n\n"
            "Minecraftが26.62より下なら、別本体とのローカルバージョン"
            "合わせで26.62ちょうどに上げます。相手が26.62より新しいと"
            "行き過ぎて戻せません。オンライン更新は絶対にしないでください。"
        ),
        "guide_firmware_title": "3. ESP32ファームウェアを書き込む",
        "guide_firmware_body": (
            "ボードを接続し（S3はネイティブUSB側のソケット、"
            "S2 MiniはUSB-C。UART側ではありません）、"
            "ホスティングタブで「ボード」を実物に合わせて選び、"
            "「ファームを書き込む」を押すだけです。ポートは"
            "自動検出され、同梱バイナリ（0.2.0-bedrop）が"
            "書き込まれます。失敗する場合は"
            "BOOTボタンを押しながら接続して再試行してください。\n"
            "exe版では、同じフォルダの"
            "bedrop-esptool-helper.exeが必要です（消すと書き込み"
            "できません。直接使うものではなく、GUIが自動で"
            "起動します）。\n"
        ),
        "guide_prod_keys_title": "4. prod.keysを用意する",
        "guide_prod_keys_body": (
            "prod.keysは自分のSwitch 1から自分で用意してください。"
            "この配布物には含めません。GUIではファイルの場所を指定"
            "するだけで、中身を画面・ログ・ファイルへ出しません。"
            "prod.keysの中身を他人やチャットへ貼らないでください。"
        ),
        "guide_world_title": "2. 必要なファイルを取得する",
        "guide_world_body": (
            "ホスティングタブの「必要なファイルを取得」ボタンで、"
            "同梱していないファイルを公式GitHubから取得します。\n\n"
            "・ワールド（saveフォルダ）: BelopodeさんのbedROPldnから"
            "saveフォルダだけを取得し、「ワールドフォルダ」へ"
            "自動反映します。\n\n"
            "・常駐化: kayvzXDさんのbedropFS-kaihenを取得し、"
            "「bedropFS-kaihenフォルダ」へ自動反映します。\n\n"
            "・kaiHEN（SDカード用ファイル）: ouncebrew公式リリース"
            "20261201.1（SHA-256検証付き）のsdcard/の中身を、"
            "exeと同じフォルダのkaihen-sdcardフォルダへ取得します。"
            "その中身をSDカードのルートへコピーしてください"
            "（kaihen-sdcardフォルダ自体ではなく、中身です）。\n\n"
            "手動の場合は各公式リポジトリから取得してください。"
            "ワールドはbedROPldnの中のsaveフォルダを指定します。"
            "BedROPのSwitchセーブ用リリースフォルダをそのまま"
            "指定しないでください。\n\n"
            "入手先:\n"
            "https://github.com/Belopode/bedROPldn\n"
            "https://github.com/kayvzXD/bedropFS-kaihen\n"
            "https://github.com/ouncebrew/kaihen\n\n"
            "【日本語表示のまま使う場合のtexts追加手順】\n"
            "ファイル取得後、ホスティング前に行います。\n"
            "1. 取得したsaveフォルダ内を検索し、"
            "Payload Installerパックのmanifest.jsonがある"
            "フォルダを開く\n"
            "2. manifest.jsonと同じ場所にtextsフォルダを作る\n"
            "3. textsフォルダの中に、空のja_JP.langを作る\n"
            "4. 同じtextsフォルダにlanguages.jsonを作り、"
            "内容を [\"en_US\", \"ja_JP\"] にする"
        ),
        "guide_nsa_title": "5. フレンドのNSA IDを取得する",
        "guide_nsa_body": (
            "NSA IDはnxapiで取得します。Node.js（npm）が入った"
            "PCで、下のコマンドをPowerShellに1行ずつ貼って"
            "実行してください。\n"
            "1. 1行目でnxapiをインストールします。\n"
            "2. 2行目で認証します。本体でMinecraftを使うユーザーと"
            "同じNintendo Accountでログインし、画面の案内に従って"
            "ください。認証用リンクが表示されたら、そのリンクを"
            "ブラウザで開いてログインし、案内通りに戻ります。"
            "認証リンクやトークンは他人やチャットへ貼らないで"
            "ください。\n"
            "3. 3行目でフレンド一覧が表で表示されます。本体に"
            "キャッシュ済みのフレンドを1人選び、その行の"
            "「NSA ID」列にある16桁hexを控えて、ホスティング"
            "タブの「フレンドNSA ID」へ入力してください。"
            "自分のNSA IDではなく、フレンドのものです。\n"
            "NSA IDを他人やチャットへ貼らないでください。"
            "入力したNSA IDは下のCLIコマンド例に反映されるので、"
            "画面共有・スクリーンショットに注意してください。"
            "このアプリはNSA IDを保存せず、ログにも出しません。"
        ),
        "guide_hosting_title": "6. ホスティングからパック確認まで",
        "guide_hosting_body": (
            "1. 先にMinecraftのワールドをバックアップします。"
            "多言語版は表示言語を英語にしておきます。"
            "日本語表示のまま使う場合は、2章のtexts追加手順を"
            "先に行ってください（クラッシュ警告もあります）。\n"
            "2. GUIでポート（自動検出。違う場合は再検出／手動選択）、"
            "prod.keys、saveフォルダ、NSA ID、"
            "チャンネルを設定し、「ホスティング開始」を押します。\n"
            "3. Switch 2のMinecraftでYボタンからLocal Wirelessを"
            "選び、Play→フレンド欄を開きます。\n"
            "4. BedrockLDNのワールドが表示されたら参加します。"
            "リソースパックのダウンロードを求められたら受け入れます。\n"
            "5. ワールドに入ったら、＋ボタン→セーブして終了で抜け、"
            "インストールが終わるまで待ちます。\n"
            "6. 設定→グローバルリソースパックで、ペイロードパックが"
            "入っているか確認します。消すとき、設定に入ると"
            "エラーで落ちる場合があります。その場合は本体の"
            "設定→データ管理→セーブデータの管理からMinecraftの"
            "セーブデータを削除してください（ワールドも消える"
            "ので注意）。\n"
            "7. 終わったらGUIの「停止」を押します。\n"
            "※参加〜パック配信のみ実機確認済みです（FW 23.6.0、kaiHENは動きません）。"
            "うまくいかない場合は"
            "下のトラブルシュートとログのLDN statsを確認してください。"
        ),
        "guide_cli_title": "7. CLI版でホスティングする（コピペ用）",
        "guide_cli_body": (
            "GUIを使わずPowerShellから実行する場合のコマンドです。"
            "ホスティングタブで選択したポート、prod.keysパス、"
            "ワールドフォルダパス、チャンネル、NSA IDが自動で"
            "反映されます。NSA IDはコマンド例に反映されます。"
            "画面共有・スクリーンショット・コピーの取り扱いに"
            "注意してください。NSA IDはファイル保存されず、ログにも"
            "出ません。未入力の項目はプレースホルダのまま表示"
            "されます。"
        ),
        "guide_persist_title": "8. 常駐化（bedropFS-kaihen）",
        "guide_persist_body": (
            "パック導入の先、FS権限昇格→kaiHEN起動と常駐化は"
            "kayvzXDさんのbedropFS-kaihenが担います。このツールは"
            "同梱しません。「必要なファイルを取得」ボタンで公式"
            "GitHubから取得するか、自分で取得したフォルダの"
            "dist/persist成果物をrunnerへ送るだけです。kaiHEN本体は"
            "「必要なファイルを取得」でexeと同じフォルダの"
            "kaihen-sdcardフォルダへ取得されます。その中身を"
            "SDカードのルートへコピーしてください。\n\n"
            "取得先: https://github.com/kayvzXD/bedropFS-kaihen\n"
            "1. ホスティングを停止します。送信方法は2つあります。"
            "推奨はESP32オフラインです: 新しいファームウェア"
            "（0.2.0-bedrop）を書き込んだESP32で「オフラインAP"
            "開始」を押し、本体のWi-Fi設定でSSID「bedrop-offline」"
            "（パスワード「bedrop1234」）に接続します。このAPは"
            "インターネットに繋がらないので、本体はネットに"
            "触れません（LDNホスティングとは排他です）。通常LAN"
            "の場合はSwitch 2とPCを同じLANにつなぎます"
            "（常駐化送信はLDNではなくポート9026へのTCPです）。\n"
            "補足（利用者報告の回避策）：APに接続した状態でMinecraftを"
            "起動すると、起動直後に接続エラーのポップアップが割り込んで"
            "固まる場合があるという報告があります。その場合は、先に本体の"
            "Wi-Fi設定でSSID「bedrop-offline」に一度接続して本体に"
            "覚えさせておき、「オフラインAP停止」の状態でMinecraftを"
            "開いてPlayを押し、「Awaiting payload」表示が出てから"
            "「オフラインAP開始」を押してください。本体が覚えた"
            "ネットワークへ自動で接続し直し、そのまま進めたという"
            "報告があります。\n"
            "2. Minecraftを開いてPlayを押し、「Awaiting payload "
            "at <IP>:9026」表示にします。SDカードにはkaiHENの"
            "ファイルが入っている必要があります（kaihen-sdcard"
            "フォルダの中身をSDカードのルートへコピーして"
            "ください）。\n\n"
            "3. ホスティングタブの常駐化セクションで送信方法を"
            "選び、表示されたコンソールIP（オフライン時はDHCP"
            "割当IPが自動入力されます）と、取得した"
            "bedropFS-kaihenフォルダを指定し、「常駐化を"
            "インストール」を押します。ブリックリスク確認"
            "ダイアログは毎回出ます。終わったら「オフラインAP"
            "停止」を押してください。\n"
            "4. ログに「persist install: OK」が出たら、Minecraftを"
            "通常終了して開き直し、Playを押します。次回からは"
            "PCもESP32も不要で、PlayだけでkaiHENまで進みます"
            "（電源を切るとkaiHENは消えるので、起動のたびにPlayが"
            "必要です）。「=== HEN IS RUNNING ===」の後はMinecraftを"
            "通常終了し、Rを押しながらゲームを2回開きます。\n"
            "解除は「常駐化を解除」ボタンです（runnerが"
            "「Awaiting payload」表示のとき）。解除後はMinecraftを"
            "通常終了して開き直すと元のrunnerに戻ります。\n"
            "警告: ブリックの可能性があります。失敗したwaveは"
            "ヒープの未知のアドレスに書き込む場合があり、リスクは"
            "ゼロではありません。必ず読んでください: "
            "https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n"
            "「STATE IS UNSAFE」「STATE IS UNKNOWN」が出たら通常"
            "再起動せず、電源ボタン15秒長押しでハードリブートして"
            "ください。\n"
            "確認状況: 対象機（FW 23.0.1）での参加→パック→"
            "runner→常駐化→kaiHEN→hbmenuの完走は、Alberto "
            "Antonio MariscalさんがESP32-S2 Miniで確認済みです"
            "（参加12/12）。かずまの本体では完走テストができて"
            "いません（FW 23.0.1以下の機にフレンドキャッシュが"
            "なく、フレンドキャッシュのある機はFW 23.6.0で"
            "対象外）。ESP32オフライン送信は実機未確認です。"
        ),
        "guide_trouble_title": "9. トラブルシュート",
        "guide_trouble_body": (
            "・ワールドが見えない：本体にキャッシュ済みフレンドが"
            "いない可能性が高いです。広告内のNSA IDを本体のフレンド"
            "キャッシュと照合して表示判定するため、未連携・常時"
            "オフライン本体では表示されません。対象本体をオンラインに"
            "出して同期しないでください（FW更新の危険があります）。\n"
            "・バージョン不一致：Minecraftは26.62ちょうど、FWは"
            "23.0.1以下か確認します。オンライン更新は禁止です。\n"
            "・ESP32ポートが見つからない：ネイティブUSB側の"
            "ソケット（UART側ではない）、別ケーブル、再検出を"
            "試し、BOOTボタンを押しながら接続・"
            "書き込みを試してください。\n"
            "・nxapiのアカウント不一致：本体でMinecraftを使うユーザーと"
            "同じNintendo Accountで認証し、そのアカウントのフレンドの"
            "NSA IDを使います。\n"
            "・「リソースパックの読み込みに失敗しました」："
            "日本語表示ではtexts追加手順（2章）が必要です。"
            "多言語版は表示言語を英語にしてから参加し直して"
            "ください。"
            "パックを消すとき、設定に入るとエラーで落ちる場合が"
            "あります。その場合は本体の設定→データ管理→"
            "セーブデータの管理からMinecraftのセーブデータを"
            "削除してください（ワールドも消えるので注意）。\n"
            "・参加できない／パックが来ない：参加〜パック配信は"
            "実機確認済み（FW 23.6.0）で、対象機（FW 23.0.1）"
            "での完走もAlbertoさんが確認済みです。"
            "LDN statsのadv_tx、sta_connected、auth_req等と、"
            "止まった段階を記録してください。NSA IDや鍵素材は"
            "共有しないでください。"
            "\n・常駐化送信のときに起動直後で固まる：APに接続した状態で"
            "Minecraftを起動すると、接続エラーのポップアップが"
            "割り込んで固まる場合があります。8章の補足にある"
            "「APは後から開始する」手順を試してください。"
        ),
        "guide_credits_title": "クレジットと状態",
        "guide_credits_body": (
            "Gezine（元のexploit）/ falsidge（BedROP）/ safenut（UI）/ "
            "Belopode（bedROPldn LDNホスト方式）/ kinnay・Yannik"
            "（ldnパッケージ）/ kayvzXD（bedropFS-kaihen：FS＋"
            "kaiHEN移植・常駐化。上流クレジットは同リポジトリの"
            "README参照 https://github.com/kayvzXD/bedropFS-kaihen）/ "
            "Alberto Antonio Mariscal（ESP32-S2 Mini移植 "
            "https://github.com/amariscalc/bedropldn-windows-esp32）/ "
            "ouncebrew（kaiHEN https://github.com/ouncebrew/kaihen）\n\n"
            "参加〜パック配信のみ実機確認済みです（FW 23.6.0、kaiHENは動きません）。"
            "対象機（FW 23.0.1）での完走はAlbertoさんが確認済み"
            "です（参加12/12、常駐化＋kaiHEN＋hbmenu）。"
        ),
        "guide_copy": "コピー",
        "dialog_prod_keys": "prod.keysを選択",
        "dialog_world_dir": "bedROPldnのsaveフォルダを選択",
        "dialog_error_title": "入力エラー",
        "err_port": "ESP32のシリアルポートを選択してください（例: COM5）。",
        "err_prod_keys_missing": "prod.keysファイルを選択してください。",
        "err_prod_keys_not_found": "prod.keysが見つかりません: {path}",
        "err_world_missing": "ワールドフォルダ（bedROPldnのsave）を選択してください。",
        "err_world_not_found": "ワールドフォルダが見つかりません: {path}",
        "err_nsa_id": "NSA IDは16桁の16進数で入力してください。",
        "err_channel": "チャンネルは1 / 6 / 11から選択してください。",
    },
    "en": {
        "title": "bedROP LDN Host (Windows + ESP32-S3 / S2 Mini)",
        "subtitle": "Host a Minecraft world from Windows + ESP32-S3 / S2 Mini",
        "language": "Language",
        "prerequisites_title": "Prerequisites (please check)",
        "prerequisites": (
            "• Minecraft on Switch 2 must be exactly v26.62 "
            "(neither higher nor lower)\n"
            "• Switch 2 firmware must be 23.0.1 or lower\n"
            "• At least 1 cached friend on the console is required "
            "(without one, the world will not appear)\n"
            "• Never update online (it overshoots and cannot be undone)\n"
            "• Only the multi-language model, which can switch "
            "the display language to English, is supported. "
            "The Japanese domestic model is not supported "
            "(its display language cannot be switched to "
            "English, so the Payload runner pack cannot load)\n"
            "• Supply your own prod.keys (not bundled). The "
            "world/packs, bedropFS-kaihen and kaiHEN are not "
            "bundled either, but the \"Download required "
            "files\" button fetches them from the official "
            "GitHub repos. The kaiHEN SD-card files are "
            "downloaded to a kaihen-sdcard folder next to the "
            "exe; copy its contents to the root of the SD card"
        ),
        "settings_title": "Settings",
        "port": "ESP32 port",
        "port_hint": "ESP32-S3: native USB socket; S2 Mini: USB-C (not the UART socket)",
        "refresh_ports": "Refresh",
        "port_autodetected": "Auto-detected ESP32 port: {port}",
        "port_candidates": (
            "Multiple ESP32-like ports found: {ports}. "
            "Please select one manually."
        ),
        "port_not_detected": (
            "No ESP32-like port found. Check the connection and "
            "refresh, or select a port manually."
        ),
        "prod_keys": "prod.keys",
        "world_dir": "World folder",
        "paths_saved_hint": "The prod.keys and world folder locations are saved and restored on next launch",
        "browse": "Browse",
        "nsa_id": "Friend NSA ID",
        "nsa_id_hint": "16 hex digits, never saved",
        "channel": "Channel",
        "board": "Board",
        "board_esp32s3": "ESP32-S3",
        "board_esp32s3_supermini": "ESP32-S3 Super Mini",
        "board_esp32s2": "ESP32-S2 Mini",
        "flash_firmware": "Flash firmware",
        "flash_hint": (
            "If it fails, retry while holding BOOT"
        ),
        "flash_confirm_title": "Flash firmware",
        "flash_confirm_body": (
            "Flash the {board} firmware (0.2.0-bedrop) to the "
            "selected port. Check the board selection matches "
            "your board (ESP32-S3: native USB socket; S2 Mini: "
            "USB-C; not the UART socket) and do not unplug it while "
            "flashing. If it "
            "fails, connect while holding BOOT and try again."
            "\n\nProceed?"
        ),
        "state_flashing": "Flashing",
        "download_title": "Download required files",
        "download_hint": (
            "Files that are not bundled are fetched from the "
            "official GitHub repos only when you press the "
            "button, and the fields are filled in automatically.\n"
            "- World (save folder): bedROPldn by Belopode "
            "https://github.com/Belopode/bedROPldn\n"
            "- Persistence: bedropFS-kaihen by kayvzXD "
            "https://github.com/kayvzXD/bedropFS-kaihen\n"
            "- kaiHEN (SD-card files): official ouncebrew "
            "https://github.com/ouncebrew/kaihen\n"
            "kaiHEN is downloaded to a kaihen-sdcard folder "
            "next to the exe; copy its contents to the root "
            "of the SD card. Downloading again replaces the "
            "previous download."
        ),
        "download_sd_warning": "⚠ DO THIS FIRST: after downloading, copy the CONTENTS of the kaihen-sdcard folder to the root of the SD card. kaiHEN will not start without this.",
        "download_button": "Download required files",
        "state_downloading": "Downloading",
        "persist_title": "Persistence (bedropFS-kaihen)",
        "persist_hint": (
            "Run this after pack installation, with Minecraft "
            "showing \"Awaiting payload\" after pressing Play. "
            "bedropFS-kaihen is not bundled; fetch it with the "
            "\"Download required files\" button or point this at "
            "the folder you obtained yourself. The SD card must "
            "contain the kaiHEN files (copy the contents of the "
            "kaihen-sdcard folder to the SD card root). Once "
            "installed, later "
            "boots only need Play to reach kaiHEN (kaiHEN ends "
            "when the console powers off)."
        ),
        "persist_method": "Send method",
        "persist_method_offline": "ESP32 offline (recommended)",
        "persist_method_lan": "Normal LAN",
        "offline_ap_start": "Start offline AP",
        "offline_ap_stop": "Stop offline AP",
        "offline_hint": (
            "The ESP32 raises an isolated AP (SSID "
            "\"bedrop-offline\", password \"bedrop1234\"); "
            "the console never reaches the internet. The console connection test showing an error is normal (a check mark on the access point means it is connected). Order: "
            "start the AP, join the console to that SSID, press "
            "Play in Minecraft, the IP fills in automatically, "
            "then install. Requires the new firmware "
            "(0.2.0-bedrop). Exclusive with LDN hosting."
        ),
        "console_ip": "Console IP",
        "console_ip_hint": "IP in the Awaiting payload line",
        "persist_dir": "bedropFS-kaihen folder",
        "persist_install": "Install persistence",
        "persist_uninstall": "Remove persistence",
        "persist_confirm_title": "Install persistence (brick risk)",
        "persist_confirm_body": (
            "Install bedropFS-kaihen persistence.\n\n"
            "- Target: firmware 23.0.1 or lower and Minecraft "
            "exactly 26.62 only\n"
            "- Bricking is possible. A failed wave may write to "
            "an unknown heap address and the risk is not zero "
            "(author's warning). Details: "
            "https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n"
            "- Back up your worlds first\n"
            "- If \"STATE IS UNSAFE\" or \"STATE IS UNKNOWN\" "
            "appears, do not reboot normally; hard reboot by "
            "holding the power button for 15 seconds\n"
            "- A full run on a target console is verified by "
            "Alberto Antonio Mariscal (FW 23.0.1, 12/12 joins, "
            "persistence + kaiHEN + hbmenu). It has not been "
            "tested on the author's consoles (the "
            "23.0.1-or-lower units have no cached friend, and "
            "the units with a cached friend are on 23.6.0, "
            "out of scope)\n\n"
            "Proceed with this understood?"
        ),
        "persist_uninstall_confirm_title": "Remove persistence",
        "persist_uninstall_confirm_body": (
            "Remove persistence and restore the original "
            "Payload runner. Make sure Minecraft shows "
            "\"Awaiting payload\". Afterwards, close Minecraft "
            "normally and reopen it.\n\nProceed?"
        ),
        "state_persisting": "Installing persistence",
        "dialog_persist_dir": "Select the bedropFS-kaihen folder",
        "start": "Start hosting",
        "hosting_hint": "See the Guide tab for the steps. Finish the settings, press Start hosting, then join from Minecraft on the Switch 2.",
        "stop": "Stop",
        "state_label": "Status",
        "state_stopped": "Stopped",
        "state_preparing": "Preparing",
        "state_hosting": "Hosting",
        "state_stopping": "Stopping",
        "state_error": "Error",
        "progress_idle": "Progress: idle",
        "progress_flashing": "Progress: flashing firmware",
        "progress_hosting": "Progress: preparing hosting",
        "progress_persist": "Progress: sending persistence",
        "progress_offline": "Progress: offline AP",
        "progress_download": "Progress: downloading files",
        "progress_done": "Progress: done",
        "progress_error": "Progress: error",
        "progress_done_flashing": "Progress: firmware flashing complete ✓",
        "progress_error_flashing": "Progress: firmware flashing failed \u2717",
        "progress_done_download": "Progress: download complete \u2713",
        "progress_error_download": "Progress: download failed \u2717",
        "download_done_title": "Download complete",
        "download_done_body": (
            "Downloaded the required files and filled in the "
            "world folder and bedropFS-kaihen folder fields. "
            "The kaiHEN SD-card files were downloaded to the "
            "kaihen-sdcard folder next to the exe; copy its "
            "contents to the root of the SD card."),
        "download_failed_title": "Download failed",
        "download_failed_body": (
            "Downloading the files failed. "
            "Please check the error in the log."),
        "flash_done_title": "Flashing complete",
        "flash_done_body": "Firmware flashing completed successfully.",
        "flash_failed_title": "Flashing failed",
        "flash_failed_body": (
            "Firmware flashing failed. "
            "Please check the error in the log."),
        "stats_none": "LDN stats: (none yet)",
        "log_title": "Log",
        "credits": (
            "Credits: Gezine / falsidge / safenut / Belopode / "
            "kinnay & Yannik / kayvzXD / ouncebrew (kaiHEN) / "
            "Alberto Antonio Mariscal "
            "(S2 Mini port) (details in the Guide tab)"
        ),
        "status_notice": (
            "Joining through pack delivery is verified on real "
            "hardware (FW 23.6.0); a full run on a target "
            "console (FW 23.0.1) is verified by Alberto "
            "(12/12 joins, persistence + kaiHEN + hbmenu)."
        ),
        "tab_host": "Hosting",
        "tab_guide": "Guide",
        "guide_intro_title": "About this tool",
        "guide_intro_body": (
            "This is a Windows + ESP32-S3 / S2 Mini version of "
            "Belopode's bedROPldn LDN host method (originally for "
            "Linux). The ESP32 replaces the injection-capable "
            "Wi-Fi adapter.\n\n"
            "Joining through pack delivery is verified on real "
            "hardware (FW 23.6.0, Minecraft 26.62: join, 7.4 MB "
            "pack download, installation complete).\n\n"
            "A full run on a target console (FW 23.0.1, "
            "Minecraft 26.62, cached friend) is verified by "
            "Alberto Antonio Mariscal on an ESP32-S2 Mini "
            "(12/12 joins, persistence + kaiHEN + hbmenu). It "
            "has not been tested on the author's consoles, and "
            "the ESP32 offline persistence send is unverified "
            "on hardware."
        ),
        "guide_prepare_title": "1. What you need",
        "guide_prepare_body": (
            "• A Windows PC (the exe form needs no Python)\n"
            "• An ESP32-S3 board (connect to the native USB socket, "
            "not the UART socket) or an ESP32-S2 Mini "
            "(LOLIN S2 Mini, USB-C)\n"
            "• A Switch 2 on firmware 23.0.1 or lower, with "
            "Minecraft (Switch 1 edition) at exactly v26.62\n"
            "• At least 1 cached friend on the console\n"
            "• prod.keys from your own Switch 1\n"
            "• The bedROPldn save folder (world + packs)\n"
            "• The cached friend's NSA ID (16 hex digits)\n"
            "• Only the multi-language model, which can switch "
            "the display language to English, is supported. "
            "The Japanese domestic model is not supported "
            "(its display language cannot be switched to "
            "English, and with Japanese display language "
            "installation ends with \"Failed to load resource "
            "pack\" and the Payload runner pack cannot load)\n\n"
            "If Minecraft is below 26.62, raise it to exactly 26.62 "
            "with local version matching from another console. If "
            "the other console is newer than 26.62, it will overshoot "
            "and cannot be undone. Never update online."
        ),
        "guide_firmware_title": "3. Flash the ESP32 firmware",
        "guide_firmware_body": (
            "Connect the board (ESP32-S3: native USB socket; "
            "S2 Mini: USB-C; not the UART socket), select it "
            "under \"Board\" on the Hosting tab, and press "
            "\"Flash firmware\". The port is auto-detected and "
            "the bundled binary (0.2.0-bedrop) is written. "
            "If flashing fails, connect "
            "while holding BOOT and retry.\n"
            "In the exe form, bedrop-esptool-helper.exe in the "
            "same folder is required (deleting it breaks "
            "flashing; you never run it yourself, the GUI "
            "launches it automatically).\n"
        ),
        "guide_prod_keys_title": "4. Prepare prod.keys",
        "guide_prod_keys_body": (
            "Prepare prod.keys yourself from your own Switch 1. It "
            "is not included in this distribution. The GUI only "
            "takes the file path and never shows its contents on "
            "screen, in logs, or in files. Do not paste prod.keys "
            "contents to anyone or into chat."
        ),
        "guide_world_title": "2. Download required files",
        "guide_world_body": (
            "Press \"Download required files\" on the Hosting "
            "tab to fetch the non-bundled files from the "
            "official GitHub repos.\n\n"
            "- World (save folder): only the save folder from "
            "Belopode's bedROPldn, filled into the World folder "
            "automatically.\n\n"
            "- Persistence: kayvzXD's bedropFS-kaihen, filled "
            "into the bedropFS-kaihen folder automatically.\n\n"
            "- kaiHEN (SD-card files): the sdcard/ contents of "
            "the official ouncebrew release 20261201.1 "
            "(SHA-256 verified), downloaded to a kaihen-sdcard "
            "folder next to the exe. Copy its contents to the "
            "root of the SD card (the contents, not the "
            "kaihen-sdcard folder itself).\n\n"
            "Manually: obtain them from each official repo. For "
            "the world, select bedROPldn's save folder; do not "
            "select the BedROP Switch save release folder "
            "directly.\n\n"
            "Sources:\n"
            "https://github.com/Belopode/bedROPldn\n"
            "https://github.com/kayvzXD/bedropFS-kaihen\n"
            "https://github.com/ouncebrew/kaihen"
        ),
        "guide_nsa_title": "5. Get a friend's NSA ID",
        "guide_nsa_body": (
            "Get the NSA ID with nxapi. On a PC with Node.js "
            "(npm) installed, paste the commands below into "
            "PowerShell one line at a time.\n"
            "1. The first line installs nxapi.\n"
            "2. The second line authenticates. Log in with the "
            "same Nintendo Account as the user who plays "
            "Minecraft on the console and follow the on-screen "
            "instructions. If an authentication link is shown, "
            "open it in your browser, log in, and return as "
            "instructed. Do not paste auth links or tokens to "
            "anyone or into chat.\n"
            "3. The third line shows your friend list as a "
            "table. Pick a friend who is cached on the console "
            "and copy the 16 hex digits in that row's "
            "\"NSA ID\" column into the Friend NSA ID field "
            "on the Hosting tab. Use a friend's NSA ID, not "
            "your own.\n"
            "Do not paste the NSA ID to anyone or into chat. "
            "The entered NSA ID is reflected into the CLI "
            "command example below, so take care with screen "
            "sharing and screenshots. This app never saves "
            "the NSA ID or writes it to the log."
        ),
        "guide_hosting_title": "6. Host, join, and check the pack",
        "guide_hosting_body": (
            "1. Back up your Minecraft worlds first. Set the "
            "display language to English (the Payload runner pack "
            "cannot load with Japanese display language, and "
            "crashes have been warned about).\n"
            "2. In the GUI, check the port (auto-detected; "
            "refresh or pick manually if wrong), prod.keys, "
            "save folder, "
            "NSA ID, and channel, then press Start hosting.\n"
            "3. In Minecraft on Switch 2, press Y, choose Local "
            "Wireless, then open Play and the Friends tab.\n"
            "4. Join the BedrockLDN world when it appears. Accept "
            "the resource-pack download if prompted.\n"
            "5. After entering the world, press + and choose Save "
            "& Quit, then wait for installation to finish.\n"
            "6. Check Settings -> Global Resource Packs for the "
            "payload pack. To delete it: opening Settings may "
            "crash with an error. In that case, delete the "
            "Minecraft save data from the console's Settings -> "
            "Data Management -> Manage Save Data (note: your "
            "worlds will also be deleted).\n"
            "7. Press Stop in the GUI when finished.\n"
            "Note: joining through pack delivery is verified on "
            "real hardware (FW 23.6.0). If it fails, check the "
            "troubleshooting "
            "section and the LDN stats in the log."
        ),
        "guide_cli_title": "7. Host from the CLI (copy & paste)",
        "guide_cli_body": (
            "Use this command to run from PowerShell instead of the "
            "GUI. The port, prod.keys path, world folder path, and "
            "channel, and NSA ID entered on the Hosting tab are "
            "reflected automatically. The NSA ID is reflected into "
            "the command example, so take care with screen sharing, "
            "screenshots, and clipboard contents. The NSA ID is "
            "never saved to a file or written to the log. Fields "
            "you have not filled in yet stay as placeholders."
        ),
        "guide_persist_title": "8. Persistence (bedropFS-kaihen)",
        "guide_persist_body": (
            "Beyond pack delivery, FS privilege escalation, "
            "kaiHEN startup, and persistence are provided by "
            "kayvzXD's bedropFS-kaihen. This tool does not bundle "
            "it; fetch it from the official GitHub repo with the "
            "\"Download required files\" button, or obtain it "
            "yourself. It only sends the dist/persist artifacts "
            "to the runner. kaiHEN itself is fetched by "
            "\"Download required files\" into the kaihen-sdcard "
            "folder next to the exe; copy its contents to the "
            "root of the SD card.\n\n"
            "Get it from: https://github.com/kayvzXD/bedropFS-kaihen\n"
            "1. Stop hosting. Two send methods: ESP32 offline "
            "(recommended) -- with the new firmware "
            "(0.2.0-bedrop) flashed, press \"Start offline AP\" "
            "and join the console to Wi-Fi SSID "
            "\"bedrop-offline\" (password \"bedrop1234\"). "
            "That AP has no internet connection, so the console "
            "never touches the internet (exclusive with LDN "
            "hosting). Or normal LAN: put the Switch 2 and PC on "
            "the same LAN (the persistence send is TCP to port "
            "9026, not LDN).\n"
            "Note (user-reported workaround): if Minecraft freezes "
            "right after launch while the console is connected to "
            "the AP because a connection-error popup interrupts, a "
            "user reported this sequence instead: first join the "
            "console to SSID \"bedrop-offline\" once so the console "
            "remembers the network, then stop the offline AP, open "
            "Minecraft and press Play, and only when the \"Awaiting "
            "payload\" line appears press \"Start offline AP\". The "
            "console reconnects to the remembered network "
            "automatically and the send went through.\n"
            "2. Open Minecraft, press Play, and wait for the "
            "\"Awaiting payload at <IP>:9026\" line. The SD card "
            "must already contain the kaiHEN files (copy the "
            "contents of the kaihen-sdcard folder to the SD "
            "card root).\n\n"
            "3. In the Hosting tab's persistence section, pick "
            "the send method, enter the console IP shown (the "
            "DHCP-assigned IP fills in automatically offline) "
            "and the bedropFS-kaihen folder you obtained, then "
            "press Install persistence. The brick-risk "
            "confirmation dialog appears every time. Press "
            "\"Stop offline AP\" when finished.\n"
            "4. When the log shows \"persist install: OK\", close "
            "Minecraft normally, reopen it, and press Play. From "
            "then on, no PC or ESP32 is needed: Play alone "
            "reaches kaiHEN (kaiHEN ends at power-off, so Play "
            "is needed after every boot). After \"=== HEN IS "
            "RUNNING ===\", close Minecraft normally and hold R "
            "while opening a game twice.\n"
            "To remove it, use the Remove persistence button "
            "while the runner shows \"Awaiting payload\"; then "
            "close and reopen Minecraft to return to the "
            "original runner.\n"
            "Warning: bricking is possible. A failed wave may "
            "write to an unknown heap address and the risk is "
            "not zero. Read this first: "
            "https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n"
            "If \"STATE IS UNSAFE\" or \"STATE IS UNKNOWN\" "
            "appears, do not reboot normally; hard reboot by "
            "holding the power button for 15 seconds.\n"
            "Verification status: a full join -> pack -> "
            "runner -> persistence -> kaiHEN -> hbmenu run on a "
            "target console (FW 23.0.1) is verified by Alberto "
            "Antonio Mariscal on an ESP32-S2 Mini (12/12 "
            "joins). It has not been tested on the author's "
            "consoles (the 23.0.1-or-lower units have no cached "
            "friend, and the units with a cached friend are on "
            "23.6.0, out of scope). The ESP32 offline send is "
            "unverified on hardware."
        ),
        "guide_trouble_title": "9. Troubleshooting",
        "guide_trouble_body": (
            "• World does not appear: the console most likely has "
            "no cached friend. The NSA ID in the advertisement is "
            "checked against the console's friend cache, so an "
            "unlinked, always-offline console will not show it. Do "
            "not take the target console online to sync friends "
            "(firmware-update risk).\n"
            "• Version mismatch: check Minecraft is exactly 26.62 "
            "and firmware is 23.0.1 or lower. Never update online.\n"
            "• ESP32 port not found: use the native USB socket "
            "(not the UART socket), try another cable, refresh "
            "the port list, and try "
            "connecting/flashing while holding BOOT.\n"
            "• nxapi account mismatch: authenticate with the same "
            "Nintendo Account as the Minecraft user on the console "
            "and use that account's friend's NSA ID.\n"
            "• \"Failed to load resource pack\": the Payload "
            "runner pack cannot load with Japanese display "
            "language. Switch the display language to English, "
            "then join again. To delete the pack: opening "
            "Settings may crash with an error. In that case, "
            "delete the Minecraft save data from the console's "
            "Settings -> Data Management -> Manage Save Data "
            "(note: your worlds will also be deleted).\n"
            "• Cannot join / pack does not arrive: joining "
            "through pack delivery is verified on real hardware "
            "(FW 23.6.0), and a full run on a target console "
            "(FW 23.0.1) is verified by Alberto. Record LDN stats "
            "such as adv_tx, sta_connected, and auth_req, plus the "
            "stage where it stopped. Do not share the NSA ID or "
            "key material."
            "\n• Freezes right after launch during a persistence "
            "send: with the console already connected to the AP, a "
            "connection-error popup can interrupt Minecraft at "
            "launch and freeze it. Try the \"start the AP "
            "afterwards\" sequence in the note in chapter 8."
        ),
        "guide_credits_title": "Credits and status",
        "guide_credits_body": (
            "Gezine (original exploit) / falsidge (BedROP) / "
            "safenut (UI) / Belopode (bedROPldn LDN host method) / "
            "kinnay & Yannik (ldn package) / kayvzXD "
            "(bedropFS-kaihen: FS + kaiHEN port and persistence; "
            "see its README for upstream credits: "
            "https://github.com/kayvzXD/bedropFS-kaihen) / "
            "Alberto Antonio Mariscal (ESP32-S2 Mini port: "
            "https://github.com/amariscalc/bedropldn-windows-esp32) / "
            "ouncebrew (kaiHEN: https://github.com/ouncebrew/kaihen)\n\n"
            "Joining through pack delivery is verified on real "
            "hardware (FW 23.6.0); a full run on a target "
            "console (FW 23.0.1) is verified by Alberto "
            "(12/12 joins, persistence + kaiHEN + hbmenu)."
        ),
        "guide_copy": "Copy",
        "dialog_prod_keys": "Select prod.keys",
        "dialog_world_dir": "Select the bedROPldn save folder",
        "dialog_error_title": "Input error",
        "err_port": "Select the ESP32 serial port (e.g. COM5).",
        "err_prod_keys_missing": "Select the prod.keys file.",
        "err_prod_keys_not_found": "prod.keys not found: {path}",
        "err_world_missing": "Select the world folder (bedROPldn save).",
        "err_world_not_found": "World folder not found: {path}",
        "err_nsa_id": "Enter the NSA ID as 16 hexadecimal digits.",
        "err_channel": "Select channel 1, 6, or 11.",
    },
    "es": {
        "title": "bedROP LDN Host (Windows + ESP32-S3 / S2 Mini)",
        "subtitle": "Aloja un mundo de Minecraft desde Windows + ESP32-S3 / S2 Mini",
        "language": "Idioma",
        "prerequisites_title": "Requisitos previos (compruébalos)",
        "prerequisites": "• Minecraft en Switch 2 debe ser exactamente la v26.62 (ni superior ni inferior)\n• El firmware de Switch 2 debe ser 23.0.1 o inferior\n• Se necesita al menos 1 amigo en caché en la consola (sin uno, el mundo no aparecerá)\n• Nunca actualices en línea (se pasa de la versión necesaria y no se puede deshacer)\n• Solo es compatible el modelo multiidioma, que puede cambiar el idioma de visualización a inglés. El modelo nacional japonés no es compatible (su idioma de visualización no se puede cambiar a inglés, por lo que el paquete Payload runner no puede cargarse)\n• Aporta tu propio prod.keys (no está incluido). El mundo/los paquetes, bedropFS-kaihen y kaiHEN tampoco están incluidos, pero el botón \"Descargar archivos necesarios\" los obtiene de los repositorios oficiales de GitHub. Los archivos de kaiHEN para la tarjeta SD se descargan en una carpeta `kaihen-sdcard` junto al exe; copia el CONTENIDO de esa carpeta a la raíz de la tarjeta SD",
        "settings_title": "Ajustes",
        "port": "Puerto ESP32",
        "port_hint": "ESP32-S3: conector USB nativo; S2 Mini: USB-C (no el conector UART)",
        "refresh_ports": "Actualizar",
        "port_autodetected": "Puerto ESP32 detectado automáticamente: {port}",
        "port_candidates": "Se encontraron varios puertos tipo ESP32: {ports}. Selecciona uno manualmente.",
        "port_not_detected": "No se encontró ningún puerto tipo ESP32. Comprueba la conexión y actualiza, o selecciona un puerto manualmente.",
        "prod_keys": "prod.keys",
        "world_dir": "Carpeta del mundo",
        "paths_saved_hint": "Las ubicaciones de prod.keys y de la carpeta del mundo se guardan y se restauran en el siguiente inicio",
        "browse": "Examinar",
        "nsa_id": "NSA ID del amigo",
        "nsa_id_hint": "16 dígitos hexadecimales, nunca se guarda",
        "channel": "Canal",
        "board": "Placa",
        "board_esp32s3": "ESP32-S3",
        "board_esp32s3_supermini": "ESP32-S3 Super Mini",
        "board_esp32s2": "ESP32-S2 Mini",
        "flash_firmware": "Grabar firmware",
        "flash_hint": "Si falla, reinténtalo manteniendo BOOT pulsado",
        "flash_confirm_title": "Grabar firmware",
        "flash_confirm_body": "Graba el firmware {board} (0.2.0-bedrop) en el puerto seleccionado. Comprueba que la placa seleccionada coincide con tu placa (ESP32-S3: conector USB nativo; S2 Mini: USB-C; no el conector UART) y no la desconectes mientras se graba. Si falla, conéctala manteniendo BOOT pulsado e inténtalo de nuevo.\n\n¿Continuar?",
        "state_flashing": "Grabando",
        "download_title": "Descargar archivos necesarios",
        "download_hint": "Los archivos que no están incluidos se obtienen de los repositorios oficiales de GitHub solo cuando pulsas el botón, y los campos se rellenan automáticamente.\n- Mundo (carpeta de guardado): bedROPldn de Belopode https://github.com/Belopode/bedROPldn\n- Persistencia: bedropFS-kaihen de kayvzXD https://github.com/kayvzXD/bedropFS-kaihen\n- kaiHEN (archivos para la tarjeta SD, 20261201.1): ouncebrew https://github.com/ouncebrew/kaihen — extraídos en una carpeta `kaihen-sdcard` junto al exe; copia el CONTENIDO de `kaihen-sdcard` a la raíz de la tarjeta SD.\nDescargar de nuevo sustituye la descarga anterior.",
        "download_sd_warning": "⚠ HAZ ESTO PRIMERO: después de descargar, copia el CONTENIDO de la carpeta kaihen-sdcard a la raíz de la tarjeta SD. Sin esto, kaiHEN no arrancará.",
        "download_button": "Descargar archivos necesarios",
        "state_downloading": "Descargando",
        "persist_title": "Persistencia (bedropFS-kaihen)",
        "persist_hint": "Ejecuta esto después de instalar el paquete, con Minecraft mostrando \"Awaiting payload\" tras pulsar Play. bedropFS-kaihen no está incluido; obtenlo con el botón \"Descargar archivos necesarios\" o indica la carpeta que hayas conseguido por tu cuenta. La tarjeta SD debe contener los archivos de kaiHEN: copia el contenido de la carpeta `kaihen-sdcard` (creada junto al exe por la descarga) a la raíz de la tarjeta SD. Una vez instalada, en los siguientes arranques solo hace falta Play para llegar a kaiHEN (kaiHEN termina cuando la consola se apaga).",
        "persist_method": "Método de envío",
        "persist_method_offline": "ESP32 sin conexión (recomendado)",
        "persist_method_lan": "LAN normal",
        "offline_ap_start": "Iniciar AP sin conexión",
        "offline_ap_stop": "Detener AP sin conexión",
        "offline_hint": "El ESP32 crea un AP aislado (SSID \"bedrop-offline\", contraseña \"bedrop1234\"); la consola nunca llega a internet. Que la prueba de conexión muestre un error es normal (la marca en el punto de acceso indica conexión). Orden: inicia el AP, conecta la consola a ese SSID, pulsa Play en Minecraft, la IP se rellena automáticamente y luego instala. Requiere el firmware nuevo (0.2.0-bedrop). Excluyente con el alojamiento LDN.",
        "console_ip": "IP de la consola",
        "console_ip_hint": "IP de la línea Awaiting payload",
        "persist_dir": "Carpeta de bedropFS-kaihen",
        "persist_install": "Instalar persistencia",
        "persist_uninstall": "Eliminar persistencia",
        "persist_confirm_title": "Instalar persistencia (riesgo de brick)",
        "persist_confirm_body": "Instala la persistencia de bedropFS-kaihen.\n\n- Objetivo: solo firmware 23.0.1 o inferior y Minecraft exactamente 26.62\n- Es posible provocar un brick. Una oleada fallida puede escribir en una dirección de heap desconocida y el riesgo no es cero (advertencia del autor). Detalles: https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n- Haz primero una copia de seguridad de tus mundos\n- Si aparece \"STATE IS UNSAFE\" o \"STATE IS UNKNOWN\", no reinicies normalmente; haz un reinicio forzado manteniendo el botón de encendido durante 15 segundos\n- Una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini: 12/12 uniones, con persistencia + kaiHEN + hbmenu confirmados. El autor sigue sin poder probarla en sus propias consolas (sus unidades con 23.0.1 o inferior no tienen ningún amigo en caché)\n\n¿Continuar entendiendo esto?",
        "persist_uninstall_confirm_title": "Eliminar persistencia",
        "persist_uninstall_confirm_body": "Elimina la persistencia y restaura el Payload runner original. Asegúrate de que Minecraft muestra \"Awaiting payload\". Después, cierra Minecraft normalmente y vuelve a abrirlo.\n\n¿Continuar?",
        "state_persisting": "Instalando persistencia",
        "dialog_persist_dir": "Selecciona la carpeta de bedropFS-kaihen",
        "start": "Iniciar alojamiento",
        "hosting_hint": "Consulta la pestaña Guía. Completa los ajustes, pulsa Iniciar alojamiento y únete desde Minecraft en la Switch 2.",
        "stop": "Detener",
        "state_label": "Estado",
        "state_stopped": "Detenido",
        "state_preparing": "Preparando",
        "state_hosting": "Alojando",
        "state_stopping": "Deteniendo",
        "state_error": "Error",
        "progress_idle": "Progreso: en espera",
        "progress_flashing": "Progreso: grabando firmware",
        "progress_hosting": "Progreso: preparando el alojamiento",
        "progress_persist": "Progreso: enviando persistencia",
        "progress_offline": "Progreso: AP sin conexión",
        "progress_download": "Progreso: descargando archivos",
        "progress_done": "Progreso: terminado",
        "progress_error": "Progreso: error",
        "progress_done_flashing": "Progreso: grabación del firmware completada ✓",
        "progress_error_flashing": "Progreso: grabación del firmware fallida ✗",
        "progress_done_download": "Progreso: descarga completada ✓",
        "progress_error_download": "Progreso: descarga fallida ✗",
        "download_done_title": "Descarga completada",
        "download_done_body": "Se descargaron los archivos necesarios y se rellenaron los campos de la carpeta del mundo y de la carpeta de bedropFS-kaihen. También se creó una carpeta `kaihen-sdcard` junto al exe: copia su CONTENIDO a la raíz de la tarjeta SD.",
        "download_failed_title": "Descarga fallida",
        "download_failed_body": "La descarga de los archivos falló. Comprueba el error en el registro.",
        "flash_done_title": "Grabación completada",
        "flash_done_body": "La grabación del firmware se completó correctamente.",
        "flash_failed_title": "Grabación fallida",
        "flash_failed_body": "La grabación del firmware falló. Comprueba el error en el registro.",
        "stats_none": "Estadísticas LDN: (todavía ninguna)",
        "log_title": "Registro",
        "credits": "Créditos: Gezine / falsidge / safenut / Belopode / kinnay & Yannik / kayvzXD / ouncebrew (kaiHEN) / Alberto Antonio Mariscal (port a S2 Mini) (detalles en la pestaña Guía)",
        "status_notice": "Estado: la unión hasta la entrega del paquete está verificada en hardware real (FW 23.6.0); una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini: 12/12 uniones, con persistencia + kaiHEN + hbmenu confirmados. El autor sigue sin poder probar la ejecución completa en sus propias consolas (ningún amigo en caché en sus unidades con 23.0.1 o inferior). El envío de persistencia sin conexión mediante ESP32 sigue sin verificarse en hardware.",
        "tab_host": "Alojamiento",
        "tab_guide": "Guía",
        "guide_intro_title": "Acerca de esta herramienta",
        "guide_intro_body": "Esta es una versión para Windows + ESP32-S3 / S2 Mini del método de alojamiento LDN bedROPldn de Belopode (originalmente para Linux). El ESP32 sustituye al adaptador Wi-Fi capaz de inyección.\n\nLa unión hasta la entrega del paquete está verificada en hardware real (FW 23.6.0, Minecraft 26.62: unión, descarga del paquete de 7.4 MB, instalación completada). Una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini: 12/12 uniones, con persistencia + kaiHEN + hbmenu confirmados.\n\nEl autor sigue sin poder probar la ejecución completa en sus propias consolas (ningún amigo en caché en sus unidades con 23.0.1 o inferior), y el envío de persistencia sin conexión mediante ESP32 sigue sin verificarse en hardware.",
        "guide_prepare_title": "1. Lo que necesitas",
        "guide_prepare_body": "• Un PC con Windows (la versión exe no necesita Python)\n• Una placa ESP32-S3 (conectada al conector USB nativo, no al conector UART) o un ESP32-S2 Mini (LOLIN S2 Mini, USB-C)\n• Una Switch 2 con firmware 23.0.1 o inferior, con Minecraft (edición de Switch 1) exactamente en la v26.62\n• Al menos 1 amigo en caché en la consola\n• prod.keys de tu propia Switch 1\n• La carpeta de guardado de bedROPldn (mundo + paquetes), bedropFS-kaihen y los archivos de kaiHEN para la tarjeta SD (el botón \"Descargar archivos necesarios\" los obtiene; consulta el capítulo 2)\n• El NSA ID del amigo en caché (16 dígitos hexadecimales)\n• Solo es compatible el modelo multiidioma, que puede cambiar el idioma de visualización a inglés. El modelo nacional japonés no es compatible (su idioma de visualización no se puede cambiar a inglés, y con el idioma de visualización en japonés la instalación termina con \"Failed to load resource pack\" y el paquete Payload runner no puede cargarse)\n\nSi Minecraft está por debajo de 26.62, súbelo exactamente a 26.62 mediante la igualación local de versión desde otra consola. Si la otra consola es más nueva que 26.62, se pasará de la versión necesaria y no se podrá deshacer. Nunca actualices en línea.",
        "guide_firmware_title": "3. Graba el firmware del ESP32",
        "guide_firmware_body": "Conecta la placa (ESP32-S3: conector USB nativo; S2 Mini: USB-C; no el conector UART), selecciónala en \"Placa\" en la pestaña Alojamiento y pulsa \"Grabar firmware\". El puerto se detecta automáticamente y se escribe el binario incluido (0.2.0-bedrop). Si la grabación falla, conéctala manteniendo BOOT pulsado y reinténtalo.\n\nEn la versión exe, se necesita bedrop-esptool-helper.exe en la misma carpeta (borrarlo impide la grabación; nunca lo ejecutas tú, la GUI lo inicia automáticamente).\n",
        "guide_prod_keys_title": "4. Prepara prod.keys",
        "guide_prod_keys_body": "Prepara prod.keys tú mismo desde tu propia Switch 1. No está incluido en esta distribución.\n\nLa GUI solo toma la ruta del archivo y nunca muestra su contenido en pantalla, en registros ni en archivos. No pegues el contenido de prod.keys a nadie ni en un chat.",
        "guide_world_title": "2. Descarga los archivos necesarios (mundo, bedropFS-kaihen, kaiHEN)",
        "guide_world_body": "Pulsa \"Descargar archivos necesarios\" en la pestaña Alojamiento. El botón obtiene tres cosas de los repositorios oficiales de GitHub y rellena los campos automáticamente:\n\n1. La carpeta de guardado (mundo + paquetes) de bedROPldn de Belopode, y rellena la carpeta del mundo.\n\n2. bedropFS-kaihen de kayvzXD (persistencia), y rellena la carpeta de bedropFS-kaihen.\n\n3. Los archivos oficiales de kaiHEN 20261201.1 para la tarjeta SD, de ouncebrew, extraídos en una carpeta `kaihen-sdcard` junto al exe. Copia el CONTENIDO de la carpeta `kaihen-sdcard` a la raíz de la tarjeta SD (no la carpeta en sí).\n\nAlternativa manual: consigue bedROPldn y selecciona su carpeta de guardado (no selecciones directamente la carpeta de la versión BedROP Switch save), consigue bedropFS-kaihen y selecciona su carpeta, y consigue los archivos de kaiHEN para la tarjeta SD y copia su contenido a la raíz de la tarjeta SD. Nada de esto está incluido en esta distribución.\n\nFuentes:\nhttps://github.com/Belopode/bedROPldn\nhttps://github.com/kayvzXD/bedropFS-kaihen\nhttps://github.com/ouncebrew/kaihen",
        "guide_nsa_title": "5. Consigue el NSA ID de un amigo",
        "guide_nsa_body": "Consigue el NSA ID con nxapi. En un PC con Node.js (npm) instalado, pega los comandos siguientes en PowerShell, una línea cada vez.\n\n1. La primera línea instala nxapi.\n\n2. La segunda línea autentica. Inicia sesión con la misma cuenta Nintendo que el usuario que juega a Minecraft en la consola y sigue las instrucciones en pantalla. Si se muestra un enlace de autenticación, ábrelo en tu navegador, inicia sesión y vuelve según se indique. No pegues enlaces de autenticación ni tokens a nadie ni en un chat.\n\n3. La tercera línea muestra tu lista de amigos como una tabla. Elige un amigo que esté en caché en la consola y copia los 16 dígitos hexadecimales de la columna \"NSA ID\" de esa fila en el campo NSA ID del amigo de la pestaña Alojamiento. Usa el NSA ID de un amigo, no el tuyo.\n\nNo pegues el NSA ID a nadie ni en un chat. El NSA ID introducido se refleja en el ejemplo de comando CLI de abajo, así que ten cuidado con compartir pantalla y con las capturas. Esta aplicación nunca guarda el NSA ID ni lo escribe en el registro.",
        "guide_hosting_title": "6. Aloja, únete y comprueba el paquete",
        "guide_hosting_body": "1. Haz primero una copia de seguridad de tus mundos de Minecraft. Pon el idioma de visualización en inglés (el paquete Payload runner no puede cargarse con el idioma de visualización en japonés, y se ha advertido de cierres).\n\n2. En la GUI, comprueba el puerto (detectado automáticamente; actualiza o elige manualmente si es incorrecto), prod.keys, la carpeta de guardado, el NSA ID y el canal, y luego pulsa Iniciar alojamiento.\n\n3. En Minecraft en Switch 2, pulsa Y, elige Local Wireless, luego abre Play y la pestaña Friends.\n\n4. Únete al mundo BedrockLDN cuando aparezca. Acepta la descarga del paquete de recursos si se te pide.\n\n5. Después de entrar en el mundo, pulsa + y elige Save & Quit, y luego espera a que termine la instalación.\n\n6. Comprueba en Settings -> Global Resource Packs el paquete payload. Para borrarlo: abrir Settings puede cerrarse con un error. En ese caso, borra los datos de guardado de Minecraft desde Settings -> Data Management -> Manage Save Data de la consola (nota: tus mundos también se borrarán).\n\n7. Pulsa Detener en la GUI cuando termines.\n\nNota: la unión hasta la entrega del paquete está verificada en hardware real (FW 23.6.0), y una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini (12/12 uniones). Si falla, consulta la sección de solución de problemas y las estadísticas LDN del registro.",
        "guide_cli_title": "7. Aloja desde la CLI (copiar y pegar)",
        "guide_cli_body": "Usa este comando para ejecutar desde PowerShell en lugar de la GUI. El puerto, la ruta de prod.keys, la ruta de la carpeta del mundo, el canal y el NSA ID introducidos en la pestaña Alojamiento se reflejan automáticamente.\n\nEl NSA ID se refleja en el ejemplo de comando, así que ten cuidado con compartir pantalla, las capturas y el contenido del portapapeles. El NSA ID nunca se guarda en un archivo ni se escribe en el registro. Los campos que aún no hayas rellenado quedan como marcadores de posición.",
        "guide_persist_title": "8. Persistencia (bedropFS-kaihen)",
        "guide_persist_body": "Más allá de la entrega del paquete, la escalada de privilegios FS, el inicio de kaiHEN y la persistencia los proporciona bedropFS-kaihen de kayvzXD. Esta herramienta no lo incluye; obtenlo del repositorio oficial de GitHub con el botón \"Descargar archivos necesarios\" (que también obtiene los archivos oficiales de kaiHEN para la tarjeta SD en una carpeta `kaihen-sdcard` junto al exe), u obtenlo por tu cuenta. Solo envía los artefactos de dist/persist al runner.\n\nConsíguelo en: https://github.com/kayvzXD/bedropFS-kaihen\n\n1. Detén el alojamiento. Dos métodos de envío: ESP32 sin conexión (recomendado): con el firmware nuevo (0.2.0-bedrop) grabado, pulsa \"Iniciar AP sin conexión\" y conecta la consola al SSID Wi-Fi \"bedrop-offline\" (contraseña \"bedrop1234\"). Ese AP no tiene conexión a internet, así que la consola nunca toca internet (excluyente con el alojamiento LDN). O LAN normal: pon la Switch 2 y el PC en la misma LAN (el envío de persistencia es TCP al puerto 9026, no LDN).\n\nNota (solución reportada por un usuario): si Minecraft se congela justo después de iniciarse estando conectado al AP porque aparece una ventana de error de conexión, un usuario reportó esta secuencia: primero conecta la consola al SSID \"bedrop-offline\" una vez para que la consola recuerde la red, luego detén el AP sin conexión, abre Minecraft y pulsa Play, y solo cuando aparezca la línea \"Awaiting payload\" pulsa \"Iniciar AP sin conexión\". La consola se reconecta automáticamente a la red recordada y el envío se completó.\n\n2. Abre Minecraft, pulsa Play y espera la línea \"Awaiting payload at <IP>:9026\". La tarjeta SD ya debe contener los archivos de kaiHEN: copia el contenido de la carpeta `kaihen-sdcard` (creada junto al exe por el botón \"Descargar archivos necesarios\") a la raíz de la tarjeta SD antes de este paso.\n\n3. En la sección de persistencia de la pestaña Alojamiento, elige el método de envío, introduce la IP de la consola mostrada (la IP asignada por DHCP se rellena automáticamente sin conexión) y la carpeta de bedropFS-kaihen que obtuviste, y luego pulsa Instalar persistencia. El diálogo de confirmación de riesgo de brick aparece cada vez. Pulsa \"Detener AP sin conexión\" cuando termines.\n\n4. Cuando el registro muestre \"persist install: OK\", cierra Minecraft normalmente, vuelve a abrirlo y pulsa Play. A partir de entonces no se necesita PC ni ESP32: solo Play llega a kaiHEN (kaiHEN termina al apagar, así que Play es necesario después de cada arranque). Después de \"=== HEN IS RUNNING ===\", cierra Minecraft normalmente y mantén R mientras abres un juego dos veces.\n\nPara eliminarla, usa el botón Eliminar persistencia mientras el runner muestra \"Awaiting payload\"; luego cierra y vuelve a abrir Minecraft para volver al runner original.\n\nAdvertencia: es posible provocar un brick. Una oleada fallida puede escribir en una dirección de heap desconocida y el riesgo no es cero. Lee esto primero: https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n\nSi aparece \"STATE IS UNSAFE\" o \"STATE IS UNKNOWN\", no reinicies normalmente; haz un reinicio forzado manteniendo el botón de encendido durante 15 segundos.\n\nEstado de verificación: una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini: 12/12 uniones, con persistencia + kaiHEN + hbmenu confirmados. El autor sigue sin poder probar la ejecución completa en sus propias consolas: las tres unidades con firmware 23.0.1 o inferior no tienen ningún amigo en caché, y las dos unidades con un amigo en caché están en 23.6.0, fuera del alcance. El envío sin conexión mediante ESP32 sigue sin verificarse en hardware.",
        "guide_trouble_title": "9. Solución de problemas",
        "guide_trouble_body": "• El mundo no aparece: lo más probable es que la consola no tenga ningún amigo en caché. El NSA ID del anuncio se comprueba contra la caché de amigos de la consola, así que una consola no vinculada y siempre sin conexión no lo mostrará. No conectes la consola objetivo a internet para sincronizar amigos (riesgo de actualización de firmware).\n• Discrepancia de versión: comprueba que Minecraft es exactamente 26.62 y que el firmware es 23.0.1 o inferior. Nunca actualices en línea.\n• Puerto ESP32 no encontrado: usa el conector USB nativo (no el conector UART), prueba otro cable, actualiza la lista de puertos e intenta conectar/grabar manteniendo BOOT pulsado.\n• Discrepancia de cuenta de nxapi: autentícate con la misma cuenta Nintendo que el usuario de Minecraft en la consola y usa el NSA ID de un amigo de esa cuenta.\n• \"Failed to load resource pack\": el paquete Payload runner no puede cargarse con el idioma de visualización en japonés. Cambia el idioma de visualización a inglés y luego únete de nuevo. Para borrar el paquete: abrir Settings puede cerrarse con un error. En ese caso, borra los datos de guardado de Minecraft desde Settings -> Data Management -> Manage Save Data de la consola (nota: tus mundos también se borrarán).\n• No se puede unir / el paquete no llega: la unión hasta la entrega del paquete está verificada en hardware real (FW 23.6.0), y una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini (12/12 uniones). Registra estadísticas LDN como adv_tx, sta_connected y auth_req, además de la etapa en la que se detuvo. No compartas el NSA ID ni material de claves.\n• Se congela justo después de iniciar durante el envío de persistencia: con la consola ya conectada al AP, una ventana de error de conexión puede interrumpir Minecraft al inicio y congelarlo. Prueba la secuencia de \"iniciar el AP después\" de la nota del capítulo 8.",
        "guide_credits_title": "Créditos y estado",
        "guide_credits_body": "Gezine (exploit original) / falsidge (BedROP) / safenut (UI) / Belopode (método de alojamiento LDN bedROPldn) / kinnay & Yannik (paquete ldn) / kayvzXD (bedropFS-kaihen: port de FS + kaiHEN y persistencia; consulta su README para los créditos anteriores: https://github.com/kayvzXD/bedropFS-kaihen) / ouncebrew (kaiHEN: https://github.com/ouncebrew/kaihen) / Alberto Antonio Mariscal (port a ESP32-S2 Mini: https://github.com/amariscalc/bedropldn-windows-esp32)\n\nEstado: la unión hasta la entrega del paquete está verificada en hardware real (FW 23.6.0); una ejecución completa en una consola objetivo (FW 23.0.1, Minecraft 26.62, amigo en caché) fue verificada por Alberto Antonio Mariscal en un ESP32-S2 Mini: 12/12 uniones, con persistencia + kaiHEN + hbmenu confirmados. El autor sigue sin poder probar la ejecución completa en sus propias consolas (ningún amigo en caché en sus unidades con 23.0.1 o inferior). El envío de persistencia sin conexión mediante ESP32 sigue sin verificarse en hardware.",
        "guide_copy": "Copiar",
        "dialog_prod_keys": "Selecciona prod.keys",
        "dialog_world_dir": "Selecciona la carpeta de guardado de bedROPldn",
        "dialog_error_title": "Error de entrada",
        "err_port": "Selecciona el puerto serie del ESP32 (p. ej., COM5).",
        "err_prod_keys_missing": "Selecciona el archivo prod.keys.",
        "err_prod_keys_not_found": "prod.keys no encontrado: {path}",
        "err_world_missing": "Selecciona la carpeta del mundo (guardado de bedROPldn).",
        "err_world_not_found": "Carpeta del mundo no encontrada: {path}",
        "err_nsa_id": "Introduce el NSA ID como 16 dígitos hexadecimales.",
        "err_channel": "Selecciona el canal 1, 6 u 11.",
    },
    "pt": {
        "title": "bedROP LDN Host (Windows + ESP32-S3 / S2 Mini)",
        "subtitle": "Hospede um mundo do Minecraft a partir do Windows + ESP32-S3 / S2 Mini",
        "language": "Idioma",
        "prerequisites_title": "Pré-requisitos (verifique)",
        "prerequisites": "• O Minecraft no Switch 2 precisa ser exatamente a v26.62 (nem maior nem menor)\n• O firmware do Switch 2 precisa ser 23.0.1 ou inferior\n• É necessário pelo menos 1 amigo em cache no console (sem um, o mundo não aparecerá)\n• Nunca atualize online (passa da versão necessária e não dá para desfazer)\n• Somente o modelo multilíngue, que pode trocar o idioma de exibição para inglês, é compatível. O modelo doméstico japonês não é compatível (o idioma de exibição dele não pode ser trocado para inglês, então o pacote Payload runner não consegue carregar)\n• Forneça seu próprio prod.keys (não está incluído). O mundo/os pacotes, o bedropFS-kaihen e o kaiHEN também não estão incluídos, mas o botão \"Baixar arquivos necessários\" os busca nos repositórios oficiais do GitHub. Os arquivos do kaiHEN para o cartão SD são baixados em uma pasta `kaihen-sdcard` ao lado do exe; copie o CONTEÚDO dessa pasta para a raiz do cartão SD",
        "settings_title": "Configurações",
        "port": "Porta do ESP32",
        "port_hint": "ESP32-S3: conector USB nativo; S2 Mini: USB-C (não o conector UART)",
        "refresh_ports": "Atualizar",
        "port_autodetected": "Porta do ESP32 detectada automaticamente: {port}",
        "port_candidates": "Foram encontradas várias portas do tipo ESP32: {ports}. Selecione uma manualmente.",
        "port_not_detected": "Nenhuma porta do tipo ESP32 foi encontrada. Verifique a conexão e atualize, ou selecione uma porta manualmente.",
        "prod_keys": "prod.keys",
        "world_dir": "Pasta do mundo",
        "paths_saved_hint": "Os locais do prod.keys e da pasta do mundo são salvos e restaurados na próxima abertura",
        "browse": "Procurar",
        "nsa_id": "NSA ID do amigo",
        "nsa_id_hint": "16 dígitos hexadecimais, nunca é salvo",
        "channel": "Canal",
        "board": "Placa",
        "board_esp32s3": "ESP32-S3",
        "board_esp32s3_supermini": "ESP32-S3 Super Mini",
        "board_esp32s2": "ESP32-S2 Mini",
        "flash_firmware": "Gravar firmware",
        "flash_hint": "Se falhar, tente de novo segurando o BOOT",
        "flash_confirm_title": "Gravar firmware",
        "flash_confirm_body": "Grave o firmware {board} (0.2.0-bedrop) na porta selecionada. Verifique se a placa selecionada corresponde à sua placa (ESP32-S3: conector USB nativo; S2 Mini: USB-C; não o conector UART) e não desconecte durante a gravação. Se falhar, conecte segurando o BOOT e tente de novo.\n\nContinuar?",
        "state_flashing": "Gravando",
        "download_title": "Baixar arquivos necessários",
        "download_hint": "Os arquivos que não estão incluídos são buscados nos repositórios oficiais do GitHub somente quando você aperta o botão, e os campos são preenchidos automaticamente.\n- Mundo (pasta de salvamento): bedROPldn de Belopode https://github.com/Belopode/bedROPldn\n- Persistência: bedropFS-kaihen de kayvzXD https://github.com/kayvzXD/bedropFS-kaihen\n- kaiHEN (arquivos para o cartão SD, 20261201.1): ouncebrew https://github.com/ouncebrew/kaihen — extraídos em uma pasta `kaihen-sdcard` ao lado do exe; copie o CONTEÚDO de `kaihen-sdcard` para a raiz do cartão SD.\nBaixar de novo substitui o download anterior.",
        "download_sd_warning": "⚠ FAÇA ISTO PRIMEIRO: depois de baixar, copie o CONTEÚDO da pasta kaihen-sdcard para a raiz do cartão SD. Sem isso, o kaiHEN não iniciará.",
        "download_button": "Baixar arquivos necessários",
        "state_downloading": "Baixando",
        "persist_title": "Persistência (bedropFS-kaihen)",
        "persist_hint": "Execute isto depois da instalação do pacote, com o Minecraft mostrando \"Awaiting payload\" após apertar Play. O bedropFS-kaihen não está incluído; busque-o com o botão \"Baixar arquivos necessários\" ou aponte para a pasta que você obteve por conta própria. O cartão SD precisa conter os arquivos do kaiHEN: copie o conteúdo da pasta `kaihen-sdcard` (criada ao lado do exe pelo download) para a raiz do cartão SD. Depois de instalada, nas próximas inicializações basta o Play para chegar ao kaiHEN (o kaiHEN termina quando o console desliga).",
        "persist_method": "Método de envio",
        "persist_method_offline": "ESP32 offline (recomendado)",
        "persist_method_lan": "LAN normal",
        "offline_ap_start": "Iniciar AP offline",
        "offline_ap_stop": "Parar AP offline",
        "offline_hint": "O ESP32 levanta um AP isolado (SSID \"bedrop-offline\", senha \"bedrop1234\"); o console nunca chega à internet. O teste de conexão mostrar erro é normal (a marca no ponto de acesso indica conexão). Ordem: inicie o AP, conecte o console a esse SSID, aperte Play no Minecraft, o IP é preenchido automaticamente e então instale. Requer o firmware novo (0.2.0-bedrop). Exclusivo com a hospedagem LDN.",
        "console_ip": "IP do console",
        "console_ip_hint": "IP da linha Awaiting payload",
        "persist_dir": "Pasta do bedropFS-kaihen",
        "persist_install": "Instalar persistência",
        "persist_uninstall": "Remover persistência",
        "persist_confirm_title": "Instalar persistência (risco de brick)",
        "persist_confirm_body": "Instale a persistência do bedropFS-kaihen.\n\n- Alvo: somente firmware 23.0.1 ou inferior e Minecraft exatamente 26.62\n- Brick é possível. Uma onda que falhar pode escrever em um endereço de heap desconhecido e o risco não é zero (aviso do autor). Detalhes: https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n- Faça backup dos seus mundos antes\n- Se aparecer \"STATE IS UNSAFE\" ou \"STATE IS UNKNOWN\", não reinicie normalmente; faça uma reinicialização forçada segurando o botão de energia por 15 segundos\n- Uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini: 12/12 entradas, com persistência + kaiHEN + hbmenu confirmados. O autor continua sem conseguir testá-la nos próprios consoles (as unidades dele com 23.0.1 ou inferior não têm nenhum amigo em cache)\n\nContinuar entendendo isso?",
        "persist_uninstall_confirm_title": "Remover persistência",
        "persist_uninstall_confirm_body": "Remova a persistência e restaure o Payload runner original. Certifique-se de que o Minecraft mostra \"Awaiting payload\". Depois, feche o Minecraft normalmente e abra de novo.\n\nContinuar?",
        "state_persisting": "Instalando persistência",
        "dialog_persist_dir": "Selecione a pasta do bedropFS-kaihen",
        "start": "Iniciar hospedagem",
        "hosting_hint": "Veja a aba Guia. Complete as configurações, pressione Iniciar hospedagem e entre pelo Minecraft no Switch 2.",
        "stop": "Parar",
        "state_label": "Status",
        "state_stopped": "Parado",
        "state_preparing": "Preparando",
        "state_hosting": "Hospedando",
        "state_stopping": "Parando",
        "state_error": "Erro",
        "progress_idle": "Progresso: ocioso",
        "progress_flashing": "Progresso: gravando firmware",
        "progress_hosting": "Progresso: preparando a hospedagem",
        "progress_persist": "Progresso: enviando persistência",
        "progress_offline": "Progresso: AP offline",
        "progress_download": "Progresso: baixando arquivos",
        "progress_done": "Progresso: concluído",
        "progress_error": "Progresso: erro",
        "progress_done_flashing": "Progresso: gravação do firmware concluída ✓",
        "progress_error_flashing": "Progresso: gravação do firmware falhou ✗",
        "progress_done_download": "Progresso: download concluído ✓",
        "progress_error_download": "Progresso: download falhou ✗",
        "download_done_title": "Download concluído",
        "download_done_body": "Os arquivos necessários foram baixados e os campos da pasta do mundo e da pasta do bedropFS-kaihen foram preenchidos. Uma pasta `kaihen-sdcard` também foi criada ao lado do exe: copie o CONTEÚDO dela para a raiz do cartão SD.",
        "download_failed_title": "Download falhou",
        "download_failed_body": "O download dos arquivos falhou. Verifique o erro no log.",
        "flash_done_title": "Gravação concluída",
        "flash_done_body": "A gravação do firmware foi concluída com sucesso.",
        "flash_failed_title": "Gravação falhou",
        "flash_failed_body": "A gravação do firmware falhou. Verifique o erro no log.",
        "stats_none": "Estatísticas LDN: (nenhuma ainda)",
        "log_title": "Log",
        "credits": "Créditos: Gezine / falsidge / safenut / Belopode / kinnay & Yannik / kayvzXD / ouncebrew (kaiHEN) / Alberto Antonio Mariscal (port para S2 Mini) (detalhes na aba Guia)",
        "status_notice": "Status: a entrada até a entrega do pacote está verificada em hardware real (FW 23.6.0); uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini: 12/12 entradas, com persistência + kaiHEN + hbmenu confirmados. O autor continua sem conseguir testar a execução completa nos próprios consoles (nenhum amigo em cache nas unidades dele com 23.0.1 ou inferior). O envio de persistência offline pelo ESP32 continua sem verificação em hardware.",
        "tab_host": "Hospedagem",
        "tab_guide": "Guia",
        "guide_intro_title": "Sobre esta ferramenta",
        "guide_intro_body": "Esta é uma versão para Windows + ESP32-S3 / S2 Mini do método de hospedagem LDN bedROPldn de Belopode (originalmente para Linux). O ESP32 substitui o adaptador Wi-Fi capaz de injeção.\n\nA entrada até a entrega do pacote está verificada em hardware real (FW 23.6.0, Minecraft 26.62: entrada, download do pacote de 7.4 MB, instalação concluída). Uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini: 12/12 entradas, com persistência + kaiHEN + hbmenu confirmados.\n\nO autor continua sem conseguir testar a execução completa nos próprios consoles (nenhum amigo em cache nas unidades dele com 23.0.1 ou inferior), e o envio de persistência offline pelo ESP32 continua sem verificação em hardware.",
        "guide_prepare_title": "1. O que você precisa",
        "guide_prepare_body": "• Um PC com Windows (a versão exe não precisa de Python)\n• Uma placa ESP32-S3 (conectada ao conector USB nativo, não ao conector UART) ou um ESP32-S2 Mini (LOLIN S2 Mini, USB-C)\n• Um Switch 2 com firmware 23.0.1 ou inferior, com Minecraft (edição de Switch 1) exatamente na v26.62\n• Pelo menos 1 amigo em cache no console\n• prod.keys do seu próprio Switch 1\n• A pasta de salvamento do bedROPldn (mundo + pacotes), o bedropFS-kaihen e os arquivos do kaiHEN para o cartão SD (o botão \"Baixar arquivos necessários\" os busca; veja o capítulo 2)\n• O NSA ID do amigo em cache (16 dígitos hexadecimais)\n• Somente o modelo multilíngue, que pode trocar o idioma de exibição para inglês, é compatível. O modelo doméstico japonês não é compatível (o idioma de exibição dele não pode ser trocado para inglês, e com o idioma de exibição em japonês a instalação termina com \"Failed to load resource pack\" e o pacote Payload runner não consegue carregar)\n\nSe o Minecraft estiver abaixo de 26.62, suba-o exatamente para 26.62 com a igualação local de versão a partir de outro console. Se o outro console for mais novo que 26.62, ele passará da versão necessária e não dará para desfazer. Nunca atualize online.",
        "guide_firmware_title": "3. Grave o firmware do ESP32",
        "guide_firmware_body": "Conecte a placa (ESP32-S3: conector USB nativo; S2 Mini: USB-C; não o conector UART), selecione-a em \"Placa\" na aba Hospedagem e aperte \"Gravar firmware\". A porta é detectada automaticamente e o binário incluído (0.2.0-bedrop) é gravado. Se a gravação falhar, conecte segurando o BOOT e tente de novo.\n\nNa versão exe, o bedrop-esptool-helper.exe na mesma pasta é necessário (apagá-lo quebra a gravação; você nunca o executa, a GUI o inicia automaticamente).\n",
        "guide_prod_keys_title": "4. Prepare o prod.keys",
        "guide_prod_keys_body": "Prepare o prod.keys você mesmo a partir do seu próprio Switch 1. Ele não está incluído nesta distribuição.\n\nA GUI só recebe o caminho do arquivo e nunca mostra o conteúdo dele na tela, em logs ou em arquivos. Não cole o conteúdo do prod.keys para ninguém nem em chats.",
        "guide_world_title": "2. Baixe os arquivos necessários (mundo, bedropFS-kaihen, kaiHEN)",
        "guide_world_body": "Aperte \"Baixar arquivos necessários\" na aba Hospedagem. O botão busca três coisas nos repositórios oficiais do GitHub e preenche os campos automaticamente:\n\n1. A pasta de salvamento (mundo + pacotes) do bedROPldn de Belopode, e preenche a pasta do mundo.\n\n2. O bedropFS-kaihen de kayvzXD (persistência), e preenche a pasta do bedropFS-kaihen.\n\n3. Os arquivos oficiais do kaiHEN 20261201.1 para o cartão SD, de ouncebrew, extraídos em uma pasta `kaihen-sdcard` ao lado do exe. Copie o CONTEÚDO da pasta `kaihen-sdcard` para a raiz do cartão SD (não a pasta em si).\n\nAlternativa manual: obtenha o bedROPldn e selecione a pasta de salvamento dele (não selecione diretamente a pasta da versão BedROP Switch save), obtenha o bedropFS-kaihen e selecione a pasta dele, e obtenha os arquivos do kaiHEN para o cartão SD e copie o conteúdo deles para a raiz do cartão SD. Nada disso está incluído nesta distribuição.\n\nFontes:\nhttps://github.com/Belopode/bedROPldn\nhttps://github.com/kayvzXD/bedropFS-kaihen\nhttps://github.com/ouncebrew/kaihen",
        "guide_nsa_title": "5. Obtenha o NSA ID de um amigo",
        "guide_nsa_body": "Obtenha o NSA ID com o nxapi. Em um PC com Node.js (npm) instalado, cole os comandos abaixo no PowerShell, uma linha de cada vez.\n\n1. A primeira linha instala o nxapi.\n\n2. A segunda linha autentica. Faça login com a mesma conta Nintendo do usuário que joga Minecraft no console e siga as instruções na tela. Se um link de autenticação for mostrado, abra-o no navegador, faça login e volte conforme indicado. Não cole links de autenticação nem tokens para ninguém nem em chats.\n\n3. A terceira linha mostra sua lista de amigos como uma tabela. Escolha um amigo que esteja em cache no console e copie os 16 dígitos hexadecimais da coluna \"NSA ID\" dessa linha para o campo NSA ID do amigo na aba Hospedagem. Use o NSA ID de um amigo, não o seu.\n\nNão cole o NSA ID para ninguém nem em chats. O NSA ID digitado é refletido no exemplo de comando CLI abaixo, então tome cuidado com compartilhamento de tela e capturas. Este aplicativo nunca salva o NSA ID nem o escreve no log.",
        "guide_hosting_title": "6. Hospede, entre e verifique o pacote",
        "guide_hosting_body": "1. Faça backup dos seus mundos do Minecraft antes. Coloque o idioma de exibição em inglês (o pacote Payload runner não consegue carregar com o idioma de exibição em japonês, e há avisos de travamentos).\n\n2. Na GUI, verifique a porta (detectada automaticamente; atualize ou escolha manualmente se estiver errada), o prod.keys, a pasta de salvamento, o NSA ID e o canal, e então aperte Iniciar hospedagem.\n\n3. No Minecraft no Switch 2, aperte Y, escolha Local Wireless, depois abra Play e a aba Friends.\n\n4. Entre no mundo BedrockLDN quando ele aparecer. Aceite o download do pacote de recursos se for solicitado.\n\n5. Depois de entrar no mundo, aperte + e escolha Save & Quit, e então espere a instalação terminar.\n\n6. Verifique em Settings -> Global Resource Packs o pacote payload. Para apagá-lo: abrir Settings pode travar com um erro. Nesse caso, apague os dados de salvamento do Minecraft em Settings -> Data Management -> Manage Save Data do console (observação: seus mundos também serão apagados).\n\n7. Aperte Parar na GUI quando terminar.\n\nObservação: a entrada até a entrega do pacote está verificada em hardware real (FW 23.6.0), e uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini (12/12 entradas). Se falhar, veja a seção de solução de problemas e as estatísticas LDN no log.",
        "guide_cli_title": "7. Hospede pela CLI (copiar e colar)",
        "guide_cli_body": "Use este comando para executar a partir do PowerShell em vez da GUI. A porta, o caminho do prod.keys, o caminho da pasta do mundo, o canal e o NSA ID digitados na aba Hospedagem são refletidos automaticamente.\n\nO NSA ID é refletido no exemplo de comando, então tome cuidado com compartilhamento de tela, capturas e o conteúdo da área de transferência. O NSA ID nunca é salvo em arquivo nem escrito no log. Os campos que você ainda não preencheu permanecem como espaços reservados.",
        "guide_persist_title": "8. Persistência (bedropFS-kaihen)",
        "guide_persist_body": "Além da entrega do pacote, a escalação de privilégio FS, a inicialização do kaiHEN e a persistência são fornecidas pelo bedropFS-kaihen de kayvzXD. Esta ferramenta não o inclui; busque-o no repositório oficial do GitHub com o botão \"Baixar arquivos necessários\" (que também busca os arquivos oficiais do kaiHEN para o cartão SD em uma pasta `kaihen-sdcard` ao lado do exe), ou obtenha-o por conta própria. Ela só envia os artefatos de dist/persist ao runner.\n\nObtenha-o em: https://github.com/kayvzXD/bedropFS-kaihen\n\n1. Pare a hospedagem. Dois métodos de envio: ESP32 offline (recomendado): com o firmware novo (0.2.0-bedrop) gravado, aperte \"Iniciar AP offline\" e conecte o console ao SSID Wi-Fi \"bedrop-offline\" (senha \"bedrop1234\"). Esse AP não tem conexão com a internet, então o console nunca toca a internet (exclusivo com a hospedagem LDN). Ou LAN normal: coloque o Switch 2 e o PC na mesma LAN (o envio de persistência é TCP para a porta 9026, não LDN).\n\nObservação (solução relatada por um usuário): se o Minecraft travar logo após iniciar enquanto conectado ao AP porque um pop-up de erro de conexão interrompe, um usuário relatou esta sequência: primeiro conecte o console ao SSID \"bedrop-offline\" uma vez para que o console memorize a rede, depois pare o AP offline, abra o Minecraft e aperte Play, e só quando a linha \"Awaiting payload\" aparecer aperte \"Iniciar AP offline\". O console se reconecta automaticamente à rede memorizada e o envio foi concluído.\n\n2. Abra o Minecraft, aperte Play e espere a linha \"Awaiting payload at <IP>:9026\". O cartão SD já precisa conter os arquivos do kaiHEN: copie o conteúdo da pasta `kaihen-sdcard` (criada ao lado do exe pelo botão \"Baixar arquivos necessários\") para a raiz do cartão SD antes desta etapa.\n\n3. Na seção de persistência da aba Hospedagem, escolha o método de envio, digite o IP do console mostrado (o IP atribuído por DHCP é preenchido automaticamente offline) e a pasta do bedropFS-kaihen que você obteve, e então aperte Instalar persistência. A caixa de confirmação de risco de brick aparece todas as vezes. Aperte \"Parar AP offline\" quando terminar.\n\n4. Quando o log mostrar \"persist install: OK\", feche o Minecraft normalmente, abra de novo e aperte Play. A partir daí, nenhum PC ou ESP32 é necessário: só o Play chega ao kaiHEN (o kaiHEN termina ao desligar, então o Play é necessário após cada inicialização). Depois de \"=== HEN IS RUNNING ===\", feche o Minecraft normalmente e segure R enquanto abre um jogo duas vezes.\n\nPara removê-la, use o botão Remover persistência enquanto o runner mostra \"Awaiting payload\"; depois feche e abra o Minecraft de novo para voltar ao runner original.\n\nAviso: brick é possível. Uma onda que falhar pode escrever em um endereço de heap desconhecido e o risco não é zero. Leia isto antes: https://github.com/kayvzXD/bedropFS-kaihen/blob/main/BRICK_RISKS.md\n\nSe aparecer \"STATE IS UNSAFE\" ou \"STATE IS UNKNOWN\", não reinicie normalmente; faça uma reinicialização forçada segurando o botão de energia por 15 segundos.\n\nStatus de verificação: uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini: 12/12 entradas, com persistência + kaiHEN + hbmenu confirmados. O autor continua sem conseguir testar a execução completa nos próprios consoles: as três unidades com firmware 23.0.1 ou inferior não têm nenhum amigo em cache, e as duas unidades com um amigo em cache estão na 23.6.0, fora do escopo. O envio offline pelo ESP32 continua sem verificação em hardware.",
        "guide_trouble_title": "9. Solução de problemas",
        "guide_trouble_body": "• O mundo não aparece: o mais provável é que o console não tenha nenhum amigo em cache. O NSA ID do anúncio é verificado contra o cache de amigos do console, então um console não vinculado e sempre offline não o mostrará. Não coloque o console-alvo online para sincronizar amigos (risco de atualização de firmware).\n• Incompatibilidade de versão: verifique se o Minecraft é exatamente 26.62 e se o firmware é 23.0.1 ou inferior. Nunca atualize online.\n• Porta do ESP32 não encontrada: use o conector USB nativo (não o conector UART), tente outro cabo, atualize a lista de portas e tente conectar/gravar segurando o BOOT.\n• Incompatibilidade de conta do nxapi: autentique-se com a mesma conta Nintendo do usuário do Minecraft no console e use o NSA ID de um amigo dessa conta.\n• \"Failed to load resource pack\": o pacote Payload runner não consegue carregar com o idioma de exibição em japonês. Troque o idioma de exibição para inglês e entre de novo. Para apagar o pacote: abrir Settings pode travar com um erro. Nesse caso, apague os dados de salvamento do Minecraft em Settings -> Data Management -> Manage Save Data do console (observação: seus mundos também serão apagados).\n• Não consegue entrar / o pacote não chega: a entrada até a entrega do pacote está verificada em hardware real (FW 23.6.0), e uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini (12/12 entradas). Registre estatísticas LDN como adv_tx, sta_connected e auth_req, além da etapa em que parou. Não compartilhe o NSA ID nem material de chaves.\n• Trava logo após iniciar durante o envio de persistência: com o console já conectado ao AP, um pop-up de erro de conexão pode interromper o Minecraft na inicialização e travá-lo. Tente a sequência de \"iniciar o AP depois\" da observação do capítulo 8.",
        "guide_credits_title": "Créditos e status",
        "guide_credits_body": "Gezine (exploit original) / falsidge (BedROP) / safenut (UI) / Belopode (método de hospedagem LDN bedROPldn) / kinnay & Yannik (pacote ldn) / kayvzXD (bedropFS-kaihen: port de FS + kaiHEN e persistência; veja o README dele para os créditos anteriores: https://github.com/kayvzXD/bedropFS-kaihen) / ouncebrew (kaiHEN: https://github.com/ouncebrew/kaihen) / Alberto Antonio Mariscal (port para ESP32-S2 Mini: https://github.com/amariscalc/bedropldn-windows-esp32)\n\nStatus: a entrada até a entrega do pacote está verificada em hardware real (FW 23.6.0); uma execução completa em um console-alvo (FW 23.0.1, Minecraft 26.62, amigo em cache) foi verificada por Alberto Antonio Mariscal em um ESP32-S2 Mini: 12/12 entradas, com persistência + kaiHEN + hbmenu confirmados. O autor continua sem conseguir testar a execução completa nos próprios consoles (nenhum amigo em cache nas unidades dele com 23.0.1 ou inferior). O envio de persistência offline pelo ESP32 continua sem verificação em hardware.",
        "guide_copy": "Copiar",
        "dialog_prod_keys": "Selecione o prod.keys",
        "dialog_world_dir": "Selecione a pasta de salvamento do bedROPldn",
        "dialog_error_title": "Erro de entrada",
        "err_port": "Selecione a porta serial do ESP32 (ex.: COM5).",
        "err_prod_keys_missing": "Selecione o arquivo prod.keys.",
        "err_prod_keys_not_found": "prod.keys não encontrado: {path}",
        "err_world_missing": "Selecione a pasta do mundo (salvamento do bedROPldn).",
        "err_world_not_found": "Pasta do mundo não encontrada: {path}",
        "err_nsa_id": "Digite o NSA ID como 16 dígitos hexadecimais.",
        "err_channel": "Selecione o canal 1, 6 ou 11.",
    },
}

# Backwards-compatible constants (Japanese defaults).
TITLE = STRINGS["ja"]["title"]
PREREQUISITES_TEXT = (
    STRINGS["ja"]["prerequisites_title"] + ":\n"
    + STRINGS["ja"]["prerequisites"]
)
CREDITS_TEXT = STRINGS["ja"]["credits"]

# Copyable command examples shown in the guide. Language-independent.
# The selected port / prod.keys path / world folder / channel are
# reflected so the commands can be pasted into PowerShell as-is.
# The NSA ID entered on the Hosting tab is reflected too, at the
# user's request; it is still never saved to a file or logged.
NSA_ID_PLACEHOLDER = "<NSA_ID>"


def _ps_quote(value: str) -> str:
    """Quote a value for PowerShell (single quotes, '' escapes ')."""
    return "'" + value.replace("'", "''") + "'"


def render_guide_commands(serial_port: str = "", prod_keys: str = "",
                          world_dir: str = "",
                          channel: int = 6,
                          nsa_id: str = "") -> dict[str, str]:
    """Guide commands with the current inputs reflected.

    Empty inputs stay as placeholders (COMx, <PROD_KEYS_PATH>,
    <WORLD_DIR>, <NSA_ID>) so copying never produces a broken
    command line. A non-empty NSA ID is reflected as entered
    (PowerShell-quoted); callers must not log or save it.
    """
    port = serial_port.strip() or "COMx"
    keys = prod_keys.strip() or "<PROD_KEYS_PATH>"
    world = world_dir.strip() or "<WORLD_DIR>"
    nsa = nsa_id.strip() or NSA_ID_PLACEHOLDER
    if channel not in CHANNELS:
        channel = 6
    return {
        "nxapi": (
            "npm install --global nxapi\n"
            "nxapi nso auth\n"
            "nxapi nso friends"
        ),
        "cli_host": (
            "cd host\n"
            f"python -m bedrop_host --nsa-id "
            f"{_ps_quote(nsa)} "
            f"--prod-keys {_ps_quote(keys)} `\n"
            f"    --world-dir {_ps_quote(world)} "
            f"--serial-port {port} --channel {channel}"
        ),
    }


# Default (placeholder) commands, kept for reuse/tests.
GUIDE_COMMANDS = render_guide_commands()

# (title key, body key, command key or None) in display order.
GUIDE_SECTIONS = (
    ("guide_intro_title", "guide_intro_body", None),
    ("guide_prepare_title", "guide_prepare_body", None),
    ("guide_world_title", "guide_world_body", None),
    ("guide_firmware_title", "guide_firmware_body", None),
    ("guide_prod_keys_title", "guide_prod_keys_body", None),
    ("guide_nsa_title", "guide_nsa_body", "nxapi"),
    ("guide_hosting_title", "guide_hosting_body", None),
    ("guide_cli_title", "guide_cli_body", "cli_host"),
    ("guide_persist_title", "guide_persist_body", None),
    ("guide_trouble_title", "guide_trouble_body", None),
    ("guide_credits_title", "guide_credits_body", None),
)


# Hosting-tab card order: prerequisites -> download -> settings
# -> persistence -> controls -> log (build_gui follows this).
HOSTING_SECTIONS = (
    "prerequisites", "download", "settings", "persist",
    "controls", "log",
)


def format_guide_body(text: str) -> str:
    """Insert blank lines between guide steps/bullets.

    The stored strings keep single newlines; display (and
    guide_text) gets paragraph spacing so dense step lists are
    readable. Existing blank lines are preserved.
    """
    text = re.sub(r"(?<!\n)\n(?=\d+\. )", "\n\n", text)
    text = re.sub(r"(?<!\n)\n(?=[•・])", "\n\n", text)
    return text


def guide_text(lang: str, serial_port: str = "", prod_keys: str = "",
               world_dir: str = "", channel: int = 6,
               nsa_id: str = "") -> str:
    """Full guide as plain text (for tests / reuse)."""
    table = strings(lang)
    commands = render_guide_commands(serial_port, prod_keys, world_dir,
                                     channel, nsa_id)
    parts = []
    for title_key, body_key, command_key in GUIDE_SECTIONS:
        parts.append(table[title_key])
        parts.append(format_guide_body(table[body_key]))
        if command_key is not None:
            parts.append(commands[command_key])
    return "\n\n".join(parts)

# References in the guide that become clickable links. URLs written
# out in the text link to themselves; the terms below link to the
# project page even where only the name is mentioned. Only https
# links are opened, always in the user's default browser.
GUIDE_TERM_LINKS = {
    "bedROPldn": "https://github.com/Belopode/bedROPldn",
    "Belopode": "https://github.com/Belopode/bedROPldn",
    "falsidge": "https://github.com/falsidge/bedROP",
    "kinnay": "https://github.com/kinnay/LDN",
    "nxapi": "https://gitlab.fancy.org.uk/samuel/nxapi",
    "ESP-IDF": "https://github.com/espressif/esp-idf",
    "kayvzXD": "https://github.com/kayvzXD/bedropFS-kaihen",
    "Alberto Antonio Mariscal":
        "https://github.com/amariscalc/bedropldn-windows-esp32",
    "bedropFS-kaihen": "https://github.com/kayvzXD/bedropFS-kaihen",
    "ouncebrew": "https://github.com/ouncebrew/kaihen",
}

_URL_RE = re.compile(r"https://[^\s）)]+")
_TERM_RE = re.compile(
    "|".join(re.escape(term) for term in
             sorted(GUIDE_TERM_LINKS, key=len, reverse=True)))


def guide_link_segments(text: str) -> list[tuple[str, str | None]]:
    """Split guide text into (segment, url-or-None) pieces.

    Joining the segments reproduces the original text exactly.
    URLs take priority so a term inside a URL is not linked twice.
    """
    segments: list[tuple[str, str | None]] = []
    pos = 0
    while pos < len(text):
        url_match = _URL_RE.search(text, pos)
        term_match = _TERM_RE.search(text, pos)
        candidates = [m for m in (url_match, term_match) if m]
        if not candidates:
            segments.append((text[pos:], None))
            break
        match = min(candidates, key=lambda m: (m.start(),
                                               -(m.end() - m.start())))
        if match.start() > pos:
            segments.append((text[pos:match.start()], None))
        if match is url_match:
            segments.append((match.group(), match.group()))
        else:
            segments.append((match.group(),
                             GUIDE_TERM_LINKS[match.group()]))
        pos = match.end()
    return [(seg, url) for seg, url in segments if seg]


def open_guide_link(url: str) -> bool:
    """Open an https guide link in the default browser."""
    if not url.startswith("https://"):
        return False
    return webbrowser.open(url)


def guide_body_height(text: str, width_chars: int = 92) -> int:
    """Estimate wrapped line count for a guide body Text widget.

    Used before the widget is mapped (the guide tab starts hidden,
    so displaylines would be meaningless then); the GUI refits the
    height from the real layout once the widget is visible.
    Full-width characters count roughly double, ASCII roughly half
    the width of a digit.
    """
    lines = 0
    for paragraph in text.split("\n"):
        units = 0.0
        for char in paragraph:
            if unicodedata.east_asian_width(char) in ("W", "F"):
                units += 1.9
            elif char == " ":
                units += 0.5
            elif ord(char) < 128:
                units += 0.55
            else:
                units += 1.0
        lines += max(1, int(units * 1.1 / width_chars) + 1)
    return max(1, lines)


# HostController reports canonical Japanese state names; the GUI maps
# them to the selected language for display.
STATE_KEYS = {
    "停止": "state_stopped",
    "準備中": "state_preparing",
    "ホスティング中": "state_hosting",
    "停止中": "state_stopping",
    "書き込み中": "state_flashing",
    "常駐化中": "state_persisting",
    "取得中": "state_downloading",
    "エラー": "state_error",
}


def strings(lang: str) -> dict[str, str]:
    """Return the string table for lang, falling back to Japanese."""
    return STRINGS.get(lang, STRINGS[DEFAULT_LANG])


def state_text(state: str, lang: str) -> str:
    """Localize a canonical HostController state name."""
    key = STATE_KEYS.get(state)
    if key is None:
        return state
    return strings(lang)[key]


def list_serial_ports() -> list[str]:
    """Enumerate serial ports via pyserial if available; [] otherwise."""
    return sorted(info["device"] for info in list_serial_port_infos())


def list_serial_port_infos() -> list[dict]:
    """Serial port details via pyserial; [] if unavailable.

    Each entry: device, description, manufacturer, product,
    vid, pid, hwid (values may be None/empty depending on OS).
    """
    try:
        from serial.tools import list_ports
    except Exception:
        return []
    try:
        ports = list_ports.comports()
    except Exception:
        return []
    infos = []
    for p in ports:
        infos.append({
            "device": p.device,
            "description": getattr(p, "description", "") or "",
            "manufacturer": getattr(p, "manufacturer", "") or "",
            "product": getattr(p, "product", "") or "",
            "vid": getattr(p, "vid", None),
            "pid": getattr(p, "pid", None),
            "hwid": getattr(p, "hwid", "") or "",
        })
    return infos


# USB IDs seen on supported boards: Espressif native USB
# Serial/JTAG (303A:1001, ESP32-S3), TinyUSB CDC (303A:4001,
# ESP32-S2 Mini after flashing), S2 ROM bootloader (303A:0002,
# while flashing), WCH CH343/CH340 (1A86:*), Silicon Labs CP210x
# (10C4:EA60). Native USB scores highest because this tool expects
# the native socket; UART bridges still count as candidates.
_ESP32_VID_SCORES = {0x303A: 100, 0x1A86: 60, 0x10C4: 60}
_ESP32_TEXT_HINTS = (
    "esp32", "espressif", "usb serial/jtag", "usb jtag",
    "tinyusb", "s2 mini", "lolin", "ch343", "ch340", "cp210",
)


def esp32_port_score(info: dict) -> int:
    """How ESP32-like a serial port looks (0 = no sign)."""
    score = _ESP32_VID_SCORES.get(info.get("vid"), 0)
    if info.get("vid") == 0x303A and info.get("pid") == 0x1001:
        score += 20  # ESP32-S3 native USB Serial/JTAG
    elif info.get("vid") == 0x303A and info.get("pid") == 0x4001:
        score += 20  # ESP32-S2 Mini TinyUSB CDC (flashed)
    elif info.get("vid") == 0x303A and info.get("pid") == 0x0002:
        score += 10  # ESP32-S2 ROM bootloader (flashing)
    text = " ".join(str(info.get(key, "")) for key in
                    ("description", "manufacturer", "product",
                     "hwid")).lower()
    if any(hint in text for hint in _ESP32_TEXT_HINTS):
        score += 40
    return score


def pick_esp32_port(
        infos: list[dict]) -> tuple[str | None, list[str]]:
    """Pick the ESP32-like port.

    Returns (device, candidates): device is set only when one
    candidate clearly wins; with several equal candidates device
    is None and the user selects manually from candidates.
    """
    scored = [(esp32_port_score(info), info["device"])
              for info in infos]
    candidates = [device for score, device in
                  sorted(scored, reverse=True) if score > 0]
    if not candidates:
        return None, []
    top_score = max(score for score, _ in scored)
    winners = [device for score, device in scored
               if score == top_score]
    if len(winners) == 1:
        return winners[0], candidates
    return None, candidates


def validate_inputs(serial_port: str, prod_keys: str, world_dir: str,
                    nsa_id_text: str, channel: int,
                    lang: str = DEFAULT_LANG) -> list[str]:
    """Return user-facing validation errors ([] = OK).

    Error messages never echo the NSA ID value.
    """
    s = strings(lang)
    errors: list[str] = []
    if not serial_port.strip():
        errors.append(s["err_port"])
    if not prod_keys.strip():
        errors.append(s["err_prod_keys_missing"])
    elif not Path(prod_keys).is_file():
        errors.append(s["err_prod_keys_not_found"].format(path=prod_keys))
    if not world_dir.strip():
        errors.append(s["err_world_missing"])
    elif not Path(world_dir).is_dir():
        errors.append(s["err_world_not_found"].format(path=world_dir))
    try:
        parse_nsa_id(nsa_id_text)
    except ValueError:
        errors.append(s["err_nsa_id"])
    if channel not in CHANNELS:
        errors.append(s["err_channel"])
    return errors


def build_args(serial_port: str, prod_keys: str, world_dir: str,
               nsa_id_text: str, channel: int,
               server_dir: str | None = None) -> argparse.Namespace:
    """Build the same Namespace shape cli.run_host expects.

    Default BDS folder: ./server from source; in exe form the
    per-user app-data folder, because the exe may live somewhere
    unwritable (e.g. Program Files) and its cwd is not reliable.
    """
    if server_dir is None:
        server_dir = str(app_data_dir() / "server") if is_frozen() \
            else "server"
    return argparse.Namespace(
        nsa_id=nsa_id_text.strip(),
        prod_keys=Path(prod_keys),
        world_dir=Path(world_dir),
        server_dir=Path(server_dir),
        world_name="BedrockLDN World",
        host_name="BedrockLDN",
        port=DEFAULT_PORT,
        bds_version=DEFAULT_BDS_VERSION,
        download_bds=False,
        start_bds=False,
        dry_run=False,
        serial_port=serial_port.strip(),
        channel=channel,
    )


SETTINGS_FILENAME = "settings.json"


def settings_path() -> Path:
    """Per-user settings file (writable in exe form too).

    On Windows this is
    ``%LOCALAPPDATA%\\bedropldn-windows-esp32\\settings.json``.
    """
    return app_data_dir() / SETTINGS_FILENAME


def load_gui_settings(path: Path | None = None) -> dict:
    """Load persisted GUI settings, sanitised.

    Returns ``{"prod_keys": str, "world_dir": str, "channel": int,
    "persist_dir": str}``.
    A saved path that no longer exists (prod.keys must be a file,
    the world folder a directory) comes back as "" so the field
    starts empty instead of pointing at something stale. A missing
    or corrupt file, or unexpected value types, fall back to
    defaults. Any other keys in the file (including an ``nsa_id``
    someone may have put there) are ignored: the NSA ID is never
    persisted or restored.
    """
    result = {"prod_keys": "", "world_dir": "", "channel": 6,
              "persist_dir": "", "persist_method": "offline",
              "lang": "", "board": DEFAULT_BOARD}
    try:
        raw = json.loads(
            (path or settings_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if not isinstance(raw, dict):
        return result
    prod_keys = raw.get("prod_keys")
    if isinstance(prod_keys, str) and prod_keys.strip() \
            and Path(prod_keys.strip()).is_file():
        result["prod_keys"] = prod_keys.strip()
    world_dir = raw.get("world_dir")
    if isinstance(world_dir, str) and world_dir.strip() \
            and Path(world_dir.strip()).is_dir():
        result["world_dir"] = world_dir.strip()
    channel = raw.get("channel")
    if channel in CHANNELS:
        result["channel"] = channel
    persist_dir = raw.get("persist_dir")
    if isinstance(persist_dir, str) and persist_dir.strip() \
            and Path(persist_dir.strip()).is_dir():
        result["persist_dir"] = persist_dir.strip()
    if raw.get("persist_method") in ("offline", "lan"):
        result["persist_method"] = raw["persist_method"]
    if raw.get("lang") in LANGUAGES:
        result["lang"] = raw["lang"]
    if raw.get("board") in BOARDS:
        result["board"] = raw["board"]
    return result


def save_gui_settings(prod_keys: str, world_dir: str,
                      channel: int = 6,
                      path: Path | None = None,
                      persist_dir: str = "",
                      persist_method: str = "offline",
                      lang: str = "",
                      board: str = DEFAULT_BOARD) -> bool:
    """Persist the prod.keys / world / persist folder paths.

    Only these paths (and channel) are written -- never the NSA ID
    or the console IP. The write is
    atomic (temp file + replace) and failures are swallowed
    (returns False) so a read-only profile cannot break the GUI.
    """
    data = {
        "prod_keys": (prod_keys or "").strip(),
        "world_dir": (world_dir or "").strip(),
        "channel": channel if channel in CHANNELS else 6,
        "persist_dir": (persist_dir or "").strip(),
        "persist_method": persist_method
        if persist_method in ("offline", "lan") else "offline",
        "lang": lang if lang in LANGUAGES else "",
        "board": board if board in BOARDS else DEFAULT_BOARD,
    }
    target = path or settings_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        tmp.replace(target)
    except OSError:
        return False
    return True


class StopWait:
    """wait() for HostDeps: sleeps briefly, raises on stop request.

    KeyboardInterrupt is what run_host already handles as a clean
    shutdown, so the GUI stop path reuses the CLI cleanup exactly.
    """

    def __init__(self) -> None:
        self.stop_event = threading.Event()

    def request_stop(self) -> None:
        self.stop_event.set()

    def __call__(self) -> None:
        if self.stop_event.wait(0.2):
            raise KeyboardInterrupt


def parse_stats_line(text: str) -> str | None:
    """Extract the LDN stats payload from a log line, if present."""
    marker = "LDN stats:"
    idx = text.find(marker)
    if idx < 0:
        return None
    return text[idx + len(marker):].strip()


# --- progress reporting -------------------------------------------
# Controllers emit (op, fraction, status) events: op is one of
# "flashing" / "hosting" / "persist" / "offline" / "download",
# fraction is
# 0.0..1.0 for determinate progress or None when the remaining
# time is unknown (the GUI shows an indeterminate bar), and
# status is "running" / "done" / "error". On error the fraction
# is None and the GUI keeps the last determinate value.

_ESPTOOL_PERCENT_RE = re.compile(r"\((\d+(?:\.\d+)?)\s*%\)")
_HOST_STEP_RE = re.compile(r"\[(\d+)/(\d+)\]")


def parse_esptool_percent(text: str) -> float | None:
    """Percent from an esptool line like "Writing at 0x.. (42 %)".

    Returns 0.0..1.0, or None when the line carries no percent.
    """
    match = _ESPTOOL_PERCENT_RE.search(text)
    if match is None:
        return None
    return min(1.0, max(0.0, float(match.group(1)) / 100.0))


def parse_host_step(text: str) -> tuple[int, int] | None:
    """(step, total) from a "[n/5]" hosting log line, if present."""
    match = _HOST_STEP_RE.search(text)
    if match is None:
        return None
    step, total = int(match.group(1)), int(match.group(2))
    if total < 2 or not 1 <= step <= total:
        return None
    return step, total


def host_step_fraction(step: int, total: int) -> float | None:
    """Determinate fraction for a hosting step.

    Step 1 (BDS download / preparation) can take an unknown
    amount of time, so it stays indeterminate (None); the last
    step means hosting is up, i.e. preparation is complete.
    """
    if step <= 1:
        return None
    return (step - 1) / (total - 1)


class _QueueLogHandler(logging.Handler):
    def __init__(self, out_queue: "queue.Queue[str]") -> None:
        super().__init__(level=logging.INFO)
        self._queue = out_queue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._queue.put(self.format(record))
        except Exception:
            pass


class HostController:
    """Runs cli.run_host on a thread; GUI-agnostic and testable."""

    def __init__(self, on_log, on_state, run_host_fn=run_host,
                 on_progress=None) -> None:
        self._on_log = on_log
        self._on_state = on_state
        self._on_progress = on_progress
        self._run_host = run_host_fn
        self._thread: threading.Thread | None = None
        self._stop_wait: StopWait | None = None
        self.state = "停止"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _set_state(self, state: str) -> None:
        self.state = state
        self._on_state(state)

    def _progress(self, fraction, status: str = "running") -> None:
        if self._on_progress is not None:
            self._on_progress(("hosting", fraction, status))

    def _log(self, text: str) -> None:
        if "[5/5]" in text and self.state == "準備中":
            self._set_state("ホスティング中")
        parsed = parse_host_step(text)
        if parsed is not None:
            step, total = parsed
            fraction = host_step_fraction(step, total)
            self._progress(
                fraction,
                "done" if step >= total else "running")
        self._on_log(text)

    def start(self, args: argparse.Namespace,
              lang_getter=None) -> None:
        if self.running:
            return
        self._stop_wait = StopWait()
        deps = HostDeps(wait=self._stop_wait, print_fn=self._log,
                        lang=lang_getter or "ja")
        self._set_state("準備中")
        self._progress(None)

        def worker() -> None:
            handler = _QueueLogHandler(_LogQueue(self._log))
            root = logging.getLogger()
            root.addHandler(handler)
            if root.level > logging.INFO or root.level == logging.NOTSET:
                root.setLevel(logging.INFO)
            try:
                self._run_host(args, deps)
                self._progress(1.0, "done")
                self._set_state("停止")
            except CliError as exc:
                self._log(f"error: {exc}")
                self._progress(None, "error")
                self._set_state("エラー")
            except Exception as exc:  # never leak args/NSA into the log
                self._log(f"error: {type(exc).__name__}: {exc}")
                self._progress(None, "error")
                self._set_state("エラー")
            finally:
                root.removeHandler(handler)

        self._thread = threading.Thread(
            target=worker, name="bedrop-host-gui", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self.running and self._stop_wait is not None:
            self._set_state("停止中")
            self._stop_wait.request_stop()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


class FlashController:
    """Runs firmware flashing on a thread; GUI-agnostic."""

    def __init__(self, on_log, on_state,
                 flash_fn=flash_firmware,
                 busy_state: str = "書き込み中",
                 on_progress=None) -> None:
        self._on_log = on_log
        self._on_state = on_state
        self._on_progress = on_progress
        self._flash = flash_fn
        self._max_fraction = 0.0
        self._busy_state = busy_state
        self._thread: threading.Thread | None = None
        self.state = "停止"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _set_state(self, state: str) -> None:
        self.state = state
        self._on_state(state)

    def _progress(self, fraction, status: str = "running") -> None:
        if self._on_progress is not None:
            self._on_progress(("flashing", fraction, status))

    def _log(self, text: str) -> None:
        # esptool reports "(42 %)" while writing; until the first
        # percent appears (connecting / erasing) the bar stays
        # indeterminate. Percent restarts per image in trio form,
        # so keep the bar monotonic within one run.
        fraction = parse_esptool_percent(text)
        if fraction is not None:
            self._max_fraction = max(self._max_fraction, fraction)
            self._progress(self._max_fraction)
        self._on_log(text)

    def start(self, port: str, board: str = DEFAULT_BOARD,
              lang="ja") -> None:
        if self.running:
            return
        self._max_fraction = 0.0
        self._set_state(self._busy_state)
        self._progress(None)

        def worker() -> None:
            try:
                ok = self._flash(port, self._log, board=board,
                                 lang=lang)
            except Exception as exc:
                self._on_log(f"error: {type(exc).__name__}: {exc}")
                ok = False
            self._progress(1.0 if ok else None,
                           "done" if ok else "error")
            self._set_state("停止" if ok else "エラー")

        self._thread = threading.Thread(
            target=worker, name="bedrop-flash-gui", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


class PersistController:
    """Runs run_persist on a thread; GUI-agnostic and testable."""

    def __init__(self, on_log, on_state,
                 persist_fn=run_persist, on_progress=None) -> None:
        self._on_log = on_log
        self._on_state = on_state
        self._on_progress = on_progress
        self._persist = persist_fn
        self._thread: threading.Thread | None = None
        self.state = "停止"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _set_state(self, state: str) -> None:
        self.state = state
        self._on_state(state)

    def start(self, console_ip: str, folder: str,
              uninstall: bool = False, lang: str = DEFAULT_LANG,
              runner=None) -> None:
        if self.running:
            return
        self._set_state("常駐化中")
        if self._on_progress is not None:
            # The runner gives no percent; indeterminate until
            # the OK marker / failure comes back.
            self._on_progress(("persist", None, "running"))
        persist_fn = runner or self._persist

        def worker() -> None:
            try:
                ok = persist_fn(
                    console_ip, folder, uninstall=uninstall,
                    log=self._on_log, lang=lang)
            except PersistError as exc:
                self._on_log(f"error: {exc}")
                ok = False
            except Exception as exc:
                self._on_log(f"error: {type(exc).__name__}: {exc}")
                ok = False
            if self._on_progress is not None:
                self._on_progress(
                    ("persist", 1.0 if ok else None,
                     "done" if ok else "error"))
            self._set_state("停止" if ok else "エラー")

        self._thread = threading.Thread(
            target=worker, name="bedrop-persist-gui", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


class DownloadController:
    """Runs fetch_required_files on a thread; GUI-agnostic.

    on_done receives {"world_dir": Path, "persist_dir": Path,
    "kaihen_dir": Path} on success so the GUI can fill the
    fields (via its queue).
    """

    def __init__(self, on_log, on_state, on_done=None,
                 fetch_fn=fetch_required_files,
                 on_progress=None) -> None:
        self._on_log = on_log
        self._on_state = on_state
        self._on_done = on_done
        self._on_progress = on_progress
        self._fetch = fetch_fn
        self._thread: threading.Thread | None = None
        self.state = "停止"

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _set_state(self, state: str) -> None:
        self.state = state
        self._on_state(state)

    def _progress(self, fraction, status: str = "running") -> None:
        if self._on_progress is not None:
            self._on_progress(("download", fraction, status))

    def start(self, lang: str = DEFAULT_LANG) -> None:
        if self.running:
            return
        self._set_state("取得中")
        self._progress(None)

        def worker() -> None:
            try:
                result = self._fetch(
                    log=self._on_log,
                    on_progress=lambda f: self._progress(f),
                    lang=lang)
            except DownloadError as exc:
                self._on_log(f"error: {exc}")
                self._progress(None, "error")
                self._set_state("エラー")
                return
            except Exception as exc:
                self._on_log(f"error: {type(exc).__name__}: {exc}")
                self._progress(None, "error")
                self._set_state("エラー")
                return
            self._progress(1.0, "done")
            if self._on_done is not None:
                self._on_done(result)
            self._set_state("停止")

        self._thread = threading.Thread(
            target=worker, name="bedrop-download-gui", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


class _LogQueue:
    """Minimal queue shim so _QueueLogHandler can call the GUI log."""

    def __init__(self, on_log) -> None:
        self._on_log = on_log

    def put(self, text: str) -> None:
        self._on_log(text)


# Dark, calm palette with a blue accent. ttk "clam" is the only
# built-in theme that honours these colours on Windows too.
COLORS = {
    "bg": "#161a22",
    "card": "#202635",
    "card_border": "#2e3648",
    "field": "#141922",
    "text": "#e8edf5",
    "muted": "#9aa7bc",
    "accent": "#4da3ff",
    "accent_active": "#6db3ff",
    "accent_text": "#0b1220",
    "success": "#3ddc84",
    "warning": "#ffb454",
    "error": "#ff6b6b",
    "log_bg": "#10141c",
    "log_fg": "#c9d6e8",
}

STATE_COLORS = {
    "停止": COLORS["muted"],
    "準備中": COLORS["warning"],
    "ホスティング中": COLORS["success"],
    "停止中": COLORS["warning"],
    "書き込み中": COLORS["warning"],
    "常駐化中": COLORS["warning"],
    "取得中": COLORS["warning"],
    "エラー": COLORS["error"],
}


def font_family_for(lang: str) -> str:
    """UI font family: Yu Gothic UI for Japanese, Segoe UI else."""
    return "Yu Gothic UI" if lang == "ja" else "Segoe UI"


def _apply_theme(root, lang: str = DEFAULT_LANG) -> None:
    from tkinter import ttk

    c = COLORS
    root.configure(bg=c["bg"])
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    family = font_family_for(lang)
    font = (family, 10)
    style.configure(".", background=c["bg"], foreground=c["text"],
                    font=font, bordercolor=c["card_border"],
                    focuscolor=c["accent"])
    style.configure("TFrame", background=c["bg"])
    style.configure("Card.TFrame", background=c["card"],
                    bordercolor=c["card_border"], relief="solid",
                    borderwidth=1)
    style.configure("CardInner.TFrame", background=c["card"])
    style.configure("TLabel", background=c["bg"], foreground=c["text"])
    style.configure("Card.TLabel", background=c["card"],
                    foreground=c["text"])
    style.configure("Muted.TLabel", background=c["bg"],
                    foreground=c["muted"], font=(family, 9))
    style.configure("CardMuted.TLabel", background=c["card"],
                    foreground=c["muted"], font=(family, 9))
    style.configure("Title.TLabel", background=c["bg"],
                    foreground=c["text"],
                    font=(family, 17, "bold"))
    style.configure("Subtitle.TLabel", background=c["bg"],
                    foreground=c["muted"], font=(family, 10))
    style.configure("CardTitle.TLabel", background=c["card"],
                    foreground=c["accent"],
                    font=(family, 11, "bold"))
    style.configure("Status.TLabel", background=c["bg"],
                    foreground=c["text"],
                    font=(family, 11, "bold"))
    style.configure("TButton", background=c["card"],
                    foreground=c["text"], bordercolor=c["card_border"],
                    padding=(14, 7), relief="flat")
    style.map("TButton",
              background=[("active", c["card_border"]),
                          ("disabled", c["bg"])],
              foreground=[("disabled", c["muted"])])
    style.configure("Accent.TButton", background=c["accent"],
                    foreground=c["accent_text"],
                    font=(family, 11, "bold"),
                    padding=(20, 9), relief="flat")
    style.map("Accent.TButton",
              background=[("active", c["accent_active"]),
                          ("disabled", c["card_border"])],
              foreground=[("disabled", c["muted"])])
    style.configure("TEntry", fieldbackground=c["field"],
                    foreground=c["text"], insertcolor=c["text"],
                    bordercolor=c["card_border"], padding=(8, 6))
    style.map("TEntry", bordercolor=[("focus", c["accent"])])
    style.configure("TCombobox", fieldbackground=c["field"],
                    foreground=c["text"], background=c["card"],
                    arrowcolor=c["muted"],
                    bordercolor=c["card_border"], padding=(8, 5))
    style.map("TCombobox",
              fieldbackground=[("readonly", c["field"])],
              foreground=[("readonly", c["text"])],
              bordercolor=[("focus", c["accent"])])
    style.configure("TRadiobutton", background=c["card"],
                    foreground=c["text"], padding=(6, 4))
    style.configure("TNotebook", background=c["bg"],
                    bordercolor=c["card_border"])
    style.configure("TNotebook.Tab", background=c["card"],
                    foreground=c["muted"], padding=(18, 8),
                    font=(family, 10, "bold"))
    style.map("TNotebook.Tab",
              background=[("selected", c["card_border"])],
              foreground=[("selected", c["text"])])
    style.configure("Horizontal.TProgressbar",
                    troughcolor=c["card"], background=c["accent"],
                    bordercolor=c["card_border"], thickness=14)
    style.configure("Error.Horizontal.TProgressbar",
                    troughcolor=c["card"], background=c["error"],
                    bordercolor=c["card_border"], thickness=14)
    style.configure("Vertical.TScrollbar", background=c["card"],
                    troughcolor=c["bg"], arrowcolor=c["muted"],
                    bordercolor=c["card_border"])
    style.map("TRadiobutton",
              background=[("active", c["card"])],
              indicatorcolor=[("selected", c["accent"]),
                              ("!selected", c["field"])],
              indicatorbackground=[("selected", c["accent"]),
                                   ("!selected", c["field"])])


def build_gui():  # pragma: no cover - exercised on Windows manually
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    for _icon in (Path(__file__).resolve().parents[2]
                  / "packaging" / "assets" / "bedrop-icon.ico",
                  Path(getattr(__import__("sys"), "_MEIPASS", ""))
                  / "bedrop-icon.ico"):
        try:
            if _icon.is_file():
                root.iconbitmap(str(_icon))
                break
        except Exception:
            pass
    root.geometry("900x1080")
    root.minsize(720, 760)
    _apply_theme(root)

    saved = load_gui_settings()  # prod.keys / world paths + channel
    initial_lang = saved.get("lang") or detect_startup_language()
    lang = {"current": initial_lang}
    log_queue: queue.Queue = queue.Queue()
    log_history: list = []
    current_state = {"value": "停止"}
    has_stats = {"value": False}
    state_var = tk.StringVar()
    stats_var = tk.StringVar()

    def s() -> dict[str, str]:
        return strings(lang["current"])

    def on_log(text: str) -> None:
        log_queue.put(text)

    def on_state(state: str) -> None:
        log_queue.put(f"\x00state:{state}")

    def on_progress(event) -> None:
        op, fraction, status = event
        value = "" if fraction is None else f"{fraction:.4f}"
        log_queue.put(f"\x00progress:{op}:{value}:{status}")

    controller = HostController(on_log=on_log, on_state=on_state,
                                on_progress=on_progress)
    flash_controller = FlashController(on_log=on_log,
                                       on_state=on_state,
                                       on_progress=on_progress)
    persist_controller = PersistController(on_log=on_log,
                                           on_state=on_state,
                                           on_progress=on_progress)
    download_controller = DownloadController(
        on_log=on_log, on_state=on_state,
        on_done=lambda result: log_queue.put(
            "\x00download_done:{}\t{}\t{}".format(
                result["world_dir"], result["persist_dir"],
                result.get("kaihen_dir", ""))),
        on_progress=on_progress)
    # ESP32 offline persistence session: owns the serial link while
    # the isolated AP is up. DHCP leases arrive on the reader
    # thread, so they go through the log queue to the GUI thread.
    offline_session = OfflinePersistSession(
        on_log=on_log,
        on_sta_ip=lambda ip: log_queue.put(f"\x00sta_ip:{ip}"))
    offline_busy = {"value": False}

    # Widgets whose text follows the selected language:
    # (widget, string key)
    localized_widgets: list[tuple[object, str]] = []

    def loc(widget, key: str):
        localized_widgets.append((widget, key))
        return widget

    outer = ttk.Frame(root, padding=(22, 18))
    outer.pack(fill="both", expand=True)

    # --- header ---------------------------------------------------
    header = ttk.Frame(outer)
    header.pack(fill="x", pady=(0, 14))
    # Grid (not pack) so the long English title cannot squeeze the
    # language selector down to just its arrow button.
    header.columnconfigure(0, weight=1)
    header.columnconfigure(1, weight=0)
    title_box = ttk.Frame(header)
    title_box.grid(row=0, column=0, sticky="ew")
    title_label = ttk.Label(title_box, style="Title.TLabel")
    title_label.pack(anchor="w")
    loc(ttk.Label(title_box, style="Subtitle.TLabel"),
        "subtitle").pack(anchor="w", pady=(2, 0))
    loc(ttk.Label(title_box, style="Muted.TLabel"),
        "status_notice").pack(anchor="w", pady=(2, 0))

    lang_box = ttk.Frame(header)
    lang_box.grid(row=0, column=1, sticky="ne", padx=(12, 0))
    loc(ttk.Label(lang_box, style="Muted.TLabel"), "language").pack(
        side="left", padx=(0, 6))
    lang_var = tk.StringVar(value=LANGUAGE_LABELS[initial_lang])
    lang_combo = ttk.Combobox(
        lang_box, textvariable=lang_var, state="readonly", width=12,
        values=[LANGUAGE_LABELS[code] for code in LANGUAGES])
    lang_combo.pack(side="left")

    notebook = ttk.Notebook(outer, height=730)
    notebook.pack(fill="both", expand=True)
    host_tab = ttk.Frame(notebook, padding=(2, 12))
    guide_tab = ttk.Frame(notebook, padding=(2, 12))
    notebook.add(host_tab, text="")
    notebook.add(guide_tab, text="")

    def make_scrollable(tab):
        """Canvas + scrollbar filling a notebook tab.

        Returns (inner frame to build content in, canvas, wheel
        handler). The wheel handler is bound on canvas enter/leave
        (bind_all) and can also be bound directly to descendant
        widgets, whose pointer area covers most of the canvas.
        """
        canvas = tk.Canvas(tab, bg=COLORS["bg"],
                           highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(tab, orient="vertical",
                               command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=inner,
                                      anchor="nw")

        def _configure(_event=None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(window,
                                 width=canvas.winfo_width())

        inner.bind("<Configure>", _configure)
        canvas.bind("<Configure>", _configure)

        def wheel(event) -> None:
            delta = getattr(event, "delta", 0)
            if delta:
                canvas.yview_scroll(-1 if delta > 0 else 1,
                                    "units")
            elif getattr(event, "num", None) == 4:
                canvas.yview_scroll(-1, "units")
            elif getattr(event, "num", None) == 5:
                canvas.yview_scroll(1, "units")

        canvas.bind(
            "<Enter>",
            lambda _e: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind(
            "<Leave>",
            lambda _e: canvas.unbind_all("<MouseWheel>"))
        canvas.bind("<Button-4>", wheel)
        canvas.bind("<Button-5>", wheel)
        return inner, canvas, wheel

    # The hosting content (prerequisites, download, settings,
    # persistence, controls, log; see HOSTING_SECTIONS) is taller
    # than the window, so the whole tab
    # scrolls; otherwise the persistence buttons and log fall
    # below the visible area with no way to reach them.
    host_inner, host_canvas, host_wheel = make_scrollable(host_tab)

    def make_card(title_key: str):
        card = ttk.Frame(host_inner, style="Card.TFrame",
                         padding=(18, 14))
        card.pack(fill="x", pady=(0, 12), padx=(0, 8))
        loc(ttk.Label(card, style="CardTitle.TLabel"), title_key).pack(
            anchor="w", pady=(0, 8))
        return card

    # --- prerequisites card --------------------------------------
    pre_card = make_card("prerequisites_title")
    pre_label = loc(
        ttk.Label(pre_card, style="Card.TLabel", justify="left",
                  wraplength=780),
        "prerequisites")
    pre_label.pack(anchor="w")

    # --- download card (official GitHub, on button press only) --
    download_card = make_card("download_title")
    loc(ttk.Label(download_card, style="CardMuted.TLabel",
                  justify="left", wraplength=780),
        "download_hint").pack(anchor="w", pady=(0, 8))
    loc(tk.Label(download_card, bg=COLORS["card"],
                 fg=COLORS["warning"], justify="left",
                 wraplength=780,
                 font=(font_family_for(lang["current"]), 10, "bold")),
        "download_sd_warning").pack(anchor="w", pady=(0, 8))
    download_btn = loc(
        ttk.Button(download_card, style="Accent.TButton"),
        "download_button")
    download_btn.pack(anchor="w")
    download_progress_var = tk.StringVar()
    ttk.Label(download_card, textvariable=download_progress_var,
              style="CardMuted.TLabel").pack(anchor="w",
                                             pady=(8, 4))
    download_progress_bar = ttk.Progressbar(
        download_card, mode="determinate", maximum=100, value=0)
    download_progress_bar.pack(fill="x")
    download_progress_state = {"indeterminate": False}

    # --- settings card -------------------------------------------
    set_card = make_card("settings_title")
    rows = ttk.Frame(set_card, style="CardInner.TFrame")
    rows.pack(fill="x")
    rows.columnconfigure(1, weight=1)

    def add_row(label_key: str) -> int:
        row = add_row.row
        loc(ttk.Label(rows, style="Card.TLabel"), label_key).grid(
            row=row, column=0, sticky="w", padx=(0, 14), pady=5)
        add_row.row += 1
        return row
    add_row.row = 0

    r = add_row("port")
    port_var = tk.StringVar()
    port_box = ttk.Combobox(rows, textvariable=port_var)
    port_box["values"] = list_serial_ports()
    port_box.grid(row=r, column=1, sticky="ew", pady=5)

    def refresh_ports() -> None:
        infos = list_serial_port_infos()
        port_box["values"] = sorted(i["device"] for i in infos)
        picked, candidates = pick_esp32_port(infos)
        if picked is not None:
            port_var.set(picked)
            on_log(localized(STRINGS, lang["current"], "port_autodetected", port=picked))
        elif candidates:
            on_log(localized(STRINGS, lang["current"],
                             "port_candidates",
                             ports=", ".join(candidates)))
        else:
            on_log(localized(STRINGS, lang["current"], "port_not_detected"))

    loc(ttk.Button(rows, command=refresh_ports), "refresh_ports").grid(
        row=r, column=2, padx=(10, 0), pady=5)

    # Which of the board's two USB sockets to use, right under the
    # port field so it is seen before selecting a port.
    hint_row = add_row.row
    add_row.row += 1
    port_hint_label = loc(
        ttk.Label(rows, style="CardMuted.TLabel"), "port_hint")
    port_hint_label.configure(foreground=COLORS["accent"])
    port_hint_label.grid(row=hint_row, column=1, sticky="w",
                         pady=(0, 5))

    r = add_row("prod_keys")
    prod_keys_var = tk.StringVar(value=saved["prod_keys"])
    ttk.Entry(rows, textvariable=prod_keys_var).grid(
        row=r, column=1, sticky="ew", pady=5)
    loc(ttk.Button(
        rows,
        command=lambda: prod_keys_var.set(
            filedialog.askopenfilename(title=s()["dialog_prod_keys"])
            or prod_keys_var.get()),
    ), "browse").grid(row=r, column=2, padx=(10, 0), pady=5)

    r = add_row("world_dir")
    world_var = tk.StringVar(value=saved["world_dir"])
    ttk.Entry(rows, textvariable=world_var).grid(
        row=r, column=1, sticky="ew", pady=5)
    loc(ttk.Button(
        rows,
        command=lambda: world_var.set(
            filedialog.askdirectory(title=s()["dialog_world_dir"])
            or world_var.get()),
    ), "browse").grid(row=r, column=2, padx=(10, 0), pady=5)

    hint_row = add_row.row
    add_row.row += 1
    loc(ttk.Label(rows, style="CardMuted.TLabel"),
        "paths_saved_hint").grid(row=hint_row, column=1, sticky="w",
                                 pady=(0, 5))

    r = add_row("nsa_id")
    nsa_var = tk.StringVar()
    ttk.Entry(rows, textvariable=nsa_var, show="•").grid(
        row=r, column=1, sticky="ew", pady=5)
    loc(ttk.Label(rows, style="CardMuted.TLabel"), "nsa_id_hint").grid(
        row=r, column=2, padx=(10, 0), pady=5, sticky="w")

    r = add_row("channel")
    channel_var = tk.IntVar(value=saved["channel"])
    channel_frame = ttk.Frame(rows, style="CardInner.TFrame")
    channel_frame.grid(row=r, column=1, sticky="w", pady=5)
    for ch in CHANNELS:
        ttk.Radiobutton(channel_frame, text=str(ch), value=ch,
                        variable=channel_var).pack(side="left", padx=4)

    r = add_row("board")
    board_var = tk.StringVar(
        value=saved.get("board", DEFAULT_BOARD))
    board_frame = ttk.Frame(rows, style="CardInner.TFrame")
    board_frame.grid(row=r, column=1, sticky="w", pady=5)
    for board_id in BOARDS:
        loc(ttk.Radiobutton(board_frame, value=board_id,
                            variable=board_var),
            f"board_{board_id}").pack(side="left", padx=4)

    r = add_row.row
    add_row.row += 1
    flash_btn_frame = ttk.Frame(rows, style="CardInner.TFrame")
    flash_btn_frame.grid(row=r, column=1, sticky="w", pady=5)
    flash_btn = loc(ttk.Button(flash_btn_frame, style="Accent.TButton"), "flash_firmware")
    flash_btn.pack(side="left")

    # Shared progress bar directly under the flash button:
    # firmware flashing (esptool percent), hosting preparation
    # ([n/5] steps) and persistence sending (indeterminate) all
    # report here.
    r = add_row.row
    add_row.row += 1
    progress_frame = ttk.Frame(rows, style="CardInner.TFrame")
    progress_frame.grid(row=r, column=1, columnspan=2,
                        sticky="ew", pady=(0, 5))
    progress_var = tk.StringVar()
    ttk.Label(progress_frame, textvariable=progress_var,
              style="CardMuted.TLabel").pack(anchor="w", pady=(0, 4))
    progress_bar = ttk.Progressbar(
        progress_frame, mode="determinate", maximum=100, value=0)
    progress_bar.pack(fill="x")

    # --- persistence card (bedropFS-kaihen, user-supplied) -------
    persist_card = make_card("persist_title")
    loc(ttk.Label(persist_card, style="CardMuted.TLabel",
                  justify="left", wraplength=780),
        "persist_hint").pack(anchor="w", pady=(0, 8))
    prows = ttk.Frame(persist_card, style="CardInner.TFrame")
    prows.pack(fill="x")
    prows.columnconfigure(1, weight=1)
    loc(ttk.Label(prows, style="Card.TLabel"),
        "persist_method").grid(row=0, column=0, sticky="w",
                               padx=(0, 14), pady=5)
    persist_method_var = tk.StringVar(
        value=saved.get("persist_method", "offline"))
    method_frame = ttk.Frame(prows, style="CardInner.TFrame")
    method_frame.grid(row=0, column=1, columnspan=2,
                      sticky="w", pady=5)
    loc(ttk.Radiobutton(method_frame, value="offline",
                        variable=persist_method_var),
        "persist_method_offline").pack(side="left", padx=4)
    loc(ttk.Radiobutton(method_frame, value="lan",
                        variable=persist_method_var),
        "persist_method_lan").pack(side="left", padx=4)
    offline_btn_frame = ttk.Frame(prows, style="CardInner.TFrame")
    offline_btn_frame.grid(row=1, column=1, sticky="w", pady=5)
    offline_start_btn = loc(ttk.Button(offline_btn_frame, style="Accent.TButton"),
                            "offline_ap_start")
    offline_start_btn.pack(side="left")
    offline_stop_btn = loc(
        ttk.Button(offline_btn_frame, state="disabled"),
        "offline_ap_stop")
    offline_stop_btn.pack(side="left", padx=(10, 0))
    # The offline hint spans the input columns on its own row;
    # putting it in column 2 squeezed column 1 (the radios and
    # the IP / folder entries) down to a sliver.
    loc(ttk.Label(prows, style="CardMuted.TLabel",
                  justify="left", wraplength=540),
        "offline_hint").grid(row=2, column=1, columnspan=2,
                             pady=(0, 5), sticky="ew")
    loc(ttk.Label(prows, style="Card.TLabel"),
        "console_ip").grid(row=3, column=0, sticky="w",
                           padx=(0, 14), pady=5)
    console_ip_var = tk.StringVar()
    ttk.Entry(prows, textvariable=console_ip_var).grid(
        row=3, column=1, sticky="ew", pady=5)
    loc(ttk.Label(prows, style="CardMuted.TLabel"),
        "console_ip_hint").grid(row=3, column=2, padx=(10, 0),
                                pady=5, sticky="w")
    loc(ttk.Label(prows, style="Card.TLabel"),
        "persist_dir").grid(row=4, column=0, sticky="w",
                            padx=(0, 14), pady=5)
    persist_dir_var = tk.StringVar(value=saved["persist_dir"])
    ttk.Entry(prows, textvariable=persist_dir_var).grid(
        row=4, column=1, sticky="ew", pady=5)
    loc(ttk.Button(
        prows,
        command=lambda: persist_dir_var.set(
            filedialog.askdirectory(title=s()["dialog_persist_dir"])
            or persist_dir_var.get()),
    ), "browse").grid(row=4, column=2, padx=(10, 0), pady=5)
    persist_btn_frame = ttk.Frame(persist_card,
                                  style="CardInner.TFrame")
    persist_btn_frame.pack(anchor="w", pady=(8, 0))
    persist_install_btn = loc(
        ttk.Button(persist_btn_frame, style="Accent.TButton"),
        "persist_install")
    persist_install_btn.pack(side="left")
    persist_uninstall_btn = loc(
        ttk.Button(persist_btn_frame), "persist_uninstall")
    persist_uninstall_btn.pack(side="left", padx=(10, 0))
    persist_progress_var = tk.StringVar()
    ttk.Label(persist_card, textvariable=persist_progress_var,
              style="Muted.TLabel").pack(anchor="w", pady=(10, 4))
    persist_progress_bar = ttk.Progressbar(
        persist_card, mode="determinate", maximum=100)
    persist_progress_bar.pack(fill="x")
    persist_progress_state = {"indeterminate": False}

    # --- controls -------------------------------------------------
    loc(ttk.Label(host_inner, style="Muted.TLabel",
                  wraplength=820, justify="left"),
        "hosting_hint").pack(anchor="w", pady=(2, 6), padx=(0, 8))
    controls = ttk.Frame(host_inner)
    controls.pack(fill="x", pady=(2, 10), padx=(0, 8))
    start_btn = loc(
        ttk.Button(controls, style="Accent.TButton"), "start")
    stop_btn = loc(ttk.Button(controls, state="disabled"), "stop")
    start_btn.pack(side="left")
    stop_btn.pack(side="left", padx=(10, 0))
    loc(ttk.Label(controls, style="Muted.TLabel"),
        "state_label").pack(side="left", padx=(22, 6))
    dot_label = ttk.Label(controls, text="●",
                          foreground=COLORS["muted"])
    dot_label.pack(side="left")
    ttk.Label(controls, textvariable=state_var,
              style="Status.TLabel").pack(side="left", padx=(4, 0))

    # Hosting controls come before the persist card (procedure order).
    persist_card.pack_forget()
    persist_card.pack(fill="x", pady=(0, 12), padx=(0, 8),
                      after=controls)

    progress_state = {"op": None, "fraction": None,
                      "status": "idle", "indeterminate": False}

    def refresh_progress_label() -> None:
        table = s()
        status = progress_state["status"]
        if status == "idle":
            progress_var.set(table["progress_idle"])
            download_progress_var.set(table["progress_idle"])
            persist_progress_var.set(table["progress_idle"])
            return
        if status == "done":
            text = table.get(
                f"progress_done_{progress_state['op']}",
                table["progress_done"])
        elif status == "error":
            text = table.get(
                f"progress_error_{progress_state['op']}",
                table["progress_error"])
        else:
            text = table.get(
                f"progress_{progress_state['op']}",
                table["progress_idle"])
        fraction = progress_state["fraction"]
        if fraction is not None:
            text += f" {fraction * 100:.0f}%"
        if progress_state["op"] == "download":
            download_progress_var.set(text)
        elif progress_state["op"] in ("persist", "offline"):
            persist_progress_var.set(text)
        else:
            progress_var.set(text)

    def apply_progress(op, fraction, status) -> None:
        progress_state["op"] = op
        progress_state["status"] = status
        if op in ("download", "persist", "offline"):
            pass  # own bar; do not sync the main (flash) one
        elif status == "error":
            if progress_state["indeterminate"]:
                progress_bar.stop()
                progress_state["indeterminate"] = False
                progress_bar.configure(mode="determinate")
                if progress_state["fraction"] is None:
                    progress_bar.configure(value=0)
            progress_bar.configure(
                style="Error.Horizontal.TProgressbar")
        elif fraction is None:
            progress_state["fraction"] = None
            progress_bar.configure(style="Horizontal.TProgressbar")
            if not progress_state["indeterminate"]:
                progress_bar.configure(mode="indeterminate")
                progress_bar.start(12)
                progress_state["indeterminate"] = True
        else:
            progress_state["fraction"] = fraction
            progress_bar.configure(style="Horizontal.TProgressbar")
            if progress_state["indeterminate"]:
                progress_bar.stop()
                progress_state["indeterminate"] = False
            progress_bar.configure(mode="determinate",
                                   value=fraction * 100)
        own = None
        if op == "download":
            own = (download_progress_bar, download_progress_state)
        elif op in ("persist", "offline"):
            own = (persist_progress_bar, persist_progress_state)
        if own is not None:
            bar, state = own
            if status == "error":
                if state["indeterminate"]:
                    bar.stop()
                    state["indeterminate"] = False
                    bar.configure(mode="determinate")
                bar.configure(style="Error.Horizontal.TProgressbar")
            elif fraction is None:
                bar.configure(style="Horizontal.TProgressbar")
                if not state["indeterminate"]:
                    bar.configure(mode="indeterminate")
                    bar.start(12)
                    state["indeterminate"] = True
            else:
                bar.configure(style="Horizontal.TProgressbar")
                if state["indeterminate"]:
                    bar.stop()
                    state["indeterminate"] = False
                bar.configure(mode="determinate", value=fraction * 100)
        refresh_progress_label()

    ttk.Label(host_inner, textvariable=stats_var,
              style="Muted.TLabel", justify="left",
              wraplength=800).pack(anchor="w", pady=(0, 8),
                                   padx=(0, 8))

    # --- log card -------------------------------------------------
    log_card = ttk.Frame(host_inner, style="Card.TFrame",
                         padding=(18, 14))
    log_card.pack(fill="x", pady=(0, 12), padx=(0, 8))
    loc(ttk.Label(log_card, style="CardTitle.TLabel"),
        "log_title").pack(anchor="w", pady=(0, 8))
    log_text = tk.Text(
        log_card, height=8, state="disabled",
        bg=COLORS["log_bg"], fg=COLORS["log_fg"],
        font=("Consolas", 9), borderwidth=0, highlightthickness=1,
        highlightbackground=COLORS["card_border"],
        highlightcolor=COLORS["accent"], padx=10, pady=8,
        insertbackground=COLORS["text"])
    log_text.pack(fill="x")

    # Mouse wheel over the hosting content scrolls the tab. The
    # content widgets cover the canvas, so bind them directly
    # (except the log Text, which scrolls itself, and the port
    # combobox, whose wheel changes the selection).
    def _bind_host_wheel(widget) -> None:
        if widget.winfo_class() not in ("Text", "TCombobox"):
            widget.bind("<MouseWheel>", host_wheel)
            widget.bind("<Button-4>", host_wheel)
            widget.bind("<Button-5>", host_wheel)
        for child in widget.winfo_children():
            _bind_host_wheel(child)

    _bind_host_wheel(host_inner)

    credits_label = loc(
        ttk.Label(outer, style="Muted.TLabel", justify="left",
                  wraplength=800),
        "credits")
    credits_label.pack(side="bottom", anchor="w", fill="x",
                       pady=(10, 0))

    # --- guide tab (scrollable, localized, copyable commands) ----
    guide_inner, guide_canvas, _guide_wheel = make_scrollable(
        guide_tab)

    def copy_to_clipboard(text: str) -> None:
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update_idletasks()

    # Command boxes reflect the Hosting-tab inputs live, including
    # the NSA ID (masked in its entry). It is not logged or saved.
    cmd_boxes: dict[str, tk.Text] = {}
    current_commands = {"value": render_guide_commands()}

    def refresh_guide_commands(*_args) -> None:
        try:
            channel = channel_var.get()
        except Exception:
            channel = 6
        commands = render_guide_commands(
            port_var.get(), prod_keys_var.get(), world_var.get(),
            channel, nsa_var.get())
        current_commands["value"] = commands
        for key, box in cmd_boxes.items():
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", commands[key])
            box.configure(height=commands[key].count("\n") + 1,
                          state="disabled")

    # Guide bodies are read-only Text widgets so URLs and named
    # references (nxapi, ESP-IDF, bedROPldn, ...) can be clickable
    # links: accent colour + underline, hand cursor, click opens
    # the default browser. Re-rendered on language switch.
    guide_bodies: list[tuple[object, str]] = []

    def render_guide_body(widget, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for index, (segment, url) in enumerate(
                guide_link_segments(text)):
            if url is None:
                widget.insert("end", segment)
                continue
            tag = f"link{index}"
            widget.insert("end", segment, tag)
            widget.tag_configure(
                tag, foreground=COLORS["accent"], underline=True)
            widget.tag_bind(
                tag, "<Button-1>",
                lambda _event, u=url: open_guide_link(u))
            widget.tag_bind(
                tag, "<Enter>",
                lambda _event: widget.configure(cursor="hand2"))
            widget.tag_bind(
                tag, "<Leave>",
                lambda _event: widget.configure(cursor=""))
        widget.configure(state="disabled",
                         height=guide_body_height(text))
        fit_guide_body(widget)

    def fit_guide_body(widget) -> None:
        # Once visible, refit height to the real wrapped layout.
        if widget.winfo_width() <= 100:
            return
        try:
            lines = widget.count("1.0", "end", "displaylines")
        except Exception:
            return
        if lines and widget.cget("height") != lines[0]:
            widget.configure(height=max(1, lines[0]))

    for title_key, body_key, command_key in GUIDE_SECTIONS:
        card = ttk.Frame(guide_inner, style="Card.TFrame",
                         padding=(20, 16))
        card.pack(fill="x", pady=(0, 14), padx=(0, 8))
        loc(ttk.Label(card, style="CardTitle.TLabel"),
            title_key).pack(anchor="w", pady=(0, 10))
        body_widget = tk.Text(
            card, height=3, width=92, wrap="word",
            bg=COLORS["card"], fg=COLORS["text"],
            font=(font_family_for(lang["current"]), 10), borderwidth=0,
            highlightthickness=0, padx=0, pady=0,
            spacing1=3, spacing3=3,
            insertbackground=COLORS["text"])
        body_widget.pack(anchor="w", fill="x")
        body_widget.bind(
            "<Configure>",
            lambda _event, w=body_widget: fit_guide_body(w))
        guide_bodies.append((body_widget, body_key))
        if command_key is not None:
            command = current_commands["value"][command_key]
            cmd_box = tk.Text(
                card, height=command.count("\n") + 1, width=76,
                bg=COLORS["log_bg"], fg=COLORS["log_fg"],
                font=("Consolas", 9), borderwidth=0,
                highlightthickness=1,
                highlightbackground=COLORS["card_border"],
                highlightcolor=COLORS["accent"], padx=10, pady=8,
                insertbackground=COLORS["text"], wrap="none")
            cmd_box.insert("1.0", command)
            cmd_box.configure(state="disabled")
            cmd_box.pack(anchor="w", pady=(10, 8), fill="x")
            cmd_boxes[command_key] = cmd_box
            loc(ttk.Button(
                card,
                command=lambda key=command_key: copy_to_clipboard(
                    current_commands["value"][key]),
            ), "guide_copy").pack(anchor="w")

    for var in (port_var, prod_keys_var, world_var, channel_var,
                nsa_var):
        var.trace_add("write", refresh_guide_commands)
    refresh_guide_commands()

    # Persist prod.keys / world folder paths (and channel) so the
    # next launch restores them. Debounced so typing a path does
    # not rewrite the file on every keystroke. The NSA ID is
    # deliberately not part of this.
    save_job = {"id": None}

    def persist_settings() -> None:
        save_job["id"] = None
        try:
            channel = channel_var.get()
        except Exception:
            channel = 6
        save_gui_settings(prod_keys_var.get(), world_var.get(),
                          channel,
                          persist_dir=persist_dir_var.get(),
                          persist_method=persist_method_var.get(),
                          lang=lang["current"],
                          board=board_var.get())

    def schedule_persist(*_args) -> None:
        if save_job["id"] is not None:
            root.after_cancel(save_job["id"])
        save_job["id"] = root.after(500, persist_settings)

    for var in (prod_keys_var, world_var, channel_var,
                persist_dir_var, persist_method_var, board_var):
        var.trace_add("write", schedule_persist)

    def refresh_state_display() -> None:
        state_var.set(state_text(current_state["value"],
                                 lang["current"]))
        dot_label.configure(
            foreground=STATE_COLORS.get(current_state["value"],
                                        COLORS["muted"]))

    def apply_language(code: str) -> None:
        lang["current"] = code
        _apply_theme(root, code)
        for widget, _body_key in guide_bodies:
            widget.configure(font=(font_family_for(code), 10))
        offline_session.lang = code
        # Keep the selector showing the current language name.
        lang_var.set(LANGUAGE_LABELS[code])
        table = s()
        root.title(f"{table['title']} v{APP_VERSION}")
        title_label.configure(
            text=f"{table['title']} v{APP_VERSION}")
        notebook.tab(host_tab, text=table["tab_host"])
        notebook.tab(guide_tab, text=table["tab_guide"])
        for widget, key in localized_widgets:
            widget.configure(text=table[key])
        for widget, body_key in guide_bodies:
            render_guide_body(
                widget, format_guide_body(table[body_key]))
        if not has_stats["value"]:
            stats_var.set(table["stats_none"])
        refresh_progress_label()
        refresh_state_display()
        if log_history:
            log_text.configure(state="normal")
            log_text.delete("1.0", "end")
            for entry in log_history:
                line = (entry.render(code)
                        if isinstance(entry, LocalizedLog)
                        else str(entry))
                log_text.insert("end", line + "\n")
            log_text.see("end")
            log_text.configure(state="disabled")

    def on_language_selected(_event=None) -> None:
        label = lang_var.get()
        for code, text in LANGUAGE_LABELS.items():
            if text == label:
                apply_language(code)
                persist_settings()
                return

    lang_combo.bind("<<ComboboxSelected>>", on_language_selected)

    def set_running_ui(running: bool) -> None:
        start_btn.configure(state="disabled" if running else "normal")
        stop_btn.configure(state="normal" if running else "disabled")
        flash_btn.configure(state="disabled" if running else "normal")
        persist_install_btn.configure(
            state="disabled" if running else "normal")
        persist_uninstall_btn.configure(
            state="disabled" if running else "normal")
        download_btn.configure(
            state="disabled" if running else "normal")
        refresh_offline_buttons()

    def refresh_offline_buttons() -> None:
        busy = (offline_busy["value"]
                or flash_controller.running
                or persist_controller.running
                or download_controller.running)
        offline_start_btn.configure(
            state="disabled" if busy or offline_session.ap_running
            else "normal")
        offline_stop_btn.configure(
            state="normal" if offline_session.ap_running
            and not persist_controller.running else "disabled")
        start_btn.configure(
            state="disabled" if (controller.running
                                 or offline_session.ap_running
                                 or offline_busy["value"])
            else "normal")

    def _offline_worker(fn) -> None:
        offline_busy["value"] = True
        refresh_offline_buttons()
        on_progress(("offline", None, "running"))

        def worker() -> None:
            ok = True
            try:
                fn()
            except PersistError as exc:
                on_log(f"error: {exc}")
                ok = False
            except Exception as exc:
                on_log(f"error: {type(exc).__name__}: {exc}")
                ok = False
            finally:
                on_progress(("offline", 1.0 if ok else None,
                             "done" if ok else "error"))
                offline_busy["value"] = False
                log_queue.put("\x00offline_buttons")

        threading.Thread(target=worker, name="bedrop-offline-ap",
                         daemon=True).start()

    def on_offline_start() -> None:
        if (offline_busy["value"]
                or download_controller.running):
            return
        try:
            channel = channel_var.get()
        except Exception:
            channel = 6
        def start_after_hosting_stop() -> None:
            if controller.running:
                controller.stop()
                controller.join(timeout=30)
            offline_session.start_ap(
                port_var.get(), channel=channel,
                lang=lambda: lang["current"])
        _offline_worker(start_after_hosting_stop)

    def on_offline_stop() -> None:
        if offline_busy["value"]:
            return
        _offline_worker(lambda: offline_session.stop_ap(
            lang=lambda: lang["current"]))

    def on_start() -> None:
        if (download_controller.running
                or offline_session.ap_running
                or offline_busy["value"]):
            return
        errors = validate_inputs(
            port_var.get(), prod_keys_var.get(), world_var.get(),
            nsa_var.get(), channel_var.get(), lang=lang["current"])
        if errors:
            messagebox.showerror(s()["dialog_error_title"],
                                 "\n".join(errors))
            return
        persist_settings()
        args = build_args(
            port_var.get(), prod_keys_var.get(), world_var.get(),
            nsa_var.get(), channel_var.get())
        set_running_ui(True)
        controller.start(args,
                         lang_getter=lambda: lang["current"])

    def on_stop() -> None:
        controller.stop()

    def on_flash() -> None:
        if (controller.running or flash_controller.running
                or persist_controller.running
                or download_controller.running):
            return
        if not port_var.get().strip():
            messagebox.showerror(s()["dialog_error_title"],
                                 s()["err_port"])
            return
        board_label = s()[f"board_{board_var.get()}"]
        if not messagebox.askokcancel(
                s()["flash_confirm_title"],
                s()["flash_confirm_body"].format(board=board_label)):
            return
        persist_settings()
        set_running_ui(True)
        stop_btn.configure(state="disabled")
        flash_controller.start(
            port_var.get(), board=board_var.get(),
            lang=lambda: lang["current"])

    def on_persist(uninstall: bool) -> None:
        if (controller.running or flash_controller.running
                or persist_controller.running
                or download_controller.running):
            return
        errors = validate_persist_inputs(
            console_ip_var.get(), persist_dir_var.get(),
            uninstall=uninstall, lang=lang["current"])
        if errors:
            messagebox.showerror(s()["dialog_error_title"],
                                 "\n".join(errors))
            return
        # Brick-risk confirmation every time, by design.
        if uninstall:
            confirmed = messagebox.askokcancel(
                s()["persist_uninstall_confirm_title"],
                s()["persist_uninstall_confirm_body"])
        else:
            confirmed = messagebox.askokcancel(
                s()["persist_confirm_title"],
                s()["persist_confirm_body"])
        if not confirmed:
            return
        persist_settings()
        set_running_ui(True)
        stop_btn.configure(state="disabled")
        runner = (offline_session.run
                  if persist_method_var.get() == "offline"
                  else None)
        persist_controller.start(
            console_ip_var.get(), persist_dir_var.get(),
            uninstall=uninstall,
            lang=lambda: lang["current"],
            runner=runner)

    def on_download() -> None:
        if (controller.running or flash_controller.running
                or persist_controller.running
                or download_controller.running
                or offline_session.ap_running):
            return
        set_running_ui(True)
        stop_btn.configure(state="disabled")
        download_controller.start(
            lang=lambda: lang["current"])

    start_btn.configure(command=on_start)
    download_btn.configure(command=on_download)
    stop_btn.configure(command=on_stop)
    flash_btn.configure(command=on_flash)
    offline_start_btn.configure(command=on_offline_start)
    offline_stop_btn.configure(command=on_offline_stop)
    persist_install_btn.configure(
        command=lambda: on_persist(False))
    persist_uninstall_btn.configure(
        command=lambda: on_persist(True))

    def poll() -> None:
        try:
            while True:
                text = log_queue.get_nowait()
                if text.startswith("\x00download_done:"):
                    fields = text[
                        len("\x00download_done:"):].split("\t")
                    world_path = fields[0]
                    persist_path = fields[1] if len(fields) > 1 else ""
                    world_var.set(world_path)
                    persist_dir_var.set(persist_path)
                    persist_settings()
                    messagebox.showinfo(
                        s()["download_done_title"],
                        s()["download_done_body"])
                    continue
                if text.startswith("\x00sta_ip:"):
                    console_ip_var.set(text.split(":", 1)[1])
                    continue
                if text.startswith("\x00progress:"):
                    _tag, op, value, status = text.split(":", 3)
                    apply_progress(
                        op, float(value) if value else None, status)
                    if op == "flashing" and status == "done":
                        messagebox.showinfo(
                            s()["flash_done_title"],
                            s()["flash_done_body"])
                    elif op == "flashing" and status == "error":
                        messagebox.showerror(
                            s()["flash_failed_title"],
                            s()["flash_failed_body"])
                    elif op == "download" and status == "error":
                        messagebox.showerror(
                            s()["download_failed_title"],
                            s()["download_failed_body"])
                    continue
                if text == "\x00offline_buttons":
                    refresh_offline_buttons()
                    continue
                if text.startswith("\x00state:"):
                    state = text.split(":", 1)[1]
                    current_state["value"] = state
                    refresh_state_display()
                    if state in ("停止", "エラー"):
                        set_running_ui(False)
                        refresh_offline_buttons()
                    continue
                log_history.append(text)
                if isinstance(text, LocalizedLog):
                    text = text.render(lang["current"])
                stats = parse_stats_line(text)
                if stats is not None:
                    has_stats["value"] = True
                    stats_var.set(f"LDN stats: {stats}")
                log_text.configure(state="normal")
                log_text.insert("end", text + "\n")
                log_text.see("end")
                log_text.configure(state="disabled")
        except queue.Empty:
            pass
        root.after(100, poll)

    def on_close() -> None:
        persist_settings()
        offline_session.stop_ap()
        controller.stop()
        controller.join(timeout=5)
        root.destroy()

    apply_language(initial_lang)
    refresh_ports()  # auto-detect the ESP32 port at startup
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(100, poll)
    return root


def main() -> int:  # pragma: no cover - manual on Windows
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    root = build_gui()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
