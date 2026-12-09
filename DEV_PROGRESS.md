# DEV_PROGRESS — 0.23.5 桌宠资源外置化及本地资源管理

> 本文件由开发过程持续维护。若会话中断，后续开发者请以：本文件 + 源码 + `git log` +
> `AGENTS.md`/`README.md`/`ROADMAP.md`/`CHANGELOG.md` 为准继续开发。
> 目标版本 **0.23.5**；分支 `dev/zcode-0.23.5`；工作目录 `C:\Users\ASUS\Documents\Custom_Toolkits\CampusWidgets_ZCode`（独立 worktree）。
> 原始目录 `CampusWidgets` 禁止改动。禁止 push / Release / 合并 main / Reset / Rebase / Clean。

## 任务概述（0.23.5 需求要点）

1. 本地导入/更新桌宠素材（选择角色 `pet` 文件夹，PNG/WebM/WAV/JSON），导入预览与校验（新增/更新/重复/缺失/无法识别，更新或跳过需确认）。
2. 导入素材保存到持久化本地目录（不得依赖导入路径或临时解压目录）；设置中可查看并打开该目录。
3. 保留全部继承规则（普通服装语音/文本回退 base；阿米娅两层升变回退）。
4. 手工微调：动作缩放/水平偏移/垂直偏移/底部对齐基线/默认朝向/行走速度，实时预览；独立保存；恢复单动作/整套默认；更新素材不覆盖微调。
5. 原始素材不可变；动画缓存独立、按需生成、重复复用（哈希一致跳过重编码）、安全清理。
6. manifest/skin.json 引入资源版本、文本版本、格式版本、最低兼容程序版本；文本版本=最后一次文本更新对应的主程序版本；未改文本不随主程序版本变化。
7. 内置+本地并存，同 ID 本地优先，浏览器去重。
8. 迁移内置桌宠到本地（批量、进度、完整性检查）；保存现有素材到本地（导出备份）；本地资源管理（来源/版本/状态/占用空间，删除确认+依赖检查）。
9. 0.24.0 起主程序不再内置媒体素材；本版为过渡版本，迁移后升级可继续使用。
10. 缺失/损坏→明确提示+导入入口+安全停用，不影响其他功能。
11. 导入检查路径安全、文件类型、资源标识、继承循环、元数据；不执行任意代码。
12. 转换不得长时间阻塞 Qt 主线程。

## 环境与基线（已完成）

- worktree 干净起步于 `39049ba`（0.23.4 + 文档更新）。
- 独立 venv：`CampusWidgets_ZCode/.venv`（Python 3.14.3，PySide6 6.10.3，PyInstaller 6.22.3）。**未被 git 跟踪，迁移到 main 后需按 README 重建。**
- 修改前基线：`python -m campuswidgets.theme_engine.validate` 通过；`unittest discover -s tests` 194 项全部通过（约 63s）。
- FFmpeg：`ffmpeg 9.0.2-full (gyan.dev)`，含 libvpx/libwebp，在 PATH。
- **缓存重建基准（临时副本）**：exusiai base 42.7s、the_legend_seeker 134.8s；重建结果与发行缓存**逐字节一致**（sha/几何/帧数/延时/透明区/底部基线全同）→ 转换管线确定性良好，导入复用缓存可行；转换耗时秒级~分钟级，必须后台线程+进度+取消。

## 架构决策（已定）

1. **本地目录布局**：`%LOCALAPPDATA%\CampusWidgets\pets\<game_id>\<character_id>\pet\<form_id>\<skin_id>\`，内含原始素材（webm/wav/png/dialogue.json）+ `render/`（缓存，可再生成）+ `skin.json`（元数据）。微调存 `<pets>/tuning.json`（与素材分离，更新素材不覆盖）。
2. **枚举与覆盖**：`pet_skins(engine, extra=…, locate_skin=…, tuning=…)`。`extra` 提供本地形态声明（与 manifest `pet_skins` 同构 dict，theme 用 SimpleNamespace(folder, game, id) 指向本地角色目录）→ 本地专属角色可枚举；`locate_skin` 返回本地皮肤目录 → 内置已迁移皮肤本地优先，回退链逐级解析（每级本地优先，缺失回内置）。内置枚举路径不变，validate/build_windows 仍用纯内置。
3. **skin.json 字段**（每套服装）：`schema_version`（=1，即格式版本，与渲染缓存 `CACHE_SCHEMA` 分开）、`identity`、`display`、`form_config`（含 promotion_bases）、`layout`（seat_y/walk_speed/facing/special_transform 快照）、`versions`（resource_version / text_version / min_app_version）、`origin`（builtin_migrated / imported）、`has_sources`、`imported_at`。**文本回退**：dialogue.json 缺 cue 时走现有 `PET_TEXTS` 默认文案，不报错。
4. **内置 manifest 版本字段**：`pet_skins.<form>.skins.<skin>` 增加可选 `resource_version`/`text_version`；form 级 `min_app_version`。内置值取 git 历史（exusiai base 0.17.6、legend_seeker 0.20.0、angelina 两套 0.20.5、amiya 三套 0.21.5；text_version 全部 0.22.2）。旧版本读取器会忽略未知键，向后兼容。
5. **微调模型**：`tuning.json`: `{skin_id: {walk_speed, facing, actions: {action: {scale, dx, dy, baseline}}}}`，None/缺省=默认。scale∈[0.5,2.0]，dx/dy∈±250，baseline 为所在缓存画布纵坐标（同 seat_y 空间）。special 动作默认变换= manifest `special_transform`，微调逐字段覆盖。
6. **转换**：`campuswidgets/pet_cache.py`（由 tools/build_pet_cache.py 重构）在工作线程执行；FFmpeg 探测顺序=设置路径→PATH；无 FFmpeg 时若导入包含合法 render/ 缓存（哈希匹配源文件）则直接复用；否则导入素材但标记"待生成缓存"并安全停用，明确提示。
7. **损坏安全**：`locate_skin` 返回前验证本地缓存可用，不可用→回退内置并标记；当前启用皮肤损坏→启动时禁用并提示。
8. **UI**：设置→桌面助手新增「桌宠资源管理…」；PetDialog 对本地专属角色增加页签并守卫 PRESETS 缺失；微调对话框含实时预览。

## 已完成（按提交顺序更新此节）

### 阶段 1：转换引擎与 pet_assets 扩展 ✅
- `campuswidgets/pet_cache.py`（新增）：scan/encode/plan_actions/build_skin/valid_cache/clean_cache/find_ffmpeg；回调 on_stage/on_progress；cancel 事件；失败抛 `ConversionError`；保持 ACTIONS 顺序与发行 manifest 一致；`crop_left(width) = (SIZE - width) // 2` 与原 crop 数学等价（曾出现新封装与发行缓存字节不一致，已修复并由测试锁定）。
- `campuswidgets/pet_assets.py`（修改）：
  - `PetSkin` 新增 `facing: int = 1`、`baselines: dict[str, int]`（画布坐标）。
  - `animation_layout(caches, transforms)` 改为按动作变换 dict（原 special_transform 仅 special 使用的行为保持）。
  - 新增 `validate_transform` / `merge_tuning`（declared 仅 special 传入；tuning 覆盖 scale/dx/dy，越界回退默认）。
  - `read_skin(..., tuning=None)`：tuning 覆盖 walk_speed/facing/动作变换/按动作 baseline（含 sit 覆盖 seat_y）；无 tuning 时行为与旧版完全一致。
  - `pet_skins(engine, *, strict, locate_skin, verify_sources, extra=None, tuning=None)`：统一遍历内置+extra。
- `tools/build_pet_cache.py` 改为 pet_cache 薄封装（110 行 → 37 行），重跑基线确认输出不变。
- 内置 3 个 manifest 已补 `resource_version` / `text_version`（form 级 `min_app_version`）。

### 阶段 2：本地资源库 `campuswidgets/pet_store.py`（新增，Qt-free）✅
`PetStore` 提供 `scan/record/status/locate_skin/declarations/load_skins/audit/tuning/set_tuning/reset_tuning/reset_tuning_action/inspect_import/stage_import/apply_import/migrate_builtin/builtin_folder/export_skin/delete_skin/clean_cache/rebuild_cache/integrity`。
- 布局：`<LOCALAPPDATA>/CampusWidgets/pets/<game>/<character>/pet/<form>/<skin>/` + `render/` + `skin.json`；微调独立存 `<pets>/tuning.json`（`schema_version=1`）。
- `locate_skin` 是本地优先闸门：需要元数据完整 **且** `cache_ready`，否则回落内置素材（保证需求 11/15/16）。
- `status()`：已停用 / 仅语音与文案 / 缺少素材 / 缓存就绪 / 缓存待生成。无 FFmpeg 导入 → 复制原件并标记 `cache_pending`，重建成功后才启用（需求 2/7/13）。
- `export_skin()` 的 `export.originals` 只列原始素材，缓存另记 `render_cache` / `render_cache_regenerable`。

### 阶段 3：接入桌宠窗口与设置 ✅
- `campuswidgets/pet_window.py`：持有 `store`，`load_skins/refresh_skins/audit`，按动作 `baselines` 计算 contact_height，初始 `facing`，素材损坏时安全停用且不影响其他模块。
- `campuswidgets/window.py`：创建 `PetStore` 并注入桌宠（`pet_store=...`）。
- `campuswidgets/settings_dialog.py`：新增「桌宠资源管理…」入口。
- `campuswidgets/pet_dialog.py`：新增「本地导入」页签，本地专属角色不再 KeyError；无内置主题时禁用「同时应用对应主题」。

### 阶段 4：`campuswidgets/pet_resources_dialog.py`（新增）✅
资源库表格（来源/版本/安装状态/占用空间）、导入预览与确认、迁移内置（进度+完整性检查）、导出、删除（使用中+继承依赖检查）、清理与重建缓存（后台 `ConvertWorker` 线程，可取消）、打开资源目录，以及逐动作微调 + 实时预览。
- 预览已改为通过 `pet_skins(..., locate_skin=store.locate_skin, extra=store.declarations(ENGINE), strict=False)` 以候选微调重新解析皮肤，再按 `skin.frames[action]` + 单一画布缩放比例绘制，接触线取 `baselines`/`seat_y`/`anchor[1]`；与 `pet_window.paintEvent` 的几何一致（`run` → `move`）。
- 微调表单与保存共用 `field_pairs()`，`candidate_tuning()` 只用于预览不落盘。

### 阶段 5：测试与冒烟 ✅
- `tests/test_pet_store.py`（新增，21 项）：导入分类与确认、缓存复用/清理/重建、打包回退、本地遮蔽与陈旧缓存回退、阿米娅式两层升变继承（`promotion_bases`、`dependents`）、同一角色两个本地形态、真实 `migrate_builtin`、微调独立保存/更新存活/单动作恢复/边界、删除、清单守卫、转换几何锁定。
- 测试暴露并修复 12 个缺陷：`_prune_unrecognized` 参数错误（迁移直接崩）、`declarations()` 折叠多形态、`migrate_builtin` 复制父形态 17MB 目录、`detect_pet_root` staticmethod 引用 `self`（导入功能完全不可用）、`stage_import` 参数数量错误、**重启后微调静默丢失（写盘缺 `schema_version`）**、`cache_pending` 未随重建/清理更新、仅语音服装被误判「已停用」（default.png / manifest 无条件要求）、仅改文本会递增 `resource_version`、重复/歧义的无效导入原因、`.staging-*` 目录出现在库中、store 自身目录可被当作导入源。
- `main.py` 新增 `verify_pet_resource_store()`（迁移 → 语音+内置动画组合 → 微调独立保存 → 导出 → 重导入识别为 duplicate → 对话框与预览跟随表单 → 删除后回退内置），在 `verify_desktop_companion` 中紧跟 `verify_amiya_companions` 调用。

## 下一步（按序）

1. 版本已升至 0.23.5；文档（AGENTS/README/ROADMAP/CHANGELOG）已更新。
2. 构建 `dist/0.23.5/CampusWidgets.exe`，实际启动验证并报告新旧体积。
3. 交互验收由用户完成；未通过项回到此处记录。
4. 后续接手者入口：`campuswidgets/pet_store.py`（模型与闸门）→ `campuswidgets/pet_resources_dialog.py`（UI）→ `main.py::verify_pet_resource_store`（端到端冒烟）→ `tests/test_pet_store.py`（回归）。
5. 0.24.0 才移除内置媒体；本版不得提前删除 `themes/**/pet`。

## 已知问题 / 注意事项

- `git ls-files` 检查 themes 时 grep 模式以 `/` 开头会被 MSYS 路径转换吞掉（此前误判"素材未跟踪"，实际全部跟踪）。
- `PySide6 QImage.constBits()` 返回定长 memoryview，不要 `.setsize()`（对比脚本曾踩坑）；`QImageReader` 取图用 `.read()`，没有 `.image()`。
- 冒烟测试断言 `preferences.pet_skin.count() == 7`：store 为空时枚举不得变化；本地 store 目录在冒烟临时目录内。
- 仅动效微调（未改素材）时**不要**触发全量 `pet_skins` 哈希校验：预览使用默认 `strict=False, verify_sources=True`（非严格模式已跳过全部哈希）。
- 被篡改的本地缓存不会写警告日志——store 层是静默回退内置，测试里不要在这种断言上用 `assertLogs`。
- 转换基准耗时：单套 43–135s；UI 必须显示进度且可取消。

## 测试结果记录

- 修改前：194 tests OK（0.23.4 基线）。
- 阶段 1 后：tests.test_pets 26 项 OK（改动仅 pet_assets/pet_cache）。
- 阶段 5 后（版本仍为 0.23.4 时）：`Ran 215 tests in 60.169s OK`。
- 版本号改为 0.23.5 后重跑：`.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"` → `Ran 215 tests in 54.102s OK`；`-m campuswidgets.theme_engine.validate` → exit 0。
- `QT_QPA_PLATFORM=offscreen .venv/Scripts/python.exe main.py --smoke-test` → exit 0（含桌宠资源库全链路）。

