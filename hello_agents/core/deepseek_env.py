"""DeepSeek 模型名兼容：把已失效的 deepseek-chat/reasoner 纠正为 V4。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

DEEPSEEK_MODEL_ALIASES: Dict[str, str] = {
    "deepseek-chat": "deepseek-v4-flash",
    "deepseek-reasoner": "deepseek-v4-pro",
}

_ENV_KEYS = (
    "LLM_MODEL_ID",
    "LLM_FAST_MODEL_ID",
    "LLM_REASONING_MODEL_ID",
)


def normalize_deepseek_model(model: Optional[str]) -> Optional[str]:
    if not model:
        return model
    return DEEPSEEK_MODEL_ALIASES.get(model.strip(), model.strip())


def apply_deepseek_model_aliases(
    env_file: Optional[str | Path] = None, *, write_env: bool = False
) -> List[str]:
    """
    纠正进程环境变量；仅在显式 ``write_env=True`` 时改写磁盘上的 ``.env``。
    返回人类可读的变更说明列表。
    """
    notes: List[str] = []
    for key in _ENV_KEYS:
        raw = (os.getenv(key) or "").strip()
        mapped = normalize_deepseek_model(raw)
        if mapped and mapped != raw:
            os.environ[key] = mapped
            notes.append(f"{key}: {raw} -> {mapped}")

    if not write_env:
        return notes

    path = Path(env_file) if env_file else Path.cwd() / ".env"
    if not path.is_file():
        # 常见：从 examples/ 启动时 cwd 不同
        alt = Path(__file__).resolve().parents[2] / ".env"
        if alt.is_file():
            path = alt
        else:
            return notes

    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return notes

    new_text = text
    for key in _ENV_KEYS:
        for old, new in DEEPSEEK_MODEL_ALIASES.items():
            pattern = re.compile(
                rf"^({re.escape(key)}\s*=\s*){re.escape(old)}(\s*)$",
                re.MULTILINE,
            )
            updated, n = pattern.subn(rf"\g<1>{new}\2", new_text)
            if n:
                new_text = updated
                notes.append(f"{path}: {key} {old} -> {new}")

    if new_text != text:
        try:
            path.write_text(new_text, encoding="utf-8")
        except OSError as e:
            notes.append(f"无法写入 {path}: {e}")
    return notes
