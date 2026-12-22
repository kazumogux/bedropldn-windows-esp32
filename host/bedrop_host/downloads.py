"""Fetch required upstream files from their official GitHub repos.

Nothing fetched here is bundled with this tool. The download only
runs when the user presses the GUI's download button; it pulls
archives from GitHub, extracts what is needed, and the GUI points
the existing world-folder / bedropFS-kaihen-folder fields at the
result:

- Belopode/bedROPldn: only the ``save/`` folder (world + packs)
  is extracted, to ``downloads/bedROPldn/save`` in the per-user
  app-data folder.
- kayvzXD/bedropFS-kaihen: the whole repository (including the
  prebuilt ``dist/persist/`` artifacts) is extracted to
  ``downloads/bedropFS-kaihen`` and validated with the same checks
  the persistence sender applies before sending.
- ouncebrew/kaihen (official kaiHEN) release 20261201.1: the
  release zip's SHA-256 is verified against the pinned digest,
  and only the ``sdcard/`` contents are extracted, into a
  ``kaihen-sdcard/`` folder next to the exe (source form: next
  to the app), so the user copies that folder's contents to the
  SD card root. The ``bootstrap.bin`` at the zip root is
  relocated to ``kaihen/bin/bootstrap.bin`` in that folder:
  kaiHEN needs it there on the SD card, and without it kaiHEN
  does not start after persistence. When the zip already
  carries ``sdcard/kaihen/bin/bootstrap.bin``, that copy wins.
  kaiHEN is not bundled; it is fetched from the official
  release only on button press.

Extraction is defensive: archive members with absolute paths,
``..`` components, drive letters, or symlinks are rejected, and
member-count / size limits guard against zip bombs. Files land in
a staging folder first and replace the previous download only
after validation, so a failed re-download keeps the old copy.
"""

from __future__ import annotations

from .logmsg import localized

import hashlib
import os
import shutil
import stat
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .persist import PersistError, load_payload
from .resources import app_data_dir, app_dir

BEDROPLDN_REPO_URL = "https://github.com/Belopode/bedROPldn"
BEDROPLDN_ARCHIVE_URL = (
    BEDROPLDN_REPO_URL + "/archive/refs/heads/main.zip")
BEDROPFS_REPO_URL = "https://github.com/kayvzXD/bedropFS-kaihen"
BEDROPFS_ARCHIVE_URL = (
    BEDROPFS_REPO_URL + "/archive/refs/heads/main.zip")
KAIHEN_REPO_URL = "https://github.com/ouncebrew/kaihen"
KAIHEN_VERSION = "20261201.1"
KAIHEN_ARCHIVE_URL = (
    KAIHEN_REPO_URL + "/releases/download/" + KAIHEN_VERSION
    + "/kaiHEN-" + KAIHEN_VERSION + ".zip")
# SHA-256 of kaiHEN-20261201.1.zip from the official release.
KAIHEN_SHA256 = (
    "352ab7668b3bea2aa096718bc9aef687880dcddac31ca634b1229c5d6559d1be")
KAIHEN_SD_DIRNAME = "kaihen-sdcard"
# Files that must exist under sdcard/ for the copy to be usable.
# kaihen/bin/bootstrap.bin is required too: the release zip
# carries bootstrap.bin at its root, and the extraction below
# relocates it to kaihen/bin/ (where kaiHEN looks for it on the
# SD card); without it kaiHEN does not start after persistence.
KAIHEN_REQUIRED_FILES = (
    "hbmenu.nro",
    "kaihen/bin/bootstrap.bin",
    "kaihen/bin/ro/main",
    "kaihen/bin/hen/main",
    "kaihen/bin/game/main",
    "kaihen/system.json",
    "switch/ounceshell/ounceshell.nro",
)

# Sanity limits (the real archives are far below these).
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 10_000
MAX_TOTAL_BYTES = 512 * 1024 * 1024
DOWNLOAD_TIMEOUT = 60

_MESSAGES = {
    "ja": {
        "downloading": "{name}を取得します: {url}",
        "downloaded": "{name}を取得しました: {path}",
        "err_download": "{name}の取得に失敗しました（{url}）。"
                        "インターネット接続を確認して再試行して"
                        "ください（{detail}）。",
        "err_archive": "{name}のアーカイブを展開できませんでした。"
                       "取得し直してください（{detail}）。",
        "err_layout": "{name}のアーカイブ内に必要なフォルダ"
                      "（{needed}）が見つかりませんでした。"
                      "上流の構成が変わった可能性があります。"
                      "手動で取得してください: {url}",
        "err_too_large": "{name}のアーカイブが大きすぎるため"
                         "中止しました。手動で取得してください: "
                         "{url}",
        "err_hash": "{name}のSHA-256が公式リリースの値と一致"
                    "しませんでした。安全のため中止しました。"
                    "再試行するか、手動で取得してください: {url}",
        "kaihen_copy": "kaiHENのSDカード用ファイルを{path}へ"
                       "取得しました。このフォルダの中身を"
                       "SDカードのルートへコピーしてください。",
    },
    "en": {
        "downloading": "Downloading {name}: {url}",
        "downloaded": "Downloaded {name}: {path}",
        "err_download": "Could not download {name} ({url}). Check "
                        "your internet connection and retry "
                        "({detail}).",
        "err_archive": "Could not extract the {name} archive. "
                       "Please download again ({detail}).",
        "err_layout": "The {name} archive does not contain the "
                      "expected folder ({needed}); the upstream "
                      "layout may have changed. Please obtain it "
                      "manually: {url}",
        "err_too_large": "The {name} archive is unexpectedly "
                         "large; aborted. Please obtain it "
                         "manually: {url}",
        "err_hash": "The SHA-256 of {name} does not match the "
                    "official release; aborted for safety. "
                    "Retry, or obtain it manually: {url}",
        "kaihen_copy": "Downloaded the kaiHEN SD-card files to "
                       "{path}. Copy the contents of that folder "
                       "to the root of the SD card.",
    },
    "es": {
        "downloading": "Descargando {name}: {url}",
        "downloaded": "Descargado {name}: {path}",
        "err_download": "No se pudo descargar {name} ({url}). "
                        "Comprueba tu conexión a internet y "
                        "reinténtalo ({detail}).",
        "err_archive": "No se pudo extraer el archivo de "
                       "{name}. Descárgalo de nuevo ({detail}).",
        "err_layout": "El archivo de {name} no contiene la "
                      "carpeta esperada ({needed}); la "
                      "estructura original puede haber cambiado. "
                      "Obtenlo manualmente: {url}",
        "err_too_large": "El archivo de {name} es "
                         "inesperadamente grande; cancelado. "
                         "Obtenlo manualmente: {url}",
        "err_hash": "El SHA-256 de {name} no coincide con la "
                    "versión oficial; cancelado por seguridad. "
                    "Reinténtalo u obtenlo manualmente: {url}",
        "kaihen_copy": "Archivos de kaiHEN para la tarjeta SD "
                       "descargados en {path}. Copia el "
                       "contenido de esa carpeta a la raíz de "
                       "la tarjeta SD.",
    },
    "pt": {
        "downloading": "Baixando {name}: {url}",
        "downloaded": "Baixado {name}: {path}",
        "err_download": "Não foi possível baixar {name} ({url}). "
                        "Verifique sua conexão com a internet e "
                        "tente novamente ({detail}).",
        "err_archive": "Não foi possível extrair o arquivo de "
                       "{name}. Baixe novamente ({detail}).",
        "err_layout": "O arquivo de {name} não contém a pasta "
                      "esperada ({needed}); a estrutura "
                      "original pode ter mudado. Obtenha "
                      "manualmente: {url}",
        "err_too_large": "O arquivo de {name} é "
                         "inesperadamente grande; cancelado. "
                         "Obtenha manualmente: {url}",
        "err_hash": "O SHA-256 de {name} não corresponde à "
                    "versão oficial; cancelado por segurança. "
                    "Tente novamente ou obtenha manualmente: "
                    "{url}",
        "kaihen_copy": "Arquivos do kaiHEN para o cartão SD "
                       "baixados em {path}. Copie o conteúdo "
                       "dessa pasta para a raiz do cartão SD.",
    },
}


def _msg(lang, key: str, **kwargs) -> str:
    # lang may be a code or a zero-arg callable returning one,
    # so GUI log lines follow language switches mid-operation.
    code = lang() if callable(lang) else lang
    return localized(_MESSAGES, code, key, **kwargs)


class DownloadError(Exception):
    """User-facing download error (already localized)."""


def downloads_dir(base: Path | None = None) -> Path:
    """Folder the fetched upstream files are extracted into."""
    return (base or app_data_dir()) / "downloads"


def _download_zip(url: str, name: str, dest: Path, *,
                  opener, on_progress, lang: str) -> None:
    """Stream url to dest, reporting fraction when length known."""
    request = urllib.request.Request(
        url, headers={"User-Agent": "bedropldn-windows-esp32"})
    try:
        response = opener(request, timeout=DOWNLOAD_TIMEOUT)
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadError(_msg(
            lang, "err_download", name=name, url=url,
            detail=exc)) from None
    total = None
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            total = int(headers.get("Content-Length"))
        except (TypeError, ValueError):
            total = None
    received = 0
    try:
        with response, open(dest, "wb") as out:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > MAX_ARCHIVE_BYTES:
                    raise DownloadError(_msg(
                        lang, "err_too_large", name=name, url=url))
                out.write(chunk)
                if on_progress is not None:
                    on_progress(received / total
                                if total else None)
    except DownloadError:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadError(_msg(
            lang, "err_download", name=name, url=url,
            detail=exc)) from None


def _safe_member_parts(name: str) -> tuple[str, ...] | None:
    """Split a zip member name, or None if it is unsafe."""
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized.split("/")[0]:
        return None
    parts = tuple(p for p in normalized.split("/") if p not in ("", "."))
    if not parts or any(p == ".." for p in parts):
        return None
    return parts


def _extract_selected(archive: Path, staging: Path, name: str,
                      repo_url: str, lang: str,
                      subtree: str | None) -> int:
    """Extract archive into staging; returns extracted file count.

    GitHub archives wrap everything in a single top folder
    (``<repo>-<branch>/``), which is stripped. When subtree is
    given (e.g. ``save``), only that folder's contents are
    extracted, into ``staging/<subtree>/``.
    """
    try:
        zf = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise DownloadError(_msg(
            lang, "err_archive", name=name, detail=exc)) from None
    count = 0
    total_bytes = 0
    with zf:
        members = zf.infolist()
        if len(members) > MAX_MEMBERS:
            raise DownloadError(_msg(
                lang, "err_too_large", name=name, url=repo_url))
        for member in members:
            parts = _safe_member_parts(member.filename)
            if parts is None:
                raise DownloadError(_msg(
                    lang, "err_archive", name=name,
                    detail=f"unsafe path: {member.filename}"))
            if len(parts) < 2:
                continue  # the wrapper folder itself
            rel = parts[1:]  # strip <repo>-<branch>/
            if subtree is not None:
                if rel[0] != subtree:
                    continue
                if len(rel) == 1:
                    continue  # the subtree folder entry itself
            mode = member.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise DownloadError(_msg(
                    lang, "err_archive", name=name,
                    detail=f"symlink in archive: {member.filename}"))
            total_bytes += member.file_size
            if total_bytes > MAX_TOTAL_BYTES:
                raise DownloadError(_msg(
                    lang, "err_too_large", name=name, url=repo_url))
            target = staging.joinpath(*rel)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zf.open(member) as src, \
                        open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
            except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
                raise DownloadError(_msg(
                    lang, "err_archive", name=name,
                    detail=exc)) from None
            count += 1
    return count


def _replace_dir(staging: Path, target: Path) -> None:
    """Move staging onto target, keeping the old copy on failure."""
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if target.exists():
        backup = Path(tempfile.mkdtemp(
            prefix=target.name + ".old-", dir=target.parent))
        backup.rmdir()
        os.replace(target, backup)
    try:
        os.replace(staging, target)
    except OSError:
        if backup is not None and backup.exists() \
                and not target.exists():
            os.replace(backup, target)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def _fetch_one(*, name: str, repo_url: str, archive_url: str,
               dest_root: Path, target_name: str,
               subtree: str | None, needed: str, validate,
               log, on_progress, opener, lang: str) -> Path:
    """Download + extract + validate one upstream repo.

    Returns the folder the GUI field should point at.
    """
    dest_root.mkdir(parents=True, exist_ok=True)
    log(_msg(lang, "downloading", name=name, url=repo_url))
    work = Path(tempfile.mkdtemp(prefix=".fetch-", dir=dest_root))
    try:
        archive = work / "archive.zip"
        _download_zip(archive_url, name, archive, opener=opener,
                      on_progress=on_progress, lang=lang)
        staging = work / "staging"
        staging.mkdir()
        extracted = _extract_selected(
            archive, staging, name, repo_url, lang, subtree)
        result = staging / subtree if subtree else staging
        if extracted == 0 or not result.is_dir() \
                or not validate(result):
            raise DownloadError(_msg(
                lang, "err_layout", name=name, needed=needed,
                url=repo_url))
        target = dest_root / target_name
        if subtree:
            # staging holds only <subtree>/; it becomes
            # <target_name>/<subtree>/ so the field points at
            # downloads/bedROPldn/save like a manual checkout.
            _replace_dir(staging, target)
            final = target / subtree
        else:
            _replace_dir(staging, target)
            final = target
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log(_msg(lang, "downloaded", name=name, path=final))
    return final


def _valid_save(folder: Path) -> bool:
    return any(p.is_file() for p in folder.rglob("*"))


def _valid_bedropfs(folder: Path) -> bool:
    # Same validation the persistence sender applies, for both
    # payloads, so a fetched copy is known usable. Reads only;
    # nothing upstream is executed.
    try:
        load_payload(folder, uninstall=False)
        load_payload(folder, uninstall=True)
    except PersistError:
        return False
    return True


def _extract_kaihen_sdcard(archive: Path, staging: Path,
                           name: str, lang: str) -> int:
    """Extract the kaiHEN release zip's SD-card files.

    The release zip has no wrapper folder: ``sdcard/...`` plus
    ``bootstrap.bin`` and ``licenses/`` at the top. The sdcard
    contents land in staging (so staging itself is what the
    user copies to the SD root), and the zip-root
    ``bootstrap.bin`` is relocated to ``kaihen/bin/`` in
    staging, where kaiHEN needs it on the SD card; when the
    zip already carries ``sdcard/kaihen/bin/bootstrap.bin``,
    that copy wins and the root one is skipped. ``licenses/``
    is not extracted. Same zip-slip / symlink / size guards
    as _extract_selected.
    """
    try:
        zf = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise DownloadError(_msg(
            lang, "err_archive", name=name, detail=exc)) from None
    count = 0
    total_bytes = 0
    with zf:
        members = zf.infolist()
        if len(members) > MAX_MEMBERS:
            raise DownloadError(_msg(
                lang, "err_too_large", name=name,
                url=KAIHEN_REPO_URL))
        # The zip-root bootstrap.bin belongs at kaihen/bin/ on
        # the SD card; a copy already inside sdcard/ wins, so
        # the root one is only relocated when sdcard/ has none.
        has_sdcard_bootstrap = any(
            _safe_member_parts(member.filename)
            == ("sdcard", "kaihen", "bin", "bootstrap.bin")
            for member in members)
        for member in members:
            parts = _safe_member_parts(member.filename)
            if parts is None:
                raise DownloadError(_msg(
                    lang, "err_archive", name=name,
                    detail=f"unsafe path: {member.filename}"))
            if parts == ("bootstrap.bin",):
                if has_sdcard_bootstrap:
                    continue
                rel = ("kaihen", "bin", "bootstrap.bin")
            elif parts[0] != "sdcard" or len(parts) == 1:
                continue
            else:
                rel = parts[1:]
            mode = member.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise DownloadError(_msg(
                    lang, "err_archive", name=name,
                    detail=f"symlink in archive: {member.filename}"))
            total_bytes += member.file_size
            if total_bytes > MAX_TOTAL_BYTES:
                raise DownloadError(_msg(
                    lang, "err_too_large", name=name,
                    url=KAIHEN_REPO_URL))
            target = staging.joinpath(*rel)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zf.open(member) as src, \
                        open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
            except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
                raise DownloadError(_msg(
                    lang, "err_archive", name=name,
                    detail=exc)) from None
            count += 1
    return count


def _valid_kaihen_sdcard(folder: Path) -> bool:
    if any(not (folder / rel).is_file()
           for rel in KAIHEN_REQUIRED_FILES):
        return False
    lib = folder / "kaihen" / "lib"
    return lib.is_dir() and any(p.is_file() for p in lib.rglob("*"))


def fetch_kaihen_sdcard(kaihen_root: Path, *,
                        log=print, on_progress=None,
                        opener=urllib.request.urlopen,
                        lang: str = "ja",
                        expected_sha256: str = KAIHEN_SHA256) -> Path:
    """Fetch official kaiHEN SD-card files next to the app.

    Downloads the pinned ouncebrew/kaihen release zip, verifies
    its SHA-256, extracts only ``sdcard/`` contents into
    ``<kaihen_root>/kaihen-sdcard`` (staging + validation first;
    a failure keeps any previous copy). Returns that folder;
    the user copies its contents to the SD card root.
    """
    name = f"kaiHEN {KAIHEN_VERSION} (ouncebrew)"
    kaihen_root.mkdir(parents=True, exist_ok=True)
    log(_msg(lang, "downloading", name=name, url=KAIHEN_REPO_URL))
    work = Path(tempfile.mkdtemp(prefix=".fetch-kaihen-",
                                  dir=kaihen_root))
    try:
        archive = work / "archive.zip"
        _download_zip(KAIHEN_ARCHIVE_URL, name, archive,
                      opener=opener, on_progress=on_progress,
                      lang=lang)
        digest = hashlib.sha256()
        with open(archive, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected_sha256.lower():
            raise DownloadError(_msg(
                lang, "err_hash", name=name, url=KAIHEN_REPO_URL))
        staging = work / "staging"
        staging.mkdir()
        extracted = _extract_kaihen_sdcard(
            archive, staging, name, lang)
        if extracted == 0 or not _valid_kaihen_sdcard(staging):
            raise DownloadError(_msg(
                lang, "err_layout", name=name, needed="sdcard",
                url=KAIHEN_REPO_URL))
        target = kaihen_root / KAIHEN_SD_DIRNAME
        _replace_dir(staging, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log(_msg(lang, "downloaded", name=name, path=target))
    log(_msg(lang, "kaihen_copy", path=target))
    return target


def fetch_required_files(dest_root: Path | None = None, *,
                         kaihen_root: Path | None = None,
                         log=print, on_progress=None,
                         opener=urllib.request.urlopen,
                         lang: str = "ja",
                         kaihen_sha256: str = KAIHEN_SHA256,
                         ) -> dict[str, Path]:
    """Fetch bedROPldn save + bedropFS-kaihen + kaiHEN SD files.

    Returns ``{"world_dir": ..., "persist_dir": ...,
    "kaihen_dir": ...}``. The first two land under dest_root
    (default: per-user downloads folder) for the GUI fields;
    kaihen_dir is ``kaihen-sdcard/`` under kaihen_root (default:
    next to the exe / app; when dest_root is given explicitly
    and kaihen_root is not, next to dest_root, so tests and
    callers with an explicit root never write beside the app).
    on_progress receives the overall fraction (0.0..1.0) or None
    while a download's size is unknown. Raises DownloadError
    (localized) on failure; a failed item leaves any previous
    download of that item in place.
    """
    root = dest_root or downloads_dir()
    if kaihen_root is None:
        kaihen_root = root.parent if dest_root is not None \
            else app_dir()

    def scaled(offset: float):
        if on_progress is None:
            return None

        def report(fraction) -> None:
            on_progress(None if fraction is None
                        else offset + fraction / 3)
        return report

    world_dir = _fetch_one(
        name="bedROPldn (Belopode)",
        repo_url=BEDROPLDN_REPO_URL,
        archive_url=BEDROPLDN_ARCHIVE_URL,
        dest_root=root, target_name="bedROPldn",
        subtree="save", needed="save", validate=_valid_save,
        log=log, on_progress=scaled(0.0), opener=opener, lang=lang)
    if on_progress is not None:
        on_progress(1 / 3)
    persist_dir = _fetch_one(
        name="bedropFS-kaihen (kayvzXD)",
        repo_url=BEDROPFS_REPO_URL,
        archive_url=BEDROPFS_ARCHIVE_URL,
        dest_root=root, target_name="bedropFS-kaihen",
        subtree=None, needed="dist/persist",
        validate=_valid_bedropfs,
        log=log, on_progress=scaled(1 / 3), opener=opener,
        lang=lang)
    if on_progress is not None:
        on_progress(2 / 3)
    kaihen_dir = fetch_kaihen_sdcard(
        kaihen_root, log=log, on_progress=scaled(2 / 3),
        opener=opener, lang=lang, expected_sha256=kaihen_sha256)
    if on_progress is not None:
        on_progress(1.0)
    return {"world_dir": world_dir, "persist_dir": persist_dir,
            "kaihen_dir": kaihen_dir}
