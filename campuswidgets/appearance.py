from dataclasses import dataclass

from . import game_tones, reality_tones, sui_tones
from .dialects import EVENT_KINDS, dialect_variant
from .empty_course_copy import DIALECT_EMPTY_COURSES, EMPTY_COURSES
from .operator_tones import COURSE_ATTENDANCE_COPY, COURSE_CLOCK_COPY, OPERATOR_TEXT, OPERATOR_UI, SCHOOL_REMINDERS
from .study_operator_tones import OPERATORS

VOICES = {
    **game_tones.VOICES, **reality_tones.VOICES, **sui_tones.VOICES,
    **{key: {
        "test_message": tone.preview,
        "test_title": f"{tone.name} · {tone.heading}试送",
        "countdown_title": tone.heading,
        "countdown_extra": f"{tone.heading} · 另有 {{count}} 项",
        "reminder_title": f"{tone.heading} · 提醒",
        "course_reminder_title": f"{tone.heading} · 上课",
        **{f"{kind}_reminder": "{kind}「{name}」 · {due}{place}。" + line
           for kind, line in zip(EVENT_KINDS, tone.events, strict=True)},
    } for key, tone in OPERATORS.items()},
}
COURSE_NOTES = {**game_tones.COURSE_NOTES, **reality_tones.COURSE_NOTES, **sui_tones.COURSE_NOTES,
                **{key: tone.course for key, tone in OPERATORS.items()}}
ATTENDANCE_NOTES = {**game_tones.ATTENDANCE_NOTES, **reality_tones.ATTENDANCE_NOTES, **sui_tones.ATTENDANCE_NOTES,
                    **{key: tone.attendance for key, tone in OPERATORS.items()}}

@dataclass(frozen=True)
class Accent:
    label: str
    light: str
    dark: str


ACCENTS = {
    "blue": Accent("蓝色", "#2655a6", "#7daaff"),
    "green": Accent("绿色", "#236744", "#83d5a5"),
    "red": Accent("红色", "#a63440", "#ff9da7"),
    "pink": Accent("粉色", "#a13371", "#f4a3d0"),
    "teal": Accent("蓝绿色", "#17666c", "#78d4d0"),
    "yellow": Accent("黄色", "#795606", "#f4d577"),
    "purple": Accent("紫色", "#6443a0", "#c3adff"),
    "lime": Accent("黄绿色", "#516714", "#c0df71"),
    "lavender": Accent("淡紫色", "#6f518f", "#dec7fc"),
    "orange": Accent("橙色", "#a04913", "#ffb57b"),
    "snow_blue": Accent("雪蓝色", "#3e6584", "#c4e7fb"),
    "blue_gray": Accent("蓝灰色", "#485d74", "#a9bdd3"),
    "gray": Accent("灰色", "#565b63", "#cfd1d5"),
    "sky_blue": Accent("天蓝色", "#176497", "#85cefa"),
    "sea_blue": Accent("海蓝色", "#07557a", "#76d3ed"),
    "wheat_yellow": Accent("麦黄色", "#81561c", "#efc67d"),
    "light_cyan": Accent("浅青色", "#24727a", "#a6eceb"),
    "grass_green": Accent("草绿色", "#456d24", "#a9db73"),
    "blue_violet": Accent("蓝紫色", "#4d4da5", "#aaa6ff"),
    "ink_green": Accent("墨绿色", "#22564c", "#72c6aa"),
    "magenta": Accent("洋红色", "#a32a60", "#ff9bc7"),
    "bright_blue": Accent("亮蓝色", "#065dbf", "#6cbbff"),
    "deep_blue": Accent("深蓝色", "#203a74", "#a0b1f5"),
    "red_purple": Accent("红紫色", "#8c286e", "#ed91dc"),
    "brown": Accent("棕色", "#784833", "#d9aa92"),
    "dark_gray": Accent("深灰色", "#3e4148", "#9da1a9"),
    "deep_red": Accent("深红色", "#81243d", "#ed809b"),
    "light_green": Accent("浅绿色", "#41723c", "#b3e5a5"),
    "light_yellow": Accent("浅黄色", "#78652c", "#f9e7a7"),
}
TONES = {"default": "默认语气", "kaltsit": "凯尔希/凯尔希·思衡托", "haruka": "遥",
         "amiya": "阿米娅/阿米娅（近卫升变）/阿米娅（医疗升变）", "priestess": "普瑞赛斯",
         "exusiai": "能天使/新约能天使", "lemuen": "蕾缪安", "angelina": "安洁莉娜/予愿安洁莉娜", "suzuran": "铃兰",
         "pramanix": "初雪/圣聆初雪", "texas": "德克萨斯/缄默德克萨斯", "lappland": "拉普兰德/荒芜拉普兰德",
         "silverash": "银灰/凛御银灰", "hooh": "霍尔海雅", "hoshiguma": "星熊/斩业星熊",
         "mizuki": "水月", "shu": "黍", "dusk": "夕", "clementia": "克莱门莎", "typhon": "提丰",
         "archetto": "空弦", "ling": "令", "necrass": "死芒", "reed": "苇草/焰影苇草",
         "eyjafjalla": "艾雅法拉/纯烬艾雅法拉",
         "chen": "陈/假日威龙陈/赤刃明霄陈", "talulah": "塔露拉", "arknights_durin": "杜林（明日方舟）",
         "w": "W/维什戴尔", "nian": "年", "chongyue": "重岳", "yu": "余", "wang": "望"}
TONES.update({key: tone.name for key, tone in OPERATORS.items()})
PRESETS = {"default": ("默认主题", "blue", "default"),
           **{key: (TONES[key], color, key) for key, color in {
               "kaltsit": "lime", "haruka": "pink", "amiya": "sky_blue", "priestess": "purple",
               "exusiai": "red", "lemuen": "pink", "angelina": "orange", "suzuran": "lavender",
               "pramanix": "snow_blue", "texas": "blue_gray", "lappland": "gray", "silverash": "snow_blue",
               "hooh": "teal", "hoshiguma": "green",
           "mizuki": "sea_blue", "shu": "wheat_yellow", "dusk": "teal", "clementia": "sky_blue", "typhon": "lavender",
           "archetto": "orange", "ling": "blue", "necrass": "purple", "reed": "yellow", "eyjafjalla": "pink",
           "chen": "deep_blue", "talulah": "gray", "arknights_durin": "yellow", "w": "red",
           "nian": "red", "chongyue": "brown", "yu": "magenta", "wang": "dark_gray",
           }.items()}}
PRESETS.update({key: (tone.name, tone.color, key) for key, tone in OPERATORS.items()})
AVATAR_DIRECTORY = "character_avatar"
AVATAR_FILES = {key: f"arknights/{'hoolheyak' if key == 'hooh' else key.removeprefix('arknights_')}.png"
                for key in PRESETS if key != "default" and not key.startswith(("endfield_", "zzz_"))}
# Keep the 0.15.1 preset ID so saved appearances and rotation rules still select 乌啾.
AVATAR_FILES["territoriya"] = "arknights/ukusik.png"
THEME_GROUPS = {"默认": ("default",), "明日方舟": tuple(AVATAR_FILES)}
for folder, game in (("endfield", "明日方舟：终末地"), ("zzz", "绝区零")):
    prefix = f"{folder}_"
    keys = tuple(key for key in OPERATORS if key.startswith(prefix))
    THEME_GROUPS[game] = keys
    AVATAR_FILES.update({key: f"{folder}/{key.removeprefix(prefix)}.png" for key in keys})
for folder, game, characters in (
    ("stellasora", "星塔旅人", (
        ("noya", "尘沙/尘沙（原初）", "light_cyan"), ("firenze", "翡冷翠", "grass_green"),
        ("firefly", "火垂", "orange"), ("chixia", "赤霞", "magenta"),
    )),
    ("starrail", "崩坏：星穹铁道", (
        ("firefly", "流萤", "teal"), ("silverwolf", "银狼/银狼Lv.999", "blue_violet"),
        ("danheng", "丹恒/丹恒·饮月/丹恒·腾荒", "ink_green"),
    )),
    ("nte", "异环", (
        ("lacrimosa", "安魂曲", "magenta"), ("akanerin", "明音凛", "bright_blue"),
        ("elyms", "曳尔沐", "sky_blue"),
    )),
    ("wuwa", "鸣潮", (("chixia", "炽霞", "red"),)),
    ("genshin", "原神", (("durin", "杜林（原神）", "red_purple"),)),
    ("reality", "现实人物", (
        ("leijun", "雷军", "orange"), ("wangteng", "王腾", "yellow"), ("chiangkaishek", "常凯申", "blue"),
    )),
):
    keys = []
    for filename, label, color in characters:
        key = f"{folder}_{filename}"
        TONES[key] = label
        PRESETS[key] = (label, color, key)
        AVATAR_FILES[key] = f"{folder}/{filename}.png"
        keys.append(key)
    THEME_GROUPS[game] = tuple(keys)
THEME_GROUPS = {game: THEME_GROUPS.get(game, ()) for game in (
    "默认", "明日方舟", "明日方舟：终末地", "崩坏：星穹铁道", "绝区零", "原神", "崩坏3",
    "鸣潮", "战双帕弥什", "异环", "蔚蓝档案", "星塔旅人", "现实人物",
)}
RETRAVELLER_THEMES = {
    "ceobe": "endfield_kay",
    "surtr": "endfield_laevatain",
    "typhon": "endfield_typhoeus",
    "eyjafjalla": "endfield_ardelia",
    "angelina": "endfield_gilberta",
}
DEFAULT_TEXT = {
    "empty_courses": "这一天没有课程",
    "empty_events": "暂无事件",
    "next_course": "下一节 · {name}",
    "reminder_title": "CampusWidgets 提醒",
    "course_reminder_title": "CampusWidgets 上课提醒",
    "test_title": "CampusWidgets 测试提醒",
    "test_message": "这是一条测试提醒，无需创建事件。",
    "countdown_title": "倒计时",
    "countdown_extra": "倒计时 · 另有 {count} 项",
    "countdown_note": "",
    "countdown_urgent": "",
    "clock_now": "当前时间  {clock}",
    "clock_due": "目标时间  {clock}",
    "event_reminder": "{kind} · {name} · {due}{place}",
    "school_reminder": "学校活动「{name}」 · {due}{place}。请查看活动通知和到场要求。",
    "event_place": " · 地点：{location}",
    "course_reminder": "上课 · {name} · {due}{location}",
    "reminder_more": "另有 {count} 项，请查看课程或事件列表",
    "countdown_course_entry": "课程倒计时",
    "course_end_clock": "本节下课 · {name}",
    "course_start_clock": "下节上课 · {name}",
    "course_start_urgent": "即将开课，请确认教室并准备本节所需材料。",
    "course_end_urgent": "即将下课，请记下作业或待确认的问题。",
    "completed_event": "已完成 · {name}",
    "remove_event_question": "确定删除「{name}」？",
    "remove_term_question": "删除「{name}」和该学期的全部课程？",
    "term_list_empty": "还没有学期",
    "term_list_detail": "{start} 开始 · 共 {weeks} 周",
}
TONE_TEXT = {"default": {}, "kaltsit": {
    "empty_courses": "博士，今天没有课。把这段空白留出来，身体也需要时间恢复。",
    "empty_events": "当前没有待处理事项。新的安排请及时登记。",
    "next_course": "待到课 · {name}",
    "reminder_title": "凯尔希 · 日程留言",
    "course_reminder_title": "凯尔希 · 到课提示",
    "test_title": "凯尔希 · 通知通道检查",
    "test_message": "博士，这条留言能读到就够了。确认通道畅通之后，回到你原先在做的事。",
    "countdown_title": "凯尔希 · 时限监测",
    "countdown_extra": "时限监测 · 另有 {count} 项",
    "countdown_note": "留意还剩多少时间，也留意自己的状态。必要时把任务拆小。",
    "countdown_urgent": "还剩最后一分钟。先完成无法延后的步骤，其余可以之后处理。",
    "clock_now": "观测时间  {clock}",
    "clock_due": "预计节点  {clock}",
    "quiz_reminder": "测验「{name}」 · {due}{place}。先找出仍有疑问的知识点。时间有限，复习应当有取舍。",
    "exam_reminder": "考试「{name}」 · {due}{place}。核对考场和证件。到了场，给自己一点时间平复下来。",
    "assignment_reminder": "提交「{name}」 · {due}{place}。核对版本和提交回执，完成这一步之后就可以放下它。",
    "personal_reminder": "个人安排「{name}」 · {due}{place}。若体力不允许，尽早调整安排。",
    "other_reminder": "博士，「{name}」安排在 {due}{place}。先确定一件现在能做的事。",
    "course_reminder": "「{name}」将在 {due} 开课{location}。检查材料，预留到场时间。",
    "reminder_more": "还有 {count} 项待核对，请查看课表或事项记录。",
    "countdown_course_entry": "到课与下课监测",
    "course_end_clock": "本节 · 距下课 · {name}",
    "course_start_clock": "下节 · 距开课 · {name}",
    "completed_event": "已结项 · {name}",
    "remove_event_question": "请确认是否从记录中移除「{name}」。",
    "remove_term_question": "请确认是否移除「{name}」及该学期的全部课程记录。",
}, "haruka": {
    "empty_courses": "今天课表留白啦！想做点什么，由你自己决定。",
    "empty_events": "手帐里还没有新安排。想记的事，随时写下来吧！",
    "next_course": "接下来 · {name}",
    "reminder_title": "遥 · 行程便签",
    "course_reminder_title": "遥 · 该去上课啦",
    "test_title": "遥 · 试播提醒",
    "test_message": "博士，试播一下！看得到这张便签吗？下次有安排，就在这里提醒你。",
    "countdown_title": "遥 · 日程倒计时",
    "countdown_extra": "日程倒计时 · 还有 {count} 项",
    "countdown_note": "下一件事已经记好啦。这会儿先专心做手头的事。",
    "countdown_urgent": "最后一分钟啦！把手头的事收个尾，该出发了。",
    "clock_now": "现在  {clock}",
    "clock_due": "约定时间  {clock}",
    "quiz_reminder": "小测「{name}」在 {due}。要不要拿一道自己最拿不准的题热个身？",
    "exam_reminder": "「{name}」{due} 开考！先把证件和笔装好，到场后给自己留一分钟喘口气。",
    "assignment_reminder": "「{name}」{due} 截止。最后看一眼文件名，提交成功再给这一项打勾吧！",
    "personal_reminder": "「{name}」约在 {due}。提前收拾一下，别让赶路占掉你的好心情。",
    "other_reminder": "给你的便签：「{name}」在 {due}。挑个顺手的方式开始，记得回来划掉它！",
    "course_reminder": "「{name}」{due} 开课{location}。带上要用的东西，我们准时出发吧！",
    "reminder_more": "便签上还有 {count} 项，记得翻看课程或事件列表。",
    "countdown_course_entry": "上课与下课时间",
    "course_end_clock": "离下课还有 · {name}",
    "course_start_clock": "离开课还有 · {name}",
    "completed_event": "打勾啦 · {name}",
    "remove_event_question": "确定要把「{name}」从手帐上划掉吗？",
    "remove_term_question": "要移除「{name}」和这个学期的全部课程吗？请先核对学期名称。",
    "term_list_empty": "课表还是空白。可以新建一个学期，或者导入现成的课表。",
}, **OPERATOR_TEXT}

UI_TEXT = {"kaltsit": {
    "设置": "应用设置", "CampusWidgets 设置": "CampusWidgets · 工作台设置",
    "课程": "课程安排", "事件": "事项", "今天": "今日", "本周": "当周",
    "添加": "登记", "编辑": "修订", "删除": "移除", "复制课程": "复制课程记录",
    "类型": "分类", "时间": "计划时间", "名称": "记录名称",
    "显示窗口": "打开工作台", "隐藏窗口": "收起工作台", "设置…": "工作台设置…",
    "隐藏到托盘": "收起至托盘", "退出 CampusWidgets": "结束 CampusWidgets 会话",
    "外观": "界面与用语", "提醒": "通知", "倒计时": "时限监测",
    "窗口与启动": "窗口与运行", "课表与数据": "课表与档案",
    "更改主题": "选择主题预设", "更改主题颜色": "调整界面配色", "更改语气风格": "选择用语风格",
    "明暗模式": "显示明暗", "语气预览": "通知范例", "自定义组合": "单独配置",
    "启用事件提醒": "发送事项通知", "同时显示应用提醒窗口": "同时弹出核查窗口",
    "上课前提醒": "课前提前通知", "测试提醒": "检查通知通道", "显示方式": "监测布局",
    "显示课程倒计时": "监测上课与下课时间", "重新打开倒计时": "恢复时限监测",
    "重新打开课程倒计时": "恢复课程时限监测", "还原倒计时窗口位置": "复位监测窗口",
    "关闭此倒计时": "结束此项监测",
    "保存": "保存记录", "取消": "取消操作", "关闭": "收起",
    "课程测验": "测验", "考试": "正式考试", "作业截止": "作业提交",
    "个人活动": "个人安排", "其他": "其他事项", "提前提醒": "预先通知",
    "倒计时提醒": "监测剩余时间", "到点或结束后自动删除": "到点或结束后移除记录",
    "添加学期…": "登记学期…", "编辑当前学期…": "修订当前学期…",
    "查看学期课表…": "核对学期课表…", "删除当前学期…": "移除当前学期…",
    "导出 JSON…": "备份 JSON…", "导入 JSON…": "载入 JSON…",
    "导入 HTML 课表…": "载入 HTML 课表…", "添加示例课程": "载入示例课程",
    "导入 HTML 课表": "载入 HTML 课表", "导入 JSON": "载入 JSON", "导出 JSON": "备份 JSON",
    "添加课程": "登记课程", "编辑课程": "修订课程", "添加事件": "登记事项", "编辑事件": "修订事项",
    "添加学期": "登记学期", "编辑学期": "修订学期", "删除学期": "移除学期",
    "教室 / 教师": "地点 / 授课教师", "教室": "授课地点", "教师": "授课教师",
    "学期名称": "学期标识", "上课周次": "到课周次", "自定义提前时间": "另设通知时点",
    "添加时间": "登记时点", "移除选中时间": "移除所选时点",
    "请检查输入": "记录需要核对", "保存失败": "记录未能保存", "操作失败": "操作未完成",
    "导入失败": "档案未能载入", "设置失败": "配置未能生效",
    "无法将事件标记为已完成。详情见日志。": "当前事项仍未标记为完成。请先查看运行日志。",
    "无法写入本地数据库。详情见日志。": "本地档案未能写入。请核对运行日志。",
    "学期课表": "学期课表档案", "默认节次和时间": "默认课时安排",
}, "haruka": {
    "CampusWidgets 设置": "CampusWidgets · 手帐设置",
    "添加": "记一笔", "编辑": "改一改", "暂无事件": "手帐还是空白",
    "事件": "日程", "显示窗口": "打开手帐", "隐藏窗口": "收起手帐",
    "启用事件提醒": "按时发便签", "测试提醒": "试发一张便签", "语气预览": "先听一句",
    "重新打开倒计时": "再看一眼倒计时", "关闭此倒计时": "打勾并关闭倒计时",
    "保存": "记好啦", "提前提醒": "提前递便签", "添加时间": "加个提醒时间",
    "保存失败": "这笔没记下", "导入失败": "这份课表没读进来",
    "课程测验": "小测", "个人活动": "私人安排",
}, **OPERATOR_UI, **game_tones.GAME_UI, **reality_tones.UI,
    **{key: {"语气预览": f"{tone.heading}预览", "测试提醒": "试送提醒"} for key, tone in OPERATORS.items()}}


def phrasing(tone, key, **values):
    tone, dialect = dialect_variant(tone)
    if key == "empty_courses":
        if dialect and tone in DIALECT_EMPTY_COURSES:
            return DIALECT_EMPTY_COURSES[tone]
        if tone in EMPTY_COURSES:
            return EMPTY_COURSES[tone]
    if dialect is not None:
        if key == "test_message":
            return dialect.preview
        if key in ("countdown_note", "countdown_urgent"):
            return dialect.countdown[key == "countdown_urgent"]
        if key in ("course_start_urgent", "course_end_urgent"):
            return dialect.course[key == "course_end_urgent"]
        if key == "course_reminder":
            return DEFAULT_TEXT[key].format(**values) + "。" + dialect.course[0]
    if tone in VOICES:
        if key in ("course_start_urgent", "course_end_urgent"):
            return COURSE_NOTES[tone][key == "course_end_urgent"]
        if key in VOICES[tone]:
            return VOICES[tone][key].format(**values)
    if key in ("course_start_urgent", "course_end_urgent") and tone in COURSE_CLOCK_COPY:
        return COURSE_CLOCK_COPY[tone][key == "course_end_urgent"]
    return TONE_TEXT.get(tone, {}).get(key, DEFAULT_TEXT.get(key, "")).format(**values)


def interface_text(tone, source):
    tone, _ = dialect_variant(tone)
    return UI_TEXT.get(tone, {}).get(source, source)


def event_reminder_text(tone, event, label):
    tone, dialect = dialect_variant(tone)
    location = event.get("location", "")
    place = phrasing(tone, "event_place", location=location) if location else ""
    values = dict(kind=label, name=event["name"], due=event["due"].replace("T", " "), location=location, place=place)
    if dialect is not None and event["kind"] in EVENT_KINDS:
        return DEFAULT_TEXT["event_reminder"].format(**values) + "。" + dialect.events[EVENT_KINDS.index(event["kind"])]
    key = f'{event["kind"]}_reminder'
    tone_text = VOICES.get(tone, TONE_TEXT.get(tone, {}))
    if key not in tone_text and key not in DEFAULT_TEXT:
        key = "event_reminder"
    school_template = SCHOOL_REMINDERS.get(tone) if key == "school_reminder" else None
    template = school_template or tone_text.get(key, DEFAULT_TEXT.get(key, ""))
    text = template.format(**values)
    return text + place if place and "{place}" not in template and "{location}" not in template else text


def course_attendance_text(tone, phase, attendance):
    tone, dialect = dialect_variant(tone)
    order = {"required": 0, "recommended": 1, "optional": 2}
    notes = dialect.attendance if dialect else ATTENDANCE_NOTES.get(
        tone, COURSE_ATTENDANCE_COPY.get(tone, COURSE_ATTENDANCE_COPY["default"]))
    return notes[phase == "end"][order.get(attendance, 1)]


def blend(base, accent, weight):
    channels = ((int(base[i:i + 2], 16), int(accent[i:i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{round(a * (1 - weight) + b * weight):02x}" for a, b in channels)


def theme_colors(color, dark):
    choice = ACCENTS[color]
    accent = choice.dark if dark else choice.light
    bg, text, field, mute, border, alt = (
        ("#171b24", "#f0f3fb", "#242936", "#b2bdd0", "#404858", "#272d3a") if dark
        else ("#ffffff", "#17233b", "#ffffff", "#50627c", "#d1d9e6", "#f8f9fc")
    )
    return dict(accent=accent, bg=blend(bg, accent, 0.05), text=text, field=field,
                muted=mute, border=blend(border, accent, 0.14), alt=blend(alt, accent, 0.09))
