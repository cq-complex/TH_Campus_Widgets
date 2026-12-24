# 桌宠运行与资源边界

## 三处资源

| 位置 | 责任 |
|---|---|
| 同级 CampusWidgets_Pets | assets 原件与 skin.json、golden 基准、独立媒体包、birthday 文本源。改素材先读该仓库的 docs/RESOURCE_SPEC.md、INHERITANCE.md |
| 主程序 | 运行时、导入、转换、微调、多实例、业务提示与 pet_birthdays.json 副本。保留历史 themes 下的 pet 目录与 legacy_pet_index.json；build_windows.stage_runtime_themes 排除主题目录的 pet，正式 EXE 不携带媒体 |
| %LOCALAPPDATA%/CampusWidgets/pets | 安装或手动导入的资源与 tuning.json。只有实际使用才访问；开发测试用临时 PetStore |

四段稳定键为 `game/character/form/skin`。物理路径为 `<根>/<game>/<character>/pet/<form>/<skin>/`。新 ID 用小写 snake_case，保留数字前导零，显示名保留官方大小写。形态、皮肤、主题键不可混用。不能将用户的本地库同步回开发仓库。

## 加载和变更

- `pet_store.PetStore.scan → locate_skin → declarations → load_skins`。同 ID 有效本地资源优先。开发环境可能有历史内置回退，正式包不可依赖。`audit` 查不可用原因。旧路径拒绝访问时可用 .recovery 独立副本，原路径恢复可读后优先原件。不得通过提权、删目录或修改 ACL 掩盖问题。
- `pet_package.stage_package` 先核对完整文件 SHA-256 与 RELEASES，再检查 schema、版本、清单和最小程序版本。`plan` 仅补缺，相同内容跳过，不同内容停止。`install_package` 经确认后移动，重新加载失败则逆序回滚。摘要白名单不等同于数字签名，不收录来源不明包。
- `pet_resources_dialog` 处理预览、编辑与后台转换。手动导入走 `inspect_import → stage_import → finalize_import`。验证路径、重解析点、身份、来源和依赖，素材作为数据读取。待转换资源需可见且可重试。重建或更新后刷新缓存与选择列表。导出区分原件与无原件的运行资产。
- `pet_assets.read_skin` 仅在当前形态内解析候选。普通皮肤缺语音时使用 base 语音与文本，视觉素材不跨普通皮肤回退。阿米娅的 guard__ / medic__ 先取 base_guard / base_medic 再取 base，分动作查找。base_medic 可仅为依赖。禁止通用递归引用。生日问候随实际语音来源，缺失时使用日常文案。
- `pet_cache.build_skin` 从原件构建固定画布的透明 WebP，参数以 manifest 和实际转换代码为准。不能逐帧独立裁剪。`PetStore.clean_cache` 检查每个 WebP 是否有同名 WebM，缺一则保留整套。不要直接清空 render。参考历史实验 [0.20.4](desktop-pet-0.20.4.md) 和 [0.21.8](desktop-pet-0.21.8.md)。

## 微调与运动

`tuning.json` 的 skins 按完整 ID 隔离。全套字段包括 walk_speed、facing、旧 resource_scale 和 bubble_gap。actions 下按动作保存 scale、dx、dy、baseline。官方布局先应用，个人仅覆盖显式字段。未设置与显式 0 要分清。单动作 0.25–3 倍，偏移 ±1024 px。脚部基线还须在对应画布内。旧版整体倍率非 100% 时保留撤销入口。`pet_assets.animation_layout` 与微调预览、实际绘制应共享变换。换动作先载入该动作的已应用值。

- `pet_state` 管选项、动作状态与一次性 interact/special。`pet_window.DesktopPet` 负责播放时钟、按帧延迟解码、绘制、语音、拖动和菜单。`pet_motion` 负责可见窗口平台、重力、抛体与 Shimeji。行走和奔跑的播放倍率应与位移匹配，镜像只在绘制时做。
- 站立时检测平台、任务栏、部件及随窗移动。高抛在完全出屏时隐藏窗口但继续模拟，关闭选项可召回。浮窗模式不参与下落，分静态及可交互动态。`window_order` 和全屏逻辑检查普通/完全置顶，隐藏时勿篡改启用状态。
- `CampusWindow.bind_pet / promote_pet / sync_extra_pets` 协调主宠与附加宠。`pet_text`、`pet_notices`、`pet_bubble` 与 DesktopPet.speak 联动。按主宠、随机或全部路由，并针对实际桌宠选词。梦境等敏感操作限制反馈数量，不显示正文或私人标签。
- 改完按 [测试矩阵](TESTING.md) 分别走开发资源、剥离媒体、临时安装包和纯本地导入路径。
