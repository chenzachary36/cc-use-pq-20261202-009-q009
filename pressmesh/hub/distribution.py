"""把当前有效指引投影为记者站专属的有序变更并发出改线提醒。"""

from ..format import canonical, hash_of, parse
from . import editorial, registry, routing


def append_event(db, at, node, payload):
    code, epoch = node["code"], node["epoch"]
    stream = registry.channel(db, code, epoch)
    sequence = stream["tip"] + 1
    packet = {"sequence": sequence, "previous": stream["head"], "content": hash_of(payload)}
    checksum = hash_of(packet)
    db.execute("INSERT INTO queue VALUES(?,?,?,?,?)", (code, epoch, sequence, checksum,
                                                        canonical({"link": packet, "item": payload})))
    db.execute("UPDATE channels SET tip=?,head=? WHERE desk=? AND epoch=?", (sequence, checksum, code, epoch))
    return sequence


def notice(db, at, node, detour, reason, audit):
    sequence = db.execute(
        "SELECT event FROM detour_notices WHERE detour=? AND desk=? AND kind=?",
        (detour["code"], node["code"], reason),
    ).fetchone()
    if sequence:
        return 0
    heading = heading_for(detour, reason)
    payload = {"kind": "notice", "session": detour["session"], "story": detour["temporary"],
               "guide": detour["code"], "reason": reason, "at": detour["closed"] or 0, "heading": heading}
    position = append_event(db, at, node, payload)
    db.execute("INSERT INTO detour_notices VALUES(?,?,?,?)", (detour["code"], node["code"], reason, position))
    audit.append(db, at, "scheduler", "guidance_noticed", node["code"],
                 {"detour": detour["code"], "reason": reason, "sequence": position})
    return 1


def heading_for(detour, reason):
    label = detour["point"]
    if reason == "restore":
        return "临时集合点（%s）已停用，场地已按原指引恢复。" % label
    if reason == "expired":
        return "临时集合点（%s）已停用，请按站内当下有效的指引行动。" % label
    return "场地正在按后续安排改线，请等待新的有效指引，勿依本机旧包自行选择地点。"


def notices(db, at, node, audit):
    """只回告实际收到过临时指引的站；未取过安排的站仅取得当下指引。"""
    count = 0
    for row in db.execute(
            """SELECT d.*,n.event AS detour_event FROM detour_notices n JOIN detours d ON d.code=n.detour
               WHERE n.desk=? AND n.kind='detour' ORDER BY d.opened""", (node["code"],)).fetchall():
        if not received(db, node, row["detour_event"]):
            continue
        base = editorial.story(db, row["base"])
        if row["state"] == "restored":
            allowed = routing.resumable(row, base, node, at, db) is not None
            reason = "restore" if allowed else "expired"
        elif row["state"] == "expired":
            reason = "expired"
        else:
            reason = "expired" if not routing.authorized(db, node, editorial.story(db, row["temporary"]), at) else None
            if reason is None:
                continue
        count += notice(db, at, node, row, reason, audit)
    for row in db.execute(
            """SELECT * FROM detours WHERE session=? AND opened<=? AND (
               state='pending' OR (state='active' AND EXISTS(
                   SELECT 1 FROM detour_notices n WHERE n.detour=detours.code
                   AND n.desk=? AND n.kind='awaiting')))""", (node["_session"], at, node["code"])).fetchall():
        recorded = db.execute("SELECT 1 FROM detour_notices WHERE detour=? AND desk=? AND kind='awaiting'",
                              (row["code"], node["code"])).fetchone()
        if row["state"] == "active":
            if not recorded:
                continue
            if db.execute("SELECT 1 FROM detour_notices WHERE detour=? AND desk=? AND kind='detour'",
                          (row["code"], node["code"])).fetchone():
                db.execute("DELETE FROM detour_notices WHERE detour=? AND desk=? AND kind='awaiting'",
                           (row["code"], node["code"]))
                continue
        if not recorded:
            count += notice(db, at, node, row, "awaiting", audit)
    return count


def received(db, node, sequence):
    """本站的持久确认水位已越过临时指引所在的序号。"""
    return db.execute(
        "SELECT 1 FROM acknowledgements WHERE desk=? AND epoch=? AND through>=?",
        (node["code"], node["epoch"], sequence)).fetchone() is not None


def diff(db, at, node, audit, sessions):
    target = routing.routes(db, node, at, sessions) if node["active"] else {}
    saved = {row["story"]: row for row in db.execute("SELECT * FROM projection WHERE desk=?", (node["code"],))}
    updates = notices(db, at, node, audit)
    for code in sorted(target.keys() | saved.keys()):
        old, item = saved.get(code), target.get(code)
        wanted = item["expires"] if item else hide_expiry(db, node, code, at)
        if item and (not old or not old["visible"] or old["revision"] != item["revision"]
                     or old["until"] != wanted or (old["event"] and payload_kind(db, node, old["event"]) == "hide")):
            payload = item_body(item)
        elif old and old["visible"] and not item:
            payload = {"kind": "hide", "story": code, "revision": old["revision"]}
            if wanted:
                payload["expires"] = wanted
        else:
            continue
        position = append_event(db, at, node, payload)
        if payload["kind"] == "detour":
            recorded = db.execute("SELECT 1 FROM detour_notices WHERE detour=? AND desk=? AND kind='detour'",
                                  (payload["guide"], node["code"])).fetchone()
            if not recorded:
                db.execute("INSERT INTO detour_notices VALUES(?,?,?,?)",
                           (payload["guide"], node["code"], "detour", position))
        db.execute(
            """INSERT INTO projection VALUES(?,?,?,?,?,?) ON CONFLICT(desk,story) DO UPDATE SET
               revision=excluded.revision,visible=excluded.visible,event=excluded.event,until=excluded.until""",
            (node["code"], code, payload.get("revision", item["revision"] if item else old["revision"]),
             int(item is not None), position, wanted),
        )
        updates += 1
    return updates


def payload_kind(db, node, sequence):
    row = db.execute("SELECT event FROM queue WHERE desk=? AND epoch=? AND seq=?",
                     (node["code"], node["epoch"], sequence)).fetchone()
    return parse(row["event"])["item"]["kind"] if row else None


def hide_expiry(db, node, code, at):
    """改线期间暂时盖住的点，在改线结束前不得在选择中重新出现。"""
    row = db.execute(
        """SELECT ends FROM detours WHERE session=? AND base=? AND state IN ('pending','active')
           AND ends>? ORDER BY opened DESC LIMIT 1""", (node["_session"], code, at)).fetchone()
    return row["ends"] if row else 0


def item_body(item):
    if item["kind"] == "detour":
        return {"kind": "detour", "session": item["session"], "story": item["story"], "guide": item["guide"],
                "title": item["title"], "body": item["body"], "revision": item["revision"],
                "released": item["released"], "until": item["until"], "expires": item["expires"], "resume": item["restorable"]}
    return {"kind": "show", "story": item["story"], "revision": item["revision"], "session": item["session"],
            "title": item["title"], "body": item["body"], "released": item["released"],
            "until": item["until"], "expires": item["expires"]}


def advance(db, at, audit, desk=None):
    activated = editorial.activate(db, at, audit)
    settled = editorial.settle(db, at, audit)
    total = 0
    places = db.execute("SELECT * FROM desks ORDER BY code") if desk is None else \
        db.execute("SELECT * FROM desks WHERE code=?", (desk,))
    for row in places:
        sessions = [place["code"] for place in db.execute("SELECT code FROM sessions ORDER BY code").fetchall()]
        if not sessions:
            continue
        node = dict(row) | {"_session": sessions[0]}
        count = diff(db, at, node, audit, sessions)
        if count:
            total += count
            audit.append(db, at, "scheduler", "stream_advanced", row["code"],
                         {"events": count, "epoch": row["epoch"]})
    return {"revisions": activated, "settled": settled, "events": total}


def visible_event(db, node, item, sequence):
    if item["kind"] in {"hide", "notice"}:
        return item
    latest = db.execute("SELECT visible,event FROM projection WHERE desk=? AND story=?",
                        (node["code"], item["story"])).fetchone()
    if latest and latest["visible"] and latest["event"] == sequence:
        return item
    return None
