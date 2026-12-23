"""Processor summary for the settings screen, on made-up topologies.

Expectations are written by hand from the runtime's placement rules, so they do not
depend on this machine.
"""

from pathlib import Path
import re
import tempfile
import unittest

from anyps3_manager import settings
from anyps3_manager.capabilities import environment_reads
from anyps3_manager.cpu_layout import describe, layout, parse_cpus
from anyps3_manager.settings_text import TEXT

SPLIT = ["ANYPS3_CACHE_SPLIT"]


class CpuLayoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def topology(self, name, lists, level="3\n"):
        root = self.base/name
        for cpu, shared in enumerate(lists):
            directory = root/f"cpu{cpu}/cache/index3"
            directory.mkdir(parents=True)
            if shared is not None:
                (directory/"shared_cpu_list").write_text(shared)
            (directory/"level").write_text(level)
        return str(root)

    def two(self):
        return self.topology("two", ["0-3,8-11\n" if cpu % 8 < 4 else "4-7,12-15\n" for cpu in range(16)])

    def test_two_domains_are_split_lowest_first(self):
        found = layout(set(range(16)), self.two())
        self.assertTrue(found["split"])
        self.assertEqual(found["critical"], {0, 1, 2, 3, 8, 9, 10, 11})
        self.assertEqual(found["compute"], {4, 5, 6, 7, 12, 13, 14, 15})
        text = describe(available=SPLIT, supported=SPLIT, root=self.base/"two", usable=set(range(16)))
        self.assertIn("2 processor cache groups with 8 threads each", text)
        self.assertIn("kept apart", text)

    def test_the_larger_domain_is_critical(self):
        root = self.topology("uneven", ["0-3\n"]*4+["4-11\n"]*8)
        found = layout(set(range(12)), root)
        self.assertEqual(found["critical"], set(range(4, 12)))
        self.assertTrue(found["split"])
        self.assertIn("4 and 8 threads", describe(available=SPLIT, root=root, usable=set(range(12))))

    def test_one_domain_needs_no_split(self):
        root = self.topology("one", ["0-7\n"]*8)
        self.assertFalse(layout(set(range(8)), root)["split"])
        self.assertIn("one processor cache group with 8 threads. No split is needed", describe(root=root, usable=set(range(8))))

    def test_too_few_cpus_on_one_side(self):
        root = self.two()
        self.assertFalse(layout({0, 1, 2, 3, 4, 5, 6}, root)["split"])
        self.assertTrue(layout({0, 1, 2, 3, 4, 5, 6, 7}, root)["split"])
        self.assertIn("too small", describe("0-6", SPLIT, SPLIT, root))

    def test_manual_list_inside_one_domain_switches_the_split_off(self):
        self.assertIn("With this list: one processor cache group with 8 threads", describe("0-3,8-11", SPLIT, SPLIT, self.two()))

    def test_unreadable_or_contradictory_topology_is_unknown(self):
        cases = {"missing": [None]*8, "text": ["x\n"]*8, "reversed": ["7-0\n"]*8, "self": ["1-7\n"]*8,
                 "overlap": ["0-3\n"]*4+["3-7\n"]*4, "empty": [""]*8}
        for name, lists in cases.items():
            with self.subTest(name):
                found = layout(set(range(8)), self.topology(name, lists))
                self.assertIsNone(found["groups"])
                self.assertFalse(found["split"])
        self.assertIsNone(layout({0}, self.topology("level2", ["0\n"], "2\n"))["groups"])
        self.assertIsNone(layout({0}, str(self.base/"absent"))["groups"])
        self.assertIn("could not be read", describe(root=str(self.base/"absent"), usable={0}))

    def test_claims_the_split_only_for_a_runtime_that_has_it(self):
        root, usable = self.two(), set(range(16))
        self.assertIn("Rebuild the game", describe("", [], SPLIT, root, usable))
        self.assertIn("does not split", describe("", [], [], root, usable))

    def test_cpu_lists(self):
        self.assertEqual(parse_cpus("0-2,5"), {0, 1, 2, 5})
        for bad in ("", "a", "1-", "-1", "3-1", "0-99999"):
            with self.assertRaises(ValueError, msg=bad):
                parse_cpus(bad)


class SettingsTextTests(unittest.TestCase):
    def test_every_setting_has_player_wording_and_nothing_else_changed(self):
        self.assertEqual(set(TEXT), set(settings.FIELDS))
        schema = settings.schema()
        for key, spec in schema.items():
            self.assertTrue(spec["label"] and spec["description"], key)
            for name in ("type", "default", "group", "scope", "env"):
                self.assertEqual(spec[name], settings.FIELDS[key][name], key)
            if spec.get("choices"):
                self.assertEqual(set(spec["choice_labels"]), set(map(str, spec["choices"])), key)
            self.assertGreaterEqual(spec["advanced"], settings.FIELDS[key]["advanced"], key)

    def test_no_resolution_is_offered_that_the_runtime_refuses(self):
        labels = settings.schema()["video.render_scale"]["choice_labels"]
        self.assertEqual(labels, {"1": "Native (720p)", "1.5": "1080p", "2": "1440p", "3": "4K (2160p)", "4": "2880p"})
        source = (Path(__file__).resolve().parents[2]/"anyps3/rsx_vk_graphics.py").read_text()
        table = re.search(r"graphics_render_scales\[\]=\{(.*?)\};", source).group(1)
        self.assertEqual(set(re.findall(r'"([^"]+)"', table)), set(labels))
        # What a build of this source publishes: every offered choice is available.
        self.assertEqual(settings.schema(environment_reads(source))["video.render_scale"]["unavailable_choices"], [])


if __name__ == "__main__":
    unittest.main()
