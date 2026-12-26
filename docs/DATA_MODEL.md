# 数据、迁移与隐私

## 存储边界

正常 Windows 档案根为 `%LOCALAPPDATA%\CampusWidgets`。`main.py:run_profile` 连接 `campuswidgets.sqlite3` 和 INI 格式的 `settings.ini`。`profile-version.json` 用于档案版本识别，`pets/` 是独立本地资源库。API 凭据不属于数据库导出。不要收集个人文件作为测试样本。

`data.Store` 打开时会初始化和迁移表。只读排查不要对真实数据库构造 Store。`profile.py` 对较新档案使用副本和校验路径，旧版本不可改写较新版本的原库。数据库迁移、JSON 导入版本、档案版本、主题 schema 和媒体包版本彼此独立。

## 关联速查

| 领域 | 主表及键 | 修改前必须检查 |
|---|---|---|
| 课表 | terms → term_courses.term_id，course_categories、term_course_metadata、term_attendance_weeks | 课程分类 ID 与具体课程 ID 分离。保留跨节、班次、周次与历史 courses。分类合并确认考试、待办及课程关联 |
| 事件 | events、event_options.details、event_locations、event_auto_delete | 检查 due / end 和关联的 quiz_course_id。固定小测可用 dates 序列，不能展开成大量独立事件 |
| 提醒与倒数日 | dispatched、event_countdowns、countdown_snapshots、event_completions、countdown_days | 循环实例用 id 和 due 区分。秒与旧分钟迁移见 _upgrade_reminder_units。日期倒数与事件闹钟是不同功能 |
| 待办 | todos.id、parent_id、completed_at、course_id、exam_id、manual_focus_ms | 父子级联删除前归档整个结构。保留排序、starts_at、due_at、deadline_at、预计分钟和可拆分性 |
| 规划与专注 | adaptive_blocks、adaptive_undo、adaptive_focus、adaptive_pause、adaptive_notices、pomodoro_daily、pomodoro_pause* | Store.planning_task 通过作业 ID 和到期时间核实归属。跨日分摊，暂停不计时，避免重复结算 |
| 睡眠与梦境 | sleep_journal、sleep_daily、dreams.sleep_id、wake_greetings | 按醒来日检查长短睡眠和每日评分。多条梦境与片段可关联同段睡眠。删除与恢复须保持关联 |
| 饮食与运动 | nutrition_rows、nutrition_config、nutrition_notices、activities、activity_settings、activity_alerts | 保存当时食物数据、营养单位和来源，不用新食品库覆盖历史。估计值与未知值分开 |
| 情绪 | mood_entries、mood_settings、mood_alerts | Windows 上 seal/unseal 使用当前用户 DPAPI，不能保证原始数据库跨账户可解密。非 Windows 的 JSON 路径不提供同等保护 |
| 生活分析 | life_goals(kind, day, amount) 记录睡眠及运动分钟、饮用水 mL | 每日最后一次有效设置，同日同类导入冲突回滚。旧数据无历史目标时留空。待办自动回收用 automatic 标识，旧归档不推测来源 |
| 回收 | recycle_bin、restored_event_deadlines | 检查恢复冲突、原有完成状态、自动回收等待期、已恢复的过期事件和彻底删除确认 |

## 导入、备份与变更

- `Store.import_json` 接受 v1–4，课程和事件先校验及检查重复 ID，v3 起导入 timetable，v4 加入 countdown_days。可带 sleep、mood、activity、nutrition 和 life_goals。事务中关联记录失败应整批回滚。检查各子模块专用导入规则。
- 待办 manual_focus_ms 只累计直接关联的番茄钟专注毫秒，旧记录从 0 起算，不补造历史关联。规划安排内的专注仍以 adaptive_focus 为准。规划估算合并两路时间，日统计只读番茄钟记录，切换任务时按实际分段结算。回收恢复保留直接关联累计。
- 校园安排只按计划课节与事件发生日计数，课间不计入课时。跨日区间按日期显示在时间轴，事件统计仅在开始日记一次。手动归档和自动回收不混计。
- `Store.export_json` 生成 v4 数据，未覆盖所有待办、专注、规划、回收站、INI 或媒体。完整迁移需另行核对这些数据。不要把业务 JSON 当作整机备份。SQLite 有 WAL 时不可只复制主文件，优先在隔离副本使用 SQLite 一致性备份。
- `SleepStore.export` 包含原始梦境。面向分享的睡眠报告要按选择脱敏，默认不带正文与私人标签。主导出默认不含情绪，显式 include_mood 才含，隐藏项另由 include_hidden 控制。导出可能为明文。不要将梦境、私人情绪、密钥写进气泡、日志或 Git。
- 修改表时同步检查初始化、旧表增列与默认值、读写校验、导入导出、回收恢复及新版档案保护。`PRAGMA user_version` 在这里还用于旧提醒单位识别，不可随程序版本随意递增。用临时旧库跑两次初始化，验证幂等、关联数、冲突与失败回滚。
- 生活分析的 HTML 与 JSON 报告仅用于查看，默认排除情绪、实际日期和逐日数据。不能替代备份。统计维持未知、未填写、明确否认、零值的区别。梦境回忆率及噩梦频率标明分母。HRV、评分、运动估算和设备睡眠阶段不作诊断或单独决定任务量。角色语气不能改变计算结果。
