import hashlib
import io
import json
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path

from bedrop_host import downloads, gui
from bedrop_host.persist import PERSIST_PROFILE


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zf.writestr(info, data)
    return buf.getvalue()


def bedropldn_zip() -> bytes:
    return make_zip({
        "bedROPldn-main/README.md": b"readme",
        "bedROPldn-main/main.py": b"# host",
        "bedROPldn-main/save/level.dat": b"world",
        "bedROPldn-main/save/resource_packs/pack/manifest.json":
            b"{}",
    })


def bedropfs_zip() -> bytes:
    manifest = json.dumps({"profile": PERSIST_PROFILE}).encode()
    return make_zip({
        "bedropFS-kaihen-main/README.md": b"readme",
        "bedropFS-kaihen-main/dist/persist/manifest.json": manifest,
        "bedropFS-kaihen-main/dist/persist/install-payload.js":
            b"// install",
        "bedropFS-kaihen-main/dist/persist/uninstall-payload.js":
            b"// uninstall",
    })


def kaihen_zip() -> bytes:
    return make_zip({
        "sdcard/hbmenu.nro": b"hbmenu",
        "sdcard/kaihen/bin/ro/main": b"ro",
        "sdcard/kaihen/bin/hen/main": b"hen",
        "sdcard/kaihen/bin/game/main": b"game",
        "sdcard/kaihen/lib/libounce.so.1": b"lib",
        "sdcard/kaihen/system.json": b"{}",
        "sdcard/switch/ounceshell/ounceshell.nro": b"shell",
        "bootstrap.bin": b"bootstrap",
        "licenses/LICENSE": b"license",
    })


KAIHEN_SHA = hashlib.sha256(kaihen_zip()).hexdigest()


class FakeResponse:
    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data))}

    def read(self, size=-1):
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_opener(mapping):
    def opener(request, timeout=None):
        url = request.full_url
        if url not in mapping:
            raise urllib.error.URLError("no route")
        return FakeResponse(mapping[url])
    return opener


def good_opener():
    return fake_opener({
        downloads.BEDROPLDN_ARCHIVE_URL: bedropldn_zip(),
        downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
        downloads.KAIHEN_ARCHIVE_URL: kaihen_zip(),
    })


def fetch(root, **kwargs):
    kwargs.setdefault("kaihen_sha256", KAIHEN_SHA)
    kwargs.setdefault("log", lambda text: None)
    kwargs.setdefault("opener", good_opener())
    return downloads.fetch_required_files(root, **kwargs)


class FetchRequiredFilesTest(unittest.TestCase):
    def test_fetches_save_only_and_bedropfs_with_dist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            logs, progress = [], []
            result = fetch(
                root, log=logs.append,
                on_progress=progress.append, lang="en")
            world = result["world_dir"]
            persist = result["persist_dir"]
            self.assertEqual(world, root / "bedROPldn" / "save")
            self.assertEqual((world / "level.dat").read_bytes(),
                             b"world")
            self.assertTrue(
                (world / "resource_packs" / "pack"
                 / "manifest.json").is_file())
            # Only save/ was extracted from bedROPldn.
            self.assertFalse(
                (root / "bedROPldn" / "main.py").exists())
            self.assertEqual(persist, root / "bedropFS-kaihen")
            self.assertTrue(
                (persist / "dist" / "persist"
                 / "install-payload.js").is_file())
            self.assertEqual(progress[-1], 1.0)
            fractions = [f for f in progress if f is not None]
            self.assertEqual(fractions, sorted(fractions))
            joined = "\n".join(logs)
            self.assertIn(downloads.BEDROPLDN_REPO_URL, joined)
            self.assertIn(downloads.BEDROPFS_REPO_URL, joined)
            self.assertIn(downloads.KAIHEN_REPO_URL, joined)
            # kaiHEN SD files land in kaihen-sdcard next to the
            # downloads root (explicit-root form): sdcard/
            # contents, plus the zip-root bootstrap.bin
            # relocated into kaihen/bin/; no licenses/, and no
            # bootstrap.bin left at the SD root.
            kaihen = result["kaihen_dir"]
            self.assertEqual(kaihen,
                             root.parent / "kaihen-sdcard")
            self.assertEqual(
                (kaihen / "hbmenu.nro").read_bytes(), b"hbmenu")
            self.assertTrue(
                (kaihen / "kaihen" / "bin" / "hen"
                 / "main").is_file())
            self.assertFalse((kaihen / "bootstrap.bin").exists())
            self.assertFalse((kaihen / "licenses").exists())
            self.assertIn("kaihen-sdcard", joined)
            self.assertIn("SD card", joined)

    def test_refetch_replaces_previous_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            fetch(root)
            stale = root / "bedROPldn" / "save" / "stale.txt"
            stale.write_text("old")
            fetch(root)
            self.assertFalse(stale.exists())

    def test_download_failure_keeps_previous_and_localizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            fetch(root)
            keep = root / "bedROPldn" / "save" / "level.dat"
            with self.assertRaises(downloads.DownloadError) as ctx:
                fetch(root, opener=fake_opener({}), lang="ja")
            self.assertIn("取得に失敗", str(ctx.exception))
            self.assertEqual(keep.read_bytes(), b"world")

    def test_missing_save_layout_is_error(self):
        bad = make_zip({"bedROPldn-main/README.md": b"x"})
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: bad,
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: kaihen_zip(),
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(downloads.DownloadError) as ctx:
                fetch(Path(tmp), opener=opener,
                    lang="en")
            self.assertIn("save", str(ctx.exception))

    def test_missing_dist_persist_is_error(self):
        bad = make_zip({"bedropFS-kaihen-main/README.md": b"x"})
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: bedropldn_zip(),
            downloads.BEDROPFS_ARCHIVE_URL: bad,
            downloads.KAIHEN_ARCHIVE_URL: kaihen_zip(),
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(downloads.DownloadError) as ctx:
                fetch(Path(tmp), opener=opener,
                    lang="en")
            self.assertIn("dist/persist", str(ctx.exception))

    def test_unsafe_member_rejected(self):
        evil = make_zip({
            "bedROPldn-main/save/../../evil.txt": b"evil",
            "bedROPldn-main/save/level.dat": b"world",
        })
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: evil,
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: kaihen_zip(),
        })
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            with self.assertRaises(downloads.DownloadError):
                fetch(root, opener=opener)
            self.assertFalse((Path(tmp) / "evil.txt").exists())
            self.assertFalse((root / "evil.txt").exists())

    def test_bad_zip_is_error(self):
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: b"not a zip",
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: kaihen_zip(),
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(downloads.DownloadError):
                fetch(Path(tmp), opener=opener)


class KaihenDownloadTest(unittest.TestCase):
    def test_hash_mismatch_keeps_previous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            fetch(root)
            keep = root.parent / "kaihen-sdcard" / "hbmenu.nro"
            self.assertEqual(keep.read_bytes(), b"hbmenu")
            with self.assertRaises(downloads.DownloadError) as ctx:
                fetch(root, kaihen_sha256="0" * 64, lang="en")
            self.assertIn("SHA-256", str(ctx.exception))
            self.assertEqual(keep.read_bytes(), b"hbmenu")

    def test_kaihen_zip_slip_rejected(self):
        evil = make_zip({
            "sdcard/hbmenu.nro": b"x",
            "sdcard/../../evil.txt": b"evil",
        })
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: bedropldn_zip(),
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: evil,
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(downloads.DownloadError):
                fetch(Path(tmp) / "downloads", opener=opener,
                      kaihen_sha256=hashlib.sha256(
                          evil).hexdigest())
            self.assertFalse((Path(tmp) / "evil.txt").exists())

    def test_kaihen_missing_layout_is_error(self):
        bad = make_zip({"sdcard/hbmenu.nro": b"x",
                        "bootstrap.bin": b"b"})
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: bedropldn_zip(),
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: bad,
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(downloads.DownloadError) as ctx:
                fetch(Path(tmp) / "downloads", opener=opener,
                      kaihen_sha256=hashlib.sha256(
                          bad).hexdigest(), lang="en")
            self.assertIn("sdcard", str(ctx.exception))

    def test_root_bootstrap_relocated_to_kaihen_bin(self):
        # The official zip carries bootstrap.bin at its root;
        # kaiHEN needs it at kaihen/bin/bootstrap.bin on the
        # SD card, so the extraction must relocate it there
        # (and not leave a copy at the SD root).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            result = fetch(root)
            kaihen = result["kaihen_dir"]
            placed = kaihen / "kaihen" / "bin" / "bootstrap.bin"
            self.assertEqual(placed.read_bytes(), b"bootstrap")
            self.assertFalse((kaihen / "bootstrap.bin").exists())

    def test_sdcard_bootstrap_wins_over_root(self):
        # When the zip already carries
        # sdcard/kaihen/bin/bootstrap.bin, that copy is kept
        # and the zip-root bootstrap.bin does not overwrite it.
        both = make_zip({
            "sdcard/hbmenu.nro": b"hbmenu",
            "sdcard/kaihen/bin/bootstrap.bin": b"from-sdcard",
            "sdcard/kaihen/bin/ro/main": b"ro",
            "sdcard/kaihen/bin/hen/main": b"hen",
            "sdcard/kaihen/bin/game/main": b"game",
            "sdcard/kaihen/lib/libounce.so.1": b"lib",
            "sdcard/kaihen/system.json": b"{}",
            "sdcard/switch/ounceshell/ounceshell.nro": b"shell",
            "bootstrap.bin": b"from-root",
        })
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: bedropldn_zip(),
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: both,
        })
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "downloads"
            result = fetch(root, opener=opener,
                           kaihen_sha256=hashlib.sha256(
                               both).hexdigest())
            kaihen = result["kaihen_dir"]
            placed = kaihen / "kaihen" / "bin" / "bootstrap.bin"
            self.assertEqual(placed.read_bytes(), b"from-sdcard")
            self.assertFalse((kaihen / "bootstrap.bin").exists())

    def test_missing_bootstrap_is_error(self):
        # No bootstrap.bin anywhere (neither zip root nor
        # sdcard/kaihen/bin/) means the layout check fails:
        # kaiHEN would not start without it.
        no_boot = make_zip({
            "sdcard/hbmenu.nro": b"hbmenu",
            "sdcard/kaihen/bin/ro/main": b"ro",
            "sdcard/kaihen/bin/hen/main": b"hen",
            "sdcard/kaihen/bin/game/main": b"game",
            "sdcard/kaihen/lib/libounce.so.1": b"lib",
            "sdcard/kaihen/system.json": b"{}",
            "sdcard/switch/ounceshell/ounceshell.nro": b"shell",
        })
        opener = fake_opener({
            downloads.BEDROPLDN_ARCHIVE_URL: bedropldn_zip(),
            downloads.BEDROPFS_ARCHIVE_URL: bedropfs_zip(),
            downloads.KAIHEN_ARCHIVE_URL: no_boot,
        })
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(downloads.DownloadError):
                fetch(Path(tmp) / "downloads", opener=opener,
                      kaihen_sha256=hashlib.sha256(
                          no_boot).hexdigest())

    def test_log_language_follows_lang(self):
        for lang, needle in (("ja", "取得します"),
                             ("en", "Downloading"),
                             ("es", "Descargando"),
                             ("pt", "Baixando")):
            with tempfile.TemporaryDirectory() as tmp:
                logs = []
                fetch(Path(tmp) / "downloads", log=logs.append,
                      lang=lang)
                self.assertTrue(
                    any(needle in line for line in logs),
                    (lang, logs))


class DownloadGuiTest(unittest.TestCase):
    def test_strings_and_guide_both_languages(self):
        for lang in ("ja", "en", "es", "pt"):
            table = gui.strings(lang)
            for key in ("download_title", "download_hint",
                        "download_button", "state_downloading",
                        "progress_download",
                        "progress_done_download",
                        "progress_error_download",
                        "download_done_title", "download_done_body",
                        "download_failed_title",
                        "download_failed_body"):
                self.assertTrue(table[key].strip(), (lang, key))
            hint = table["download_hint"]
            self.assertIn(
                "https://github.com/Belopode/bedROPldn", hint)
            self.assertIn(
                "https://github.com/kayvzXD/bedropFS-kaihen", hint)
            self.assertIn("Belopode", hint)
            self.assertIn("kayvzXD", hint)
            self.assertIn("ouncebrew", hint)
            self.assertIn("kaihen-sdcard", hint)
            self.assertIn(
                "https://github.com/ouncebrew/kaihen", hint)
            self.assertIn("kaihen-sdcard", gui.guide_text(lang))
        self.assertIn("必要なファイルを取得", gui.guide_text("ja"))
        self.assertIn("SDカードのルートへコピー",
                      gui.guide_text("ja"))
        self.assertIn("Download required files",
                      gui.guide_text("en"))
        self.assertIn("root of the SD card",
                      gui.guide_text("en"))
        self.assertEqual(gui.state_text("取得中", "en"),
                         "Downloading")

    def test_controller_success(self):
        logs, states, events, done = [], [], [], []

        def fake_fetch(log=None, on_progress=None, lang="ja"):
            log(f"fetch lang={lang}")
            on_progress(0.5)
            return {"world_dir": Path("w"), "persist_dir": Path("p"),
                    "kaihen_dir": Path("k")}

        controller = gui.DownloadController(
            on_log=logs.append, on_state=states.append,
            on_done=done.append, fetch_fn=fake_fetch,
            on_progress=events.append)
        controller.start(lang="en")
        controller.join(timeout=5)
        self.assertEqual(controller.state, "停止")
        self.assertEqual(states, ["取得中", "停止"])
        self.assertEqual(done[0]["world_dir"], Path("w"))
        self.assertEqual(events[-1], ("download", 1.0, "done"))

    def test_controller_error(self):
        logs, states, events = [], [], []

        def failing(log=None, on_progress=None, lang="ja"):
            raise downloads.DownloadError("no network")

        controller = gui.DownloadController(
            on_log=logs.append, on_state=states.append,
            fetch_fn=failing, on_progress=events.append)
        controller.start()
        controller.join(timeout=5)
        self.assertEqual(controller.state, "エラー")
        self.assertEqual(events[-1], ("download", None, "error"))
        self.assertTrue(any("no network" in line for line in logs))


if __name__ == "__main__":
    unittest.main()
