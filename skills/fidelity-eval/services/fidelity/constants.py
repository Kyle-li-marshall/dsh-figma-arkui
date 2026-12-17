"""constants.py — 全局常量定义。

集中管理权重、阈值、类型映射等常量，便于统一维护和调参。
"""

# ============================================================
# 评分权重
# ============================================================
# 全量/清洗对比权重（六维度加权，总和 = 1.0）
WEIGHTS = {"S1": 0.35, "S2": 0.25, "S3": 0.25, "S4": 0.05, "S5": 0.05, "S6": 0.05}
# 内容元素（叶子）对比权重（S4 结构层级对叶子无意义，权重置 0）
LEAF_WEIGHTS = {"S1": 0.30, "S2": 0.30, "S3": 0.30, "S4": 0.0, "S5": 0.05, "S6": 0.05}

# ============================================================
# 容差阈值
# ============================================================
POS_TOL = 0.015       # 位置容差（归一化坐标，Δx/Δy 合格阈值）
SIZE_TOL = 0.02       # 尺寸容差（归一化坐标，Δw/Δh 合格阈值）
IOU_MATCH = 0.5       # 空间 IoU 匹配阈值（≥ 此值视为同一组件）
COLOR_DE = 3.0        # CIE76 色差合格阈值（≤ 此值视为颜色一致）
OPACITY_TOL = 0.05    # 透明度差值合格阈值
TEXT_FUZZY = 0.8      # 文本模糊匹配相似度阈值（difflib ratio ≥ 此值）

# 文本样式容差
FONT_SIZE_TOL = 1.0       # fontSize 差值合格阈值（fp，含缩放转换）
FONT_WEIGHT_TOL = 100     # fontWeight 差值合格阈值（数值差）
TRUNCATION_SAFE = 0.95    # 压缩比 ≥ 此值 → 无风险
TRUNCATION_LOW = 0.85     # 压缩比 ≥ 此值 → 低风险
TRUNCATION_MID = 0.70     # 压缩比 ≥ 此值 → 中风险，< 此值 → 高风险

# ============================================================
# 对齐与评测流程配置（三流程可切换）
# ============================================================
# 对齐模式：auto(自动判定) / force_on(强制对齐) / force_off(强制不对齐)
ALIGN_MODE = "auto"

# 评测坐标模式：aligned(对齐后评测) / original(对齐前评测)
EVAL_COORD_MODE = "original"

# auto 模式自动判定阈值
AUTO_ALIGN_MIN_ANCHORS = 3        # 文本锚点 < 3 不对齐（数据不够）
AUTO_ALIGN_MAX_RESIDUAL = 0.05    # 残差中位数 > 0.05 不对齐（偏移非线性）

# 多轮对齐参数
MULTI_ALIGN_MAX_ROUNDS = 1                              # 对齐轮数（纯平移单轮即最优）
MULTI_ALIGN_CONVERGE_THRESHOLD = 0.005                  # |dx|+|dy| < 此值判定收敛
MULTI_ALIGN_TEXT_RATIO_FOR_EXTRA_ANCHOR = 0.9           # 第2轮用文本相似度≥此值的配对当额外锚点

# 三流程评测模式标识
# 修正模式(aligned): 对齐→match(nx)→score(nx)
# 诊断模式(original_aligned): 对齐→match(nx)→score(ox)
# 基准模式(original_raw): 不对齐→match(ox)→score(ox)
EVAL_MODES = {
    "aligned": {
        "name": "修正模式",
        "align": True,
        "eval_keys": ("nx", "ny", "nw", "nh"),
        "harmony_img": "alignment_comparison_post.png",
    },
    "original_aligned": {
        "name": "诊断模式",
        "align": True,
        "eval_keys": ("ox", "oy", "ow", "oh"),
        "harmony_img": "harmony_normalized.png",
    },
    "original_raw": {
        "name": "基准模式",
        "align": False,
        "eval_keys": ("ox", "oy", "ow", "oh"),
        "harmony_img": "harmony_normalized.png",
    },
}
DEFAULT_EVAL_MODE = "original_aligned"  # 默认诊断模式

# ============================================================
# 维度名称（中文）
# ============================================================
DIM_NAMES = {
    "S1": "位置与尺寸", "S2": "文本内容", "S3": "样式",
    "S4": "结构与层级", "S5": "类型分布", "S6": "节点数量",
}

# ============================================================
# 鸿蒙 fontWeight 枚举 → 数值映射
# ============================================================
HARMONY_FONT_WEIGHT_MAP = {
    "FontWeight.Thinner": 100,
    "FontWeight.Thin": 200,
    "FontWeight.Light": 300,
    "FontWeight.Normal": 400,
    "FontWeight.Regular": 400,
    "FontWeight.Medium": 500,
    "FontWeight.SemiBold": 600,
    "FontWeight.Bold": 700,
    "FontWeight.ExtraBold": 800,
    "FontWeight.Black": 900,
}

# ============================================================
# 节点类型 → 类别映射
# ============================================================
# 类别分两大层：
#   大类：Container / Text / Visual / Interactive / Other（用于 S5 类型分布评分）
#   Visual 细分子类：Shape / Image / Icon / Blank / Divider（用于阶段3空间匹配约束）
#
# 阶段3匹配使用细分子类，避免 RECTANGLE 误配 Path、ELLIPSE 误配 Image 等。
# S5 类型分布仍使用五大类（_visual_super 把子类归并回 Visual）。

# Figma 节点类型分类
FIGMA_CAT = {
    "FRAME": "Container", "COMPONENT": "Container", "GROUP": "Container", "SECTION": "Container",
    "TEXT": "Text",
    "RECTANGLE": "Shape", "ELLIPSE": "Shape",
    "VECTOR": "Icon", "BOOLEAN_OPERATION": "Icon",
    "LINE": "Divider", "STAR": "Shape", "REGULAR_POLYGON": "Shape",
    "TABLE": "Container", "TABLE_CELL": "Container",
    "SHAPE_WITH_TEXT": "Text",
    "COMPONENT_SET": "Other", "DOCUMENT": "Other", "CANVAS": "Other",
    "SLICE": "Other", "STICKY": "Other", "WIDGET": "Other",
    "CONNECTOR": "Other", "EMBED": "Other", "LINK_UNFURL": "Other",
    "WASHI_TAPE": "Other",
}
# 鸿蒙 ArkUI 节点类型分类
HARMONY_CAT = {
    "Stack": "Container", "Column": "Container", "Row": "Container", "Flex": "Container",
    "Grid": "Container", "GridRow": "Container", "GridCol": "Container", "List": "Container",
    "ListItem": "Container", "Scroll": "Container", "Tabs": "Container", "TabContent": "Container",
    "TabBar": "Container", "Swiper": "Container", "Navigation": "Container", "NavRouter": "Container",
    "NavDestination": "Container", "SideBarContainer": "Container", "Panel": "Container",
    "RelativeContainer": "Container", "WaterFlow": "Container",
    "Text": "Text", "Span": "Text", "RichEditor": "Text", "RichText": "Text",
    "Image": "Image", "Blank": "Blank", "Shape": "Shape", "Divider": "Divider", "Path": "Shape",
    "Button": "Interactive", "TextInput": "Interactive", "TextArea": "Interactive",
    "Toggle": "Interactive", "Slider": "Interactive", "Checkbox": "Interactive", "Radio": "Interactive",
    "DatePicker": "Interactive", "TextPicker": "Interactive", "TimePicker": "Interactive",
    "AlphabetIndexer": "Interactive", "Web": "Interactive", "XComponent": "Interactive",
    "Rating": "Interactive",
    "Video": "Media", "Progress": "Visual", "Loading": "Visual", "Badge": "Visual",
    "Canvas": "Visual",
    # React 布局树类型（d2c-figma-to-arkui 场景用 React 截图替代 Figma 截图，
    # 布局树格式与鸿蒙一致，直接走 extract_harmony 提取路径）
    "div": "Container", "root": "Container",
}
# 阶段3类别配对矩阵（Figma 细分类别 → 可配的鸿蒙细分类别集合）
# Icon 放宽：鸿蒙无 Icon 类型，允许配 Image/Shape/Path
# Image 放宽：鸿蒙图标/占位图常用 Shape/Path 渲染，允许跨形态配对
# Text 互通：允许文本与图标/图片跨形态配对（图标字体 vs Image/Shape）
# Divider 放宽：直线优先配分割线，次选形状
# Media 放宽：视频次选配图片
CAN_PAIR = {
    "Container":   {"Container"},
    "Text":        {"Text", "Image", "Shape", "Path"},
    "Shape":       {"Shape", "Path", "Blank", "Text", "Image"},
    "Image":       {"Image", "Shape", "Path", "Text"},
    "Icon":        {"Image", "Shape", "Path"},
    "Divider":     {"Divider", "Shape"},
    "Interactive": {"Interactive"},
    "Media":       {"Media", "Image"},
}
# Visual 子类 → 大类归并（S5 类型分布评分用）
_VISUAL_SUPER = {"Shape": "Visual", "Image": "Visual", "Icon": "Visual",
                 "Blank": "Visual", "Divider": "Visual", "Media": "Visual"}
# 装饰性节点类型（匹配时跳过，不计入有效节点）
# 方案C：VECTOR/BOOLEAN_OPERATION 归 Icon 参与匹配，状态栏已由 cleaner 过滤
DECO_TYPES = set()
# 交互组件语义识别关键词（基于 name 判断）
INTERACTIVE_KEYWORDS = {"button", "btn", "按钮", "input", "输入",
                        "search", "搜索", "toggle", "switch", "checkbox",
                        "radio", "slider", "rating"}


def _has_image_fill(fills):
    """判断 fills 数组是否含可见 IMAGE 填充。"""
    if not fills:
        return False
    return any(f.get("type") == "IMAGE" and f.get("visible", True) for f in fills)


def _detect_semantic_role(name):
    """基于 name 关键词识别交互语义。"""
    n = (name or "").lower()
    return "Interactive" if any(k in n for k in INTERACTIVE_KEYWORDS) else None
# 鸿蒙容器类型集合（判断叶子节点时排除）
HARMONY_CONTAINER_TYPES = frozenset({
    "Stack", "Column", "Row", "Flex", "Grid", "GridRow", "GridCol",
    "Tabs", "Swiper", "TabContent", "TabBar",
    "List", "ListItem", "LazyForEach", "ForEach",
    "Scroll", "SideBarContainer", "Navigation", "NavRouter", "NavDestination",
    "Panel", "Divider",
    # React 布局树容器类型（d2c 场景用 React 替代 Figma 时）
    "div", "root",
})
# Figma 中"无子节点则丢弃"的类型（清洗时使用）
EMPTY_IF_NO_CHILD_TYPES = frozenset({
    "DOCUMENT", "CANVAS", "FRAME", "COMPONENT",
    "COMPONENT_SET", "BOOLEAN_OPERATION",
})
# Figma 清洗时按 name 过滤的节点（系统状态栏等非业务内容）
FIGMA_FILTER_NAMES = frozenset({
    "State Bar",
})


def figma_category(node):
    """返回 Figma 节点的细分类别（用于阶段3空间匹配）。

    返回 Container/Text/Shape/Image/Icon/Blank/Divider/Interactive/Media/Other。

    特殊处理：
      - INSTANCE 无子节点：先看语义角色（name 识别），再看形状
      - RECTANGLE/ELLIPSE 含图片填充：归 Image
      - FRAME/GROUP 语义识别为 Interactive：归 Interactive
    """
    t = node["type"]
    if t == "INSTANCE":
        if node.get("has_children"):
            return "Container"
        return node.get("semantic_role") or "Shape"
    if t in ("RECTANGLE", "ELLIPSE") and node.get("is_image_fill"):
        return "Image"
    if t in ("FRAME", "GROUP") and node.get("semantic_role") == "Interactive":
        return "Interactive"
    cat = FIGMA_CAT.get(t)
    if cat:
        return cat
    # React 布局树类型回退到鸿蒙类别映射
    # （d2c 场景用 React 截图替代 Figma 时，reference 端走 extract_harmony，
    #   节点 type 为 div/Image/Text 等，需通过 figma_category 分类）
    return HARMONY_CAT.get(t, "Other")


def harmony_category(node):
    """返回鸿蒙节点的细分类别（用于阶段3空间匹配）。

    返回 Container/Text/Shape/Image/Blank/Divider/Interactive/Other。
    """
    return HARMONY_CAT.get(node["type"], "Other")


def figma_super_category(node):
    """返回 Figma 节点的大类别（用于 S5 类型分布评分）。

    将 Visual 子类（Shape/Image/Icon/Blank/Divider）归并为 Visual。
    """
    cat = figma_category(node)
    return _VISUAL_SUPER.get(cat, cat)


def harmony_super_category(node):
    """返回鸿蒙节点的大类别（用于 S5 类型分布评分）。

    将 Visual 子类（Shape/Image/Blank/Divider）归并为 Visual。
    """
    cat = harmony_category(node)
    return _VISUAL_SUPER.get(cat, cat)
