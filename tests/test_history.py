import shutil
import unittest
import uuid
from pathlib import Path

from myclipboard.database.history import History
from myclipboard.records import Capture


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd() / "build" / "tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.root)
        self.history = History(self.root)
        self.history.initialize()

    def test_full_text_duplicate_search_and_reopen(self):
        text = "Straße ☕\n" + "x" * 100_000
        item = Capture("text", text, (("HTML Format", b"<b>test</b>\0"),))
        first = self.history.save(item, 1, 100)
        self.assertEqual(self.history.save(item, 2, 100), first)
        rows = History(self.root).page("STRASSE", 0, 100)
        self.assertEqual([(row.id, row.timestamp) for row in rows], [(first, 2)])
        self.assertLess(len(rows[0].preview), len(text))
        self.assertEqual(self.history.full_text(first), text)
        self.assertEqual(self.history.read(first), item)

    def test_pin_limit_paging_and_clear(self):
        pinned = self.history.save(Capture("text", "Keep", ()), 1, 2)
        self.history.pin(pinned)
        for number in range(2, 6):
            self.history.save(Capture("text", f"Row {number}", ()), number, 2)
        self.assertEqual([r.preview for r in self.history.page("", 0, 2)], ["Keep", "Row 5"])
        self.assertEqual([r.preview for r in self.history.page("", 2, 2)], ["Row 4"])
        self.history.clear(False)
        self.assertEqual(len(self.history.page("", 0, 10)), 1)
        self.history.clear(True)
        self.assertEqual(self.history.page("", 0, 10), [])

    def test_image_deletion_removes_payload_and_thumbnail(self):
        item = Capture("image", "", (("PNG", b"image"),), (320, 240), b"thumbnail")
        row_id = self.history.save(item, 1, 100)
        row = self.history.page("", 0, 10)[0]
        self.assertTrue((self.root / "images" / row.image).is_file())
        self.assertEqual(self.history.read(row_id).formats, item.formats)
        self.assertEqual(self.history.thumbnail(row.image), b"thumbnail")
        self.history.expire_image_cache()
        self.assertEqual(self.history.read(row_id).formats, item.formats)
        self.history.delete(row_id)
        self.assertEqual(list((self.root / "images").iterdir()), [])
        self.assertEqual(self.history.image_cache_bytes, 0)
        with self.assertRaises(LookupError):
            self.history.read(row_id)


if __name__ == "__main__":
    unittest.main()
