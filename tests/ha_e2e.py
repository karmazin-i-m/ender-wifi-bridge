"""Інтеграція у справжньому Home Assistant, з імітацією принтера й телефона.

docker network create --internal ender-test   # без виходу в домашню мережу
docker run --rm --network ender-test -v "$PWD:/repo:ro" --entrypoint python3 \
  ghcr.io/home-assistant/home-assistant:2026.12.3 /repo/tests/ha_e2e.py
"""

import asyncio
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import traceback

import aiohttp
import yaml

sys.path.insert(0, str(Path(__file__).parent))
from mock_printer import MAC, MockPrinter  # noqa: E402

from homeassistant import block_async_io, bootstrap  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo  # noqa: E402
from homeassistant.helpers.template import Template  # noqa: E402
from homeassistant.runner import RuntimeConfig  # noqa: E402

DOMAIN = "ender_wifi_bridge"
ROOT = Path(__file__).parents[1]
CONFIG = Path(tempfile.mkdtemp())
failed = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name, detail if not ok else "", flush=True)
    if not ok:
        failed.append(name)
        if len(failed) == 3:
            raise RuntimeError("забагато помилок, далі немає сенсу")


async def until(test, secs=8):
    for _ in range(int(secs * 10)):
        if test():
            return True
        await asyncio.sleep(0.1)
    return False


async def boot():
    hass = await bootstrap.async_setup_hass(RuntimeConfig(config_dir=str(CONFIG), skip_pip=True))
    await hass.async_start()
    block_async_io.enable = lambda: None  # другий запуск у тому самому процесі
    from custom_components.ender_wifi_bridge import client, coordinator
    client.DONE_WAIT, client.AWAY_WAIT, client.RECONNECT, coordinator.EVERY = 6, 3, (0.5, 0.5), 0.5
    client.POLL = 2
    return hass


async def main():
    shutil.copytree(ROOT / "custom_components", CONFIG / "custom_components")
    (CONFIG / "configuration.yaml").write_text(
        "homeassistant:\n  name: Test\n  language: uk\nhttp:\n  server_port: 8123\nrecorder:\nlogbook:\nmobile_app:\n"
        "logger:\n  default: warning\n"
    )
    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                records.append(f"{record.levelname} {record.name}: {record.getMessage()}")

    logging.getLogger().addHandler(Keep())
    printer = MockPrinter()
    await printer.on()
    hass = await boot()

    # телефон
    user = await hass.auth.async_create_user("Test", group_ids=["system-admin"])
    token = hass.auth.async_create_access_token(await hass.auth.async_create_refresh_token(user, "http://test/"))
    async with aiohttp.ClientSession() as web:
        reply = await web.post("http://127.0.0.1:8123/api/mobile_app/registrations", headers={"Authorization": f"Bearer {token}"}, json={
            "device_id": "x1", "app_id": "test", "app_name": "Test", "app_version": "1", "device_name": "Phone", "manufacturer": "T",
            "model": "T", "os_name": "T", "os_version": "1", "supports_encryption": False,
            "app_data": {"push_token": "t", "push_url": "http://127.0.0.1/push"}})
        check("телефон зареєстровано", reply.status == 201, await reply.text())
    check("сутність телефона", await until(lambda: hass.states.async_all("notify")), records)
    phone = hass.states.async_all("notify")[0].entity_id

    # додавання
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": "user"})
    r = await flow.async_configure(r["flow_id"], {"host": "127.0.0.9:1"})
    check("хибна адреса", r.get("errors") == {"base": "cannot_connect"}, r)
    r = await flow.async_configure(r["flow_id"], {"host": "127.0.0.1"})
    check("крок сповіщень", r.get("step_id") == "notify", r)
    r = await flow.async_configure(r["flow_id"], {"targets": [phone], "events": ["finished", "runout", "error"]})
    check("створено", r["type"] == "create_entry" and r["title"] == "Принтер", r)
    entry = r["result"]
    r = await flow.async_init(DOMAIN, context={"source": "user"})
    r = await flow.async_configure(r["flow_id"], {"host": "127.0.0.1"})
    check("удруге не додається", r.get("reason") == "already_configured", r)

    S = lambda key, kind="sensor": hass.states.get(f"{kind}.printer_{key}")
    st = lambda key, kind="sensor": (S(key, kind) or type("", (), {"state": None})).state
    check("готовий", await until(lambda: st("state") == "idle"), st("state"))
    names = {e.entity_id: hass.states.get(e.entity_id).name for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    print(json.dumps(names, ensure_ascii=False, indent=1))
    check("кнопки недоступні без друку", {st(k, "button") for k in ("pause", "resume", "cancel_print")} == {"unavailable"})
    check("лічильники принтера", (st("printer_counter_starts"), st("printer_counter_time")) == ("10", "26"))
    check("калібрування", await until(lambda: (st("z_offset"), st("e_steps"), st("linear_advance")) == ("-1.4", "98.4", "0.0")),
          (st("z_offset"), st("e_steps"), st("linear_advance")))
    check("прошивка без номера плати", await until(lambda: st("firmware") == "Marlin 2.1.4 MRiscoC") and S("firmware").attributes["built"] == "2026-12-27"
          and "0000" not in str(S("firmware").attributes), S("firmware"))
    tunes = ("nozzle_target", "bed_target", "speed", "flow")
    tuned = lambda: [st(k, "number") for k in tunes]
    sets = lambda: [c for c in printer.got if re.match(r"M(104|140|220|221) S", c)]

    async def tune(key, value):
        try:
            await hass.services.async_call("number", "set_value", {"entity_id": f"number.printer_{key}", "value": value}, blocking=True)
        except Exception as err:
            return type(err).__name__

    async def refuses(name):
        errors = [await tune(k, v) for k, v in zip(tunes, (225, 70, 90, 95))]
        await asyncio.sleep(0.3)
        check(f"не гріє й не міняє: {name}", tuned() == ["unavailable"] * 4 and not sets(), (tuned(), sets(), errors))

    await refuses("без друку")
    press = lambda key: hass.services.async_call("button", "press", {"entity_id": f"button.printer_{key}"}, blocking=True)

    # спотворені рядки
    await printer.say("T:210.0.5 /210 B:60 /60", "SD printing byte 1/0", "Stats: Prints: 1", "//action:", "Current file: ", "\x00\xff")
    printer.temps[0] = 31.0
    check("спотворений рядок не заважає", await until(lambda: st("nozzle") == "31"), st("nozzle"))
    printer.temps[0] = 24.0
    await until(lambda: st("state") == "idle", 3)

    # друк, пауза з охолодженням, продовження, завершення з пізнім Done
    printer.start("lamp_PLA_1h30m.gcode", 100)
    check("друкує", await until(lambda: st("state") == "printing" and st("file") == "lamp"), (st("state"), st("file")))
    check("подія початку", await until(lambda: S("print", "event").attributes.get("event_type") == "started"))
    check("прогрес і час", st("progress") == "10" and st("time_left") not in (None, "unknown") and "T" in st("finishes_at"), (st("progress"), st("time_left"), st("finishes_at")))

    # температура, швидкість, потік
    check("параметри доступні", await until(lambda: tuned() == ["210", "60", "100", "100"]), tuned())
    for key, value in (("nozzle_target", 275), ("nozzle_target", 150), ("bed_target", 120), ("speed", 300), ("flow", 50)):
        check(f"поза межами: {key} {value}", await tune(key, value) == "ServiceValidationError" and not sets(), sets())
    for key, value in zip(tunes, (225, 70, 90, 95)):
        error = await tune(key, value)
        check(f"змінено {key}", error is None and await until(lambda: st(key, "number") == str(value), 1), (error, tuned()))
    check("рівно чотири команди", sets() == ["M104 S225", "M140 S70", "M220 S90", "M221 S95"], sets())
    check("сенсор цілі теж", st("nozzle_target") == "225" and st("bed_target") == "70", (st("nozzle_target"), st("bed_target")))
    printer.temps[0], printer.temps[2] = 225.0, 70.0
    printer.speed, printer.z_offset, printer.advance = 80, -1.35, 0.05  # змінили на екрані принтера і у файлі
    check("чужі зміни видно", await until(lambda: (st("speed", "number"), st("z_offset"), st("linear_advance")) == ("80", "-1.35", "0.05")),
          (tuned(), st("z_offset"), st("linear_advance")))
    printer.got = [c for c in printer.got if c not in sets()]

    printer.cooled = True
    await press("pause")
    check("пауза", await until(lambda: st("state") == "paused" and st("resume", "button") != "unavailable"), st("state"))
    await refuses("на паузі")
    n = printer.got.count("M108")
    await press("resume")
    check("продовжує після другого запитання", await until(lambda: st("state") == "printing"), st("state"))
    check("рівно дві M108", printer.got.count("M108") - n == 2, printer.got[-8:])
    await until(lambda: "unavailable" not in tuned())
    printer.temps[1] = 0  # файл уже вимкнув нагрів, але ще друкує
    await until(lambda: "unavailable" in tuned())
    await refuses("у кінці файлу")
    await printer.finish(delay=2)
    check("завершено", await until(lambda: st("finished_prints") == "1" and st("state") == "idle"), (st("finished_prints"), st("state")))
    last = S("last_print")
    check("журнал", last.state == "lamp" and last.attributes["result"] == "finished" and len(last.attributes["prints"]) == 1, last)
    check("сповіщення на телефон", await until(lambda: len(printer.pushes) == 1), printer.pushes)
    print("     ", {k: printer.pushes[-1].get(k) for k in ("title", "message")} if printer.pushes else None)

    # скасування: у журнал так, на телефон ні
    printer.start("cube.gcode")
    await until(lambda: st("cancel_print", "button") != "unavailable" and "unavailable" not in tuned())
    await press("cancel_print")
    check("скасовано", await until(lambda: st("failed_prints") == "1"), st("failed_prints"))
    check("про скасування не сповіщає", len(printer.pushes) == 1)
    printer.temps = [180.0, 0, 55.0, 0]
    await until(lambda: st("nozzle_target") == "0")
    await refuses("після скасування")

    # картка з репозиторію
    card, dashboard = ((ROOT / f"homeassistant/{n}.yaml").read_text() for n in ("card", "dashboard"))
    used = [set(re.findall(r"(?:sensor|button|event|number)\.printer_\w+", text)) for text in (card, dashboard)]
    check("картка бере лише наявні сутності", used[0] <= set(names), used[0] - set(names))
    check("на дашборді є всі сутності", used[1] == set(names), used[1] ^ set(names))
    cards = [c for v in yaml.safe_load(dashboard)["views"] for s in v["sections"] for c in s["cards"]]
    journal = next(c["content"] for c in cards if "last_print" in c.get("content", ""))
    shown = Template(journal, hass).async_render()
    check("журнал у картці", shown.count("\n| ") == 2 and "| lamp |" in shown and "скасовано" in shown, shown)
    print("      " + shown.strip().replace("\n", "\n      "))

    # філамент
    printer.start("vase_PETG_2h.gcode")
    await until(lambda: st("file") == "vase")
    await printer.runout()
    check("філамент", await until(lambda: st("state") == "runout" and len(printer.pushes) == 2), (st("state"), printer.pushes))
    check("дистанційно не продовжити", st("resume", "button") == "unavailable")
    for ws in list(printer.sockets):
        await ws.close()
    await until(lambda: st("state") == "offline")
    check("після обриву пам'ятає про філамент", await until(lambda: st("state") == "runout"), st("state"))
    check("і вдруге не сповіщає", len(printer.pushes) == 2 and st("resume", "button") == "unavailable")
    await printer.resumed()
    check("друкує далі", await until(lambda: st("state") == "printing"))

    # перезапуск Home Assistant посеред друку: завершення пропущено
    await hass.async_stop(force=True)
    check("сокет закрито", await until(lambda: not printer.sockets), len(printer.sockets))
    await printer.finish()
    printer.timer = 7200
    hass = await boot()
    check("завершене без HA враховано", await until(lambda: st("finished_prints") == "2"), st("finished_prints"))
    last = S("last_print")
    check("час із принтера", last.attributes["minutes"] == 120 and last.state == "vase", last)
    check("подвійного запису немає", len(last.attributes["prints"]) == 3)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    # зникло живлення посеред друку
    printer.start("box.gcode", 300)
    await until(lambda: st("file") == "box")
    await printer.off()
    check("вимкнений", await until(lambda: st("state") == "offline" and st("nozzle") == "unavailable"), (st("state"), st("nozzle")))
    check("журнал видно й тоді", st("finished_prints") == "2")
    printer.file, printer.timer, printer.temps = None, 0, [24.0, 0, 22.0, 0]
    await printer.on()
    check("перерваний друк", await until(lambda: st("failed_prints") == "2") and S("last_print").attributes["result"] == "interrupted", S("last_print"))

    # аварія
    await printer.say("Error:Thermal Runaway, system stopped! Heater_ID: E0", "Error:Printer halted. kill() called!")
    check("аварія", await until(lambda: st("state") == "error" and len(printer.pushes) >= 3), (st("state"), len(printer.pushes)))
    print("     ", printer.pushes[-1].get("title"), "|", printer.pushes[-1].get("message"))

    # Home Assistant стартує, коли принтер вимкнений
    await printer.off()
    await hass.async_stop(force=True)
    hass = await boot()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    check("старт із вимкненим принтером", entry.state.value == "loaded" and st("state") == "offline", (entry.state, st("state")))
    await printer.on()
    check("підхопився", await until(lambda: st("state") == "idle"), st("state"))

    # нова адреса
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "dhcp"},
        data=DhcpServiceInfo(ip="127.0.0.2", hostname="esp3d", macaddress=MAC.replace(":", "").lower()))
    check("DHCP оновлює адресу", r.get("reason") == "already_configured" and entry.data["host"] == "127.0.0.2", (r, entry.data))
    check("працює за новою", await until(lambda: st("state") == "idle" and len(printer.sockets) == 1), (st("state"), len(printer.sockets)))
    for _ in range(3):
        await hass.config_entries.async_reload(entry.entry_id)
    check("після перезавантажень один сокет", await until(lambda: len(printer.sockets) == 1 and st("state") == "idle"), len(printer.sockets))
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"targets": [], "events": ["finished"]})
    check("налаштування", r["type"] == "create_entry" and entry.options["targets"] == [], r)
    await until(lambda: st("state") == "idle")

    # видалення
    await hass.config_entries.async_remove(entry.entry_id)
    check("видалено разом із журналом", await until(lambda: not printer.sockets) and not list((CONFIG / ".storage").glob(DOMAIN + "*")))
    check("принтеру надіслано лише дозволене", set(c for c in printer.got if not c.startswith("M118")) ==
          {"M155 S2", "M27 S3", "M105", "M27", "M31", "M27 C", "M78", "M25", "M108", "M524",
           "M220", "M221", "M851", "M92", "M900", "M115"}, set(printer.got))
    await hass.async_stop(force=True)
    await printer.off()
    ours = [r for r in records if DOMAIN in r and "not been tested" not in r]
    check("чистий журнал помилок", not ours, ours)
    other = sorted({r[:200] for r in records} - {r[:200] for r in ours})
    print("інші попередження:", len(other), *other[:12], sep="\n   ")
    print("ПОМИЛКИ:" if failed else "УСЕ ГАРАЗД", failed or "")


async def limited():
    try:
        async with asyncio.timeout(75):
            await main()
    except BaseException:
        traceback.print_exc()
        failed.append("виняток")


asyncio.new_event_loop().run_until_complete(limited())
sys.stdout.flush()
os._exit(bool(failed))  # потоки Home Assistant не повинні тримати процес
