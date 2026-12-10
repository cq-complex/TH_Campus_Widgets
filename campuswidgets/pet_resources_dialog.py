"""Local companion resource library: import, migrate, tune and export pet assets."""

from pathlib import Path
import shutil
import threading

from PySide6.QtCore import QRectF, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressDialog,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
    QApplication,
)

from .interface_copy import exec_window_dialog
from .pet_assets import ACTIONS, pet_skins, promotion_fallbacks
from .pet_store import redirected
from .pet_cache import ConversionError, build_skin, find_ffmpeg
from .theme_engine import ENGINE

ACTION_LABELS = {"relax": "待机", "move": "行走", "run": "奔跑", "sit": "坐下", "sleep": "睡眠",
                 "interact": "互动", "special": "特殊动作"}
ORIGINS = {"builtin_migrated": "内置迁移", "imported": "本地导入"}
STATUS_LABELS = {"new": "新增", "update": "更新", "duplicate": "重复", "invalid": "无法识别"}
STAGES = {"scan": "分析透明区", "encode": "编码动画", "reuse": "复用缓存"}
PREVIEW_BOX = (240, 208)


def associated_character(game, character):
    theme = ENGINE.themes.get(character)
    return theme.name if theme is not None and theme.game == game else ""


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
        self.resize(720, 520)
        self.refresh()

    # ------------------------------------------------------------------ library
    def build_library(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        bar = QHBoxLayout()
        for label, callback in (("导入素材…", self.choose_import), ("迁移内置素材…", self.migrate_builtin),
                                ("导出到…", self.export_selected), ("重建动画缓存", self.rebuild_selected),
                                ("清理动画缓存", self.clean_selected), ("删除素材", self.delete_selected)):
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
            cell = QTableWidgetItem(state)
            if record.problems:
                cell.setToolTip("；".join(record.problems))
            self.table.setItem(row, 5, cell)
            self.table.setItem(row, 6, QTableWidgetItem(human_size(record.disk_usage())))
            self.table.setItem(row, 7, QTableWidgetItem(associated_character(record.game, record.character) or "—"))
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
        form.addRow("皮肤名称", name)
        form.addRow("关联角色", QLabel(associated_character(record.game, record.character) or "未识别"))
        form.addRow("资源标识", QLabel(record.id))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if exec_window_dialog(dialog) == QDialog.DialogCode.Accepted:
            try:
                self.store.set_outfit_name(record.id, name.text())
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "编辑桌宠资源", str(error))
            else:
                self.after_change()

    # ------------------------------------------------------------------ import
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
        for record in records:
            try:
                freed += self.store.clean_cache(record.id)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "清理动画缓存", f"{record.id}：{error}")
        self.after_change(f"已清理 {len(records)} 套素材的动画缓存，释放 {human_size(freed)}。"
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
            if record.id == self.pet.options.skin_id:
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
        self.skin_choice = QComboBox()
        self.skin_choice.currentIndexChanged.connect(self.load_tuning_form)
        layout.addWidget(QLabel("桌宠"), 0, 0)
        layout.addWidget(self.skin_choice, 0, 1, 1, 2)
        self.action_choice = QComboBox()
        for action in ACTIONS:
            self.action_choice.addItem(ACTION_LABELS[action], action)
        self.action_choice.currentIndexChanged.connect(self.render_preview)
        layout.addWidget(QLabel("动作"), 1, 0)
        layout.addWidget(self.action_choice, 1, 1, 1, 2)

        box = QWidget()
        form = QFormLayout(box)
        self.scale_value = QDoubleSpinBox(decimals=2, minimum=0.5, maximum=2.0, singleStep=0.05, value=1.0)
        self.scale_custom = QCheckBox("自定义")
        self.scale_custom.toggled.connect(self.scale_value.setEnabled)
        self.dx_value = QSpinBox(minimum=-250, maximum=250, suffix=" px")
        self.dy_value = QSpinBox(minimum=-250, maximum=250, suffix=" px")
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
        form.addRow("动作缩放", self.wrap(self.scale_custom, self.scale_value))
        form.addRow("水平偏移", self.wrap(self.dx_custom, self.dx_value))
        form.addRow("垂直偏移", self.wrap(self.dy_custom, self.dy_value))
        form.addRow("底部基线", self.wrap(self.baseline_custom, self.baseline_value))
        form.addRow("默认朝向", self.facing_choice)
        form.addRow("行走速度", self.wrap(self.speed_custom, self.speed_value))
        for widget in (self.scale_value, self.dx_value, self.dy_value, self.baseline_value,
                       self.facing_choice, self.speed_value):
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.render_preview)
            else:
                widget.valueChanged.connect(self.render_preview)
        layout.addWidget(box, 2, 0, 3, 2)

        self.preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(*PREVIEW_BOX)
        self.preview.setStyleSheet("background: palette(base); border: 1px solid palette(mid);")
        layout.addWidget(self.preview, 2, 2, 2, 1)
        self.preview_note = QLabel("预览为当前动作的示意，红色横线是脚部接触线。")
        self.preview_note.setWordWrap(True)
        layout.addWidget(self.preview_note, 4, 2, 1, 1)

        buttons = QHBoxLayout()
        save = QPushButton("保存并应用")
        save.setAutoDefault(False)
        save.clicked.connect(self.save_tuning)
        reset_action = QPushButton("恢复此动作")
        reset_action.setAutoDefault(False)
        reset_action.clicked.connect(self.reset_tuning_action)
        reset_all = QPushButton("恢复整套默认")
        reset_all.setAutoDefault(False)
        reset_all.clicked.connect(self.reset_tuning)
        buttons.addWidget(save)
        buttons.addWidget(reset_action)
        buttons.addWidget(reset_all)
        buttons.addStretch()
        layout.addLayout(buttons, 5, 0, 1, 3)
        layout.setColumnStretch(1, 1)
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

    def defaults(self, skin_id):
        """Declared per-skin defaults read from the local metadata or the packaged manifest."""
        record = self.store.scan().get(skin_id)
        if record is not None:
            layout = record.metadata.get("layout") or {}
            return {key: layout.get(key) for key in ("seat_y", "walk_speed", "special_transform")}
        parts = skin_id.split("/")
        if len(parts) != 4:
            return {}
        theme = ENGINE.themes.get(parts[1])
        if theme is None:
            return {}
        definition = theme.pet_skins.get(parts[2], {})
        entry = (definition.get("skins") or {}).get(parts[3], {})
        if not isinstance(entry, dict):
            return {}
        return {key: entry.get(key) for key in ("seat_y", "walk_speed", "special_transform")}

    def load_tuning_form(self):
        skin = self.current_skin()
        if skin is None:
            return
        tuning = self.store.tuning(skin.id)
        actions = tuning.get("actions") or {}
        entry = actions.get(self.action_choice.currentData()) or {}
        defaults = self.defaults(skin.id)
        self.scale_custom.setChecked(entry.get("scale") is not None)
        self.scale_value.setEnabled(self.scale_custom.isChecked())
        self.scale_value.setValue(entry.get("scale") or 1.0)
        self.dx_custom.setChecked(entry.get("dx") is not None)
        self.dx_value.setEnabled(self.dx_custom.isChecked())
        self.dx_value.setValue(entry.get("dx") or 0)
        self.dy_custom.setChecked(entry.get("dy") is not None)
        self.dy_value.setEnabled(self.dy_custom.isChecked())
        self.dy_value.setValue(entry.get("dy") or 0)
        self.baseline_custom.setChecked(entry.get("baseline") is not None)
        self.baseline_value.setEnabled(self.baseline_custom.isChecked())
        self.baseline_value.setValue(entry.get("baseline") or defaults.get("seat_y") or 1)
        self.facing_choice.setCurrentIndex({1: 1, -1: 2}.get(tuning.get("facing"), 0))
        self.speed_custom.setChecked(tuning.get("walk_speed") is not None)
        self.speed_value.setEnabled(self.speed_custom.isChecked())
        self.speed_value.setValue(tuning.get("walk_speed") or defaults.get("walk_speed") or skin.walk_speed)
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
        entry = dict(actions.get(action) or {})
        for key, (checkbox, widget) in self.field_pairs().items():
            if checkbox.isChecked():
                entry[key] = widget.value() if key == "scale" else int(widget.value())
            else:
                entry.pop(key, None)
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
        return merged

    def resolve(self, skin_id, tuning):
        """Re-resolve one skin through the engine, so the preview uses the real layout math."""
        skins = pet_skins(ENGINE, locate_skin=self.store.locate_skin, tuning={skin_id: tuning},
                          extra=self.store.declarations(ENGINE))
        return skins.get(skin_id)

    def render_preview(self):
        skin = self.current_skin()
        if skin is None:
            self.preview.setText("没有可用的桌宠")
            return
        action = self.action_choice.currentData()
        asset = "move" if action == "run" else action
        candidate = self.candidate_tuning(skin)
        resolved = (skin if candidate == self.store.tuning(skin.id)
                    else self.resolve(skin.id, candidate) or skin)
        frame = resolved.frames.get(asset) or resolved.frames.get("relax")
        path = resolved.clips.get(asset) or resolved.clips.get("relax")
        if path is None or frame is None:
            self.preview.setText("该动作没有可用的动画缓存")
            return
        image = QImageReader(str(path)).read()
        if image.isNull():
            self.preview.setText("动画缓存无法读取")
            return
        x, y, width, height = frame
        ratio = min(PREVIEW_BOX[0] / max(1, resolved.size[0]), PREVIEW_BOX[1] / max(1, resolved.size[1]))
        anchor_y = resolved.baselines.get(asset)
        if anchor_y is None:
            anchor_y = resolved.seat_y if asset == "sit" and resolved.seat_y is not None else resolved.anchor[1]
        canvas = QImage(PREVIEW_BOX[0], PREVIEW_BOX[1], QImage.Format.Format_ARGB32_Premultiplied)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        bounds = QRectF(x * ratio, y * ratio, width * ratio, height * ratio)
        if self.facing_choice.currentData() == -1:
            pivot = resolved.anchor[0] * ratio
            painter.translate(2 * pivot, 0)
            painter.scale(-1, 1)
        painter.drawImage(bounds, image)
        painter.resetTransform()
        pen = QPen(QColor(220, 40, 40))
        pen.setWidth(2)
        painter.setPen(pen)
        line = round(anchor_y * ratio)
        painter.drawLine(0, line, PREVIEW_BOX[0], line)
        painter.end()
        self.preview.setPixmap(QPixmap.fromImage(canvas))

    def collect_tuning(self):
        action = self.action_choice.currentData()
        skin = self.current_skin()
        current = dict(self.store.tuning(skin.id))
        actions = dict(current.get("actions") or {})
        entry = dict(actions.get(action) or {})
        for key, (check, field) in self.field_pairs().items():
            if check.isChecked():
                entry[key] = field.value() if key == "scale" else int(field.value())
            else:
                entry.pop(key, None)
        if entry:
            actions[action] = entry
        else:
            actions.pop(action, None)
        current["actions"] = actions
        if self.speed_custom.isChecked():
            current["walk_speed"] = int(self.speed_value.value())
        else:
            current.pop("walk_speed", None)
        facing = self.facing_choice.currentData()
        if facing:
            current["facing"] = facing
        else:
            current.pop("facing", None)
        return current

    def save_tuning(self):
        skin = self.current_skin()
        if skin is None:
            return
        self.store.set_tuning(skin.id, self.collect_tuning())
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
