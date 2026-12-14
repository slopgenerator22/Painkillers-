"""Тесты бэкенда (без Qt и без Windows). Запуск:

    set ZAPRET_REPO=C:\\путь\\к\\zapret-discord-youtube     (Windows)
    export ZAPRET_REPO=/путь/к/zapret-discord-youtube       (Linux/macOS)
    python -m unittest discover -s tests -v
"""
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from painkillers.core import settings_files as sf  # noqa: E402
from painkillers.core import strategies, tester  # noqa: E402
from painkillers.core.batinfo import ServiceBatInfo  # noqa: E402
from painkillers.core.installer import build_sc_create, parse_winws_args  # noqa: E402
from painkillers.core.paths import RepoPaths, is_repo  # noqa: E402
from painkillers.core.probes import parse_targets  # noqa: E402
from painkillers.core.util import natural_key, relative_day_ru  # noqa: E402

REPO = Path(os.environ.get("ZAPRET_REPO", "/home/claude/flowseal/zapret-discord-youtube"))


@unittest.skipUnless(is_repo(REPO), "задайте ZAPRET_REPO — путь к распакованному репозиторию")
class RepoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = RepoPaths(REPO)
        cls.info = ServiceBatInfo.load(cls.paths.service_bat, cls.paths.version_txt)

    # --- стратегии -----------------------------------------------------
    def test_discovery_matches_filesystem(self):
        found = strategies.discover(REPO)
        expected = sorted(p.name for p in REPO.glob("general*.bat"))
        self.assertTrue(found)
        self.assertEqual(sorted(s.filename for s in found), expected)
        names = [s.name for s in found]
        self.assertLess(names.index("general (ALT9)"), names.index("general (ALT10)"))
        self.assertLess(names.index("general (ALT2)"), names.index("general (ALT10)"))

    def test_filters(self):
        found = strategies.discover(REPO)
        by = {k: [s.name for s in found if strategies.matches_filter(s, k)]
              for k, _ in strategies.FILTERS}
        self.assertIn("general (ALT)", by["ALT"])
        self.assertIn("general (FAKE TLS AUTO)", by["FAKE TLS AUTO"])
        self.assertIn("general (SIMPLE FAKE)", by["FAKE"])
        self.assertEqual(by["Экспериментальные"], ["general (EXP)"])
        self.assertNotIn("general (EXP)", by["ALT"])

    def test_natural_key(self):
        self.assertEqual(sorted(["a10", "a2", "a1"], key=natural_key), ["a1", "a2", "a10"])
        # смесь «число первым» / «текст первым» не должна падать
        sorted(["1a", "a1", "b"], key=natural_key)

    # --- service.bat как источник правды ----------------------------------
    def test_batinfo(self):
        self.assertEqual(self.info.version, "2.0.0")
        self.assertEqual(self.info.ws_mode_names(),
                         ["disabled", "ws-fake", "ws-disorder", "ws-disorder2"])
        self.assertEqual(self.info.warnings, [])
        self.assertIn("%YoutubeWSActions%", self.info.ws_profile)
        self.assertTrue(self.info.ws_options.startswith("--wf-tcp-empty=1"))
        self.assertTrue(self.info.ws_options.endswith('wssize-retry.lua"'))
        self.assertTrue(self.info.version_url.endswith(".service/version.txt"))
        self.assertTrue(self.info.ipset_url.endswith("ipset-service.txt"))
        self.assertTrue(self.info.hosts_url.endswith(".service/hosts"))
        self.assertEqual(self.info.ws_mode("ws-fake").extra, "--blob=gz:0x00000000")

    # --- разбор general*.bat для службы --------------------------------------
    def test_parse_args_all_strategies(self):
        for s in strategies.discover(REPO):
            args = parse_winws_args(s.file, self.paths, self.info)
            self.assertIsNotNone(args, s.name)
            self.assertTrue(args.startswith("--chdir --wf-tcp-out="), s.name)
            self.assertNotRegex(args, r"%[A-Za-z]+%", s.name)   # подстановки выполнены
            self.assertNotIn("winws2.exe", args, s.name)
            self.assertNotIn("^", args, s.name)
            self.assertIn("..\\lists\\", args, s.name)

    def test_parse_args_alt_exact(self):
        # флаги в чистом репозитории не созданы: GameFilter выключен (порт 12),
        # YouTube WS по умолчанию ws-disorder
        args = parse_winws_args(REPO / "general (ALT).bat", self.paths, self.info)
        self.assertTrue(args.startswith(
            "--chdir --wf-tcp-out=80,443,2053,2083,2087,2096,8443,12 "
            "--wf-udp-out=443,19294-19344,50000-50100,12 --wf-tcp-empty=1"))
        self.assertIn('--lua-init=@"..\\lua\\blobs.lua"', args)
        self.assertIn("--name=GooglevideoWS", args)
        self.assertIn("--lua-desync=multidisorder:pos=1,midsld-1:ip_id=zero", args)
        self.assertTrue(args.rstrip().endswith("--lua-desync=fake:blob=ACTIVE_GAME:repeats=12:payload=all"))

    def test_sc_create_quoting(self):
        args = parse_winws_args(REPO / "general.bat", self.paths, self.info)
        cmd = build_sc_create(self.paths, args)
        self.assertTrue(cmd.startswith('sc create zapret binPath= "\\"'))
        self.assertIn('winws2.exe\\" --chdir', cmd)
        self.assertTrue(cmd.endswith('" DisplayName= "zapret" start= auto'))
        self.assertNotIn('--lua-init=@"', cmd)           # внутренние кавычки экранированы
        self.assertIn('--lua-init=@\\"..\\lua\\blobs.lua\\"', cmd)

    def test_targets(self):
        t = parse_targets(self.paths.targets)
        names = {x.name: x for x in t}
        self.assertEqual(names["DiscordMain"].host, "discord.com")
        self.assertTrue(names["DiscordMain"].tls)
        self.assertEqual(names["CloudflareDNS1111"].host, "1.1.1.1")
        self.assertFalse(names["CloudflareDNS1111"].tls)
        self.assertGreaterEqual(len(t), 10)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "utils").mkdir()
        (self.tmp / "lists").mkdir()
        self.paths = RepoPaths(self.tmp)
        self.info = ServiceBatInfo()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_range_validation(self):
        v = sf.validate_port_ranges
        self.assertEqual(v("1024-65535"), "1024-65535")
        self.assertEqual(v("80, 443,1024-2000"), "80,443,1024-2000")
        for bad in ("", "0", "70000", "10-5", "abc", "1,,2", "1-2-3", "123456", None):
            self.assertIsNone(v(bad), bad)

    def test_game_filter_roundtrip_and_values(self):
        self.assertEqual(sf.read_game_filter(self.paths).mode, "disabled")
        gf = sf.set_game_mode(self.paths, "all")
        raw = self.paths.game_flag.read_bytes()
        self.assertEqual(raw, b"mode=all\r\ntcp=1024-65535\r\nudp=1024-65535\r\n")
        self.assertEqual(gf.port_values(), ("1024-65535",) * 3)
        sf.set_game_mode(self.paths, "udp")
        self.assertEqual(sf.read_game_filter(self.paths).port_values(),
                         ("1024-65535", "12", "1024-65535"))
        sf.set_game_mode(self.paths, "tcp")
        self.assertEqual(sf.read_game_filter(self.paths).port_values(),
                         ("1024-65535", "1024-65535", "12"))
        sf.set_game_mode(self.paths, "disabled")
        self.assertFalse(sf.read_game_filter(self.paths).enabled)

    def test_game_filter_legacy_and_custom_ranges(self):
        self.paths.game_flag.write_text("mode=tcp\ntcp=2000-3000\nudp=bad\n")
        gf = sf.read_game_filter(self.paths)
        self.assertEqual((gf.mode, gf.tcp, gf.udp), ("tcp", "2000-3000", "1024-65535"))
        self.paths.game_flag.write_text("all\n")
        self.assertEqual(sf.read_game_filter(self.paths).mode, "all")

    def test_youtube_ws(self):
        # нет файла -> ws-disorder (как в service.bat)
        self.assertEqual(sf.read_youtube_ws(self.paths, self.info), "ws-disorder")
        sf.write_youtube_ws(self.paths, "ws-fake")
        self.assertEqual(self.paths.ytws_flag.read_bytes(), b"mode=ws-fake\r\n")
        self.assertEqual(sf.read_youtube_ws(self.paths, self.info), "ws-fake")
        opts, prof = sf.youtube_ws_substitutions(self.info, "ws-fake")
        self.assertTrue(opts.endswith("--blob=gz:0x00000000"))
        self.assertIn("multidisorder:pos=1,midsld:ip_id=zero --new", prof)
        self.paths.ytws_flag.write_text("mode=something-unknown\n")
        self.assertEqual(sf.read_youtube_ws(self.paths, self.info), "disabled")
        self.assertEqual(sf.youtube_ws_substitutions(self.info, "disabled"), ("", ""))

    def test_auto_update(self):
        self.assertFalse(sf.auto_update_enabled(self.paths))
        sf.set_auto_update(self.paths, True)
        self.assertTrue(sf.auto_update_enabled(self.paths))
        sf.set_auto_update(self.paths, False)
        sf.set_auto_update(self.paths, False)  # повторное выключение не падает
        self.assertFalse(sf.auto_update_enabled(self.paths))

    def test_ipset_cycle(self):
        lst, bak = self.paths.ipset, self.paths.ipset_backup
        lst.write_text("1.2.3.0/24\n4.5.6.0/24\n")
        self.assertEqual(sf.ipset_status(self.paths), "loaded")
        # loaded -> none (список уходит в .backup)
        self.assertEqual(sf.ipset_cycle(self.paths)[0], "none")
        self.assertEqual(lst.read_bytes(), b"203.0.113.113/32\r\n")
        self.assertEqual(bak.read_text(), "1.2.3.0/24\n4.5.6.0/24\n")
        # none -> any
        self.assertEqual(sf.ipset_cycle(self.paths)[0], "any")
        self.assertEqual(lst.read_bytes(), b"")
        self.assertEqual(sf.ipset_status(self.paths), "any")
        # any -> loaded (резервная копия возвращается)
        self.assertEqual(sf.ipset_cycle(self.paths)[0], "loaded")
        self.assertEqual(lst.read_text(), "1.2.3.0/24\n4.5.6.0/24\n")
        self.assertFalse(bak.exists())

    def test_ipset_any_without_backup(self):
        self.paths.ipset.write_bytes(b"")
        status, msg = sf.ipset_cycle(self.paths)
        self.assertIsNone(status)
        self.assertIn("резервной копии", msg)


class TesterParsingTests(unittest.TestCase):
    TRANSCRIPT = """\
[OK] Administrator rights detected
------------------------------------------------------------
  [3/24] general (ALT2).bat
------------------------------------------------------------
  > Starting config...
  > Running tests...
  DiscordMain           HTTP:OK      TLS1.2:OK      TLS1.3:ERROR | Ping: 42 ms
  YouTubeWeb            HTTP:SSL     TLS1.2:UNSUP   TLS1.3:OK    | Ping: Timeout
  CloudflareDNS1111      Ping: 12 ms
  > Strategy failed to start (winws2 process not found). Skipping...
[TLS1.2] code=200 buf_up=1 bytes (0 KB) buf_down=2 bytes (0 KB) time=1.2s status=LIKELY_BLOCKED
All tests finished.
general (ALT).bat       : HTTP OK:  10, ERR:   2, UNSUP:   0, Ping OK:  16, Fail:   1
general (ALT2).bat      : OK:  5, FAIL:   1, UNSUP:   2, BLOCKED:   3
Best strategy: general (ALT).bat
Results saved to C:\\zapret\\utils\\test results\\test_results_2026-01-01_10-00-00.txt
"""

    def test_events(self):
        evs = [e for e in (tester.parse_line(l) for l in self.TRANSCRIPT.splitlines()) if e]
        kinds = [e.kind for e in evs]
        self.assertEqual(kinds, ["header", "target", "target", "target", "failed", "dpi",
                                 "analytics", "analytics", "best", "saved"])
        header = evs[0].data
        self.assertEqual((header["index"], header["total"], header["name"]),
                         (3, 24, "general (ALT2).bat"))
        t1, t2, t3 = (e.data for e in evs[1:4])
        self.assertEqual(t1["name"], "DiscordMain")
        self.assertEqual(t1["tokens"], [("HTTP", "OK"), ("TLS1.2", "OK"), ("TLS1.3", "ERROR")])
        self.assertEqual(t1["ping"], 42)
        self.assertTrue(t2["timeout"])
        self.assertIsNone(t2["ping"])
        self.assertEqual(t3["name"], "CloudflareDNS1111")
        self.assertEqual(t3["ping"], 12)
        self.assertEqual(evs[5].data["status"], "LIKELY_BLOCKED")
        std, dpi = evs[6].data, evs[7].data
        self.assertEqual((std["name"], std["ok"], std["bad"], std["ping_ok"]),
                         ("general (ALT).bat", 10, 2, 16))
        self.assertEqual((dpi["kind"], dpi["ok"], dpi["bad"]), ("dpi", 5, 4))  # FAIL + BLOCKED
        self.assertEqual(evs[8].data["name"], "general (ALT).bat")
        self.assertTrue(evs[9].data["path"].endswith(".txt"))

    def test_inputs(self):
        files = ["general (ALT).bat", "general (ALT2).bat", "general.bat"]
        self.assertEqual(tester.build_inputs(tester.STANDARD, files, None), "1\n1\n\n")
        self.assertEqual(tester.build_inputs(tester.DPI, files, None), "2\n1\n\n")
        self.assertEqual(
            tester.build_inputs(tester.STANDARD, files, ["general.bat", "general (ALT).bat"]),
            "1\n2\n1,3\n\n")

    def test_script_config_order_matches_service_logic(self):
        if not is_repo(REPO):
            self.skipTest("нет репозитория")
        names = tester.script_config_files(RepoPaths(REPO))
        self.assertNotIn("service.bat", names)
        self.assertIn("general (ALT10).bat", names)
        self.assertLess(names.index("general (ALT9).bat"), names.index("general (ALT10).bat"))


class MiscTests(unittest.TestCase):
    def test_relative_day(self):
        now = time.time()
        self.assertEqual(relative_day_ru(now, now), "сегодня")
        self.assertEqual(relative_day_ru(now - 86400, now), "вчера")
        self.assertEqual(relative_day_ru(now - 3 * 86400, now), "3 дн. назад")
        self.assertEqual(relative_day_ru(now - 9 * 86400, now), "на прошлой неделе")
        self.assertRegex(relative_day_ru(now - 40 * 86400, now), r"^\d\d\.\d\d\.\d{4}$")


if __name__ == "__main__":
    unittest.main()
