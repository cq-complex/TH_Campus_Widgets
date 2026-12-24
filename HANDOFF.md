# CampusWidgets 接手单

先读 [开发规范](AGENTS.md)，再查 [模块地图](docs/ARCHITECTURE.md) 和 [待验证事项](docs/KNOWN_ISSUES.md)。新会话可直接运行以下 PowerShell 命令。

~~~powershell
Set-Location 'C:\Users\ASUS\Documents\Custom_Toolkits\CampusWidgets'
git status -sb
git log -3 --oneline
.\.venv\Scripts\python.exe -B -X utf8 tools/project_status.py
.\.venv\Scripts\python.exe -B -X utf8 tools/verify_handoff.py
~~~

其他机器可从仓库根目录开始，缺少虚拟环境时见 [测试手册](docs/TESTING.md)。同级 `CampusWidgets_Pets` 为独立仓库，`CampusWidgets_ZCode` 仅存档。默认开发分支 `main`。无新需求时不要提前开发路线图、推送或发布。

## 当前交付

| 项目 | 最近确认的事实 |
|---|---|
| 主程序 | 0.25.4，心有晴雨系列。由 Antigravity 开发，功能提交 `256aafe`，本地 Verified |
| 前一版 | 0.25.3 `9bd9f1e`、0.25.2 `d3c1983`。均未发布。上次正式发行 v0.25.1，检查时本地 origin/main 为 `d224157` |
| 配套资源 | Pets 0.1.1 `16c10d4`，仍可安装 0.1.0。生日增量沿用 0.25.2 |
| 构建记录 | `dist/0.25.4/CampusWidgets.exe`，67,505,932 B。SHA-256 为 `e417dc8c058873ea3067fe66d0d619c58c2413c818af9a98cd1fb0229103fe15` |
| 功能版本验证 | 268 项主程序测试、主题校验、源码与 EXE 冒烟（offscreen）通过。构建时包内 CHANGELOG 与当时源码一致，无桌宠媒体。后续补录的 Agent 署名未回写既有 EXE。配套资源未改动。 |

[近期更新](CHANGELOG.md) 新增「Google Antigravity 额度」提供商（通过本机 `agy usage --json` 只读查询），参照 ChatGPT 套餐额度显示双环、倒计时、动态额度提醒、时间轴与桌宠提醒。本机未安装 `agy`，实际 CLI 联调与桌面视觉需用户环境确认。

当前没有待续写的功能任务。后续按用户指令选择任务。实际桌面仍需观察溶溶月校准、高抛体验及 Antigravity 实机查询效果，禁止把自动测试等同于人工验收。下次若要求发行，先按 [发行手册](docs/RELEASE.md) 重新确认上次发行和本次范围。

## 交给下一位 Agent

可复制这段话，并在末尾附上具体任务。

> 先读 CampusWidgets 的 AGENTS.md 与 HANDOFF.md，核实当前目录、Git 状态和最近验证记录，按任务查架构及测试手册。涉及桌宠素材时再读同级 CampusWidgets_Pets 的指引。保留历史工作树和用户数据。只按本次明确需求操作，不推送、不发布。

如果工作中断，复制下表并填入「当前交付」下方。每次接手先核对实际文件，完成后把结论并回交付记录。

| 项目 | 待填写 |
|---|---|
| 参与开发的 Agent | 按参与顺序保留各阶段开发者名称和分工，交付时核对 CHANGELOG 署名 |
| 目标与边界 | 指定版本、需求原意、最新修正、尚未授权的操作 |
| 本地现场 | 当前工作树和分支、起点提交、用户预存的改动、本次改动文件 |
| 已完成 | 可复验结果、测试命令及退出码、已知跳过与产物位置 |
| 阻塞与尝试 | 复现条件、已试方案、错误摘要，去掉私人内容 |
| 下一步 | 第一条可安全执行的命令、剩余验收、是否需要用户决定 |

## 更新交接

- 启动时在本仓根目录运行 `python -B tools/project_status.py`，需要机器读取时加 `--json`。工具只使用 Python 3.11+ 标准库与本地 Git，不启动程序、不联网。输出含修改文件名，分享前检查隐私。上游差值来自已有跟踪引用。
- 功能改动完成后先审查并暂存预期源码、资源和测试。`unstaged_inputs` 应为 False。核对测试及产物后，把状态输出的 `baseline` 对象更新到下方唯一的 JSON 块，同时更新上文状态、验证与遗留项。`index_sha256` 来自脚本 INPUTS 范围的 Git 暂存条目，排除文档和交接工具，避免提交自身导致过期。新增构建输入时扩充 INPUTS。不要复制未审查的摘要来消除错误。
- `python -B tools/verify_handoff.py` 检查基线、文档、版本及逐版 Agent 署名格式。署名归属由交接双方核实。普通检出缺少本地产物或同级仓库会警告，`--strict` 下按失败处理。可用 `--peer "另一仓库根目录"` 指定实际路径。退出 0 表示所执行检查通过，非零需查错。它不验证自然语言、实际运行、远程状态或授权。如同级资源仓存在，还会比对实际运行包与程序白名单。提交后重跑，实际 HEAD 用 Git 查询，无需再提交一次来记录自身哈希。
- 若中途交接，保留上一次通过的基线。另写明目标与最新需求、改动路径和未提交工作、已验证与失败命令、未解决原因、下一步及禁止操作。不要把进行中的状态写成已验收。

## 可核验基线

~~~json
{
  "app_version": "0.25.4",
  "registered_themes": 105,
  "dialect_themes": 11,
  "latest_pets": "0.1.1",
  "pets_sha256": "6c2d3d7da9a71f1101fd8cc7ad788835bd6ac72b37f900a3e7c1887137bb0483",
  "birthday_text_version": "0.25.2",
  "index_sha256": "eb80ab05366f2f0a54d47cc2e000838d49039ccbb083a3912dcdf0abec06d842"
}
~~~
