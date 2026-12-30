"""Built-in NodeTypeSchema definitions seeded at startup."""

from __future__ import annotations

from typing import Any

BUILTIN_NODE_TYPE_SCHEMAS: list[dict[str, Any]] = [
    {
        "type_key": "item",
        "display_name": "通用条目",
        "icon": "box",
        "owner_plugin": None,
        "is_builtin": True,
        "fields_schema_json": {
            "category": {
                "type": "enum",
                "label": "类别",
                "options": ["game", "book", "video", "audio", "image", "model", "other"],
            },
            "creator": {"type": "text", "label": "作者 / 制作方", "max_length": 200},
            "release_date": {"type": "date", "label": "发行 / 创建日期"},
            "rating": {"type": "rating", "label": "综合评分", "min": 1, "max": 10},
            "dimension_ratings": {
                "type": "multi_rating",
                "label": "维度评分",
                "min": 1,
                "max": 10,
            },
            "external_ref": {"type": "external_id", "label": "外部平台 ID"},
            "aliases": {"type": "string_list", "label": "别名"},
        },
    },
    {
        "type_key": "media",
        "display_name": "媒体作品",
        "icon": "film",
        "owner_plugin": None,
        "is_builtin": True,
        "fields_schema_json": {
            "media_kind": {
                "type": "enum",
                "label": "媒体形态",
                "options": ["video", "audio", "image", "ebook", "game", "archive"],
            },
            "creator": {"type": "text", "label": "创作者", "max_length": 200},
            "release_date": {"type": "date", "label": "发行日期"},
            "duration_seconds": {"type": "number", "label": "时长（秒）", "min": 0},
            "rating": {"type": "rating", "label": "评分", "min": 1, "max": 10},
            "dimension_ratings": {
                "type": "multi_rating",
                "label": "维度评分",
                "min": 1,
                "max": 10,
            },
            "external_ref": {"type": "external_id", "label": "外部源 ID"},
        },
    },
    {
        "type_key": "note",
        "display_name": "笔记 / 评测",
        "icon": "file-text",
        "owner_plugin": None,
        "is_builtin": True,
        "fields_schema_json": {
            "status": {
                "type": "enum",
                "label": "状态",
                "options": ["draft", "published", "evergreen"],
            },
            "topic": {"type": "text", "label": "主题", "max_length": 120},
            "rating": {"type": "rating", "label": "推荐度", "min": 1, "max": 10},
            "references": {"type": "string_list", "label": "参考来源"},
        },
    },
]
