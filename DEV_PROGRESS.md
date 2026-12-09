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

### [进行中] 阶段 1：转换引擎与 pet_assets 扩展
- `campuswidgets/pet_cache.py`（新增）：scan/encode/plan_actions/build_skin/valid_cache/clean_cache/find_ffmpeg；回调 on_stage/on_progress；cancel 事件；失败抛 `ConversionError`；保持 ACTIONS 顺序与发行 manifest 一致；half_offset=(SIZE-width)//2 与原 crop 数学等价。
- `campuswidgets/pet_assets.py`（修改）：
  - `PetSkin` 新增 `facing: int = 1`、`baselines: dict[str, int]`（画布坐标）。
  - `animation_layout(caches, transforms)` 改为按动作变换 dict（原 special_transform 仅 special 使用的行为保持）。
  - 新增 `validate_transform` / `merge_tuning`（declared 仅 special 传入；tuning 覆盖 scale/dx/dy，越界回退默认）。
  - `read_skin(..., tuning=None)`：tuning 覆盖 walk_speed/facing/动作变换/按动作 baseline（含 sit 覆盖 seat_y）；无 tuning 时行为与旧版完全一致。
  - `pet_skins(engine, *, strict, locate_skin, verify_sources, extra=None, tuning=None)`：统一遍历内置+extra。
- 验证：`tests.test_pets` 26 项 OK；validate 通过。（全量回归在阶段完成后重跑）

## 下一步（按序）

1. `tools/build_pet_cache.py` 改为 pet_cache 薄封装并重跑基线对比确认输出不变。
2. `campuswidgets/pet_store.py`：PetStore（scan/locate_skin/declarations/tuning/audit/迁移/导入预览/更新/导出/删除+依赖/缓存清理/空间统计）；WIP 测试。
3. 内置 3 个 manifest 加版本字段；`validate.py` 校验。
4. `pet_window.py` 接入 store、reload_skins、按动作 baseline 的 contact_height、初始 facing、安全停用；`window.py` 创建 store 并传入。
5. `pet_resources_dialog.py` + `settings_dialog.py` 入口 + `pet_dialog.py` 本地页签。
6. `tests/test_pet_store.py`；全量回归。
7. `main.py` 冒烟扩展（迁移→微调→导出→重导入→删除回退，全程无 FFmpeg 依赖）。
8. 文档与版本号 0.23.5；构建 EXE；交互验证；Commit。

## 已知问题 / 注意事项

- `git ls-files` 检查 themes 时 grep 模式以 `/` 开头会被 MSYS 路径转换吞掉（此前误判"素材未跟踪"，实际全部跟踪）。
- `PySide6 QImage.constBits()` 返回定长 memoryview，不要 `.setsize()`（对比脚本曾踩坑）。
- 冒烟测试断言 `preferences.pet_skin.count() == 7`：store 为空时枚举不得变化；本地 store 目录在冒烟临时目录内。
- `PetDialog` 的 `PRESETS[skin.id.split("/")[1]]` 对本地专属角色会 KeyError，需守卫。
- 转换基准耗时：单套 43–135s；UI 必须显示进度且可取消。

## 测试结果记录

- 修改前：194 tests OK（0.23.4 基线）。
- 阶段 1 后：tests.test_pets 26 项 OK（改动仅 pet_assets/pet_cache）。
