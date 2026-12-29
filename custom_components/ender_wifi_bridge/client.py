"""Зв'язок із принтером через ESP3D: сокет, розбір відповідей Marlin, стан друку.

Тут немає нічого від Home Assistant, тож модуль можна запускати й перевіряти окремо.
"""

from __future__ import annotations

import asyncio
import codecs
from collections.abc import Callable
import contextlib
from dataclasses import asdict, dataclass
from datetime import datetime
import logging
import random
import re
import string
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

SILENCE = 45  # с без жодного рядка: принтер не відповідає (під час роботи він пише щодві секунди)
DONE_WAIT = 300  # с від кінця файлу до «Done printing file»: принтер ще виконує останні команди
AWAY_WAIT = 20  # с на відповідь M78 після повернення зв'язку
RESUME_WAIT = 240  # с: скільки «Продовжити» може відповідати на запитання про нагріте сопло
RECONNECT = (3, 5, 10, 20, 30)
POLL = 60  # с між запитами SETTINGS: їх міняють і екран, і сторінка, і сам файл, а звіту про це нема
LATE = 180  # с: доки пам'ятаємо, що надісланий нагрів ще міг не виконатись
NOZZLE_MIN = 180  # °C: холоднішим соплом прошивка не друкує

RE_MARK = re.compile(r"^(~\w{4}):(\d+)$")
RE_TEMP = re.compile(r"T:(-?[\d.]+) */(-?[\d.]+).*?B:(-?[\d.]+) */(-?[\d.]+)")
RE_BYTES = re.compile(r"SD printing byte (\d+)/(\d+)")
RE_FILE = re.compile(r"^Current file: (\S+)(?: (.+))?")
RE_TIME = re.compile(r"Print time: (.+)")
RE_COUNT = re.compile(r"^Stats: Prints: (\d+), Finished: (\d+), Failed: (\d+)")
RE_TOTAL = re.compile(r"^Stats: Total time: (.*), Longest job:")
RE_NAME = re.compile(
    r"^(.+?)_(PLA|PETG|ABS|ASA|TPU|PC|PA)[^_]*_((?:\d+d)?(?:\d+h)?(?:\d+m)?(?:\d+s)?)$", re.I
)
UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1}

RE_FIRMWARE = re.compile(r"^FIRMWARE_NAME:(Marlin \S+(?: [A-Z]\w+)?).*?\((\w{3} [\d ]\d \d{4}) [\d:]+\)")
SETTINGS = ["M220", "M221", "M851", "M92", "M900"]
RE_SETTINGS = {
    "speed": re.compile(r"^FR:(\d+)%"),
    "flow": re.compile(r"E0 Flow: (\d+)%"),
    "z_offset": re.compile(r"^M851 .*Z(-?[\d.]+)"),
    "e_steps": re.compile(r"^M92 .*E([\d.]+)"),
    "linear_advance": re.compile(r"Advance K=([\d.]+)"),
}
# Що можна міняти під час друку: чим задати і чим одразу перечитати
TUNE = {
    "nozzle_target": ("M104", "M105"),
    "bed_target": ("M140", "M105"),
    "speed": ("M220", "M220"),
    "flow": ("M221", "M221"),
}

STATES = ["offline", "idle", "heating", "printing", "paused", "runout", "error"]
RESULTS = ["finished", "cancelled", "error", "interrupted"]
EVENTS = ["started", "paused", "resumed", "runout", *RESULTS]


class CannotConnect(Exception):
    """ESP32 не відповідає або це не ESP3D."""


def seconds(text: str) -> int:
    """«1d 2h 3m 4s» у секунди."""
    return sum(int(n) * UNITS[u] for n, u in re.findall(r"(\d+)([dhms])", text))


def parse_name(path: str) -> tuple[str, str | None, int | None]:
    """Назва, матеріал і час від слайсера з імені на зразок «lamp_PLA_1h30m.gcode»."""
    base = re.sub(r"\.gco(de)?$", "", path.rsplit("/", 1)[-1], flags=re.I)
    if (m := RE_NAME.match(base)) and m[3]:
        return m[1], m[2].upper(), seconds(m[3].lower())
    return base, None, None


@dataclass
class Job:
    """Поточний друк. Зберігається на диск, щоб перезапуск HA його не загубив."""

    started: float
    seen: float  # коли принтер востаннє підтвердив, що друкує
    file: str = ""
    held: float = 0  # с на паузах
    hold_at: float | None = None
    finished_before: int | None = None  # лічильник завершених друків на початку
    announced: bool = False
    runout: bool = False

    def elapsed(self, now: float) -> float:
        """Час друку без пауз."""
        return max(0, (self.hold_at or now) - self.started - self.held)


class Printer:
    """Стан принтера, складений із рядків, які він пише."""

    def __init__(self, on_event: Callable[[str, dict[str, Any]], None]) -> None:
        """on_event отримує назву з EVENTS і дані про друк."""
        self.on_event = on_event
        self.linked = False
        self.last = 0.0
        self.nozzle: float | None = None
        self.nozzle_target: float | None = None
        self.bed: float | None = None
        self.bed_target: float | None = None
        self.position = self.total = 0
        self.job: Job | None = None
        self.paused = False
        self.error = ""
        self.prints: int | None = None  # лічильники самого принтера (M78)
        self.finished: int | None = None
        self.print_time: int | None = None
        self.settings: dict[str, float] = {}  # ключі з RE_SETTINGS
        self.firmware: tuple[str, str] | None = None  # версія й дата збірки
        self.requests: list[list[str]] = []  # що спитати в принтера, забирає Client
        self._cause = ("", 0.0)
        self._error_at = self._linked_at = self._resume_at = 0.0
        self._ending: float | None = None  # файл прочитано, чекаємо, чим закінчиться
        self._asked = False
        self._away = False  # після підключення ще не знаємо, чи друк той самий
        self._timer = 0
        self._prompt = ""
        self._greet = False  # версію спитаємо, коли побачимо, що друку нема: відповідь довга
        self._heating: dict[str, tuple[int, float]] = {}  # надісланий нагрів, ще не підтверджений

    # ---- що бачить решта коду

    def state(self, now: float | None = None) -> str:
        """Один зі STATES."""
        now = now or time.time()
        if not self.linked:
            return "offline"
        if self.error:
            return "error"
        if now - self.last > SILENCE or self.nozzle is None:
            return "offline"
        cold = (self.nozzle_target > 40 and self.nozzle < self.nozzle_target - 4) or (
            self.bed_target > 30 and self.bed < self.bed_target - 2
        )
        if self.job:
            if self.paused:
                return "runout" if self.job.runout else "paused"
            return "heating" if cold and self.position < self.total * 0.02 else "printing"
        return "heating" if cold else "idle"

    @property
    def progress(self) -> float | None:
        """Частка прочитаного файлу, 0…1."""
        return self.position / self.total if self.job and self.total else None

    def remaining(self, now: float | None = None) -> float | None:
        """Секунд до кінця: на початку віримо слайсеру, далі дедалі більше швидкості друку."""
        now = now or time.time()
        if not self.job or self.paused or not (part := self.progress):
            return None
        slicer = parse_name(self.job.file)[2]
        if part < 0.05 and not slicer:
            return None
        elapsed = self.job.elapsed(now)
        total = elapsed / max(part, 0.001)
        if slicer:
            total = total * part + slicer * (1 - part)
        return max(0, total - elapsed)

    # ---- події зв'язку

    def link(self, up: bool, now: float | None = None) -> None:
        """Сокет відкрився або закрився."""
        now = now or time.time()
        self.linked = up
        self.paused = False  # якщо пауза ще триває, принтер про це нагадає
        self.position = self.total = 0
        self.last = self._linked_at = now
        self.nozzle = None
        self.error = ""
        self._ending = None
        self._resume_at = 0
        self._away = up
        self.requests = []
        self.settings = {}  # вимкнений принтер забуває швидкість і потік
        self._heating = {}
        if up:
            self.hello()

    def hello(self) -> None:
        """Вмикає автозвіти й питає, що відбувається. Нічого не рухає й не гріє."""
        self._greet = True
        self.requests += [["M155 S2", "M27 S3", "M105", "M27", "M31"], ["M27 C", "M78"], SETTINGS]

    def tick(self, now: float | None = None) -> None:
        """Раз на кілька секунд: те, чого принтер сам не скаже."""
        now = now or time.time()
        if self._resume_at and now - self._resume_at > RESUME_WAIT:
            self._resume_at = 0
        if not self.job:
            return
        if self._ending:
            waited = now - self._ending
            if self._away:
                if waited > AWAY_WAIT:
                    self._finish("interrupted", now)
            elif waited > DONE_WAIT:
                self._finish("cancelled", now)
            elif waited > 20 and not self._asked:
                self._asked = True
                self.requests.append(["M78"])
        elif not self.job.announced and now - self.job.started > 120:
            self._announce()

    # ---- розбір

    def line(self, text: str, now: float | None = None) -> None:
        """Один рядок від принтера."""
        now = now or time.time()
        self.last = now
        if m := RE_TEMP.search(text):
            self.nozzle, self.nozzle_target, self.bed, self.bed_target = map(float, m.groups())
            if self.error and now - self._error_at > 3:
                self.error = ""
            self._heated(now)
        elif m := RE_BYTES.search(text):
            self._printing(int(m[1]), int(m[2]), now)
        elif text.startswith("Not SD printing"):
            if self.job and not self._ending and (self._away or now - self.job.started > 8):
                self._ending = now
                self._asked = False
            elif not self.job:
                self._away = False
                if self._greet:
                    self._greet = False
                    self.requests.append(["M115"])
        elif text.startswith("Done printing file"):
            if self.job:
                self._finish("finished", now)
        elif m := RE_FILE.match(text):
            self._file("" if m[1].startswith("(no") else m[2] or m[1], now)
        elif m := RE_TIME.search(text):
            self._elapsed(seconds(m[1]), now)
        elif m := RE_COUNT.match(text):
            self._counters(int(m[1]), int(m[2]), now)
        elif m := RE_TOTAL.match(text):
            self.print_time = seconds(m[1])
        elif "busy: paused for user" in text:
            self._pause(now)
        elif text.startswith("//action:"):
            self._action(text[9:], now)
        elif text.startswith("Error:"):
            self._failure(text[6:].strip(), now)
        elif text == "start" and now - self._linked_at > 4:  # принтер перезапустився
            if self.job:
                self._finish("interrupted", now)
            self.error = ""
            self._linked_at = now
            self.hello()
        elif m := RE_FIRMWARE.match(text):
            self.firmware = m[1], datetime.strptime(m[2], "%b %d %Y").date().isoformat()
        else:
            for key, pattern in RE_SETTINGS.items():
                if m := pattern.search(text):
                    self.settings[key] = float(m[1])

    def _heated(self, now: float) -> None:
        """Команда стоїть у черзі принтера і може виконатись, коли друк уже скінчився.

        Тоді ніхто не вимкнув би нагрів, тож це робимо ми. Підтверджений вчасно вимикає сам файл.
        """
        for key, (value, at) in list(self._heating.items()):
            if now - at > LATE:
                del self._heating[key]
            elif getattr(self, key) == value:
                del self._heating[key]
                if value and (not self.job or self._ending):
                    self.requests.append([f"{TUNE[key][0]} S0"])

    def _printing(self, position: int, total: int, now: float) -> None:
        if not 0 <= position <= total or not total:  # спотворений рядок не починає друк
            return
        if self._ending:  # попередній друк уже скінчився, а це наступний
            self._finish("interrupted" if self._away else "cancelled", now)
        moving = 0 < self.position < position
        self.position, self.total = position, total
        if not self.job:
            # Приєдналися посеред друку: про початок уже пізно сповіщати
            self.job = Job(started=now, seen=now, announced=self._away)
            self._heating = {}
            self.paused = self._away = False
            self.requests.append(["M27 C", "M31", "M78"])
        if moving and not self.paused:  # філамент заправили й продовжили, поки зв'язку не було
            self.job.runout = False
        if not self._away:  # поки не звірили, що друк той самий, його кінцем лишається обрив
            self.job.seen = now

    def _file(self, name: str, now: float) -> None:
        if not self.job or not name or self._ending:
            return
        if self._away and self.job.file and self.job.file != name:
            self._replace(now)
        self._away = False
        self.job.seen = now
        self.job.file = name
        self._announce()

    def _elapsed(self, value: int, now: float) -> None:
        self._timer = value
        if not self.job or self._ending or not value:
            return
        if self._away and value < self.job.elapsed(self.job.seen) - 300:
            self._replace(now)  # таймер менший, ніж був: файл той самий, а друк уже інший
        self.job.started, self.job.held = now - value, 0
        self.job.hold_at = now if self.paused else None

    def _replace(self, now: float) -> None:
        self._ending = now
        self._finish("interrupted", now)
        self.job = Job(started=now, seen=now, announced=True)
        self.requests.append(["M27 C", "M31", "M78"])

    def _counters(self, prints: int, finished: int, now: float) -> None:
        self.prints, self.finished = prints, finished
        if not self.job:
            return
        if self.job.finished_before is None:
            if not self._ending:
                self.job.finished_before = finished
        elif self._ending and finished > self.job.finished_before:
            self._finish("finished", now)
        elif self._ending and self._away:
            self._finish("interrupted", now)

    def _announce(self) -> None:
        if self.job and not self.job.announced:
            self.job.announced = True
            self.on_event("started", self._about())

    def _about(self) -> dict[str, Any]:
        title, material, _ = parse_name(self.job.file) if self.job else ("", None, None)
        return {"file": self.job.file if self.job else "", "title": title, "material": material}

    def _finish(self, result: str, now: float, reason: str = "") -> None:
        job, away = self.job, self._away
        # Поки зв'язку не було, точний кінець невідомий: беремо останню мить, коли друк бачили
        end = job.seen if away or result == "interrupted" else self._ending or now
        spent = job.elapsed(end)
        if away and result == "finished":
            spent = max(spent, self._timer)
            end = max(end, job.started + job.held + spent)
        record = self._about() | {
            "started": round(job.started),
            "ended": round(end),
            "seconds": round(spent),
            "result": result,
        }
        if reason:
            record["reason"] = reason
        self.job = None
        self.paused = self._away = self._asked = False
        self._ending = None
        self._resume_at = 0
        self.position = self.total = 0
        if not away and result != "error":
            self.requests.append(["M78"])
        self.on_event(result, record)

    def _pause(self, now: float) -> None:
        if self.job and not self.paused:
            self.paused = True
            self.job.hold_at = self.job.hold_at or now
            if not self.job.runout and not self._away:
                self.on_event("paused", self._about())

    def _action(self, action: str, now: float) -> None:
        # Прошивка пише «prompt_begin FilamentRunout T0», а тоді «paused filament_runout 0»
        if self.job and not self.job.runout and re.search("filament_?runout|out_of_filament", action, re.I):
            self.job.runout = True
            self.on_event("runout", self._about())
        word = action.split(" ", 1)[0]
        if word in ("paused", "pause"):
            self._pause(now)
        elif word in ("resumed", "resume"):
            self._resume_at = 0
            if self.job and self.paused:
                self.job.runout = False
                self.paused = False
                if self.job.hold_at:
                    self.job.held += now - self.job.hold_at
                    self.job.hold_at = None
                self.on_event("resumed", self._about())
        elif word == "cancel":
            if self.job:
                self._finish("cancelled", now)
        elif word == "prompt_begin":
            self._prompt = action
        elif word == "prompt_show" and self._resume_at and self.paused and "Reheat Done" in self._prompt:
            # Сопло встигло охолонути, і після нагріву принтер питає ще раз. На інші запитання,
            # як-от «Load Filament», має відповідати людина біля принтера
            self.requests.append(["M108"])

    def _failure(self, reason: str, now: float) -> None:
        if not re.search(r"halted|kill\(", reason, re.I):
            self._cause = (reason, now)
            return
        if self.error:
            return
        cause, at = self._cause
        self.error = cause if now - at < 9 else reason
        self._error_at = now
        if self.job:
            self._finish("error", now, self.error)
        else:
            self.on_event("error", {"reason": self.error})

    # ---- керування

    @property
    def can_pause(self) -> bool:
        """Друкує й не на паузі."""
        return self.state() in ("printing", "heating") and self.job is not None and not self._ending

    @property
    def can_resume(self) -> bool:
        """На паузі. Коли скінчився філамент, продовжувати треба біля принтера."""
        return self.state() == "paused" and not self._resume_at

    @property
    def can_cancel(self) -> bool:
        """Є що скасовувати."""
        return self.job is not None and self.state() not in ("offline", "error") and not self._ending

    @property
    def can_tune(self) -> bool:
        """Друкує просто зараз. На паузі й під час прогріву черга стоїть, і команда спізнилася б.

        Холодна ціль сопла означає, що файл уже вимкнув нагрів і друк ось-ось скінчиться.
        """
        return (
            self.state() == "printing" and self.total > 0 and not self._ending
            and self.nozzle_target >= NOZZLE_MIN
        )

    def tune(self, key: str, value: int) -> list[str]:
        """Команди, які міняють параметр із TUNE."""
        command, check = TUNE[key]
        if check == "M105":
            self._heating[key] = value, time.time()
        return [f"{command} S{value}", check]

    def resume(self) -> None:
        """M24 на паузі стояв би в черзі, а M108 принтер виконує одразу."""
        self._resume_at = time.time()
        self.requests.append(["M108"])


class Client:
    """Тримає з'єднання з ESP3D і відновлює його."""

    def __init__(
        self, session: aiohttp.ClientSession, host: str, port: int, printer: Printer,
        on_update: Callable[[bool], None],
    ) -> None:
        """on_update(True) означає важливу зміну, False звичайний рядок із температурою."""
        self.session, self.host, self.port = session, host, port
        self.printer, self.on_update = printer, on_update
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._id = "~" + "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
        self._n = 0
        self._marks: dict[int, asyncio.Future[None]] = {}
        self._queue: asyncio.Queue[list[str]] = asyncio.Queue()
        self._urgent: set[asyncio.Task[None]] = set()
        self._polled = 0.0

    async def run(self) -> None:
        """Працює, доки не скасують."""
        tries = 0
        while True:
            try:
                async with asyncio.timeout(10):
                    ws = await self.session.ws_connect(
                        f"ws://{self.host}:{self.port}/", protocols=("esp3d-v1",), heartbeat=20,
                        timeout=aiohttp.ClientWSTimeout(ws_close=3),
                    )
            except (aiohttp.ClientError, OSError, TimeoutError) as err:
                _LOGGER.debug("Немає з'єднання з %s: %s", self.host, err)
                await asyncio.sleep(RECONNECT[min(tries, len(RECONNECT) - 1)])
                tries += 1
                continue
            tries = 0
            try:
                await self._serve(ws)
            except (aiohttp.ClientError, OSError) as err:
                _LOGGER.debug("З'єднання з %s обірвалося: %s", self.host, err)
            except Exception:
                _LOGGER.exception("Збій обміну з принтером, підключаюся знову")
            finally:
                self._ws = None
                self.printer.link(False)
                self.on_update(True)
                with contextlib.suppress(Exception):
                    await ws.close()
            await asyncio.sleep(RECONNECT[0])

    async def _serve(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self._ws = ws
        self._queue = asyncio.Queue()
        self.printer.link(True)
        self._drain()
        helpers = [asyncio.create_task(self._ask()), asyncio.create_task(self._tick())]
        decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        rest = ""
        try:
            async for msg in ws:
                if msg.type is aiohttp.WSMsgType.BINARY:
                    rest += decode(msg.data)
                elif msg.type is aiohttp.WSMsgType.TEXT:
                    rest += msg.data
                else:
                    break
                *lines, rest = rest.split("\n")
                before = self._snapshot()
                for text in filter(None, map(str.strip, lines)):
                    if m := RE_MARK.match(text):
                        if m[1] == self._id and (mark := self._marks.pop(int(m[2]), None)):
                            mark.done() or mark.set_result(None)
                    else:
                        try:
                            self.printer.line(text)
                        except Exception:  # один зіпсований рядок не привід зупинятися
                            _LOGGER.debug("Незрозумілий рядок: %r", text, exc_info=True)
                self._drain()
                self.on_update(self._snapshot() != before)
        finally:
            for task in helpers:
                task.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            self._marks.clear()

    def _snapshot(self) -> tuple[Any, ...]:
        p = self.printer
        return (
            p.state(), p.job and p.job.file, p.prints, p.finished, p.can_resume, p.can_cancel, p.can_tune,
            p.nozzle_target, p.bed_target, p.firmware, *p.settings.items(),
        )

    def _drain(self) -> None:
        for lines in self.printer.requests:
            if lines == ["M108"]:  # виконується повз чергу, тож і тут нікого не чекає
                task = asyncio.create_task(self._send(lines, 0.4))
                self._urgent.add(task)
                task.add_done_callback(self._urgent.discard)
            else:
                self._queue.put_nowait(lines)
        self.printer.requests = []

    async def _ask(self) -> None:
        """Черга запитань. «ok» бачать усі клієнти, тому свою відповідь пізнаємо за міткою M118."""
        while True:
            lines = await self._queue.get()
            self._n += 1
            mark = self._marks[self._n] = asyncio.get_running_loop().create_future()
            await self._send([*lines, f"M118 {self._id}:{self._n}"])
            with contextlib.suppress(TimeoutError):  # під час нагріву черга принтера стоїть хвилинами
                async with asyncio.timeout(600 if self.printer.job else 60):
                    await mark
            self._marks.pop(self._n, None)

    async def _tick(self) -> None:
        while True:
            await asyncio.sleep(5)
            before = self._snapshot()
            try:
                self.printer.tick()
            except Exception:
                _LOGGER.exception("Збій обліку друку")
            self._drain()
            if (
                self.printer.can_tune and time.time() - self._polled > POLL
                and self._queue.empty() and not self._marks  # попереднє запитання вже має відповідь
            ):
                self._polled = time.time()
                self._queue.put_nowait(SETTINGS)
            if time.time() - self.printer.last > 15 and not self.printer.error:
                await self._send(["M155 S2", "M27 S3", "M105"])
            self.on_update(self._snapshot() != before)

    async def _send(self, lines: list[str], delay: float = 0) -> None:
        await asyncio.sleep(delay)
        if self._ws and not self._ws.closed:
            with contextlib.suppress(ConnectionError, aiohttp.ClientError):
                await self._ws.send_str("\n".join(lines) + "\n")

    async def pause(self) -> None:
        """Паркує сопло й чекає на «Продовжити»."""
        if self.printer.can_pause:
            await self._send(["M25"])

    async def resume(self) -> None:
        """Продовжує друк після паузи."""
        if self.printer.can_resume:
            self.printer.resume()
            self._drain()
            self.on_update(True)

    async def tune(self, key: str, value: int) -> None:
        """Міняє параметр із TUNE повз чергу запитань, щоб команда не дочекалася кінця друку."""
        if self.printer.can_tune:
            await self._send(self.printer.tune(key, value))

    async def cancel(self) -> None:
        """Скасовує друк, принтер сам вимикає нагрів."""
        if self.printer.can_cancel:
            await self._send(["M524"])


async def probe(session: aiohttp.ClientSession, host: str) -> dict[str, Any]:
    """Питає в ESP3D, хто він: MAC, порт сокета, версія."""
    try:
        async with asyncio.timeout(10):
            async with session.get(
                f"http://{host}/command", params={"cmd": "[ESP420]json=yes"}
            ) as reply:
                reply.raise_for_status()
                rows = (await reply.json(content_type=None))["data"]
        info: dict[str, str] = {}
        for row in rows:  # другий «mac» належить точці доступу, потрібен перший
            info.setdefault(row["id"], row["value"])
        return {"mac": info["mac"], "port": int(info["Websocket port"]), "version": info.get("FW ver")}
    except (aiohttp.ClientError, OSError, TimeoutError, ValueError, KeyError, TypeError) as err:
        raise CannotConnect(str(err)) from err


def job_to_dict(job: Job | None) -> dict[str, Any] | None:
    """Для збереження на диск."""
    return asdict(job) if job else None
