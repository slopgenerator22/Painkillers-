import tempfile
import unittest
from pathlib import Path

from painkillers.core import strategies as S
from painkillers.core import strategy_meta as M

GOOD = '@echo off\nstart "zapret" /min "%~dp0bin\\winws2.exe" --wf-tcp=443 --lua-init=@x\n'


class MetaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.meta = M.StrategyMeta(self.tmp / "strategies.json")

    def bat(self, name="my.bat", text=GOOD, sub="x"):
        d = self.tmp / sub
        d.mkdir(exist_ok=True)
        p = d / name
        p.write_text(text, encoding="utf-8")
        return p

    def test_validate(self):
        self.assertTrue(M.validate_bat(self.bat()).ok)
        self.assertFalse(M.validate_bat(self.tmp / "nope.bat").ok)
        self.assertFalse(M.validate_bat(self.bat("a.txt")).ok)
        self.assertFalse(M.validate_bat(self.bat("e.bat", "")).ok)
        self.assertFalse(M.validate_bat(self.bat("n.bat", "@echo hi\n")).ok)
        v = M.validate_bat(self.bat("r.bat", GOOD + "powershell -c x\ndel /q c:\\a\n"))
        self.assertTrue(v.ok)
        self.assertIn("powershell", v.warnings)
        self.assertTrue(any("del" in w for w in v.warnings))

    def test_add_duplicates_and_names(self):
        p = self.bat()
        e = self.meta.add_custom(p, taken_names={"general"})
        self.assertEqual(e["name"], "my")
        with self.assertRaises(M.DuplicateError):
            self.meta.add_custom(p, taken_names=set())                       # тот же путь
        with self.assertRaises(M.DuplicateError):
            self.meta.add_custom(self.bat(sub="y"), taken_names=set())       # то же содержимое
        e2 = self.meta.add_custom(self.bat("my.bat", GOOD + "rem 2\n", sub="z"), taken_names=set())
        self.assertNotEqual(e2["name"], "my")                                # не перезаписывает имя
        with self.assertRaises(M.DuplicateError):
            self.meta.add_custom(self.bat("g.bat", GOOD + "rem 3\n", "q"), taken_names=set(),
                                 known_paths={M._norm(self.tmp / "q" / "g.bat")})
        # коллизия с именем стратегии запрета
        e3 = self.meta.add_custom(self.bat("general.bat", GOOD + "rem 4\n", "w"),
                                  taken_names={"general"})
        self.assertEqual(e3["name"], "general (свой)")

    def test_remove_keeps_file(self):
        p = self.bat()
        e = self.meta.add_custom(p, taken_names=set())
        self.meta.set_favorite(e["name"], True)
        self.meta.remove_custom(e["id"])
        self.assertTrue(p.exists())                       # файл не удаляется
        self.assertEqual(self.meta.customs(), [])
        self.assertFalse(self.meta.is_favorite(e["name"]))

    def test_persistence(self):
        e = self.meta.add_custom(self.bat(), taken_names=set(), display="Моя", description="d")
        self.meta.set_favorite("general", True)
        self.meta.set_hidden("general (ALT)", True)
        self.meta.set_note("general", "  заметка ")
        self.meta.trust(e["id"], e["sha256"])
        m2 = M.StrategyMeta(self.tmp / "strategies.json")
        self.assertTrue(m2.is_favorite("general"))
        self.assertTrue(m2.is_hidden("general (ALT)"))
        self.assertEqual(m2.note("general"), "заметка")
        self.assertEqual(m2.customs()[0]["display"], "Моя")
        self.assertTrue(m2.is_trusted(e["id"], e["sha256"]))
        self.assertFalse(m2.is_trusted(e["id"], "other"))     # файл изменился — нужно подтвердить снова
        m2.set_favorite("general", False)
        self.assertFalse(M.StrategyMeta(self.tmp / "strategies.json").is_favorite("general"))

    def test_corrupt_file(self):
        f = self.tmp / "strategies.json"
        f.write_text("{not json", encoding="utf-8")
        m = M.StrategyMeta(f)
        self.assertEqual(m.customs(), [])
        self.assertTrue(list(self.tmp.glob("strategies.json.corrupt-*")))

    def test_with_customs(self):
        found = [S.Strategy(Path("general.bat"))]
        e = {"id": "1", "path": str(self.tmp / "gone.bat"), "name": "gone", "display": "G",
             "description": "d"}
        out = S.with_customs(found, [e, {**e, "id": "2", "name": "general"}])
        self.assertEqual([s.name for s in out], ["general", "gone"])   # дубль имени отброшен
        self.assertTrue(out[1].custom and out[1].missing)
        self.assertEqual(out[1].title, "G")
        self.assertTrue(S.matches_query(out[1], "g"))


if __name__ == "__main__":
    unittest.main()
