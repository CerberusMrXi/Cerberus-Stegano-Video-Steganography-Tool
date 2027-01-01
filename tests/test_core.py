"""Run from the project folder:  .venv\\Scripts\\python -m unittest discover tests"""
import os, subprocess, sys, tempfile, threading, unittest
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cerberus_core as core
from common import Cancelled, StegoError, VideoInfo, find_tool

QUIET = lambda *_: None


def ff(*args):
    subprocess.run([find_tool("ffmpeg"), "-v", "error", "-y", *args], check=True)


def luma(path):
    return np.frombuffer(subprocess.run([find_tool("ffmpeg"), "-v", "error", "-i", path, "-map", "0:v:0", "-f",
                                         "rawvideo", "-"], capture_output=True, check=True).stdout, np.uint8)


class Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = os.path.join(cls.tmp.name, "space é")
        os.mkdir(cls.dir)
        cls.video = cls.path("in.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", cls.video)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def path(cls, name):
        return os.path.join(cls.dir, name)

    def hide(self, data=b"x", password="", video=None, out="out.mkv", kind=b"F", name="a.bin", cancel=None):
        return core.hide(video or self.video, self.path(out), kind, name, data, password, QUIET,
                         cancel or threading.Event())

    def extract(self, path, password=""):
        return core.extract(path, password, QUIET, threading.Event())

    def test_round_trips(self):
        big = os.urandom(200_000)  # spans many frames
        for data in (b"", b"\0", "Héllo 你好 🎥".encode(), big):
            for password in ("", "pä ss"):
                for out in ("out.mkv", "out.mp4"):
                    with self.subTest(size=len(data), password=password, out=out):
                        path = self.hide(data, password, out=out, name="ñ.bin")
                        self.assertEqual(self.extract(path, password), (b"F", "ñ.bin", data))

    def test_cover_unchanged_but_for_low_bit_and_keeps_sound(self):
        path = self.hide(os.urandom(200_000))
        before, after = luma(self.video), luma(path)
        self.assertEqual(before.size, after.size)
        self.assertFalse(((before ^ after) & 0xFE).any())
        self.assertEqual(VideoInfo(path).audio_codec, "aac")

    def test_awkward_sources(self):
        makers = {
            "full.mp4": ["-vf", "scale=out_range=pc,format=yuvj420p", "-color_range", "pc", "-c:v", "libx264"],
            "tenbit.mkv": ["-c:v", "libx264", "-pix_fmt", "yuv420p10le"],
            "odd.mkv": ["-vf", "scale=321:241", "-c:v", "ffv1", "-pix_fmt", "yuv444p"],
            "ntsc.avi": ["-r", "30000/1001", "-c:v", "mpeg4"],
            "sar.mp4": ["-vf", "setsar=4/3", "-c:v", "libx264"],
        }
        data = os.urandom(50_000)
        for name, args in makers.items():
            with self.subTest(name):
                ff("-i", self.video, *args, self.path(name))
                self.assertEqual(self.extract(self.hide(data, video=self.path(name)))[2], data)
        ff("-display_rotation", "90", "-i", self.video, "-c", "copy", self.path("phone.mp4"))
        path = self.hide(data, video=self.path("phone.mp4"))
        self.assertEqual((VideoInfo(path).width, VideoInfo(path).height), (240, 320))

    def test_too_big_leaves_nothing_behind(self):
        with self.assertRaisesRegex(StegoError, "too big"):
            self.hide(bytes(core.capacity(VideoInfo(self.video)) + 1000), out="big.mkv")
        self.assertFalse([f for f in os.listdir(self.dir) if f.startswith("big")])

    def test_stated_capacity_fits(self):
        data = bytes(core.capacity(VideoInfo(self.video)))
        self.assertEqual(self.extract(self.hide(data, "pw"), "pw")[2], data)

    def test_passwords(self):
        path = self.hide(b"data", "right")
        with self.assertRaisesRegex(StegoError, "Wrong password"):
            self.extract(path, "wrong")
        with self.assertRaisesRegex(StegoError, "protected"):
            self.extract(path)

    def test_ordinary_and_reencoded_videos(self):
        ff("-i", self.hide(b"data"), "-c:v", "libx264", "-crf", "23", self.path("re.mp4"))
        for path in (self.video, self.path("re.mp4")):
            with self.assertRaisesRegex(StegoError, "No hidden data"):
                self.extract(path)

    def test_cancel_and_overwrite_guard(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            self.hide(out="stop.mkv", cancel=stop)
        self.assertFalse([f for f in os.listdir(self.dir) if f.startswith("stop")])
        with self.assertRaisesRegex(StegoError, "different file"):
            self.hide(out="in.mp4")

    def test_saved_names_are_safe(self):
        for name in ("..\\..\\evil.exe", "C:\\x.txt", "nul.txt", "", "a:b"):
            path = core.save_file(self.dir, name, b"1")
            self.assertEqual(os.path.dirname(path), self.dir)
            self.assertTrue(os.path.isfile(path))
            self.assertNotEqual(core.save_file(self.dir, name, b"2"), path)


if __name__ == "__main__":
    unittest.main()
