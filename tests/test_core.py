import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from make import numbers, custom_cuts, read, store
from matching import split
from publication import clock, millis, resolve


class Checks(unittest.TestCase):
    def test_mixed_audio_and_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ["0002 sample.mp3", "第1集.m4a", "notes.txt"]:
                (folder / name).touch()
            self.assertEqual(list(numbers(folder)), [1, 2])
            (folder / "01 duplicate.mp3").touch()
            with self.assertRaises(ValueError):
                numbers(folder)

    def test_cache_and_cuts(self):
        self.assertEqual(custom_cuts(None), {})
        with tempfile.TemporaryDirectory() as directory:
            f = Path(directory) / "input.csv"
            f.write_text("episode,begin,end\n1,3.5,100\n", encoding="utf-8-sig")
            self.assertEqual(custom_cuts(f)[1], (3.5, 100))
            f.write_text("episode,begin,end\n1,3,20\n1,1,8\n", encoding="utf8")
            with self.assertRaises(ValueError):
                custom_cuts(f)
            target = f.with_suffix(".gz")
            store(target, [1,2])
            self.assertEqual(read(target), [1,2])

    def test_text(self):
        text = "树叶落下。微风吹过。"*12
        self.assertEqual("".join(split(text)),text)

    def test_smil(self):
        for n in (0, 25, 3600500, 400000123):
            self.assertEqual(millis(clock(n)), n)
        self.assertEqual(resolve("OPS/clip.smil", "../Text/a.xhtml#part"), "Text/a.xhtml")
        with self.assertRaises(ValueError):
            resolve("OPS/clip.smil", "../../outside")


if __name__ == "__main__":
    unittest.main()
