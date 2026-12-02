"""决定任一记者站在此刻应看到的唯一有效指引与改线提醒。"""

from ..format import parse
from . import editorial


def authorized(db, node, story, at):
    """本站仍持有该场次的有效接收许可且接收组相符。"""
    if story["state"] == "retracted" or story["live"] is None:
        return None
    record = db.execute(
        """SELECT p.ends FROM subscriptions p JOIN sessions e ON e.code=p.session
           WHERE p.desk=? AND p.session=? AND p.starts<=? AND p.ends>? AND p.withdrawn IS NULL
             AND e.state='open'""", (node["code"], story["session"], at, at),
    ).fetchone()
    if not record or not node["active"]:
        return None
    revision = editorial.revision(db, story["code"], story["live"])
    if not revision or node["audience"] not in parse(revision["audiences"]):
        return None
    return record["ends"]


def resumable(detour, base, node, at, db):
    """原指引仍在本站许可内，且中心此前已允许按它接续。"""
    if detour["resume"] != "original" or not node["active"]:
        return None
    return authorized(db, node, base, at)


def detour_payload(db, detour, node, at):
    temporary = editorial.story(db, detour["temporary"])
    ends = authorized(db, node, temporary, at)
    if ends is None:
        return None
    revision = editorial.revision(db, temporary["code"], temporary["live"])
    base = editorial.story(db, detour["base"])
    return {"kind": "detour", "story": temporary["code"], "session": temporary["session"],
            "guide": detour["code"], "released": revision["embargo"], "expires": min(ends, detour["ends"]),
            "title": revision["title"], "body": revision["body"], "revision": temporary["live"],
            "until": min(ends, detour["ends"]),
            "restorable": resumable(detour, base, node, at, db) is not None}


def routes(db, node, at, sessions):
    """本站此刻在各场次的有效指引；改线期间不会与原指引并列。"""
    place = {}
    for session in sessions:
        place.update(one(db, dict(node) | {"_session": session}, at))
    return place


def one(db, node, at):
    place = ordinary(db, node, at)
    for detour in db.execute(
            "SELECT * FROM detours WHERE session=? AND state IN ('pending','active','restored','expired')"
            " ORDER BY opened DESC", (node["_session"],)).fetchall():
        place.pop(detour["temporary"], None)
        if detour["state"] == "pending":
            place.pop(detour["base"], None)
            continue
        if detour["state"] != "active":
            if detour["state"] in {"restored", "expired"} and (
                    detour["resume"] != "original" or detour["restore_mode"] == "later"):
                place.pop(detour["base"], None)
            if detour["state"] in {"restored", "expired"} and detour["restore_mode"] == "later":
                place.pop(detour["restore_story"], None)
                later = editorial.story(db, detour["restore_story"])
                ends = authorized(db, node, later, at)
                if ends is not None:
                    revision = editorial.revision(db, later["code"], later["live"])
                    place[later["code"]] = {
                        "kind": "show", "story": later["code"], "revision": later["live"],
                        "session": later["session"], "title": revision["title"], "body": revision["body"],
                        "released": revision["embargo"], "until": ends, "expires": ends}
            continue
        place.pop(detour["base"], None)
        if not detour["starts"] <= at < detour["ends"]:
            continue
        shown = detour_payload(db, detour, node, at)
        if shown is not None:
            place[shown["story"]] = shown
    return place


def ordinary(db, node, at):
    rows = db.execute(
        """SELECT s.code,v.title,v.body,v.embargo FROM sessions e
           JOIN stories s ON s.session=e.code JOIN revisions v ON v.story=s.code AND v.revision=s.live
           WHERE e.state='open' AND s.state='live' AND s.session=?""", (node["_session"],),
    ).fetchall()
    place = {}
    for row in rows:
        story = editorial.story(db, row["code"])
        ends = authorized(db, node, story, at)
        if ends is None:
            continue
        place[row["code"]] = {"kind": "show", "story": row["code"], "revision": story["live"],
                              "session": story["session"], "title": row["title"], "body": row["body"],
                              "released": row["embargo"], "until": ends, "expires": ends}
    return place
