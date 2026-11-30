import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import closing
from datetime import datetime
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
    from campuswidgets.todo_panel import TodoOverlayList, TodoPanel

    app = QApplication([])
    with TemporaryDirectory() as folder:
        store = Store(Path(folder) / "test.sqlite3")
        with closing(store.db):
            parent = store.todos.add("Parent")
            first = store.todos.add("First", parent)
            second = store.todos.add("Second", parent)
            panel = TodoPanel(store.todos, lambda key, **values: text("default", key, **values))
            overlay = TodoOverlayList()
            hide_immediately = False
            overlay.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                   | Qt.WindowType.WindowStaysOnTopHint)
            overlay.update_rows(store.todos.preview())
            overlay.checked.connect(panel.set_completion, Qt.ConnectionType.QueuedConnection)

            def update_overlay():
                overlay.update_rows(store.todos.preview(now=datetime.now(), hide_after=0 if hide_immediately else None))

            panel.changed.connect(update_overlay)
            panel.resize(690, 410)
            panel.show()
            overlay.show()
            app.processEvents()
            for tree, counterpart in ((panel.tree, overlay), (overlay, panel.tree)):
                top = tree.topLevelItem(0)
                rows = (top, top.child(0), top.child(1))
                for index in range(120):
                    item = rows[index % len(rows)]
                    option = QStyleOptionViewItem()
                    option.initFrom(tree)
                    option.rect = tree.visualRect(tree.indexFromItem(item, 0))
                    option.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
                    indicator = tree.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, tree)
                    assert indicator.width() >= 16
                    assert option.rect.height() >= indicator.height() + 4
                    before = item.checkState(0)
                    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=indicator.center())
                    app.processEvents()
                    assert tree.topLevelItem(0) is top
                    assert item.checkState(0) != before
                    if item is top:
                        assert all(child.checkState(0) == top.checkState(0) for child in rows[1:])
                    stamps = {row["id"]: bool(row["completed_at"]) for row in store.todos.rows()}
                    other_top = counterpart.topLevelItem(0)
                    other_rows = (other_top, other_top.child(0), other_top.child(1))
                    for key, local, remote in zip((parent, first, second), rows, other_rows):
                        assert local.checkState(0) == remote.checkState(0)
                        assert local.font(0).strikeOut() == remote.font(0).strikeOut() == stamps[key]
            panel.set_completion(parent, False)
            hide_immediately = True
            top = overlay.topLevelItem(0)
            option = QStyleOptionViewItem()
            option.initFrom(overlay)
            option.rect = overlay.visualRect(overlay.indexFromItem(top, 0))
            option.features |= QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
            indicator = overlay.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, overlay)
            QTest.mouseClick(overlay.viewport(), Qt.MouseButton.LeftButton, pos=indicator.center())
            app.processEvents()
            assert overlay.topLevelItemCount() == 0
            assert panel.tree.topLevelItem(0).checkState(0) == Qt.CheckState.Checked
            assert len(store.todos.rows()) == 3
            panel.set_completion(parent, False)
            assert overlay.topLevelItemCount() == 1
            overlay.close()
            panel.close()


if __name__ == "__main__":
    exercise_clicks()
