"""Unit tests for worker placement (hub spawn --layout)."""
import importlib.machinery
import importlib.util
import os
import unittest

HUB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "hub")
_loader = importlib.machinery.SourceFileLoader("hub_cli", HUB)
_spec = importlib.util.spec_from_loader("hub_cli", _loader)
hub = importlib.util.module_from_spec(_spec)
_loader.exec_module(hub)

SUP, TAB = "w1:p1", "w1:t1"


def w(pane, created, tab=TAB):
    return {"pane_id": pane, "tab_id": tab, "created": created}


class TestPlacement(unittest.TestCase):
    def place(self, workers, layout="auto", max_splits=2, direction="auto"):
        return hub.choose_placement(layout, max_splits, SUP, TAB, workers, direction)

    def test_first_worker_splits_supervisor_right(self):
        self.assertEqual(self.place([]), ("split", SUP, "right"))

    def test_second_worker_stacks_down(self):
        self.assertEqual(self.place([w("w1:p2", 1)]), ("split", "w1:p2", "down"))

    def test_third_worker_goes_to_tab(self):
        self.assertEqual(self.place([w("w1:p2", 1), w("w1:p3", 2)]), ("tab", None, None))

    def test_closed_split_frees_a_slot(self):
        # only live split workers are passed in: one closed → back to splitting
        self.assertEqual(self.place([w("w1:p3", 2)]), ("split", "w1:p3", "down"))

    def test_workers_in_other_tabs_do_not_count(self):
        self.assertEqual(self.place([w("w1:p2", 1), w("w1:p9", 2, tab="w1:t2")]),
                         ("split", "w1:p2", "down"))

    def test_max_splits_configurable(self):
        self.assertEqual(self.place([w("w1:p2", 1)], max_splits=1), ("tab", None, None))
        self.assertEqual(self.place([w("w1:p2", 1), w("w1:p3", 2)], max_splits=3),
                         ("split", "w1:p3", "down"))

    def test_split_layout_never_tabs(self):
        self.assertEqual(self.place([w("w1:p2", 1), w("w1:p3", 2)], layout="split"),
                         ("split", "w1:p3", "down"))

    def test_tab_layout_always_tabs(self):
        self.assertEqual(self.place([], layout="tab"), ("tab", None, None))

    def test_explicit_direction_splits_supervisor(self):
        self.assertEqual(self.place([w("w1:p2", 1), w("w1:p3", 2)], direction="down"),
                         ("split", SUP, "down"))


if __name__ == "__main__":
    unittest.main()
