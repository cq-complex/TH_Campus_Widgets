# 架构地图

[接手单](../HANDOFF.md) · [数据模型](DATA_MODEL.md) · [决策记录](DESIGN_DECISIONS.md)

除根入口外，下表路径相对于 `campuswidgets/`。程序采用一个 Qt 事件循环。先查对应类和方法，再沿信号、存储和展示三个方向检查影响范围。

## 启动和界面生命周期

1. `main.py:main` 解析参数，在 QApplication 之前处理显示环境。`run` / `run_profile` 处理实例、配置兼容、数据连接和主窗。`--smoke-test` 使用临时目录，普通入口会接触真实档案。
2. `instance.py`、`profile.py`、`startup.py` 分别负责实例协调、新版数据兼容及登录启动。`display.py`、`typography.py`、`window_order.py` 管 DPI、字号、层级与全屏。重启和退出要考虑托盘、已显示浮窗、子窗口及后台查询。
3. `window.py:CampusWindow` 协调页签、设置、托盘、提醒和定时更新。`settings_dialog.py` 同时有即时生效与暂存项目，修改设置检查加载、应用、确定、右上角关闭和重启。`interface_copy.py` 负责界面文案适配。
4. `CampusWindow.tick` 取当前时间，处理全屏与主题轮换、计划提示、到期和回收、作息与健康页、额度状态、提醒领取和浮窗刷新。不要在此做同步网络、转码或反复创建大型控件。全屏隐藏应保留计时、查询与原启用状态。

## 功能入口

| 任务 | 输入、运算与存储 | 交互与输出 |
|---|---|---|
| 学期和课程 | timetable、course_catalog、course_options、attendance、html_timetable、markdown_timetable | term_manager、course_catalog_dialog、schedule_dialogs、timetable_grid、week_view |
| 事件与倒数日 | data、event_options、countdown_days | event_editor、repeat_editor、window、countdown |
| 待办、备考与专注 | todo、study_plan、pomodoro、data | todo_panel、study_plan_dialog、widgets、浮窗 |
| 自适应规划 | planning_context 提取业务数据，adaptive_plan 计算，adaptive_store 持久化与撤销 | adaptive_dialog、时间轴、桌宠 |
| 时间轴 | calendar_schedule.schedule_range、event_occurrences、timeline_lanes | window.timeline_schedule / open_timeline_entry、timeline_dialog、浮窗 |
| 睡眠、梦境与作息 | sleep_store、sleep_analysis、dreams、routine、widgets | sleep_page、dream_page、作息设置与提示 |
| 饮食、运动、情绪 | nutrition、activity、mood | 同名 *_page 模块、规划输入、统计与导出 |
| 生活分析 | life_stats 按日读取各业务源，life_goals 记录已生效的目标，life_report 生成脱敏快照 | life_page、life_charts、day_review、规划预览与单桌宠回应 |
| 额度 | quota 处理 ChatGPT，antigravity_quota 处理 Google Antigravity CLI，online_quota 处理在线提供商，credentials 管凭据 | widgets、settings_dialog、countdown、pet_notices |
| 数据生命周期 | data、retention、profile、data_reset | recycle_dialog、reset_dialog |
| 主题与轮换 | theme_engine、theme_engine/migration、theme_rotation | theme_dialog、theme_rotation_dialog、interface_copy，见 [主题指南](THEME_GUIDE.md) |
| 桌宠 | pet_store、pet_assets、pet_state、pet_motion | pet_window、pet_dialog、pet_bubble、pet_resources_dialog，见 [桌宠系统](PET_SYSTEM.md) |

## 三条常用追踪路径

- 事件缺提醒时，从编辑器输出及 `clean_record` 查起，核对 `Store.events` 中的 due、repeat、提前量与优先级。`delete_due_events` 可推进循环并提供最终通知，`claim_reminders` 做去重。继续检查 `check_pet_notices`、`update_countdowns`、全屏过滤、`notify`。已领取与实际弹窗是两个观察点，禁止为重试而清空真实去重表。
- 生活分析和饮食综合趋势共用 daily_execution 批量读取区间数据。day_review 只在本机按所选维度连接时间轴和报告，原事项名称不进入导出。日程完成、任务变更和专注状态变化仅在概览启用时合并刷新。
- 长列表由 search_choice 的代理模型检索，提交时映射回原索引并保留稳定 ID。course_catalog_dialog 复用课程分类、事件编辑器和待办，选定周次用于定位实际日期。
- 修改计划时，`planning_context.fixed_constraints` 整合固定安排，`PlanTask`、`Constraint` 进入 `build_plan`。预览 `PlanBlock` 和 `Unscheduled`，确认后才存。核对时间轴、锁定块、已完成块、撤销和实际专注记录。备考另由 `calculate_review` 预览、`save_review` 写入待办，保留共用番茄钟。
- 新增统计时，先看 `sleep_summary`、`daily_sleep_totals`、`dreams.report`、`nutrition.known_totals`、`daily_activity`、`mood.summarize` 以及计划执行记录。按日期口径聚合，过滤禁用模块与隐私内容。生活报告只在打开、切换范围或手动刷新时汇总。展示和导出在筛选完成后共用 snapshot。未来规划见 [路线图](../ROADMAP.md)，不要据此提前写新功能。
