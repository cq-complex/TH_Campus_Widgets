# 需要保留的设计决策

这里记录变更的理由与验证入口。版本顺序查 [CHANGELOG](../CHANGELOG.md)，当前限制见 [KNOWN_ISSUES](KNOWN_ISSUES.md)。后续改变决定时同时更新依据和回归用例。

| 决策 | 保护的场景 | 验证入口 |
|---|---|---|
| 保留主题 ID 映射并分离主题名和资源 ID | 同名跨游戏角色、乌啾与国度、历史随机套组都要独立 | test_theme_engine、test_theme_rotation |
| 不在复选框回调中销毁原树 | 0.18.1 之前快速点按可能导致 Qt 原生闪退，退出后的临时目录警告不能作为根因 | test_todo_clicks、test_todo |
| 按事件 ID 与实例 due 处理关闭 | 双击和旧弹窗不能连带完成下一次，最后一期才按设置回收 | test_event_options、test_data |
| 番茄钟按实际有效区间结算 | 暂停跨日和恢复后预计结束时间可能改变，不能沿用初始起点 | test_study_views、test_planning、源码冒烟 |
| 计划先预览再写入 | 保护用户锁定、固定课、考试、睡眠与生活时间，无可行解要显示原因 | test_adaptive、test_planning |
| 隐藏浮窗仅影响临时可见性 | 全屏期间不改启用状态，不堆积过期提醒。高优先级事件有单独通知策略 | window.tick、test_adaptive、手测多屏 |
| 额度窗口在接收时判定 | ChatGPT 与 Antigravity 同时要求余量未消耗、重置倒计时等于完整周期或比它短 1–2 秒。缺失重置时间不作推断。百分比仅在展示时取舍小数。隐藏某提供商浮窗会暂停它的自动查询，手动刷新保留 | test_widgets、test_antigravity_quota、test_multi_quota |
| 0.24.0 起正式 EXE 不含桌宠媒体 | 控制体积，独立升级。0.24.4 起运行包中的 WebP 可能没有 WebM 原件 | test_pet_package、test_pet_store |
| 按动作固定画布，字段级合并 | 避免逐帧跳动，官方补正不抹去个人偏移。旧整体倍率保留可撤销入口 | test_pets、main.py 的资源微调冒烟 |
| 阿米娅以升变服装表达差异 | 同一角色，不同语音归属，允许仅语音依赖，不复制大文件 | test_pet_package、Pets 的 test_package |
| 作息界面归睡眠健康 | 0.25.0 已移除 WidgetsPanel.sleep_box，入口为 SleepPage.routine_box，旧配置仍需读取 | test_sleep、源码冒烟 |
| 情绪与梦境默认保密 | 用户可分别控制导出与反馈，默认仅一个桌宠反馈梦境，不外显隐私内容 | test_mood、test_dreams |
| 使用普通权限及隔离配置 | 自启、更新、回退版本均不能要求用户关闭 UAC 或破坏原数据 | test_profile、test_startup、test_data_reset |
