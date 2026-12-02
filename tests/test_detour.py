"""改线临时指引、恢复与提醒在中心与记者站两侧的行为。"""

from support import RelayCase


class DetourTests(RelayCase):
    def setUp(self):
        super().setUp()
        self.flow.setup(self.press, self.guests)
        self.put("field-note", "原定集合指引：中心广场北门", audience=("press", "guests"))
        self.put("alt-guide", "临时集合指引：西侧临时入口", audience=("press", "guests"))
        self.flow.pull(self.press)
        self.flow.pull(self.guests)

    def detour(self, **changes):
        value = {"detour": "detour-one", "session": "field-visit", "base": "field-note",
                 "temporary": "alt-guide", "point": "西侧临时入口",
                 "starts": self.clock.now, "ends": self.clock.now + 60, "resume": "original"}
        return value | changes

    def open(self, **changes):
        return self.flow.ask("editor", "open-detour", self.detour(**changes))

    def restore(self, **changes):
        return self.flow.ask("reviewer", "restore-detour", {"detour": "detour-one", "mode": "original"} | changes)

    def shelf(self, edge=None):
        return (edge or self.press).list({})["items"]

    def reminders(self, edge=None):
        return (edge or self.press).reminders({})["items"]

    def test_active_detour_replaces_original_without_parallel_guidance(self):
        self.assertEqual(self.open()["state"], "active")
        self.flow.pull(self.press)
        self.assertEqual([row["story"] for row in self.shelf()], ["alt-guide"])
        self.assertEqual([row["story"] for row in self.reminders()], [])
        with self.assertRaises(Exception):
            self.read("field-note")

    def test_restore_notifies_station_that_received_temporary_guidance(self):
        self.open()
        self.flow.pull(self.press)
        self.assertEqual(self.restore()["state"], "restored")
        self.flow.pull(self.press)
        self.assertEqual([row["story"] for row in self.shelf()], ["field-note"])
        told = self.reminders()
        self.assertEqual([row["kind"] for row in told], ["restore"])
        self.assertIn("西侧临时入口", told[0]["heading"])
        self.assertEqual(told[0]["story"], "alt-guide")
        self.assertEqual(self.read("field-note")["body"], "原定集合指引：中心广场北门")

    def test_station_without_any_guidance_only_gets_current_route(self):
        self.flow.ask("reviewer", "unsubscribe", {"desk": self.guests.code,
                                                  "session": "field-visit", "reason": "未参加"})
        self.open()
        self.flow.pull(self.guests)
        self.assertEqual(self.shelf(edge=self.guests), [])
        self.assertEqual(self.reminders(edge=self.guests), [])
        self.restore()
        self.flow.pull(self.guests)
        self.assertEqual(self.shelf(edge=self.guests), [])
        self.assertEqual(self.reminders(edge=self.guests), [])

    def test_follow_up_after_permission_lost_does_not_send_new_location(self):
        self.open()
        self.flow.pull(self.press)
        self.flow.ask("reviewer", "unsubscribe", {"desk": self.press.code,
                                                  "session": "field-visit", "reason": "许可结束"})
        self.restore()
        self.flow.pull(self.press)
        self.assertEqual(self.shelf(), [])
        told = self.reminders()
        self.assertEqual([row["kind"] for row in told], ["expired"])
        self.assertNotIn("原定集合指引", str(told))
        self.assertNotIn("中心广场北门", str(told))

    def test_late_packet_cannot_restore_old_temporary_point(self):
        self.open()
        early = self.flow.hub.send(self.press.request())
        self.restore()
        self.flow.pull(self.press)
        with self.error("packet_order"):
            self.press.apply(early)
        self.assertEqual([row["story"] for row in self.shelf()], ["field-note"])

    def test_expired_temporary_guidance_stops_at_its_own_deadline(self):
        self.open(ends=self.clock.now + 10)
        self.flow.pull(self.press)
        self.assertEqual([row["story"] for row in self.shelf()], ["alt-guide"])
        self.clock.now += 9
        self.assertEqual([row["story"] for row in self.shelf()], ["alt-guide"])
        self.clock.now += 1
        self.assertEqual([row["story"] for row in self.shelf()], ["field-note"])
        self.flow.pull(self.press)
        self.assertEqual([row["story"] for row in self.shelf()], ["field-note"])

    def test_replaceable_original_returns_only_when_center_allowed_continuation(self):
        self.open(resume="hold")
        self.flow.pull(self.press)
        self.restore(mode="original")
        self.flow.pull(self.press)
        self.assertEqual(self.shelf(), [])
        self.assertEqual([row["kind"] for row in self.reminders()], ["expired"])

    def test_pending_detour_tells_station_to_wait_without_choosing_local_point(self):
        self.open(starts=self.clock.now + 20)
        self.flow.pull(self.press)
        self.assertEqual(self.shelf(), [])
        self.assertEqual([row["kind"] for row in self.reminders()], ["awaiting"])
        self.assertIn("等待新的有效指引", self.reminders()[0]["heading"])

    def test_ordinary_briefings_still_publish_while_other_session_detours(self):
        self.flow.ask("editor", "create-session", {"session": "second-visit", "title": "第二场"})
        self.flow.ask("reviewer", "subscribe", {"desk": self.press.code, "session": "second-visit",
                                                "starts": self.clock.now, "ends": self.clock.now + 900})
        value = {"story": "plain", "session": "second-visit", "title": "普通简报",
                 "body": "无关改线", "audiences": ["press"], "embargo": self.clock.now}
        self.flow.ask("editor", "draft", value)
        self.flow.ask("reviewer", "review", {"story": "plain", "revision": 1, "accept": True})
        self.open()
        self.flow.pull(self.press)
        self.assertEqual(sorted(row["story"] for row in self.shelf()), ["alt-guide", "plain"])


class RecoveryTests(DetourTests):
    def test_station_that_never_pulled_temporary_gets_no_restore_reminder(self):
        self.open()
        self.restore()
        self.flow.pull(self.press)
        self.assertEqual([row["story"] for row in self.shelf()], ["field-note"])
        self.assertEqual(self.reminders(), [])

    def test_active_package_lost_permission_cannot_be_resumed_elsewhere(self):
        self.open()
        self.flow.pull(self.press)
        self.flow.ask("reviewer", "unsubscribe", {"desk": self.press.code,
                                                  "session": "field-visit", "reason": "临时中止"})
        self.flow.pull(self.press)
        self.assertEqual(self.shelf(), [])
        self.assertIn("已停用", " ".join(row["heading"] for row in self.reminders()))

    def test_later_approved_arrangement_replaces_temporary_route(self):
        self.put("later-guide", "后续安排：南门集合", audience=("press", "guests"))
        self.open()
        self.flow.pull(self.press)
        self.flow.ask("reviewer", "restore-detour",
                      {"detour": "detour-one", "mode": "later", "story": "later-guide"})
        self.flow.pull(self.press)
        self.assertEqual(len(self.shelf()), 1)
        self.assertEqual(self.read("later-guide")["body"], "后续安排：南门集合")
        self.assertEqual([row["kind"] for row in self.reminders()], ["restore"])
