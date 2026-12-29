"""Імітація принтера за ESP3D: HTTP і WebSocket, як у справжнього, але з вигаданими даними."""

import asyncio
import re

from aiohttp import web

MAC = "02:00:00:00:00:01"
SETTINGS = {  # так відповідає справжній принтер
    "M220": "FR:{0.speed}%",
    "M221": "echo:E0 Flow: {0.flow}%",
    "M851": "  M851 X-40.00 Y-12.00 Z{0.z_offset:.2f} ; (mm)",
    "M92": "  M92 X80.00 Y80.00 Z400.00 E98.40",
    "M900": "echo:Advance K={0.advance:.2f}",
}
FIRMWARE = (
    "FIRMWARE_NAME:Marlin 2.1.4 MRiscoC Ender-3 Max Neo, based on bugfix-2.1.x (Dec 27 2026 23:55:24) "
    "SOURCE_CODE_URL:github.com/mriscoc/Ender3V2S1 PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender-3 Max Neo "
    "KINEMATICS:Cartesian EXTRUDER_COUNT:1 UUID:00000000-0000-0000-0000-000000000000"
)


class MockPrinter:
    def __init__(self, http_port=80, ws_port=8282):
        self.http_port, self.ws_port = http_port, ws_port
        self.backlog = []
        self.sockets, self.got, self.pushes, self.runners = set(), [], [], []
        self.temps = [24.0, 0, 22.0, 0]
        self.file = None
        self.pos = self.total = 0
        self.paused = self.cooled = False
        self.prints, self.finished, self.timer = 10, 9, 0
        self.speed = self.flow = 100
        self.z_offset, self.advance = -1.4, 0.0

    async def on(self):
        """Живлення ввімкнено."""
        web_app, ws_app = web.Application(), web.Application()
        web_app.router.add_get("/command", self.command)
        web_app.router.add_post("/push", self.push)
        ws_app.router.add_get("/", self.socket)
        for app, port in ((web_app, self.http_port), (ws_app, self.ws_port)):
            runner = web.AppRunner(app, shutdown_timeout=0.2)
            await runner.setup()
            await web.TCPSite(runner, "0.0.0.0", port).start()
            self.runners.append(runner)
        self.loop = asyncio.create_task(self.reports())

    async def off(self):
        """Живлення зникло."""
        self.loop.cancel()
        for ws in list(self.sockets):
            await ws.close()
        for runner in self.runners:
            await runner.cleanup()
        self.runners = []

    async def command(self, request):
        assert request.query["cmd"] == "[ESP420]json=yes"
        rows = {"hostname": "esp3d", "Websocket port": str(self.ws_port), "FW ver": "3.1.3"}
        data = [{"id": k, "value": v} for k, v in rows.items()]
        data += [{"id": "mac", "value": MAC}, {"id": "mac", "value": "02:00:00:00:00:02"}]
        return web.json_response({"cmd": "420", "status": "ok", "data": data})

    async def push(self, request):
        self.pushes.append(await request.json())
        return web.json_response({"rateLimits": {"successful": 1, "errors": 0, "maximum": 500, "resetsAt": "2030-01-01T00:00:00Z"}}, status=201)

    async def socket(self, request):
        ws = web.WebSocketResponse(protocols=("esp3d-v1",))
        await ws.prepare(request)
        self.sockets.add(ws)
        try:
            async for msg in ws:
                for text in msg.data.strip().split("\n"):
                    self.got.append(text)
                    await self.answer(text)
        finally:
            self.sockets.discard(ws)
        return ws

    async def say(self, *lines):
        for text in lines:
            for ws in list(self.sockets):
                if not ws.closed:
                    await ws.send_bytes((text + "\n").encode())

    async def reports(self):
        while True:
            await asyncio.sleep(0.5)
            t = self.temps
            await self.say(" T:%.2f /%.2f B:%.2f /%.2f @:0 B@:0" % tuple(t), self.sd())
            if self.paused:
                await self.say("echo:busy: paused for user")

    def sd(self):
        return f"SD printing byte {self.pos}/{self.total}" if self.file else "Not SD printing"

    async def answer(self, c):
        if self.paused and c not in ("M108", "M524"):  # на паузі принтер не читає чергу
            self.backlog.append(c)
            return
        if c.startswith("M118"):
            await self.say(c[5:])
        elif c == "M27":
            await self.say(self.sd())
        elif c == "M27 C":
            await self.say(f"Current file: A~1.GCO {self.file}" if self.file else "Current file: (no file)")
        elif c == "M31":
            await self.say(f"echo:Print time: {self.timer // 60}m {self.timer % 60}s")
        elif c == "M78":
            failed = self.prints - self.finished - bool(self.file)
            await self.say(f"Stats: Prints: {self.prints}, Finished: {self.finished}, Failed: {failed}",
                           "Stats: Total time: 1d 2h 0m 0s, Longest job: 5h 6m 7s", "Stats: Filament used: 1.00m")
        elif c == "M25":
            self.paused = True
            await self.say("//action:paused")
        elif c == "M108" and self.paused:
            if self.cooled:
                self.cooled = False
                await self.say("//action:prompt_begin Reheat Done", "//action:prompt_button Continue", "//action:prompt_show")
            else:
                await self.resumed()
        elif c == "M524":
            self.file, self.paused = None, False
            await self.say("//action:cancel", "Not SD printing")
        elif m := re.match(r"M(104|140) S(\d+)$", c):
            self.temps[1 if m[1] == "104" else 3] = float(m[2])
        elif m := re.match(r"M22([01]) S(\d+)$", c):
            setattr(self, ("speed", "flow")[int(m[1])], int(m[2]))
        elif c == "M105":
            await self.say("ok T:%.2f /%.2f B:%.2f /%.2f @:0 B@:0" % tuple(self.temps))
            return
        elif c in SETTINGS:
            await self.say(SETTINGS[c].format(self))
        elif c == "M115":
            await self.say(FIRMWARE, "Cap:SERIAL_XON_XOFF:0", "Cap:EEPROM:1", "area:{full:{min:{x:-24.00,y:-4.00}}}")
        elif not re.match(r"M155 S2$|M27 S3$", c):
            raise AssertionError(f"несподівана команда {c}")
        await self.say("ok P15 B15")

    async def resumed(self):
        """Друк пішов далі, черга ожила."""
        self.paused = False
        self.pos += 1
        await self.say("//action:resumed")
        backlog, self.backlog = self.backlog, []
        for c in backlog:
            await self.answer(c)

    def start(self, name, pos=1, total=1000):
        self.file, self.pos, self.total = name, pos, total
        self.temps = [210.0, 210.0, 60.0, 60.0]
        self.prints += 1
        self.timer = 1

    async def runout(self):
        """Те саме, що пише Marlin: event_filament_runout(), далі M600."""
        self.paused = True
        await self.say("//action:prompt_end", "//action:prompt_begin FilamentRunout T0", "//action:prompt_show",
                       "//action:paused filament_runout 0", "//action:paused", "//action:prompt_end",
                       "//action:prompt_begin Pause", "//action:prompt_button Dismiss", "//action:prompt_show",
                       "echo:busy: paused for user", "//action:prompt_end", "//action:prompt_begin Nozzle Parked",
                       "//action:prompt_button Continue", "//action:prompt_show")

    async def finish(self, delay=0.0):
        self.file = None
        await self.say("Not SD printing")
        await asyncio.sleep(delay)
        self.finished += 1
        self.temps = [180.0, 0, 55.0, 0]
        await self.say("Done printing file")
