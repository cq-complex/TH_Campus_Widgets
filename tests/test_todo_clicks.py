import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import closing
from tempfile import TemporaryDirectory


class TodoClickTests(unittest.TestCase):
    def test_rapid_native_checkbox_events(self):
        command = "import runpy, sys; runpy.run_path(sys.argv[1], run_name='__main__')"
        result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", command, __file__],
                                env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                                capture_output=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))


def exercise_clicks():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

    from campuswidgets.data import Store
    from campuswidgets.theme_engine import text
    from campuswidgets.todo_panel import TodoPanel

    app = QApplication([])
    with TemporaryDirectory() as folder:
        store = Store(Path(folder) / "test.sqlite3")
        with closing(store.db):
            parent = store.todos.add("Parent")
            store.todos.add("First", parent)
            store.todos.add("Second", parent)
            panel = TodoPanel(store.todos, lambda key, **values: text("default", key, **values))
            panel.resize(690, 410)
            panel.show()
            app.processEvents()
            tree = panel.tree
            top = tree.topLevelItem(0)
            rows = (top, top.child(0), top.child(1))
            for index in range(120):
                item = rows[index % len(rows)]
                option = QStyleOptionViewItem()
                option.initFrom(tree)
                option.rect = tree.visualRect(tree.indexFromItem(item, 0))
                option.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
                indicator = tree.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, tree)
                before = item.checkState(0)
                QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=indicator.center())
                assert tree.topLevelItem(0) is top
                assert item.checkState(0) != before
                if item is top:
                    assert all(child.checkState(0) == top.checkState(0) for child in rows[1:])
                assert item.font(0).strikeOut() == (item.checkState(0) == Qt.CheckState.Checked)
            panel.close()


if __name__ == "__main__":
    exercise_clicks()
