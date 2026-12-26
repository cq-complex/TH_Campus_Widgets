# Windows 测试与构建

## 准备

在主仓根目录使用 PowerShell。优先使用已有 .venv，CI 目前为 Windows 2022、Python 3.13。新环境按 [requirements.txt](../requirements.txt) 安装固定版本。下列步骤只在确需准备依赖时执行。

~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
~~~

测试使用合成数据、临时数据库、临时 PetStore 和模拟的查询/注册表。`QT_QPA_PLATFORM=offscreen` 仅隔离显示，不能替代临时档案；不要直接启动不带冒烟参数的 EXE 做自动化。不要为测试读取真实健康资料、更改自启、调用有费用的额度服务或关闭 UAC。

## 功能版本验收

在新的 PowerShell 会话逐条执行，任一步非零先排查。对照 unittest 最后报告中的 failures、errors、skipped 和实际运行数。上一次通过数量见 [接手单](../HANDOFF.md)，不要以固定数量代替当前结果。

~~~powershell
$py = '.\.venv\Scripts\python.exe'
$env:QT_QPA_PLATFORM = 'offscreen'
& $py -X utf8 -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw '回归失败' }
& $py -X utf8 -m campuswidgets.theme_engine.validate
if ($LASTEXITCODE) { throw '主题校验失败' }
& $py -X utf8 main.py --smoke-test
if ($LASTEXITCODE) { throw '源码冒烟失败' }
~~~

资源联调时先确认同级 Pets 仓库同时提供当前包及旧包。`tests/test_pet_package.py` 有 skipUnless，缺包可跳过，须如实报告。定向命令示例为 `& $py -X utf8 -m unittest discover -s tests -p 'test_pet*.py' -v`。修改转换逻辑时还要在临时素材副本运行真实 FFmpeg，stub 不能证明保留 Alpha。

## 生成与验证 EXE

`build_windows.py` 会调用 PyInstaller 并带 --noconfirm。先检查输出位置，禁止覆盖同版历史产物。默认使用 `dist/<版本>/`，复验已有版本时指定全新的隔离输出目录。

~~~powershell
$v = & $py -c 'from campuswidgets import __version__; print(__version__)'
if ($LASTEXITCODE -or !$v) { throw '版本读取失败' }
$out = "dist/$v"
if (Test-Path -LiteralPath $out) { throw '输出目录已存在，请核对并另选空路径' }
& $py -X utf8 build_windows.py --distpath $out
if ($LASTEXITCODE) { throw '构建失败' }
$exe = Get-Item -LiteralPath "$out/CampusWidgets.exe" -ErrorAction Stop
if ($exe.VersionInfo.FileVersion -ne $v) { throw '文件版本不符' }
Get-FileHash -LiteralPath $exe.FullName -Algorithm SHA256
$p = Start-Process -FilePath $exe.FullName -ArgumentList '--smoke-test' -WindowStyle Hidden -PassThru
if (!$p.WaitForExit(260000)) { throw "冒烟超时，请检查本次测试进程 $($p.Id)" }
if ($p.ExitCode -ne 0) { throw "冒烟失败 $($p.ExitCode)" }
~~~

用 PyInstaller.archive.readers.CArchiveReader 检查 toc 与打包 CHANGELOG。应有主题、头像、生日增量、旧资源索引，不能有主题 pet 目录或桌宠 WebM/WAV。CI 配置见 [.github/workflows/windows.yml](../.github/workflows/windows.yml)。本地及托管环境均等待打包冒烟最多 260 秒。Windows CI 从 RUNNER_TEMP 解析真实路径，并为后续步骤指定专用 TMPDIR、TEMP 和 TMP。避免短路径或联接使测试素材被误判为重定向。不得绕过 PetStore 导入路径检查。

## 回归矩阵

测试名称对应 tests/test_*.py。在完整回归之外按修改补足实机观察。

| 范围 | 定向套件 | 关键场景 |
|---|---|---|
| 课程与时间轴 | timetable、html_timetable、markdown_timetable、study_views | 跨周、午夜、当前节、短区间、重叠与跳转 |
| 事件和计划 | data、event_options、adaptive、planning | 到期去重、提前关闭重复实例、跨日、无解、锁定与撤销 |
| 待办与番茄钟 | todo、todo_clicks、study_views、planning、recycle | 父子快速连点、双窗口同步、暂停重启、跨日实际秒数 |
| 跨模块联动 | integration、源码与打包冒烟 | 课程筛选与预填、课程分类变更、截止点、年度重复、当日回顾、长列表 ID、暂停换任务与回收恢复、年度查询次数 |
| 生活分析 | life、源码及打包冒烟 | 空样本、跨日、目标迁移、任务回收、计划执行、关联配对、隐藏记录与预览脱敏、四种图表和无效范围 |
| 健康 | sleep、dreams、nutrition、activity、mood | 同日多段、缺失与零值、隐私、旧数据导入、删除恢复 |
| 显示及系统 | display、appearance、adaptive、profile、startup、data_reset | 小字号、深浅切换、不同 DPI 多屏、全屏恢复、普通权限、临时档案 |
| 额度 | widgets、online_quota、antigravity_quota、multi_quota | 离线检查整期与临近重置进度、多模型窗口、重试、并发、重置、原始满额与时间容差、小数和隐藏后停查。冒烟测试覆盖浮窗复选框联动及主界面和浮窗的单双环切换与居中 |
| 主题与桌宠 | theme_engine、theme_rotation、pets、pet_store、pet_package | 空库、同名回退、损坏资源、安装回滚、不可再生缓存、微调、拖放与多实例 |

## 只改文档或维护脚本时

两仓分别运行 `python -B tools/test_handoff.py`、`python -B tools/verify_handoff.py --strict`、`git -c core.whitespace=cr-at-eol diff --cached --check`。若只有一份检出，先跑普通模式并注明缺失证据。核对应用与资源的源码、版本及历史构建摘要不变。此类维护不构建新 EXE。
