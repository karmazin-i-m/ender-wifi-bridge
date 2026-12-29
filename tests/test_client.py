"""Розбір протоколу й облік друків. Запуск: python3 -m unittest tests/test_client.py (потрібен aiohttp)."""

import importlib.util
from pathlib import Path
import sys
import unittest
from unittest import mock

PATH = Path(__file__).parents[1] / "custom_components/ender_wifi_bridge/client.py"
spec = importlib.util.spec_from_file_location("bridge_client", PATH)
client = sys.modules["bridge_client"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)
sys.path.insert(0, str(Path(__file__).parent))
import mock_printer  # noqa: E402

HOT = "T:210.00 /210.00 B:60.00 /60.00 @:0 B@:0"
COLD = "ok T:24.10 /0.00 B:22.00 /0.00 @:0 B@:0"
RUNOUT = ("//action:prompt_end", "//action:prompt_begin FilamentRunout T0", "//action:prompt_show",
          "//action:paused filament_runout 0", "//action:paused", "echo:busy: paused for user")
NAME = "Current file: LAMP~1.GCO lamp_PLA_1h30m.gcode"


def stats(prints, finished):
    return f"Stats: Prints: {prints}, Finished: {finished}, Failed: {prints - finished}"


class Case(unittest.TestCase):
    def setUp(self):
        self.now, self.events = 1_000_000.0, []
        self.p = client.Printer(lambda kind, data: self.events.append((kind, data)))
        self.p.link(True, self.now)

    def feed(self, *lines, after=1):
        for text in lines:
            self.now += after
            self.p.line(text, self.now)

    def wait(self, secs):
        for _ in range(0, secs, 5):
            self.now += 5
            self.p.line(HOT, self.now)
            self.p.tick(self.now)

    def kinds(self):
        return [k for k, _ in self.events]

    def begin(self):
        self.feed(COLD, "Not SD printing", stats(10, 9), after=1)
        self.feed("SD printing byte 1/1000", NAME, "echo:Print time: 1s", stats(11, 9), HOT)

    def state(self):
        return self.p.state(self.now)

    def test_names(self):
        self.assertEqual(client.parse_name("a/lamp_PLA_1h30m.gcode"), ("lamp", "PLA", 5400))
        self.assertEqual(client.parse_name("cube.gco"), ("cube", None, None))
        self.assertEqual(client.seconds("86d 8h 12m 20s"), 86 * 86400 + 8 * 3600 + 740)

    def test_connecting_only_reads(self):
        sent = " ".join(" ".join(r) for r in self.p.requests)
        self.assertEqual(sent, "M155 S2 M27 S3 M105 M27 M31 M27 C M78 M220 M221 M851 M92 M900")
        self.p.requests = []
        self.feed("Not SD printing", "Not SD printing")
        self.assertEqual(self.p.requests, [["M115"]])

    def test_version_waits_for_idle(self):
        self.p.requests = []
        self.feed("SD printing byte 500/1000", HOT, NAME)
        self.assertNotIn(["M115"], self.p.requests)
        self.feed("Done printing file", "Not SD printing")
        self.assertIn(["M115"], self.p.requests)

    def test_settings(self):
        self.feed("FR:95%", "echo:E0 Flow: 98%", "M851 X-40.00 Y-12.00 Z-1.40 ; (mm)",
                  "M92 X80.00 Y80.00 Z400.00 E98.40", "echo:Advance K=0.05")
        self.assertEqual(self.p.settings, {"speed": 95, "flow": 98, "z_offset": -1.4, "e_steps": 98.4, "linear_advance": 0.05})
        self.feed(mock_printer.FIRMWARE)
        self.assertEqual(self.p.firmware, ("Marlin 2.1.4 MRiscoC", "2026-12-27"))
        self.feed("FIRMWARE_NAME:Marlin bugfix-2.1.x (Jan  5 2026 01:02:03) SOURCE_CODE_URL:x")
        self.assertEqual(self.p.firmware, ("Marlin bugfix-2.1.x", "2026-01-05"))
        self.p.link(False, self.now)
        self.p.link(True, self.now)
        self.assertEqual(self.p.settings, {})  # швидкість могла скинутись разом із живленням

    def tunable(self):
        with mock.patch.object(client.time, "time", lambda: self.now):
            return self.p.can_tune

    def test_tuning_only_while_printing(self):
        self.feed(COLD, "Not SD printing")
        self.assertFalse(self.tunable())
        self.begin()
        self.assertTrue(self.tunable())
        self.feed("T:150.00 /210.00 B:60.00 /60.00 @:0 B@:0")  # прогрів перед друком
        self.assertEqual((self.state(), self.tunable()), ("heating", False))
        self.feed(HOT, "//action:paused")
        self.assertFalse(self.tunable())
        self.feed("//action:resumed", HOT)
        self.assertTrue(self.tunable())
        self.feed("T:209.00 /0.00 B:60.00 /0.00 @:0 B@:0")  # файл уже вимкнув нагрів
        self.assertEqual((self.state(), self.tunable()), ("printing", False))
        self.feed(HOT, "Not SD printing")
        self.assertFalse(self.tunable())

    def test_stored_job_is_not_printing_yet(self):
        self.begin()
        self.p.link(False, self.now)
        self.assertFalse(self.tunable())
        self.p.link(True, self.now)
        self.feed(HOT)  # друк ще лише на диску, принтер його не підтвердив
        self.assertEqual((self.state(), self.tunable()), ("printing", False))

    def tune(self, *args):
        with mock.patch.object(client.time, "time", lambda: self.now):
            return self.p.tune(*args)

    def test_late_heat_is_switched_off(self):
        self.begin()
        self.assertEqual(self.tune("nozzle_target", 225), ["M104 S225", "M105"])
        self.assertEqual(self.tune("speed", 90), ["M220 S90", "M220"])
        self.feed("T:210.00 /225.00 B:60.00 /60.00 @:0 B@:0", "//action:cancel")
        self.p.requests = []
        self.feed("T:220.00 /0.00 B:60.00 /0.00 @:0 B@:0")
        self.assertEqual(self.p.requests, [])  # підтвердилось ще під час друку, далі вимикає файл
        self.begin()
        self.tune("bed_target", 70)
        self.feed("//action:cancel")
        self.p.requests = []
        self.feed("T:210.00 /0.00 B:60.00 /0.00 @:0 B@:0", "T:209.00 /0.00 B:60.00 /70.00 @:0 B@:0")
        self.assertEqual(self.p.requests, [["M140 S0"]])
        self.feed("T:208.00 /0.00 B:60.00 /70.00 @:0 B@:0")
        self.assertEqual(self.p.requests, [["M140 S0"]])

    def test_later_heating_is_not_touched(self):
        for wait, start in ((client.LATE + 5, False), (2, True)):
            self.begin()
            self.tune("bed_target", 70)
            self.feed("//action:cancel", "T:209.00 /0.00 B:60.00 /0.00 @:0 B@:0")
            self.now += wait
            if start:  # одразу почався наступний друк, і він сам гріє стіл
                self.feed("SD printing byte 1/1000")
            self.p.requests = []
            self.feed("T:209.00 /210.00 B:60.00 /70.00 @:0 B@:0")
            self.assertEqual(self.p.requests, [])
            self.feed("//action:cancel")

    def test_finish_waits_for_done(self):
        self.begin()
        self.assertEqual(self.state(), "printing")
        self.feed("SD printing byte 1000/1000", after=600)
        self.feed("Not SD printing")
        self.wait(30)
        self.assertEqual(self.kinds(), ["started"])
        self.feed("Done printing file")
        self.assertEqual(self.kinds(), ["started", "finished"])
        self.assertEqual(self.events[1][1]["title"], "lamp")
        self.assertAlmostEqual(self.events[1][1]["seconds"], 605, delta=5)
        self.feed("Not SD printing", COLD)
        self.wait(200)
        self.assertEqual(self.kinds(), ["started", "finished"])

    def test_finish_seen_only_by_counter(self):
        self.begin()
        self.feed("Not SD printing", after=60)
        self.p.requests = []
        self.wait(25)
        self.assertEqual(self.p.requests, [["M78"]])
        self.feed(stats(11, 10))
        self.assertEqual(self.kinds()[-1], "finished")

    def test_cancel_and_silent_cancel(self):
        self.begin()
        self.feed("//action:cancel", "Not SD printing")
        self.assertEqual(self.kinds(), ["started", "cancelled"])
        self.begin()
        self.feed("Not SD printing", after=60)
        self.wait(client.DONE_WAIT + 10)
        self.assertEqual(self.kinds()[-1], "cancelled")

    def test_pause_is_not_print_time(self):
        self.begin()
        self.feed("SD printing byte 500/1000", after=600)
        self.feed("//action:paused", "echo:busy: paused for user", "//action:paused")
        self.assertEqual(self.state(), "paused")
        self.wait(300)
        self.feed("//action:resumed")
        self.feed("Done printing file", after=60)
        self.assertEqual(self.kinds(), ["started", "paused", "resumed", "finished"])
        self.assertAlmostEqual(self.events[-1][1]["seconds"], 665, delta=8)

    def test_runout_reports_once(self):
        self.begin()
        self.feed(*RUNOUT)
        self.assertEqual((self.kinds(), self.state()), (["started", "runout"], "runout"))
        self.feed("//action:resumed", HOT)
        self.assertEqual((self.kinds()[-1], self.state()), ("resumed", "printing"))

    def test_runout_survives_lost_link(self):
        self.begin()
        self.feed(*RUNOUT)
        self.p.link(False, self.now)
        self.p.link(True, self.now)
        self.feed("SD printing byte 1/1000", HOT, "echo:busy: paused for user")
        self.assertEqual((self.state(), self.kinds()), ("runout", ["started", "runout"]))
        self.p.link(False, self.now)
        self.p.link(True, self.now)  # тим часом філамент заправили й продовжили
        self.feed("SD printing byte 1/1000", HOT, "echo:Print time: 30s", NAME, "SD printing byte 2/1000")
        self.assertEqual(self.state(), "printing")
        self.feed("//action:paused")
        self.assertEqual(self.state(), "paused")

    def test_resume_answers_second_question(self):
        self.begin()
        self.assertEqual(self.p.requests[-1], ["M27 C", "M31", "M78"])
        prompt = ["//action:prompt_begin Reheat Done", "//action:prompt_button Continue", "//action:prompt_show"]
        self.feed("//action:paused")
        self.p.requests = []
        self.feed(*prompt)  # ніхто не просив продовжувати
        self.assertEqual(self.p.requests, [])
        self.p.resume()
        self.p._resume_at = self.now
        self.p.requests = []
        self.feed(*prompt)
        self.assertEqual(self.p.requests, [["M108"]])
        self.p.requests = []
        self.feed("//action:prompt_begin Load Filament T0", "//action:prompt_button Continue", "//action:prompt_show")
        self.assertEqual(self.p.requests, [])

    def test_halt(self):
        self.begin()
        self.feed("Error:Heating Failed, system stopped! Heater_ID: E0", "Error:Printer halted. kill() called!")
        self.assertEqual((self.state(), self.kinds()), ("error", ["started", "error"]))
        self.assertIn("Heating Failed", self.events[-1][1]["reason"])

    def test_plain_words_are_not_failures(self):
        self.begin()
        self.feed(stats(344, 331), "Error:Home XYZ first")
        self.assertEqual((self.state(), self.kinds()), ("printing", ["started"]))

    def test_joining_midway_is_silent(self):
        self.feed("SD printing byte 500/1000", HOT, NAME, "echo:Print time: 40m 0s")
        self.assertEqual((self.kinds(), self.state()), ([], "printing"))
        self.assertAlmostEqual(self.p.job.elapsed(self.now), 2400, delta=2)

    def test_link_lost_same_print(self):
        self.begin()
        self.p.link(False, self.now)
        self.assertEqual(self.state(), "offline")
        self.now += 900
        self.p.link(True, self.now)
        self.feed("SD printing byte 700/1000", "echo:Print time: 15m 20s", NAME, stats(11, 9), HOT)
        self.assertEqual((self.kinds(), self.state()), (["started"], "printing"))

    def away(self, *lines):
        self.begin()
        self.feed("SD printing byte 900/1000", after=1000)
        self.p.link(False, self.now)
        self.now += 3600
        self.p.link(True, self.now)
        self.feed(*lines, after=0.2)
        self.wait(40)
        return self.events[-1]

    def test_finished_while_away(self):
        kind, data = self.away("Not SD printing", "echo:Print time: 20m 0s", stats(11, 10))
        self.assertEqual((kind, data["seconds"]), ("finished", 1200))

    def test_power_cut(self):
        kind, data = self.away("Not SD printing", stats(11, 9))
        self.assertEqual(kind, "interrupted")
        self.assertAlmostEqual(data["seconds"], 1004, delta=5)

    def test_another_print_while_away(self):
        self.away("SD printing byte 5/2000", "echo:Print time: 2m 0s", "Current file: B~1.GCO b_PETG_2h.gcode")
        self.assertEqual(self.kinds(), ["started", "interrupted"])
        self.assertAlmostEqual(self.events[-1][1]["seconds"], 1004, delta=5)
        self.assertEqual(client.parse_name(self.p.job.file)[0], "b")

    def test_same_file_again_while_away(self):
        self.away("SD printing byte 5/2000", "echo:Print time: 2m 0s", NAME)
        self.assertEqual(self.kinds(), ["started", "interrupted"])
        self.assertAlmostEqual(self.events[-1][1]["seconds"], 1004, delta=5)

    def test_long_pause_while_away(self):
        self.away("SD printing byte 950/1000", "echo:Print time: 18m 0s", NAME)
        self.assertEqual((self.kinds(), self.state()), (["started"], "printing"))
        self.feed("Done printing file")
        self.assertAlmostEqual(self.events[-1][1]["seconds"], 1080 + 41, delta=5)

    def test_garbage_raises_but_changes_nothing(self):
        self.feed(COLD)
        with self.assertRaises(ValueError):
            self.p.line("T:210.0.5 /210 B:60 /60", self.now)
        self.assertEqual(self.p.nozzle, 24.1)
        self.feed("SD printing byte 1/0", "SD printing byte 900/10")
        self.assertIsNone(self.p.job)

    def test_reconnect_during_pause(self):
        self.begin()
        self.feed("//action:paused")
        self.p.link(False, self.now)
        self.p.link(True, self.now + 5)
        self.feed("SD printing byte 1/1000", "echo:busy: paused for user", HOT, after=3)
        self.assertEqual((self.state(), self.kinds()), ("paused", ["started", "paused"]))

    def test_silence(self):
        self.feed(COLD)
        self.now += 60
        self.assertEqual(self.state(), "offline")

    def test_remaining(self):
        self.begin()
        self.p.job.started = self.now - 1800
        self.feed("SD printing byte 500/1000", after=0)
        self.assertAlmostEqual(self.p.remaining(self.now) / 60, 45, delta=1)  # між 60 хв за темпом і 90 хв від слайсера


if __name__ == "__main__":
    unittest.main()
