# 主题与文案开发

## 注册与校验

1. 核对用户给出的游戏、角色、内部 ID、颜色、头像和异格。`themes/catalog.json` 的 games 顺序决定浏览器顺序，themes 数组决定注册顺序。角色键全局唯一，使用小写 snake_case。空组可保留。仅预留头像的目录不要写 manifest 或注册。
2. 在 `themes/<game>/<id>/` 放 `manifest.json`、`texts.json` 与 `avatar.png` 或 `avatar.webp`。参见 [陈的清单](../themes/arknights/chen/manifest.json)。schema_version 当前为 1，id 和 game 必须匹配目录。name、tone_name、accent、avatar 决定名称、语气、调色板键和头像文件。头像路径不得逃出资源目录。accent 必须在 accents 内有浅色及深色六位色值。不要随意改变既有 dream_text_version 的语义。
3. 默认包在 `themes/default/default/`。texts 包含 normal 和 dialect 两个字符串映射。无方言时后者用空对象。启用方言同时声明 manifest.dialect 的 name、classification 以及方言文案。不要在用户可见处擅加 CV 和排行。跨游戏原型和再旅者用双向 counterpart，如 typhon ↔ endfield_typhoeus。
4. 给全新人物查证角色身份、称呼、语气、游戏版本及方言，保留来源供审核。按场景原创，不混用同名角色，不擅改已有原创文本。健康与日程分析先产出确定的事实再选文案，不让文案改变数据口径。
5. 执行 `python -m campuswidgets.theme_engine.validate` 及 test_theme_engine、test_theme_rotation，检查明暗配色、预览、当前定位、随机套组、独立颜色与语气切换。固定文案基准 `tests/fixtures/theme_0161.json` 不随实现重写。

## 新增文案键

`campuswidgets/theme_engine/__init__.py` 暴露 `text = ENGINE.resolve`。比如 `text(tone, "routine.wake_greeting", time="07:00")`。按功能命名，先定参数、缺参回退和隐私边界，再补默认文本。`theme_engine/validate.py` 的 FIELDS、REQUIRED、PERSONAL 等集合声明参数、必填与覆盖统计。新增参数要同步调用方和占位符测试。

| 查找次序 | 规则 |
|---|---|
| 1 | /dialect 语气优先查当前角色 dialect |
| 2 | 同角色 normal |
| 3 | default.normal |
| 4 | SAFE_TEXT 和调用方 fallback |

格式化失败继续尝试下一层；避免将任意用户输入当作格式模板。运行时允许回退。明确要求全角色覆盖的功能须逐一核实所有 normal 和已启用 dialect，校验退出 0 不能证明每句符合人物语气。

## 兼容与分工

- `migration.canonical_id` 保留旧 territoriya → ukusik 的映射及 /dialect 后缀，国度始终为 arknights_territoriya。`canonical_presets` 负责轮换套组归一与去重。不要恢复 0.18.0 已移除的旧接口。
- arknights_durin 与 genshin_durin、stellasora_chixia 与 wuwa_chixia 必须分别加载，禁止按读音或英文名推断文件。
- 通用业务文案随主程序。桌宠形态、语音和皮肤专属文本见 [桌宠系统](PET_SYSTEM.md)。主题可无桌宠，也不能从主题 ID 推断所有桌宠资源路径。
