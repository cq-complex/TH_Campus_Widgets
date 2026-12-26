"""Local companion resource library: import, migrate, tune and export pet assets."""

from pathlib import Path
import shutil
import threading

from PySide6.QtCore import QEvent, QRectF, QSignalBlocker, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressDialog,
    QPushButton, QScrollArea, QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
    QApplication,
)

from .search_choice import SearchChoice
from .interface_copy import exec_window_dialog
from .pet_assets import ACTIONS, ACTION_OFFSET, ACTION_SCALE, BUBBLE_GAP_DEFAULT, BUBBLE_GAP_RANGE, pet_skins, promotion_fallbacks
from .pet_store import redirected
from .pet_window import DRAW_SCALE, visible_frame_rows
from .pet_cache import ConversionError, build_skin, find_ffmpeg
from .theme_engine import ENGINE

ACTION_LABELS = {"relax": "待机", "move": "行走", "run": "奔跑", "sit": "坐下", "sleep": "睡眠",
                 "interact": "互动", "special": "特殊动作"}
ORIGINS = {"package": "独立资源包", "builtin_migrated": "内置迁移", "imported": "本地导入"}
STATUS_LABELS = {"new": "新增", "update": "更新", "duplicate": "重复", "invalid": "无法识别"}
STAGES = {"scan": "分析透明区", "encode": "编码动画", "reuse": "复用缓存"}
def associated_character(game, character, display=None):
    if display is not None and "related_theme" in display:
        theme_id = display["related_theme"]
        theme = ENGINE.themes.get(theme_id) if isinstance(theme_id, str) else None
    else:
        theme = ENGINE.themes.get(character)
        if theme is not None and theme.game != game:
            theme = None
    return theme.name if theme is not None else ""


def human_size(value):
    for unit, limit in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if value >= limit:
            return f"{value / limit:.1f} {unit}"
    return f"{value} B"


class ConvertWorker(QThread):
    """Convert queued skin folders on a worker thread so the UI stays responsive."""

    stage = Signal(str, str)
    completion = Signal(str, bool, str)

    def __init__(self, jobs, ffmpeg, parent=None):
        super().__init__(parent)
        self.jobs = list(jobs)
        self.ffmpeg = ffmpeg
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def run(self):
        for label, folder, anchor in self.jobs:
            if self.cancelled.is_set():
                return
            try:
                build_skin(Path(folder), self.ffmpeg, cancel=self.cancelled, anchor_source=anchor,
                           on_stage=lambda stage, _count, label=label:
                           self.stage.emit(label, STAGES.get(stage, stage)))
            except (ConversionError, OSError, ValueError) as error:
                self.completion.emit(label, False, str(error))
            else:
                self.completion.emit(label, True, "")


class ImportPreviewDialog(QDialog):
    """Preview what a user-selected folder would add, change or leave untouched."""

    def __init__(self, owner, source, game, character):
        super().__init__(owner)
        self.owner = owner
        self.source = Path(source)
        self.setWindowTitle("导入桌宠素材")
        outer = QVBoxLayout(self)
        form = QFormLayout()
        self.game_field = QLineEdit(game)
        self.character_field = QLineEdit(character)
        self.character_name = QLineEdit()
        form.addRow("游戏标识", self.game_field)
        form.addRow("角色标识", self.character_field)
        self.character_name.setReadOnly(True)
        form.addRow("关联角色", self.character_name)
        outer.addLayout(form)
        self.note = QLabel("只有勾选的条目会被导入。已有素材不会被覆盖，除非勾选“更新”。")
        self.note.setWordWrap(True)
        outer.addWidget(self.note)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("选择", "资源", "皮肤名称", "状态", "说明"))
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 48)
        self.table.setColumnWidth(1, 220)
        self.table.setColumnWidth(2, 130)
        self.table.setColumnWidth(3, 72)
        outer.addWidget(self.table, 1)
        self.summary = QLabel("")
        outer.addWidget(self.summary)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("导入所选")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.resize(640, 420)
        self.items = []
        self.rescan()
        self.game_field.editingFinished.connect(self.rescan)
        self.character_field.editingFinished.connect(self.rescan)

    def rescan(self):
        for row in range(self.table.rowCount()):
            self.table.removeRow(0)
        self.game_field.setText(self.game_field.text().strip().lower())
        self.character_field.setText(self.character_field.text().strip().lower())
        self.character_name.setText(associated_character(self.game_field.text(), self.character_field.text())
                                    or "未识别")
        try:
            self.items = self.owner.store.inspect_import(
                self.source, game=self.game_field.text(), character=self.character_field.text(),
                existing_skins=self.owner.pet.skins)
        except (OSError, ValueError) as error:
            self.summary.setText(f"无法读取所选文件夹：{error}")
            self.items = []
            return
        if not self.items:
            self.summary.setText("所选文件夹中没有符合 pet/<形态>/<服装>/ 结构的素材。")
            return
        counts = {}
        for index, item in enumerate(self.items):
            self.table.insertRow(index)
            box = QCheckBox()
            box.setChecked(item.status != "duplicate" and item.importable)
            box.setEnabled(item.importable and item.status != "duplicate")
            holder = QWidget()
            layout = QHBoxLayout(holder)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(box)
            self.table.setCellWidget(index, 0, holder)
            self.table.setItem(index, 1, QTableWidgetItem(f"{item.label}\n{item.form}/{item.skin}"))
            previous = self.owner.store.scan().get(item.key)
            name = QLineEdit(item.outfit or (previous.outfit if previous else item.skin))
            name.setEnabled(box.isEnabled())
            self.table.setCellWidget(index, 2, name)
            self.table.setItem(index, 3, QTableWidgetItem(STATUS_LABELS.get(item.status, item.status)))
            notes = list(item.reasons)
            if item.unrecognized:
                notes.append("忽略文件：" + "、".join(item.unrecognized))
            self.table.setItem(index, 4, QTableWidgetItem("；".join(notes) or "可导入"))
            counts[item.status] = counts.get(item.status, 0) + 1
        self.counts = counts
        self.checks = [self.table.cellWidget(row, 0).findChild(QCheckBox) for row in range(self.table.rowCount())]
        self.summary.setText("发现 {total} 套服装：新增 {new}、更新 {update}、重复 {duplicate}、无效 {invalid}。".format(
            total=len(self.items), new=counts.get("new", 0), update=counts.get("update", 0),
            duplicate=counts.get("duplicate", 0), invalid=counts.get("invalid", 0)))

    def chosen(self):
        chosen = []
        for row, (item, box) in enumerate(zip(self.items, getattr(self, "checks", []))):
            if box.isChecked():
                item.outfit = self.table.cellWidget(row, 2).text().strip() or item.skin
                chosen.append(item)
        return chosen

    def accept(self):
        items = self.chosen()
        if not items:
            QMessageBox.information(self, "桌宠素材", "请至少勾选一套可导入的素材。")
            return
        updates = [item.label for item in items if item.status == "update"]
        if updates:
            answer = QMessageBox.question(
                self, "确认覆盖已有素材",
                "以下服装已存在，导入会覆盖本地版本（用户微调会保留）：\n" + "\n".join(updates),
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Ok:
                return
        if not (self.game_field.text() and self.character_field.text()):
            QMessageBox.warning(self, "桌宠素材", "游戏与角色标识不能为空。")
            return
        super().accept()


class PetResourcesDialog(QDialog):
    """Manage packaged and locally imported companion resources."""

    resources_changed = Signal()

    def __init__(self, pet, parent=None):
        super().__init__(parent)
        self.pet = pet
        self.store = pet.store
        self.worker = None
        self.jobs = {}
        self.records = []
        self.loading_tuning = False
        self.preview_key = None
        self.preview_reader = None
        self.preview_path = None
        self.preview_index = 1
        self.setWindowTitle("桌宠资源管理")
        outer = QVBoxLayout(self)
        if self.store is None:
            outer.addWidget(QLabel("当前实例未启用本地桌宠资源库。"))
            outer.addWidget(QDialogButtonBox(QDialogButtonBox.StandardButton.Close))
            return
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        self.tabs.addTab(self.build_library(), "本地资源库")
        self.tabs.addTab(self.build_tuning(), "素材微调")
        self.header = QLabel()
        self.header.setWordWrap(True)
        outer.insertWidget(0, self.header)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        area = self.screen().availableGeometry()
        self.resize(min(1100, area.width() - 48), min(760, area.height() - 70))
        self.setSizeGripEnabled(True)
        self.refresh()

    # ------------------------------------------------------------------ library
    def build_library(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        bar = QHBoxLayout()
        for label, callback in (("导入素材…", self.choose_import), ("从旧版 EXE 迁移…", self.from_previous), ("迁移内置素材…", self.migrate_builtin),
                                ("导出到…", self.export_selected), ("重建动画缓存", self.rebuild_selected),
                                ("清理动画缓存", self.clean_selected), ("删除素材", self.delete_selected)):
            if label == "迁移内置素材…" and not pet_skins(ENGINE):
                continue
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            bar.addWidget(button)
        bar.addStretch()
        outer.addLayout(bar)
        tools = QHBoxLayout()
        tools.addWidget(QLabel("FFmpeg："))
        self.ffmpeg_field = QLineEdit(str(self.pet.settings.value("pet/ffmpeg_path", "") or ""))
        self.ffmpeg_field.setPlaceholderText("留空表示使用系统 PATH")
        self.ffmpeg_field.textChanged.connect(self.update_header)
        browse = QPushButton("浏览…")
        browse.setAutoDefault(False)
        browse.clicked.connect(self.pick_ffmpeg)
        tools.addWidget(self.ffmpeg_field, 1)
        tools.addWidget(browse)
        open_folder = QPushButton("打开资源目录")
        open_folder.setAutoDefault(False)
        open_folder.clicked.connect(self.open_store_folder)
        tools.addWidget(open_folder)
        package = QPushButton("安装资源包…")
        package.clicked.connect(self.install_package)
        tools.addWidget(package)
        outer.addLayout(tools)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(("皮肤名称", "标识", "来源", "资源版本", "文本版本", "状态", "占用", "关联角色"))
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.edit_record)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        outer.addWidget(self.table, 1)
        self.status_line = QLabel("")
        outer.addWidget(self.status_line)
        return page

    def ffmpeg(self):
        return find_ffmpeg(self.ffmpeg_field.text().strip())

    def pick_ffmpeg(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 ffmpeg 可执行文件", "", "可执行文件 (ffmpeg.exe);;所有文件 (*)")
        if path:
            self.ffmpeg_field.setText(path)
            self.pet.settings.setValue("pet/ffmpeg_path", path)
            self.pet.settings.sync()

    def open_store_folder(self):
        folder = self.store.ensure_folder()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.information(self, "桌宠资源目录", str(folder))

    def update_header(self):
        if self.store is None:
            return
        ready = "已找到" if self.ffmpeg() is not None else "未找到（导入时可只复制素材，之后再生成缓存）"
        self.header.setText(f"本地资源目录：{self.store.folder}\nFFmpeg：{ready}")

    def refresh(self):
        if self.store is None:
            return
        self.store.invalidate()
        self.update_header()
        records = sorted(self.store.scan().values(), key=lambda record: record.id)
        if self.store.scan_errors:
            self.header.setText(self.header.text() + "\n部分原目录不可读。可安装官方资源包补齐同名副本，原目录恢复可读后优先使用原件。")
        self.table.setRowCount(len(records))
        self.records = records
        for row, record in enumerate(records):
            versions = record.versions
            self.table.setItem(row, 0, QTableWidgetItem(record.outfit))
            self.table.setItem(row, 1, QTableWidgetItem(record.id))
            self.table.setItem(row, 2, QTableWidgetItem(ORIGINS.get(record.origin, record.origin or "未知")))
            self.table.setItem(row, 3, QTableWidgetItem(versions.get("resource_version", "—")))
            self.table.setItem(row, 4, QTableWidgetItem(versions.get("text_version", "—")))
            state = self.store.status(record)
            if state == "缓存就绪" and not record.has_sources:
                state = "运行资源（受保护）"
            if record.folder.is_relative_to(self.store.folder / ".recovery"):
                state = "恢复副本 · " + state
            cell = QTableWidgetItem(state)
            if record.problems:
                cell.setToolTip("；".join(record.problems))
            self.table.setItem(row, 5, cell)
            self.table.setItem(row, 6, QTableWidgetItem(human_size(record.disk_usage())))
            self.table.setItem(row, 7, QTableWidgetItem(
                associated_character(record.game, record.character, record.metadata.get("display")) or "—"))
            self.table.item(row, 0).setToolTip(f"{record.form_name} · {record.outfit}")
        pending = len(self.store.pending_builtin(pet_skins(ENGINE)))
        self.status_line.setText(
            f"本地素材 {len(records)} 套，占用 {human_size(self.store.space())}；"
            f"内置素材尚未迁移 {pending} 套。")
        self.reload_skin_choices()

    def selected_records(self):
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self.records[row] for row in rows if row < len(self.records)]

    def edit_record(self, row, _column):
        if self.worker is not None or not 0 <= row < len(self.records):
            return
        record = self.records[row]
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑桌宠资源")
        form = QFormLayout(dialog)
        name = QLineEdit(record.outfit)
        character_name = QLineEdit(record.form_name)
        association = SearchChoice("关联角色")
        automatic = associated_character(record.game, record.character)
        association.addItem(f"自动识别 · {automatic}" if automatic else "自动识别", "")
        association.addItem("不关联", None)
        for group, theme_ids in ENGINE.groups.items():
            for theme_id in theme_ids:
                if theme_id != "default":
                    association.addItem(f"{group} · {ENGINE.themes[theme_id].name}", theme_id)
        value = record.metadata.get("display", {}).get("related_theme", "")
        association.setCurrentIndex(max(0, association.findData(value)))
        form.addRow("皮肤名称", name)
        form.addRow("角色显示名称", character_name)
        form.addRow("关联角色", association)
        form.addRow("资源标识", QLabel(record.id))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if exec_window_dialog(dialog) == QDialog.DialogCode.Accepted:
            try:
                self.store.set_display(record.id, {"outfit": name.text(), "character": character_name.text(),
                                                   "related_theme": association.currentData()})
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "编辑桌宠资源", str(error))
            else:
                self.after_change()

    # ------------------------------------------------------------------ import
    def install_package(self):
        from .pet_package import install_package
        path = QFileDialog.getOpenFileName(self, "安装桌宠资源包", "", "CampusWidgets Pets (*.thcwpet)")[0]
        if not path:
            return

        def approve(names):
            return QMessageBox.question(self, "确认安装", "仅补齐以下资源，保留现有素材和微调。"
                                        "原目录无权访问时将使用 .recovery 下的独立副本。\n"
                                        + "\n".join(names)) == QMessageBox.Yes

        try:
            count = install_package(self.store, path, ENGINE, approve)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "资源包安装失败", str(error))
            return
        self.after_change(f"新增 {count} 个资源单元。")

    def choose_import(self):
        source = QFileDialog.getExistingDirectory(self, "选择角色、pet 或单个皮肤文件夹")
        if not source:
            return
        game, character = self.store.derive_identity(source)
        dialog = ImportPreviewDialog(self, source, game, character)
        if exec_window_dialog(dialog) != QDialog.DialogCode.Accepted:
            return
        items = dialog.chosen()
        if not items:
            return
        self.begin_import(items)

    def begin_import(self, items):
        jobs = []
        self.jobs = {}
        ffmpeg = self.ffmpeg()
        deferred = 0
        for item in items:
            try:
                staging = self.store.stage_import(item)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "导入素材", f"{item.label}：{error}")
                continue
            has_animation = any(name.endswith(".webm") for name in item.files)
            if has_animation and not item.has_valid_cache and ffmpeg is not None and item.key not in self.store.scan():
                try:
                    record = self.store.finalize_import(item, staging, pending=True)
                except (OSError, ValueError) as error:
                    shutil.rmtree(staging, ignore_errors=True)
                    QMessageBox.warning(self, "导入素材", f"{item.label}：{error}")
                    continue
                self.jobs[item.key] = (None, record.folder)
                anchor = self.anchor_source(item.key, item.promotion_bases, item.source.parent)
                jobs.append((item.key, record.folder, anchor))
                continue
            if item.has_valid_cache or not has_animation or ffmpeg is None:
                try:
                    pending = has_animation and not item.has_valid_cache
                    self.store.finalize_import(item, staging, pending=pending)
                    deferred += int(pending)
                except (OSError, ValueError) as error:
                    shutil.rmtree(staging, ignore_errors=True)
                    QMessageBox.warning(self, "导入素材", f"{item.label}：{error}")
                continue
            self.jobs[item.key] = (item, staging)
            anchor = self.anchor_source(item.key, item.promotion_bases, item.source.parent)
            jobs.append((item.key, staging, anchor))
        if jobs:
            self.start_worker(jobs, "导入")
        else:
            self.after_change(f"{deferred} 套素材等待生成动画缓存。" if deferred else "")

    # -------------------------------------------------------------- migration
    def from_previous(self):
        from .legacy_pets import migrate_previous
        path = QFileDialog.getOpenFileName(self, "选择 0.23.9 原版程序（保留现有资源）", "", "*.exe")[0]
        if path:
            try:
                count = migrate_previous(path, self.store)
                self.after_change(f"已验证 {count} 套旧版桌宠。")
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "旧版迁移", str(error))

    def migrate_builtin(self):
        pending = self.store.pending_builtin(pet_skins(ENGINE))
        if not pending:
            QMessageBox.information(self, "迁移内置素材", "所有内置桌宠素材都已保存在本地资源目录。")
            return
        answer = QMessageBox.question(
            self, "迁移内置素材",
            f"将 {len(pending)} 套内置桌宠素材复制到本地资源目录，之后即可导入更新与微调。\n\n"
            "内置素材本身不会被修改。是否继续？",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Ok)
        if answer != QMessageBox.StandardButton.Ok:
            return
        progress = QProgressDialog("正在迁移内置桌宠素材…", "取消", 0, len(pending), self)
        progress.setWindowTitle("迁移内置素材")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        failures = []
        for index, (skin_id, skin, _record) in enumerate(pending):
            progress.setValue(index)
            QApplication.processEvents()
            if progress.wasCanceled():
                break
            try:
                record = self.store.migrate_builtin(skin, ENGINE)
                if record is None:
                    existing = self.store.scan().get(skin_id)
                    if existing is not None and self.store.locate_skin(skin_id) is not None:
                        record = existing
                    elif existing is not None and existing.origin != "builtin_migrated":
                        failures.append(f"{skin_id}：本地已有导入的素材，未覆盖")
                        continue
                    else:
                        record = self.store.migrate_builtin(skin, ENGINE, overwrite=True)
                problems = self.store.integrity(record.id) if record is not None else ["未写入本地素材"]
                if problems:
                    failures.append(f"{skin_id}：{'；'.join(problems)}")
            except (OSError, ValueError) as error:
                failures.append(f"{skin_id}：{error}")
        progress.setValue(len(pending))
        progress.close()
        message = f"已迁移 {len(pending) - len(failures)}/{len(pending)} 套素材。"
        if failures:
            message += "\n未完成：\n" + "\n".join(failures)
        QMessageBox.information(self, "迁移内置素材", message)
        self.after_change(message)

    # ----------------------------------------------------------------- export
    def export_selected(self):
        records = self.selected_records()
        if len(records) != 1:
            QMessageBox.information(self, "导出素材", "请选择一套本地素材后再导出。")
            return
        record = records[0]
        destination = QFileDialog.getExistingDirectory(self, f"导出 {record.id} 到文件夹")
        if not destination:
            return
        try:
            target = self.store.export_skin(record, Path(destination))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "导出素材", str(error))
            return
        QMessageBox.information(
            self, "导出素材",
            f"已导出到：\n{target}\n\nrender/ 目录是可重新生成的动画缓存，不属于原始素材。")

    # ------------------------------------------------------------------ cache
    def rebuild_selected(self):
        ffmpeg = self.ffmpeg()
        if ffmpeg is None:
            QMessageBox.warning(self, "重建动画缓存", "未找到 FFmpeg。请在上方指定 ffmpeg 可执行文件路径。")
            return
        records = [record for record in self.selected_records()
                   if record.has_sources and not record.problems and not self.store.requires_newer_app(record)]
        if not records:
            QMessageBox.information(self, "重建动画缓存", "请选择包含原始动画（webm）的素材。")
            return
        jobs = []
        self.jobs = {}
        for record in records:
            self.jobs[record.id] = (None, record.folder)
            promotions = record.metadata.get("form_config", {}).get("promotion_bases", {})
            jobs.append((record.id, record.folder, self.anchor_source(record.id, promotions)))
        self.start_worker(jobs, "重建")

    def anchor_source(self, skin_id, promotions, source_form=None):
        game, character, form, skin = skin_id.split("/")
        theme = ENGINE.themes.get(character)
        if theme is not None and theme.game == game:
            definition = theme.pet_skins.get(form, {})
            promotions = definition.get("promotion_bases", promotions)
            bundled = theme.folder / "pet" / form
        else:
            bundled = None
        if not promotions:
            return None
        local = self.store.skin_folder(game, character, form, skin).parent
        for fallback in promotion_fallbacks(skin, promotions):
            for root in (source_form, local, bundled):
                if root is not None:
                    candidate = root / fallback / "relax.webm"
                    if (candidate.is_file() and not redirected(candidate) and not redirected(candidate.parent)
                            and candidate.resolve().is_relative_to(root.resolve())):
                        return candidate
        return None

    def clean_selected(self):
        records = self.selected_records()
        if not records:
            return
        freed = 0
        cleaned = 0
        for record in records:
            try:
                amount = self.store.clean_cache(record.id)
                freed += amount
                cleaned += int(amount > 0)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "清理动画缓存", f"{record.id}：{error}")
        self.after_change(f"已清理 {cleaned} 套素材的动画缓存，释放 {human_size(freed)}。"
                          "原始素材未受影响，可随时重建。")

    def delete_selected(self):
        records = self.selected_records()
        if not records:
            return
        notes = []
        for record in records:
            users = [other.id for other in self.store.dependents(record.id)]
            if users:
                notes.append(f"{record.id} 被 {', '.join(users)} 作为回退素材使用")
            if record.id == self.pet.options.skin_id or any(
                    p.options.skin_id == record.id for p in getattr(self.pet, "companions", ())):
                notes.append(f"{record.id} 是当前桌宠，删除后桌宠会停用")
        answer = QMessageBox.question(
            self, "删除本地素材",
            f"确定从本地资源目录删除 {len(records)} 套素材吗？内置素材不受影响。\n\n" +
            ("\n".join(notes) + "\n\n" if notes else ""),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Ok:
            return
        for record in records:
            try:
                self.store.delete_skin(record.id)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "删除本地素材", f"{record.id}：{error}")
        self.after_change("本地素材已删除。")

    # ---------------------------------------------------------------- worker
    def start_worker(self, jobs, purpose):
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "桌宠资源", "已有转换任务在进行，请稍候。")
            return
        self.progress = QProgressDialog(f"正在{purpose}动画缓存…", "取消", 0, len(jobs), self)
        self.progress.setWindowTitle("桌宠资源")
        self.progress.setWindowModality(Qt.WindowModality.WindowModal)
        self.progress.setMinimumDuration(0)
        self.progress.setLabelText(f"正在{purpose}动画缓存… 0/{len(jobs)}")
        self.progress.setValue(0)
        self.total_jobs = len(jobs)
        self.done_jobs = 0
        self.purpose = purpose
        self.failures = []
        self.worker = ConvertWorker(jobs, self.ffmpeg(), self)
        self.worker.stage.connect(self.on_stage)
        self.worker.completion.connect(self.on_completion)
        self.worker.finished.connect(self.on_worker_done)
        self.progress.canceled.connect(self.worker.cancel)
        self.worker.start()

    def on_stage(self, label, stage):
        self.progress.setLabelText(f"{label}：{stage}… {self.done_jobs}/{self.total_jobs}")

    def on_completion(self, label, ok, message):
        self.done_jobs += 1
        item, staging = self.jobs.pop(label, (None, None))
        if not ok:
            self.failures.append(f"{label}：{message}")
            if item is not None and staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
        elif item is not None:
            try:
                self.store.finalize_import(item, staging)
            except (OSError, ValueError) as error:
                shutil.rmtree(staging, ignore_errors=True)
                self.failures.append(f"{label}：{error}")
        else:
            try:
                self.store.finish_rebuild(label)
            except (OSError, ValueError) as error:
                self.failures.append(f"{label}：{error}")
        self.progress.setValue(self.done_jobs)

    def on_worker_done(self):
        self.progress.close()
        self.worker = None
        for item, staging in self.jobs.values():
            if item is not None:
                shutil.rmtree(staging, ignore_errors=True)
        self.jobs.clear()
        text = f"{self.purpose}完成：{self.done_jobs} 项"
        if self.failures:
            text += "，失败 " + str(len(self.failures)) + " 项：\n" + "\n".join(self.failures)
        self.after_change(text)
        if self.failures:
            QMessageBox.warning(self, "桌宠资源", text)

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            return
        super().reject()

    def after_change(self, message=""):
        skins, problems, disabled = self.pet.refresh_skins()
        self.pet.settings.sync()
        self.refresh()
        self.status_line.setText((message + "\n" if message else "") + self.status_line.text())
        self.resources_changed.emit()
        if disabled:
            QMessageBox.warning(
                self, "桌宠已停用",
                f"当前桌宠 {self.pet.options.skin_id} 的素材缺失或已损坏，桌宠已暂时停用。\n"
                "可重新导入该素材，或在设置中选择其他桌宠。")
        elif problems:
            self.header.setText(self.header.text() + "\n资源检查：" +
                                "；".join(f"{skin_id}：{'、'.join(notes)}" for skin_id, notes in problems[:3]))

    # ----------------------------------------------------------------- tuning
    def build_tuning(self):
        page = QWidget()
        layout = QGridLayout(page)
        self.skin_choice = SearchChoice("选择微调素材")
        self.skin_choice.currentIndexChanged.connect(self.load_tuning_form)
        layout.addWidget(QLabel("桌宠"), 0, 0)
        layout.addWidget(self.skin_choice, 0, 1, 1, 2)
        self.action_choice = QComboBox()
        for action in ACTIONS:
            self.action_choice.addItem(ACTION_LABELS[action], action)
        self.action_choice.currentIndexChanged.connect(self.load_action_form)
        layout.addWidget(QLabel("动作"), 1, 0)
        layout.addWidget(self.action_choice, 1, 1, 1, 2)

        box = QWidget()
        form = QFormLayout(box)
        self.scale_value = QDoubleSpinBox(decimals=2, minimum=ACTION_SCALE[0], maximum=ACTION_SCALE[1],
                                          singleStep=0.01, value=1.0, suffix=" 倍")
        self.scale_value.setToolTip("仅调整当前动作，1.00 为原始大小。取消自定义可恢复服装默认比例。")
        self.scale_custom = QCheckBox("自定义")
        self.scale_value.valueChanged.connect(self.edit_action_scale)
        self.scale_custom.toggled.connect(self.reset_scale_field)
        self.dx_value = QSpinBox(minimum=-ACTION_OFFSET, maximum=ACTION_OFFSET, suffix=" px")
        self.dy_value = QSpinBox(minimum=-ACTION_OFFSET, maximum=ACTION_OFFSET, suffix=" px")
        self.baseline_value = QSpinBox(minimum=1, maximum=1020, suffix=" px")
        self.baseline_custom = QCheckBox("自定义")
        self.baseline_custom.toggled.connect(self.baseline_value.setEnabled)
        self.dx_custom = QCheckBox("自定义")
        self.dx_custom.toggled.connect(self.dx_value.setEnabled)
        self.dy_custom = QCheckBox("自定义")
        self.dy_custom.toggled.connect(self.dy_value.setEnabled)
        self.facing_choice = QComboBox()
        self.facing_choice.addItem("跟随移动方向", 0)
        self.facing_choice.addItem("默认朝右", 1)
        self.facing_choice.addItem("默认朝左", -1)
        self.speed_value = QSpinBox(minimum=10, maximum=200, suffix=" px/s")
        self.speed_custom = QCheckBox("自定义")
        self.speed_custom.toggled.connect(self.speed_value.setEnabled)
        self.resource_size = QSpinBox(minimum=50, maximum=300, singleStep=5, value=100, suffix="%")
        self.bubble_gap = QSpinBox(minimum=BUBBLE_GAP_RANGE[0], maximum=BUBBLE_GAP_RANGE[1],
                                   singleStep=2, value=BUBBLE_GAP_DEFAULT, suffix=" px")
        self.bubble_gap.setToolTip("调小可让气泡贴近角色。负值允许气泡与角色部分重叠。")
        form.addRow("当前动作缩放", self.wrap(self.scale_custom, self.scale_value))
        form.addRow("水平偏移", self.wrap(self.dx_custom, self.dx_value))
        form.addRow("垂直偏移", self.wrap(self.dy_custom, self.dy_value))
        form.addRow("底部基线", self.wrap(self.baseline_custom, self.baseline_value))
        form.addRow("默认朝向", self.facing_choice)
        form.addRow("行走速度", self.wrap(self.speed_custom, self.speed_value))
        # Keep a way to undo pre-0.25.3 multipliers without changing unrelated actions.
        self.tuning_form = form
        form.addRow("旧版整体倍率", self.resource_size)
        self.resource_size.setToolTip("仅为兼容旧设置显示。设为 100% 并保存可取消旧倍率。")
        form.addRow("气泡间距", self.bubble_gap)
        for widget in (self.scale_value, self.dx_value, self.dy_value, self.baseline_value,
                       self.facing_choice, self.speed_value, self.resource_size):
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.render_preview)
            else:
                widget.valueChanged.connect(self.render_preview)
        for checkbox, widget in self.field_pairs().values():
            if checkbox is not self.scale_custom:
                checkbox.toggled.connect(widget.setEnabled)
            checkbox.toggled.connect(self.render_preview)
        layout.addWidget(box, 2, 0, 3, 2)

        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview_area = QScrollArea(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview_area.setWidget(self.preview)
        self.preview_area.setMinimumSize(260, 240)
        self.preview_area.viewport().installEventFilter(self)
        layout.addWidget(self.preview_area, 2, 2, 2, 1)
        preview_tools = QHBoxLayout()
        self.preview_zoom = QComboBox()
        for title, ratio in (("适应窗口", 0), ("桌面尺寸", -1), ("画布 1:1", 1),
                             ("150%", 1.5), ("200%", 2)):
            self.preview_zoom.addItem(title, ratio)
        self.preview_zoom.setCurrentIndex(self.preview_zoom.findData(-1))
        self.preview_zoom.currentIndexChanged.connect(self.render_preview)
        preview_tools.addWidget(self.preview_zoom)
        for title, delta in (("首帧", 0), ("下一帧", 1)):
            button = QPushButton(title, autoDefault=False)
            button.clicked.connect(lambda _checked, step=delta: self.step_preview(step))
            preview_tools.addWidget(button)
        self.preview_note = QLabel("红线为脚部接触线。切换动作会读取该动作已应用的数值。")
        self.preview_note.setWordWrap(True)
        panel = QVBoxLayout()
        panel.addLayout(preview_tools)
        from .pet_bubble import PetBubble, TAIL
        sample = PetBubble(self)
        sample.label.setFixedWidth(253)
        sample.label.setText("早上好！今天也按自己的节奏来吧。")
        sample.tip_x = 137
        sample.resize(275, sample.label.heightForWidth(253) + 16 + TAIL)
        self.bubble_sample = sample.grab()
        sample.deleteLater()
        self.preview_bubble = QCheckBox("显示示例气泡")
        self.preview_bubble.toggled.connect(self.render_preview)
        self.bubble_gap.valueChanged.connect(self.render_preview)
        panel.addWidget(self.preview_bubble)
        frame_tools = QHBoxLayout()
        self.preview_slider = QSlider(Qt.Orientation.Horizontal)
        self.preview_frame = QSpinBox(keyboardTracking=False, prefix="第 ", suffix=" 帧")
        self.preview_total = QLabel()
        self.preview_seek_timer = QTimer(self, singleShot=True, interval=35)
        self.preview_seek_timer.timeout.connect(lambda: self.seek_preview(self.preview_frame.value()))
        for control in (self.preview_slider, self.preview_frame):
            control.valueChanged.connect(self.preview_position_changed)
        frame_tools.addWidget(self.preview_slider, 1)
        frame_tools.addWidget(self.preview_frame)
        frame_tools.addWidget(self.preview_total)
        panel.addLayout(frame_tools)
        self.set_preview_position(0)
        panel.addWidget(self.preview_note)
        layout.addLayout(panel, 4, 2)

        buttons = QHBoxLayout()
        save = QPushButton("保存并应用")
        save.setAutoDefault(False)
        save.clicked.connect(self.save_tuning)
        reload = QPushButton("读取已应用数值", autoDefault=False)
        reload.clicked.connect(self.load_tuning_form)
        reset_action = QPushButton("恢复此动作")
        reset_action.setAutoDefault(False)
        reset_action.clicked.connect(self.reset_tuning_action)
        reset_all = QPushButton("恢复整套默认")
        reset_all.setAutoDefault(False)
        reset_all.clicked.connect(self.reset_tuning)
        buttons.addWidget(save)
        buttons.addWidget(reload)
        buttons.addWidget(reset_action)
        buttons.addWidget(reset_all)
        buttons.addStretch()
        layout.addLayout(buttons, 5, 0, 1, 3)
        layout.setColumnStretch(2, 1)
        layout.setRowStretch(2, 1)
        page.setEnabled(True)
        return page

    @staticmethod
    def wrap(check, field):
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(field, 1)
        layout.addWidget(check)
        return holder

    def reload_skin_choices(self):
        current = self.skin_choice.currentData()
        self.skin_choice.blockSignals(True)
        self.skin_choice.clear()
        for skin_id, skin in sorted(self.pet.skins.items()):
            self.skin_choice.addItem(skin.label, skin_id)
        index = max(0, self.skin_choice.findData(current or self.pet.options.skin_id))
        self.skin_choice.setCurrentIndex(index)
        self.skin_choice.blockSignals(False)
        self.load_tuning_form()

    def current_skin(self):
        return self.pet.skins.get(self.skin_choice.currentData())

    def load_tuning_form(self):
        skin = self.current_skin()
        tuning = self.store.tuning(skin.id) if skin else {}
        self.loading_tuning = True
        self.facing_choice.setCurrentIndex({1: 1, -1: 2}.get(tuning.get("facing"), 0))
        self.speed_custom.setChecked(tuning.get("walk_speed") is not None)
        self.speed_value.setEnabled(self.speed_custom.isChecked())
        self.speed_value.setValue(tuning.get("walk_speed", skin.walk_speed if skin else 50))
        self.resource_size.setValue(round(100 * tuning.get("resource_scale", 1.0)))
        self.tuning_form.setRowVisible(self.resource_size, self.resource_size.value() != 100)
        self.bubble_gap.setValue(tuning.get("bubble_gap", BUBBLE_GAP_DEFAULT))
        self.loading_tuning = False
        self.load_action_form()

    def edit_action_scale(self):
        if not self.loading_tuning:
            self.scale_custom.setChecked(True)

    def reset_scale_field(self, enabled):
        if not self.loading_tuning and not enabled and (skin := self.current_skin()):
            default = skin.action_defaults.get(self.action_choice.currentData(), (1,))[0]
            with QSignalBlocker(self.scale_value):
                self.scale_value.setValue(default)

    def load_action_form(self):
        skin = self.current_skin()
        action = self.action_choice.currentData()
        available = skin is not None and action in skin.clips
        tuning = self.store.tuning(skin.id) if skin else {}
        entry = (tuning.get("actions") or {}).get(action) or {}
        defaults = skin.action_defaults.get(action, (1, 0, 0, 1)) if available else (1, 0, 0, 1)
        self.loading_tuning = True
        for (key, (checkbox, widget)), default in zip(self.field_pairs().items(), defaults):
            active = available and key in entry
            checkbox.setEnabled(available)
            checkbox.setChecked(active)
            widget.setEnabled(available if key == "scale" else active)
            widget.setValue(entry[key] if active else default)
        self.loading_tuning = False
        self.render_preview()

    def field_pairs(self):
        return {"scale": (self.scale_custom, self.scale_value), "dx": (self.dx_custom, self.dx_value),
                "dy": (self.dy_custom, self.dy_value), "baseline": (self.baseline_custom, self.baseline_value)}

    def candidate_tuning(self, skin):
        """Stored tuning with the form's current values applied, for live preview only."""
        stored = self.store.tuning(skin.id)
        merged = {key: value for key, value in stored.items() if key != "actions"}
        actions = {key: dict(value) for key, value in (stored.get("actions") or {}).items()}
        action = self.action_choice.currentData()
        if action in skin.clips:
            entry = {key: widget.value() for key, (checkbox, widget) in self.field_pairs().items()
                     if checkbox.isChecked()}
            if entry:
                actions[action] = entry
            else:
                actions.pop(action, None)
        if actions:
            merged["actions"] = actions
        facing = self.facing_choice.currentData()
        if facing:
            merged["facing"] = facing
        else:
            merged.pop("facing", None)
        if self.speed_custom.isChecked():
            merged["walk_speed"] = int(self.speed_value.value())
        else:
            merged.pop("walk_speed", None)
        scale = self.resource_size.value() / 100
        if scale != 1:
            merged["resource_scale"] = scale
        else:
            merged.pop("resource_scale", None)
        gap = self.bubble_gap.value()
        if gap != BUBBLE_GAP_DEFAULT:
            merged["bubble_gap"] = gap
        else:
            merged.pop("bubble_gap", None)
        return merged

    def resolve(self, skin_id, tuning):
        """Re-resolve one skin through the engine, so the preview uses the real layout math."""
        skins = pet_skins(ENGINE, locate_skin=self.store.locate_skin, tuning={skin_id: tuning},
                          extra=self.store.declarations(ENGINE))
        return skins.get(skin_id)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Resize and hasattr(self, "preview_zoom")
                and watched is self.preview_area.viewport() and self.preview_zoom.currentData() == 0):
            self.render_preview()
        return super().eventFilter(watched, event)

    def step_preview(self, advance):
        count = self.preview_frame.maximum()
        self.seek_preview(self.preview_index + 1 if advance and self.preview_index < count else 1)

    def set_preview_position(self, count, index=1):
        for control in (self.preview_slider, self.preview_frame):
            with QSignalBlocker(control):
                control.setRange(1 if count else 0, count)
                control.setValue(index if count else 0)
                control.setEnabled(count > 0)
        self.preview_total.setText(f"共 {count} 帧")

    def preview_position_changed(self, index):
        for control in (self.preview_slider, self.preview_frame):
            with QSignalBlocker(control):
                control.setValue(index)
        self.preview_seek_timer.start()

    def seek_preview(self, index):
        self.preview_seek_timer.stop()
        if self.preview_reader is None or not 1 <= index <= self.preview_frame.maximum():
            return
        if index < self.preview_index:
            self.preview_reader = QImageReader(str(self.preview_path))
            self.preview_index = 0
        limit = min(self.preview_index + 12, index)
        while self.preview_index < limit:
            image = self.preview_reader.read()
            if image.isNull():
                break
            self.preview_image = image
            self.preview_index += 1
        if self.preview_index == limit and limit < index:
            self.preview_position_changed(index)
            return
        self.set_preview_position(self.preview_frame.maximum(), self.preview_index)
        self.render_preview()

    def render_preview(self):
        if self.loading_tuning:
            return
        skin = self.current_skin()
        if skin is None:
            self.preview_key = self.preview_reader = None
            self.set_preview_position(0)
            self.preview.setText("没有可用的桌宠")
            self.preview.adjustSize()
            return
        asset = self.action_choice.currentData()
        if asset not in skin.clips:
            self.preview_key = self.preview_reader = None
            self.set_preview_position(0)
            self.preview.setText("该动作没有可用的动画缓存")
            self.preview.adjustSize()
            return
        candidate = self.candidate_tuning(skin)
        resolved = (skin if candidate == self.store.tuning(skin.id)
                    else self.resolve(skin.id, candidate) or skin)
        frame = resolved.frames[asset]
        path = resolved.clips[asset]
        key = (skin.id, asset, path)
        if key != self.preview_key:
            self.preview_seek_timer.stop()
            self.preview_key = key
            self.preview_path = path
            self.preview_reader = QImageReader(str(path))
            count = self.preview_reader.imageCount()
            self.preview_image = self.preview_reader.read()
            self.preview_index = 1
            self.set_preview_position(max(1, count) if not self.preview_image.isNull() else 0)
        image = self.preview_image
        if image.isNull():
            self.preview.setText("动画缓存无法读取")
            self.preview.adjustSize()
            return
        x, y, width, height = frame
        ratio = self.preview_zoom.currentData()
        dpi = self.preview_area.devicePixelRatioF()
        desktop_ratio = DRAW_SCALE * resolved.resource_scale * self.pet.options.size_percent / (100 * resolved.pixel_ratio)
        show_bubble = self.preview_bubble.isChecked()
        self.preview_note.setText(f"当前动作 {round(width * desktop_ratio)} × "
                                  f"{round(height * desktop_ratio)} px · 红线为脚部接触线")
        if ratio == 0:
            viewport = self.preview_area.maximumViewportSize()
            ratio = dpi * min(max(32, viewport.width() - 4) / resolved.size[0],
                              max(32, viewport.height() - (52 if show_bubble else 4)) / resolved.size[1])
        elif ratio == -1:
            ratio = dpi * desktop_ratio
        bubble_top = 0
        padding = 0
        sample_size = self.bubble_sample.deviceIndependentSize()
        bubble_width = round(sample_size.width() * ratio / desktop_ratio) if show_bubble else 0
        bubble_height = round(sample_size.height() * ratio / desktop_ratio) if show_bubble else 0
        sprite_width = max(1, round(resolved.size[0] * ratio))
        offset = max(0, (bubble_width - sprite_width) / 2)
        if show_bubble:
            rows = visible_frame_rows(image)
            visible_top = y + rows[0] * height / image.height() if rows else y
            bubble_top = round((visible_top - resolved.bubble_gap / desktop_ratio) * ratio) - bubble_height
            padding = max(0, -bubble_top + round(3 * dpi))
        anchor_y = resolved.baselines.get(asset)
        if anchor_y is None:
            anchor_y = resolved.seat_y if asset == "sit" and resolved.seat_y is not None else resolved.anchor[1]
        canvas_width = max(sprite_width, bubble_width)
        canvas_height = max(1, round(resolved.size[1] * ratio) + padding,
                            bubble_top + padding + bubble_height if show_bubble else 0)
        if canvas_width * canvas_height > 24_000_000:
            self.preview.setText("预览尺寸过大，请选择「适应窗口」或降低预览倍率。")
            self.preview.adjustSize()
            return
        canvas = QImage(canvas_width, canvas_height, QImage.Format.Format_ARGB32_Premultiplied)
        if canvas.isNull():
            self.preview.setText("无法分配当前尺寸的预览")
            self.preview.adjustSize()
            return
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(offset, 0)
        bounds = QRectF(x * ratio, y * ratio + padding, width * ratio, height * ratio)
        if self.facing_choice.currentData() == -1:
            pivot = resolved.anchor[0] * ratio
            painter.translate(2 * pivot, 0)
            painter.scale(-1, 1)
        painter.drawImage(bounds, image)
        painter.resetTransform()
        pen = QPen(QColor(220, 40, 40))
        pen.setWidth(2)
        painter.setPen(pen)
        line = round(anchor_y * ratio) + padding
        painter.drawLine(0, line, canvas.width(), line)
        if show_bubble:
            bubble = QRectF((canvas.width() - bubble_width) / 2, bubble_top + padding,
                            bubble_width, bubble_height)
            painter.drawPixmap(bubble, self.bubble_sample, QRectF(self.bubble_sample.rect()))
        painter.end()
        pixmap = QPixmap.fromImage(canvas)
        pixmap.setDevicePixelRatio(dpi)
        self.preview.setPixmap(pixmap)
        self.preview.resize(pixmap.deviceIndependentSize().toSize())

    def save_tuning(self):
        skin = self.current_skin()
        if skin is None:
            return
        self.store.set_tuning(skin.id, self.candidate_tuning(skin))
        self.after_change(f"已保存 {skin.label} 的微调。")

    def reset_tuning_action(self):
        skin = self.current_skin()
        if skin is None:
            return
        self.store.reset_tuning_action(skin.id, self.action_choice.currentData())
        self.after_change(f"已恢复 {skin.label} 的默认动作参数。")
        self.load_tuning_form()

    def reset_tuning(self):
        skin = self.current_skin()
        if skin is None:
            return
        answer = QMessageBox.question(self, "恢复整套默认",
                                      f"清除 {skin.label} 的全部微调参数？",
                                      QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Ok:
            return
        self.store.reset_tuning(skin.id)
        self.after_change(f"已恢复 {skin.label} 的整套默认参数。")
        self.load_tuning_form()
