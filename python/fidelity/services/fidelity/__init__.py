"""core 包 —— Figma × 鸿蒙 还原度对比核心模块。

模块职责划分：
  constants    — 常量定义（路径、权重、阈值、类型映射）
  utils        — 共享工具函数（颜色、文本、数学、bounds 解析）
  figma_cleaner — Figma 数据清洗（剪枝、扁平化、去空容器）
  harmony_parser — 鸿蒙数据解析与清洗（去 WindowScene、节点收集）
  extractor    — 节点提取（从 JSON 树提取统一格式节点列表）
  normalizer   — 坐标归一化与文本锚点对齐
  matcher      — IoU/rect 辅助函数（原 match_nodes 已被 graph_matcher 替代）
  scorer       — 六维度评分模型（位置/文本/颜色/结构/类型/数量）
  annotator    — 图片标注（Figma + 鸿蒙 统一标注）
  comparator   — 对比流程编排（compare / process_pair）
  visual_scorer — 像素级视觉评分（SSIM / Edge / MAE / 色差 / 高度差）
  inspector_simplifier — 鸿蒙 Inspector JSON 精简（属性裁剪、结构对齐）
  report_md    — Markdown 报告生成
  report_html  — HTML 报告生成（含 Tab 切换、iframe 隔离）
"""


# 导出主要接口，方便外部使用
from .constants import (
    WEIGHTS, LEAF_WEIGHTS, DIM_NAMES,
    POS_TOL, SIZE_TOL, IOU_MATCH, COLOR_DE, OPACITY_TOL, TEXT_FUZZY,
    CAN_PAIR,
)
from .utils import (
    parse_color, color_delta_e, norm_text, text_ratio, cosine, parse_bounds,
)
from .extractor import extract_figma, extract_figma_raw, extract_harmony
from .normalizer import normalize, align_by_similarity_transform
from .matcher import iou, rect
from .graph_matcher import match_graph
from .visual_cleaner import annotate_visual_role, filter_by_role
from .scorer import grade
from .comparator import compare, process_pair
from .visual_scorer import compare_images, aggregate_visual
from .inspector_simplifier import simplify_inspector
from .figma_cleaner import clean_layout_tree
from .harmony_parser import clean_layout
from .report_md import write_diagnostic_report
from .report_html import (
    write_html_report,
    build_tab_shell,
    build_tree_data,
    write_visual_report,
)
from .annotator import (
    annotate_raw_layout, annotate_cleaned_layout,
    annotate_leaf_layout, annotate_harmony_layout,
)
