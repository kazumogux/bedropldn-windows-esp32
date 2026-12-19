"""Flash the ESP32-S3 / ESP32-S2 Mini firmware without ESP-IDF, via esptool.

Prebuilt images live in ``firmware/bin/`` next to the project root:

- preferred: a merged flash image (bootloader + partition table +
  app) written at 0x0 -- ``bedrop-firmware-0.2.0-bedrop.bin`` for
  ESP32-S3, ``bedrop-firmware-s2-0.2.0-bedrop.bin`` for the
  ESP32-S2 Mini (LOLIN S2 Mini; S2 support is based on Alberto
  Antonio Mariscal's port), ``bedrop-firmware-s3-supermini-
  0.2.0-bedrop.bin`` for the ESP32-S3 Super Mini (same
  esp32s3 chip, 4MB flash / 2MB quad PSRAM build);
- or the ESP-IDF build trio copied as-is: ``bootloader.bin`` (0x0),
  ``partition-table.bin`` (0x8000), ``bedrop_esp32_radio.bin``
  (0x10000, ``app.bin`` also accepted).

The merged image and the trio are bundled in ``firmware/bin/``.
See ``firmware/bin/README.md`` for how to regenerate them.

esptool is a pip package; if it is missing, the GUI installs it
(``pip install esptool``) before flashing, so end users never need
ESP-IDF. Flashing runs ``python -m esptool`` as a subprocess and
streams its output to the GUI log. In exe form (PyInstaller, no
Python/pip on the user's PC) esptool is bundled instead and run by
re-invoking the shipped console helper exe with
``--internal-esptool``; firmware images are searched next to the
exe first, then inside the bundle (``sys._MEIPASS``), then in the
source tree (see resources.py). Images saved from a board go next
to the exe so they persist.

Extraction is the reverse route, also ESP-IDF-free: read a clean
merged image back from a board that was already flashed with this
firmware (``esptool read_flash``), scrub the board-specific NVS /
phy_init area, verify it really is this firmware version, and save
it as the merged image above. After that, the flash button can write
it to other boards. This is how a bundled binary can be produced on
a PC that has no ESP-IDF, as long as one already-flashed board is at
hand.
"""

from __future__ import annotations

from .logmsg import localized

import os
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .resources import (
    ESPTOOL_FLAG,
    ESPTOOL_HELPER_NAME,
    firmware_bin_dirs,
    is_frozen,
    source_root,
    writable_firmware_bin_dir,
)

FIRMWARE_VERSION = "0.2.0-bedrop"
MERGED_IMAGE_NAME = f"bedrop-firmware-{FIRMWARE_VERSION}.bin"
MERGED_IMAGE_NAME_S2 = f"bedrop-firmware-s2-{FIRMWARE_VERSION}.bin"
MERGED_IMAGE_NAME_S3_SUPERMINI = \
    f"bedrop-firmware-s3-supermini-{FIRMWARE_VERSION}.bin"

_MESSAGES = {
    "ja": {
        "err_bundled_esptool": "error: 同梱esptoolを起動できませんでした。配布zipを展開し直してください。",
        "installing_esptool": "esptoolが見つからないため pip でインストールします…",
        "esptool_installed": "esptoolをインストールしました。",
        "err_start_esptool": "error: esptoolを起動できません: {exc}",
        "err_no_port": "error: ESP32ポートが未選択です。",
        "err_no_binary": "error: 書き込み用バイナリがありません: {directory} に {name}（統合イメージ）を置いてください。作り方は firmware/bin/README.md を参照。",
        "flashing": "ファームウェアを書き込んでいます…（失敗する場合はBOOTボタンを押しながら再試行）",
        "flash_done": "ファームウェア書き込み完了。",
        "err_flash_failed": "error: 書き込みに失敗しました (exit {code})。BOOTボタンを押しながら接続し、もう一度試してください。",
        "reading": "ボードからファームウェアを読み出しています…（ボードはリセットされます。失敗する場合はBOOTボタンを押しながら再試行）",
        "err_read_failed": "error: 読み出しに失敗しました (exit {code})。BOOTボタンを押しながら接続し、もう一度試してください。",
        "err_partition_table": "error: パーティションテーブルを読めませんでした ({exc})。このボードにはbedROPファームウェア（{version}）が入っていない可能性があります。保存はしませんでした。",
        "err_app_partition": "error: アプリパーティションの位置が不正です (offset 0x{offset:X}, size 0x{size:X})。保存はしませんでした。",
        "app_partition": "アプリパーティション: offset 0x{offset:X}, size 0x{size:X}",
        "err_truncated": "error: 読み出しが途中で終わっています ({got} / {total} bytes)。保存はしませんでした。",
        "err_wrong_firmware": "error: このボードにはbedROPファームウェア（{version}）が入っていないようです（{problems}）。別のファームウェア（例: NX2）の可能性があります。保存はしませんでした。",
        "saved": "ファームウェアを保存しました: {destination} ({size} bytes)。NVS領域は消去済みです。これで「ファームを書き込む」ボタンで他のボードへ書き込めます。",
    },
    "en": {
        "err_bundled_esptool": "error: Could not run the bundled esptool. Please re-extract the distribution zip.",
        "installing_esptool": "esptool not found; installing it with pip…",
        "esptool_installed": "esptool installed.",
        "err_start_esptool": "error: Could not start esptool: {exc}",
        "err_no_port": "error: No ESP32 port selected.",
        "err_no_binary": "error: No firmware binary found: place {name} (merged image) in {directory}. See firmware/bin/README.md.",
        "flashing": "Flashing firmware… (if it fails, retry while holding BOOT)",
        "flash_done": "Firmware flashing complete.",
        "err_flash_failed": "error: Flashing failed (exit {code}). Connect while holding BOOT and try again.",
        "reading": "Reading firmware from the board… (the board will reset; if it fails, retry while holding BOOT)",
        "err_read_failed": "error: Reading failed (exit {code}). Connect while holding BOOT and try again.",
        "err_partition_table": "error: Could not read the partition table ({exc}). This board may not carry the bedROP firmware ({version}); nothing was saved.",
        "err_app_partition": "error: Implausible app partition (offset 0x{offset:X}, size 0x{size:X}); nothing was saved.",
        "app_partition": "App partition: offset 0x{offset:X}, size 0x{size:X}",
        "err_truncated": "error: Readback was truncated ({got} / {total} bytes); nothing was saved.",
        "err_wrong_firmware": "error: This board does not appear to carry the bedROP firmware ({version}): {problems}. It may carry different firmware (e.g. NX2). Extraction refused; nothing was saved.",
        "saved": "Saved firmware: {destination} ({size} bytes), NVS area scrubbed. The \"Flash firmware\" button can now write it to other boards.",
    },
    "es": {
        "err_bundled_esptool": "error: No se pudo ejecutar el esptool incluido. Vuelve a extraer el zip de distribución.",
        "installing_esptool": "esptool no encontrado; instalándolo con pip…",
        "esptool_installed": "esptool instalado.",
        "err_start_esptool": "error: No se pudo iniciar esptool: {exc}",
        "err_no_port": "error: Ningún puerto ESP32 seleccionado.",
        "err_no_binary": "error: No se encontró el binario de firmware: coloca {name} (imagen combinada) en {directory}. Consulta firmware/bin/README.md.",
        "flashing": "Grabando el firmware… (si falla, reinténtalo manteniendo BOOT)",
        "flash_done": "Grabación de firmware completa.",
        "err_flash_failed": "error: La grabación falló (exit {code}). Conecta manteniendo BOOT y vuelve a intentarlo.",
        "reading": "Leyendo el firmware de la placa… (la placa se reiniciará; si falla, reinténtalo manteniendo BOOT)",
        "err_read_failed": "error: La lectura falló (exit {code}). Conecta manteniendo BOOT y vuelve a intentarlo.",
        "err_partition_table": "error: No se pudo leer la tabla de particiones ({exc}). Esta placa puede no llevar el firmware bedROP ({version}); no se guardó nada.",
        "err_app_partition": "error: Partición de aplicación no plausible (offset 0x{offset:X}, size 0x{size:X}); no se guardó nada.",
        "app_partition": "Partición de aplicación: offset 0x{offset:X}, size 0x{size:X}",
        "err_truncated": "error: La lectura se truncó ({got} / {total} bytes); no se guardó nada.",
        "err_wrong_firmware": "error: Esta placa no parece llevar el firmware bedROP ({version}): {problems}. Puede llevar otro firmware (p. ej. NX2). Extracción rechazada; no se guardó nada.",
        "saved": "Firmware guardado: {destination} ({size} bytes), área NVS borrada. El botón \"Grabar firmware\" ya puede escribirlo en otras placas.",
    },
    "pt": {
        "err_bundled_esptool": "error: Não foi possível executar o esptool incluído. Extraia novamente o zip de distribuição.",
        "installing_esptool": "esptool não encontrado; instalando com pip…",
        "esptool_installed": "esptool instalado.",
        "err_start_esptool": "error: Não foi possível iniciar o esptool: {exc}",
        "err_no_port": "error: Nenhuma porta ESP32 selecionada.",
        "err_no_binary": "error: Binário de firmware não encontrado: coloque {name} (imagem combinada) em {directory}. Consulte firmware/bin/README.md.",
        "flashing": "Gravando o firmware… (se falhar, tente novamente segurando BOOT)",
        "flash_done": "Gravação do firmware concluída.",
        "err_flash_failed": "error: A gravação falhou (exit {code}). Conecte segurando BOOT e tente novamente.",
        "reading": "Lendo o firmware da placa… (a placa será reiniciada; se falhar, tente novamente segurando BOOT)",
        "err_read_failed": "error: A leitura falhou (exit {code}). Conecte segurando BOOT e tente novamente.",
        "err_partition_table": "error: Não foi possível ler a tabela de partições ({exc}). Esta placa pode não ter o firmware bedROP ({version}); nada foi salvo.",
        "err_app_partition": "error: Partição de aplicativo implausível (offset 0x{offset:X}, size 0x{size:X}); nada foi salvo.",
        "app_partition": "Partição de aplicativo: offset 0x{offset:X}, size 0x{size:X}",
        "err_truncated": "error: A leitura foi truncada ({got} / {total} bytes); nada foi salvo.",
        "err_wrong_firmware": "error: Esta placa não parece ter o firmware bedROP ({version}): {problems}. Pode ter outro firmware (ex.: NX2). Extração recusada; nada foi salvo.",
        "saved": "Firmware salvo: {destination} ({size} bytes), área NVS apagada. O botão \"Gravar firmware\" já pode escrevê-lo em outras placas.",
    },
}


def _msg(lang, key: str, **kwargs) -> str:
    # lang may be a code or a zero-arg callable returning one,
    # so GUI log lines follow language switches mid-operation.
    code = lang() if callable(lang) else lang
    return localized(_MESSAGES, code, key, **kwargs)


BOARD_ESP32S3 = "esp32s3"
BOARD_ESP32S2 = "esp32s2"
BOARD_ESP32S3_SUPERMINI = "esp32s3_supermini"
BOARDS = (BOARD_ESP32S3, BOARD_ESP32S3_SUPERMINI, BOARD_ESP32S2)
DEFAULT_BOARD = BOARD_ESP32S3


@dataclass(frozen=True)
class Board:
    """A supported board: esptool chip, merged image, flash params."""

    board_id: str
    chip: str
    merged_image_name: str
    # Extra write_flash params; empty = image header defaults
    # (the S2 Mini merged image is written as-is, matching the
    # verified S2 port's esptool command).
    flash_params: tuple = ()


_BOARD_SPECS = {
    BOARD_ESP32S3: Board(
        BOARD_ESP32S3, "esp32s3", MERGED_IMAGE_NAME,
        ("--flash_mode", "dio", "--flash_freq", "80m",
         "--flash_size", "16MB")),
    BOARD_ESP32S2: Board(
        BOARD_ESP32S2, "esp32s2", MERGED_IMAGE_NAME_S2, ()),
    # Super Mini (ESP32-S3FH4R2): same chip as the regular S3,
    # but the dedicated 4MB / quad-PSRAM build. Merged image only
    # (like the S2), so it can never be mixed up with the regular
    # S3 trio; only the flash size is forced, the image header
    # supplies mode/freq. Verified on real hardware by
    # Ignacio (@ignacio8ule), reported 2026-12-20.
    BOARD_ESP32S3_SUPERMINI: Board(
        BOARD_ESP32S3_SUPERMINI, "esp32s3",
        MERGED_IMAGE_NAME_S3_SUPERMINI,
        ("--flash_size", "4MB")),
}


def board_spec(board: str | None = None) -> Board:
    """Board spec for a board id (unknown/None -> ESP32-S3)."""
    return _BOARD_SPECS.get(board or DEFAULT_BOARD,
                            _BOARD_SPECS[DEFAULT_BOARD])

# (filename, flash offset) for the ESP-IDF build trio on ESP32-S3.
TRIO_IMAGES = (
    ("bootloader.bin", 0x0),
    ("partition-table.bin", 0x8000),
)
APP_IMAGE_NAMES = ("bedrop_esp32_radio.bin", "app.bin")
APP_OFFSET = 0x10000


def project_root() -> Path:
    """Project root (the folder containing host/ and firmware/)."""
    return source_root()


def firmware_bin_dir(root: Path | None = None) -> Path:
    """Default firmware/bin folder (save target / error guidance).

    Next to the exe in exe form, the source tree otherwise. Image
    lookup searches more places; see find_firmware_images().
    """
    if root is not None:
        return root / "firmware" / "bin"
    return writable_firmware_bin_dir()


@dataclass(frozen=True)
class FlashImage:
    path: Path
    offset: int


def _image_has_current_version(path: Path) -> bool:
    try:
        return FIRMWARE_VERSION.encode() in path.read_bytes()
    except OSError:
        return False


def _images_in(directory: Path,
               board: str = DEFAULT_BOARD) -> list[FlashImage]:
    spec = board_spec(board)
    merged = directory / spec.merged_image_name
    if merged.is_file() and _image_has_current_version(merged):
        return [FlashImage(merged, 0x0)]
    if spec.board_id != BOARD_ESP32S3:
        # The generic trio filenames are the S3 build outputs; an
        # S2 image must be the merged S2 image so the two boards'
        # binaries can never be mixed up.
        return []
    images: list[FlashImage] = []
    for name, offset in TRIO_IMAGES:
        path = directory / name
        if not path.is_file():
            return []
        images.append(FlashImage(path, offset))
    for name in APP_IMAGE_NAMES:
        path = directory / name
        if path.is_file() and _image_has_current_version(path):
            images.append(FlashImage(path, APP_OFFSET))
            return images
    return []


def find_firmware_images(
        bin_dir: Path | None = None,
        board: str = DEFAULT_BOARD) -> list[FlashImage]:
    """Return flash images ([] = none bundled yet).

    With no bin_dir, searches next to the exe, then the PyInstaller
    bundle (sys._MEIPASS), then the source tree -- first folder with
    a complete image set wins. A merged image wins over the trio
    when both are present in the same folder.
    """
    directories = [bin_dir] if bin_dir is not None \
        else firmware_bin_dirs()
    for directory in directories:
        images = _images_in(directory, board)
        if images:
            return images
    return []


def esptool_command_prefix(python: str | None = None) -> list[str]:
    """How to run esptool in this form of the tool.

    Source form: ``<python> -m esptool``. Exe form: sys.executable
    is the GUI exe, not Python, so re-invoke the bundled console
    helper (falling back to the GUI exe itself) with the hidden
    --internal-esptool flag; esptool is bundled at build time.
    """
    if python:
        return [python, "-m", "esptool"]
    if is_frozen():
        exe = Path(sys.executable)
        helper = exe.parent / ESPTOOL_HELPER_NAME
        program = helper if helper.is_file() else exe
        return [str(program), ESPTOOL_FLAG]
    return [sys.executable, "-m", "esptool"]


def build_esptool_command(port: str, images: list[FlashImage],
                          python: str | None = None,
                          board: str = DEFAULT_BOARD) -> list[str]:
    """esptool write_flash command for the selected port/board."""
    spec = board_spec(board)
    cmd = esptool_command_prefix(python) + [
        "--chip", spec.chip,
        "--port", port.strip(),
        "--baud", "460800",
        "write_flash",
        *spec.flash_params,
    ]
    for image in images:
        cmd += [hex(image.offset), str(image.path)]
    return cmd


def esptool_available(python: str | None = None,
                      runner=subprocess.run) -> bool:
    try:
        result = runner(
            esptool_command_prefix(python) + ["version"],
            capture_output=True, text=True, timeout=30)
    except Exception:
        return False
    return result.returncode == 0


def install_esptool(on_log, python: str | None = None,
                    runner=subprocess.run,
                    lang: str = "ja") -> bool:
    """pip install esptool, streaming a short log. True on success.

    Exe form bundles esptool and has no pip; if it is somehow
    missing there, say so instead of trying to install.
    """
    if python is None and is_frozen():
        on_log(_msg(lang, "err_bundled_esptool"))
        return False
    on_log(_msg(lang, "installing_esptool"))
    try:
        result = runner(
            [python or sys.executable, "-m", "pip", "install",
             "esptool"],
            capture_output=True, text=True, timeout=600)
    except Exception as exc:
        on_log(f"error: pip install esptool failed: {exc}")
        return False
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip()
        on_log("error: pip install esptool failed."
               + (f"\n{tail[-500:]}" if tail else ""))
        return False
    on_log(_msg(lang, "esptool_installed"))
    return True


def _run_esptool_streaming(cmd: list[str], on_log,
                           popen=subprocess.Popen,
                           lang: str = "ja") -> int | None:
    """Run esptool, streaming output to on_log.

    Returns the exit code, or None if esptool could not be started
    (already logged).
    """
    on_log("$ " + " ".join(cmd))
    kwargs: dict = {}
    if os.name == "nt":
        # No flashing console window behind the GUI (exe form runs a
        # console helper exe; its output is piped to the log).
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = popen(cmd, stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, text=True,
                     encoding="utf-8", errors="replace", **kwargs)
    except Exception as exc:
        on_log(_msg(lang, "err_start_esptool", exc=exc))
        return None
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            on_log(line)
    return proc.wait()


def flash_firmware(port: str, on_log,
                   bin_dir: Path | None = None,
                   python: str | None = None,
                   popen=subprocess.Popen,
                   runner=subprocess.run,
                   board: str = DEFAULT_BOARD,
                   lang: str = "ja") -> bool:
    """Flash firmware/bin images to port. True on success.

    All user-facing progress goes through on_log, localized to
    lang (ja/en/es/pt); esptool's own output stays as-is.
    """
    if not port.strip():
        on_log(_msg(lang, "err_no_port"))
        return False
    spec = board_spec(board)
    images = find_firmware_images(bin_dir, spec.board_id)
    if not images:
        directory = bin_dir or firmware_bin_dir()
        on_log(_msg(lang, "err_no_binary", directory=directory,
                    name=spec.merged_image_name))
        return False
    if not esptool_available(python, runner=runner):
        if not install_esptool(on_log, python, runner=runner, lang=lang):
            return False
    cmd = build_esptool_command(port, images, python,
                                board=spec.board_id)
    on_log(_msg(lang, "flashing"))
    return_code = _run_esptool_streaming(cmd, on_log, popen=popen, lang=lang)
    if return_code is None:
        return False
    if return_code == 0:
        on_log(_msg(lang, "flash_done"))
        return True
    on_log(_msg(lang, "err_flash_failed", code=return_code))
    return False


# --- Extraction: read a merged image back from a flashed board -----
#
# Layout on ESP32-S3/S2 (ESP-IDF defaults): bootloader at 0x0, partition
# table at 0x8000 (0x1000 bytes), then NVS / phy_init, then the app
# partition (factory, normally 0x10000). Extraction reads the
# partition table first to learn the app offset/size, then reads
# 0x0..app_end in one go. The region between the end of the
# partition table (0x9000) and the app (NVS + phy_init, which hold
# board-specific state such as Wi-Fi config) is filled with 0xFF so
# nothing board-specific is cloned into the saved image; a freshly
# flashed board re-initialises NVS on first boot. Trailing 0xFF
# (the unused tail of the app partition) is trimmed to a 0x1000
# boundary. Before saving, the image must look like this firmware:
# ESP image magic 0xE9 at 0x0 and at the app offset, and the
# FIRMWARE_VERSION string present. Otherwise extraction is refused
# and nothing is saved (e.g. the board carries NX2 firmware).

PARTITION_TABLE_OFFSET = 0x8000
PARTITION_TABLE_SIZE = 0x1000
# First byte after the partition table; scrubbing starts here.
SCRUB_START = PARTITION_TABLE_OFFSET + PARTITION_TABLE_SIZE  # 0x9000
PARTITION_ENTRY_SIZE = 32
PARTITION_MAGIC = 0x50AA  # stored little-endian: AA 50
PARTITION_MD5_MAGIC = 0xEBEB
PARTITION_TYPE_APP = 0x00
PARTITION_SUBTYPE_FACTORY = 0x00
ESP_IMAGE_MAGIC = 0xE9
# Sanity bound for the app partition end (boards here are 16 MB).
MAX_FLASH_SIZE = 16 * 1024 * 1024


@dataclass(frozen=True)
class PartitionEntry:
    type: int
    subtype: int
    offset: int
    size: int
    label: str


def parse_partition_table(data: bytes) -> list[PartitionEntry]:
    """Parse an ESP-IDF partition table (32-byte entries).

    Raises ValueError on anything that does not look like a real
    partition table (bad magic, no entries).
    """
    if len(data) < PARTITION_ENTRY_SIZE:
        raise ValueError("partition table too short")
    entries: list[PartitionEntry] = []
    for start in range(0, len(data) - PARTITION_ENTRY_SIZE + 1,
                       PARTITION_ENTRY_SIZE):
        chunk = data[start:start + PARTITION_ENTRY_SIZE]
        if chunk == b"\xff" * PARTITION_ENTRY_SIZE:
            break  # erased flash: end of table
        magic, ptype, subtype, offset, size = struct.unpack(
            "<HBBII", chunk[:12])
        if magic == PARTITION_MD5_MAGIC:
            break  # MD5 checksum entry: end of table
        if magic != PARTITION_MAGIC:
            raise ValueError(
                f"bad partition entry magic 0x{magic:04X} "
                f"at table offset 0x{start:X}")
        label = chunk[12:28].split(b"\x00", 1)[0].decode(
            "ascii", errors="replace")
        entries.append(PartitionEntry(ptype, subtype, offset, size,
                                      label))
    if not entries:
        raise ValueError("no partition entries found")
    return entries


def find_app_partition(
        entries: list[PartitionEntry]) -> PartitionEntry:
    """Factory app partition, else the first app partition.

    Raises ValueError if there is no app partition at all.
    """
    apps = [e for e in entries if e.type == PARTITION_TYPE_APP]
    for entry in apps:
        if entry.subtype == PARTITION_SUBTYPE_FACTORY:
            return entry
    if apps:
        return apps[0]
    raise ValueError("no app partition found")


def build_esptool_read_command(port: str, offset: int, size: int,
                               out_path: Path,
                               python: str | None = None,
                               board: str = DEFAULT_BOARD) -> list[str]:
    """esptool read_flash command: read_flash <offset> <size> <file>."""
    return esptool_command_prefix(python) + [
        "--chip", board_spec(board).chip,
        "--port", port.strip(),
        "--baud", "460800",
        "read_flash",
        hex(offset), hex(size), str(out_path),
    ]


def scrub_and_trim(image: bytes, app_offset: int) -> bytes:
    """Erase NVS/phy_init (0x9000..app_offset) and trim 0xFF tail.

    The tail is trimmed to a 0x1000 boundary, keeping at least
    app_offset + 0x1000 bytes.
    """
    data = bytearray(image)
    if app_offset > SCRUB_START:
        end = min(app_offset, len(data))
        data[SCRUB_START:end] = b"\xff" * (end - SCRUB_START)
    last = len(data)
    while last > 0 and data[last - 1] == 0xFF:
        last -= 1
    keep = (last + 0xFFF) & ~0xFFF  # round up to 0x1000
    keep = max(keep, app_offset + 0x1000)
    return bytes(data[:keep])


def validate_extracted_image(image: bytes,
                             app_offset: int) -> list[str]:
    """Problems with an extracted image ([] = looks like ours)."""
    problems: list[str] = []
    if not image or image[0] != ESP_IMAGE_MAGIC:
        problems.append("bootloader magic (0xE9 at 0x0) missing")
    if (app_offset >= len(image)
            or image[app_offset] != ESP_IMAGE_MAGIC):
        problems.append(
            f"app magic (0xE9 at 0x{app_offset:X}) missing")
    if FIRMWARE_VERSION.encode() not in image:
        problems.append(f"version string {FIRMWARE_VERSION} missing")
    return problems


def extract_firmware(port: str, on_log,
                     bin_dir: Path | None = None,
                     python: str | None = None,
                     popen=subprocess.Popen,
                     runner=subprocess.run,
                     board: str = DEFAULT_BOARD,
                     lang: str = "ja") -> bool:
    """Read firmware from an already-flashed board and save it as
    firmware/bin/<MERGED_IMAGE_NAME>. True on success.

    Refuses (saving nothing) when the board does not carry this
    firmware version. The NVS/phy_init area is scrubbed from the
    saved image, so no board-specific config is cloned.
    """
    if not port.strip():
        on_log(_msg(lang, "err_no_port"))
        return False
    if not esptool_available(python, runner=runner):
        if not install_esptool(on_log, python, runner=runner, lang=lang):
            return False
    on_log(_msg(lang, "reading"))
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)

        def read_flash(offset: int, size: int,
                       name: str) -> bytes | None:
            out_path = tmp_dir / name
            cmd = build_esptool_read_command(
                port, offset, size, out_path, python, board=board)
            return_code = _run_esptool_streaming(
                cmd, on_log, popen=popen, lang=lang)
            if return_code is None:
                return None
            if return_code != 0 or not out_path.is_file():
                on_log(_msg(lang, "err_read_failed",
                            code=return_code))
                return None
            return out_path.read_bytes()

        table = read_flash(PARTITION_TABLE_OFFSET,
                           PARTITION_TABLE_SIZE,
                           "partition-table.bin")
        if table is None:
            return False
        try:
            app = find_app_partition(parse_partition_table(table))
        except ValueError as exc:
            on_log(_msg(lang, "err_partition_table", exc=exc,
                        version=FIRMWARE_VERSION))
            return False
        if (app.offset < SCRUB_START or app.size <= 0
                or app.offset + app.size > MAX_FLASH_SIZE):
            on_log(_msg(lang, "err_app_partition",
                        offset=app.offset, size=app.size))
            return False
        on_log(_msg(lang, "app_partition", offset=app.offset,
                    size=app.size))
        total = app.offset + app.size
        raw = read_flash(0x0, total, "flash-readback.bin")
        if raw is None:
            return False
        if len(raw) < total:
            on_log(_msg(lang, "err_truncated", got=len(raw),
                        total=total))
            return False

    image = scrub_and_trim(raw, app.offset)
    problems = validate_extracted_image(image, app.offset)
    if problems:
        on_log(_msg(lang, "err_wrong_firmware",
                    version=FIRMWARE_VERSION,
                    problems="; ".join(problems)))
        return False

    directory = bin_dir or firmware_bin_dir()
    directory.mkdir(parents=True, exist_ok=True)
    merged_name = board_spec(board).merged_image_name
    destination = directory / merged_name
    staging = directory / (merged_name + ".tmp")
    staging.write_bytes(image)
    os.replace(staging, destination)
    on_log(_msg(lang, "saved", destination=destination,
                size=len(image)))
    return True
