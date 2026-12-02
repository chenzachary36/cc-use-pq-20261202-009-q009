"""演示流动采访站的延迟时序与中心确认链。"""

from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time

from .edge.reader import Edge
from .format import Problem, encode_key
from .hub.console import Hub
from .hub.registry import make
from .storage import EDGE, HUB, Store


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Session:
    def __init__(self, folder, now):
        self.clock, self.folder = Clock(now), Path(folder)
        storage = Store(self.folder / "dispatch.sqlite", HUB)
        storage.initialise()
        self.hub = Hub(storage, secrets.token_bytes(32), self.clock)
        self.people = {}
        for role in ("editor", "reviewer", "auditor"):
            material = secrets.token_bytes(32)
            self.people[role] = material
            self.hub.manage("add-actor", {"actor": role, "role": role, "material": encode_key(material)})

    def add(self, code, audience):
        material = encode_key(secrets.token_bytes(32))
        self.hub.manage("add-desk", {"desk": code, "label": code, "audience": audience, "material": material})
        store = Store(self.folder / (code + ".sqlite"), EDGE)
        store.initialise()
        return Edge(store, {"desk": code, "material": material, "epoch": 1}, self.clock)

    def ask(self, role, action, body, request=None):
        envelope = make(self.people[role], role, self.clock.now, action, request or ("req-" + secrets.token_hex(12)), body)
        return self.hub.operation(envelope)

    def draft(self, code, content, audiences, embargo, base=None):
        value = {"story": code, "session": "field-visit", "title": "走访合成简报",
                 "body": content, "audiences": audiences, "embargo": embargo}
        if base:
            value["base"] = base
        self.ask("editor", "draft", value)
        return self.ask("reviewer", "review", {"story": code, "revision": (base or 0) + 1, "accept": True})

    def setup(self, *nodes):
        self.ask("editor", "create-session", {"session": "field-visit", "title": "合成交流场次"})
        for edge in nodes:
            self.ask("reviewer", "subscribe", {"desk": edge.code, "session": "field-visit",
                                             "starts": self.clock.now, "ends": self.clock.now + 900})

    def pull(self, edge, limit=18):
        value = self.hub.send(edge.request(limit))
        ack = edge.apply(value)
        return value, self.hub.confirm(ack)


def assertion(value, message):
    if not value:
        raise RuntimeError(message)


def scenario(flow, media, guests):
    start = flow.clock.now
    flow.setup(media, guests)
    flow.draft("field-note", "原定采访集合地点", ["press", "guests"], start + 10)
    waiting, _ = flow.pull(media)
    assertion(waiting["value"]["frames"] == [] and media.list({})["items"] == [], "解禁前出现了简报")
    flow.clock.now += 11
    flow.pull(media)
    assertion(media.read({"story": "field-note"})["revision"] == 1, "首次投递未保存")
    flow.draft("field-note", "记者站更正集合地点", ["press"], flow.clock.now, 1)
    outdated, _ = flow.pull(guests)
    assertion(all(row["item"] is None or row["item"]["kind"] == "hide" for row in outdated["value"]["frames"]),
              "延迟收件仍取得了无权材料")
    sent, acked = flow.pull(media)
    assertion(acked["advanced"] and media.read({"story": "field-note"})["revision"] == 2, "更正未取得实收")
    detour(flow, media, guests)
    flow.ask("reviewer", "retract", {"story": "field-note", "reason": "合成场次取消"})
    flow.pull(media)
    report = flow.hub.check()
    assertion(report["ok"] and media.check()["ok"] and guests.check()["ok"], "中继账本未通过核验")
    try:
        media.read({"story": "field-note"})
    except Problem as error:
        assertion(error.code == "not_visible", "撤回失败")
    else:
        raise RuntimeError("已撤回简报仍在可读架")
    return {"embargo_held": True, "corrected_revision": 2, "guest_redacted": True,
            "detour_restored": True, "withdrawn": True, "through": sent["value"]["through"],
            "counts": report["counts"]}


def detour(flow, media, guests):
    flow.draft("alternate-note", "临时集合点：侧门岗亭", ["press", "guests"], flow.clock.now)
    flow.ask("editor", "open-detour", {
        "detour": "route-change", "session": "field-visit", "base": "field-note",
        "temporary": "alternate-note", "point": "侧门岗亭",
        "starts": flow.clock.now, "ends": flow.clock.now + 60, "resume": "original"})
    flow.pull(media)
    assertion([row["story"] for row in media.list({})["items"]] == ["alternate-note"],
              "改线期间出现了两份并列指引")
    flow.ask("reviewer", "restore-detour", {"detour": "route-change", "mode": "original"})
    flow.pull(media)
    flow.pull(guests)
    guidance = media.reminders({})["items"]
    assertion([row["kind"] for row in guidance] == ["restore"] and "侧门岗亭" in guidance[0]["heading"],
              "实际收到临时指引的站没有明确的停用提醒")
    assertion([row["story"] for row in media.list({})["items"]] == ["field-note"], "恢复后未回到原集合点")
    assertion(guests.reminders({})["items"] == [], "未取过临时指引的站收到了多余提醒")


def demo():
    with TemporaryDirectory(prefix="pressmesh-demo-") as name:
        flow = Session(name, int(time.time()))
        return scenario(flow, flow.add("media-room", "press"), flow.add("guest-room", "guests"))
