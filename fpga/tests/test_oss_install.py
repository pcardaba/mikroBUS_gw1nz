"""OSS CAD Suite install from an archive placed by hand (download blocked by a proxy): no network."""
import _env  # noqa: F401  (test settings: first import)
import hashlib
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mkbus_gw1nz import toolchain
from mkbus_gw1nz.toolchain import ToolError


def fake_suite() -> bytes:
    """A tiny .tgz with the release layout: oss-cad-suite/bin/."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"#!/bin/sh\n"
        info = tarfile.TarInfo("oss-cad-suite/bin/yosys")
        info.size = len(data)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class PlacedArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"MKBUS_TOOLS_DIR": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.plat = toolchain.oss_cad_platform()
        self.data = fake_suite()
        sha = mock.patch.dict(toolchain.OSS_CAD_SHA256, {self.plat: hashlib.sha256(self.data).hexdigest()})
        sha.start()
        self.addCleanup(sha.stop)
        # any network access is a failure of the test
        net = mock.patch.object(toolchain.urllib.request, "urlopen", side_effect=AssertionError("network used"))
        net.start()
        self.addCleanup(net.stop)

    def test_archive_location_matches_release_asset(self):
        archive = toolchain.oss_cad_archive(self.plat)
        self.assertEqual(archive.parent, Path(self.tmp.name))
        self.assertEqual(archive.name, toolchain.oss_cad_url(self.plat).rsplit("/", 1)[1])
        self.assertIn(toolchain.OSS_CAD_DATE.replace("-", ""), archive.name)

    def test_placed_archive_is_used_without_download(self):
        archive = toolchain.oss_cad_archive(self.plat)
        archive.write_bytes(self.data)
        log = []
        root = toolchain.install_oss_cad(log=log.append)
        self.assertTrue((root / "bin" / "yosys").is_file())
        self.assertEqual((root / ".mkbus_release").read_text().strip(), toolchain.OSS_CAD_DATE)
        self.assertFalse(archive.exists())                      # removed after extraction, like a download
        self.assertTrue(any("no download" in l for l in log))

    def test_wrong_placed_archive_is_refused_and_kept(self):
        archive = toolchain.oss_cad_archive(self.plat)
        archive.write_bytes(self.data[:-10])                    # truncated download
        with self.assertRaises(ToolError) as cm:
            toolchain.install_oss_cad(log=lambda _: None)
        self.assertIn("checksum mismatch", str(cm.exception))
        self.assertTrue(archive.exists())
        self.assertFalse((Path(self.tmp.name) / "oss-cad-suite").exists())

    def test_failed_download_names_the_manual_route(self):
        with mock.patch.object(toolchain.urllib.request, "urlopen", side_effect=OSError("proxy refused")):
            with self.assertRaises(ToolError) as cm:
                toolchain.install_oss_cad(log=lambda _: None)
        msg = str(cm.exception)
        self.assertIn(str(toolchain.oss_cad_archive(self.plat)), msg)
        self.assertIn(toolchain.oss_cad_url(self.plat), msg)
        self.assertFalse(toolchain.oss_cad_archive(self.plat).exists())


if __name__ == "__main__":
    unittest.main()
