"""由场次负责人办理可结束的改线，由中心复核并明确恢复去向。"""

from ..format import fail, fields, hidden, ident, number, text
from . import agenda, editorial
from .registry import require


def save(db, code):
    row = db.execute("SELECT * FROM detours WHERE code=?", (ident(code, "改线"),)).fetchone()
    if not row:
        hidden()
    return row


def opening(db, person, at, raw, audit):
    """负责该场次的人办理一次有起止时刻的改线。"""
    require(person, "editor")
    fields(raw, ("detour", "session", "base", "temporary", "point", "starts", "ends"), ("resume",))
    place = agenda.active_session(db, raw["session"])
    if place["owner"] != person.code:
        fail("forbidden", "只能由该场次负责人办理改线")
    code = ident(raw["detour"], "改线")
    if db.execute("SELECT 1 FROM detours WHERE code=?", (code,)).fetchone():
        fail("detour_exists", "该改线编号已经登记")
    base = editorial.story(db, raw["base"])
    temporary = editorial.story(db, raw["temporary"])
    if base["session"] != place["code"] or temporary["session"] != place["code"]:
        fail("session", "改线指引须属于同一场次")
    if base["code"] != temporary["code"] and base["live"] is None:
        fail("detour_base", "原指引尚未生效")
    if base["code"] == temporary["code"]:
        fail("detour_base", "原指引与临时指引须为不同简报")
    if temporary["state"] == "retracted":
        fail("detour_story", "临时指引已撤回")
    current = editorial.revision(db, temporary["code"], temporary["revision"])
    if current is None or current["state"] != "approved":
        fail("detour_story", "临时指引须先经复核批准")
    starts = number(raw["starts"], "改线开始", at, at + 30 * 86400)
    ends = number(raw["ends"], "改线结束", starts + 1, starts + 30 * 86400)
    if current["embargo"] > starts:
        fail("detour_story", "临时指引在改线开始时尚不可刊发")
    resume = raw.get("resume", "original")
    if resume not in {"original", "hold"}:
        fail("choice", "接续去向无效")
    point = text(raw["point"], "集合点标签", 120)
    db.execute(
        """INSERT INTO detours(code,session,base,temporary,point,starts,ends,resume,state,opened)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (code, place["code"], base["code"], temporary["code"], point, starts, ends, resume,
         "pending" if starts > at else "active", at),
    )
    if starts <= at:
        editorial.mark_live(db, temporary["code"], at, audit)
    audit.append(db, at, person.code, "detour_opened", code,
                 {"session": place["code"], "base": base["code"], "temporary": temporary["code"],
                  "starts": starts, "ends": ends, "resume": resume})
    return {"detour": code, "state": "pending" if starts > at else "active",
            "starts": starts, "ends": ends}


def restoring(db, person, at, raw, audit):
    """中心复核后明确何时恢复原指引或采用后续已批准的安排。"""
    require(person, "reviewer")
    fields(raw, ("detour", "mode"), ("story", "at"))
    row = save(db, raw["detour"])
    if row["state"] in {"restored", "expired"}:
        return {"detour": row["code"], "state": row["state"], "changed": False}
    place = agenda.active_session(db, row["session"])
    mode = raw["mode"]
    if mode not in {"original", "later"}:
        fail("choice", "恢复去向无效")
    if mode == "original":
        if "story" in raw:
            fail("fields", "恢复原指引不接受其他简报")
        base = editorial.story(db, row["base"])
        if row["resume"] == "original" and (base["state"] == "retracted" or base["live"] is None):
            fail("detour_base", "原指引已不可接续")
        target = base["code"]
    else:
        if "story" not in raw:
            fail("fields", "采用后续安排须指明已批准的简报")
        later = editorial.story(db, raw["story"])
        if later["session"] != place["code"]:
            fail("session", "后续安排须属于同一场次")
        current = editorial.revision(db, later["code"], later["revision"])
        if current is None or current["state"] != "approved" or current["embargo"] > at:
            fail("detour_story", "后续安排须是已批准且可刊发的版本")
        target = later["code"]
    when = number(raw.get("at", at), "恢复时刻", at, at + 30 * 86400)
    state = "restored" if when <= at else "active"
    db.execute(
        "UPDATE detours SET state=?,restore_mode=?,restore_story=?,restore_at=? WHERE code=?",
        (state, mode, target, when, row["code"]),
    )
    audit.append(db, at, person.code, "detour_restored", row["code"],
                 {"mode": mode, "story": target, "at": when})
    return {"detour": row["code"], "state": state, "mode": mode, "story": target, "at": when, "changed": True}


def terminated(db, person, at, raw, audit):
    """现场在到期前主动终止一次改线。"""
    require(person, "reviewer")
    fields(raw, ("detour", "reason"))
    row = save(db, raw["detour"])
    if row["state"] in {"restored", "expired"}:
        return {"detour": row["code"], "state": row["state"], "changed": False}
    reason = text(raw["reason"], "终止原因")
    mode = "original" if row["resume"] == "original" else "later"
    target = editorial.story(db, row["base"])["code"] if mode == "original" else None
    db.execute(
        "UPDATE detours SET state='restored',restore_mode=?,restore_story=?,restore_at=?,reason=? WHERE code=?",
        (mode, target, at, reason, row["code"]),
    )
    audit.append(db, at, person.code, "detour_terminated", row["code"], {"reason": reason})
    return {"detour": row["code"], "state": "restored", "changed": True}


def listing(db, person, at, raw, audit):
    fields(raw, ("session",), ("after", "limit"))
    place = agenda.session(db, raw["session"])
    cursor = ident(raw["after"]) if "after" in raw else ""
    size = number(raw.get("limit", 25), "页长", 1, 65)
    rows = db.execute(
        "SELECT * FROM detours WHERE session=? AND code>? ORDER BY code LIMIT ?",
        (place["code"], cursor, size + 1),
    ).fetchall()
    return {"items": [dict(row) for row in rows[:size]],
            "next": rows[size - 1]["code"] if len(rows) > size else None}
