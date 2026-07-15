"""V7 ML Controller — BGE-small-zh 编码 + 状态三分类头。

架构：
  BGE-small-zh 主体（冻结，本地加载）→ [CLS] pooling → 1 个分类头
  - state_head: 3 种状态 (chat / explore / execute)

冷启动：分类头未训练 → 输出高熵 → fallback → 关键词兜底。
"""

import logging
import math
import os

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

logger = logging.getLogger(__name__)

_MODEL_DIR = os.path.join(os.path.dirname(__file__), "ml_model", "bge_small_zh")
_HEADS_DIR = os.path.join(os.path.dirname(__file__), "ml_model", "heads")

STATE_NAMES = ["chat", "explore", "execute"]

# V6 mode → V7 state 映射（训练数据映射用）
_MODE_TO_STATE_IDX = {
    "exploratory": 1,  # explore
    "inspect": 1,      # explore
    "verify": 2,       # execute
    "recovery": 2,     # execute
}


# ============================================================
# BGE Controller 模型定义
# ============================================================

class BGEController(nn.Module):
    """BGE-small-zh Transformer + 状态三分类头。

    冻结 BGE 主体，只训练分类头。
    """

    def __init__(self, model_dir: str = _MODEL_DIR):
        super().__init__()
        from transformers import AutoModel
        self.transformer = AutoModel.from_pretrained(model_dir)
        hidden = self.transformer.config.hidden_size  # 512

        self.state_head = nn.Linear(hidden, 3)

    def forward(self, input_ids: torch.Tensor,
                attention_mask: torch.Tensor) -> dict:
        outputs = self.transformer(
            input_ids=input_ids,
            attention_mask=attention_mask,
        )
        cls_vec = outputs.last_hidden_state[:, 0, :]  # [CLS] token

        logits = self.state_head(cls_vec)
        return {
            "logits": logits,
            "probs": F.softmax(logits, dim=-1),
        }


# ============================================================
# 全局单例
# ============================================================

_controller: BGEController | None = None
_tokenizer = None
_device = None


def _get_device() -> torch.device:
    global _device
    if _device is None:
        if torch.cuda.is_available():
            _device = torch.device("cuda")
        elif torch.backends.mps.is_available():
            _device = torch.device("mps")
        else:
            _device = torch.device("cpu")
    return _device


def get_tokenizer():
    global _tokenizer
    if _tokenizer is None:
        from transformers import AutoTokenizer
        _tokenizer = AutoTokenizer.from_pretrained(_MODEL_DIR)
    return _tokenizer


def get_controller() -> BGEController | None:
    """加载 BGE 控制器 + 分类头权重。失败返回 None。"""
    global _controller
    if _controller is not None:
        return _controller
    try:
        _controller = BGEController(_MODEL_DIR)
        _controller.to(_get_device())

        # 加载分类头权重
        heads_path = os.path.join(_HEADS_DIR, "heads.pt")
        if os.path.exists(heads_path):
            state = torch.load(heads_path, map_location=_get_device(),
                              weights_only=True)
            if "state_head.weight" in state:
                _controller.state_head.load_state_dict(
                    {k.replace("state_head.", ""): v for k, v in state.items()
                     if k.startswith("state_head.")}, strict=True)
                logger.info("[EE:ml] 分类头权重已加载")
            else:
                logger.info("[EE:ml] heads.pt 缺少 state_head 权重（旧格式）")
        else:
            logger.info("[EE:ml] 分类头未训练（关键词兜底）")

        _controller.eval()
        return _controller
    except Exception as e:
        logger.warning("[EE:ml] 控制器加载失败: %s，全部规则兜底", e)
        _controller = None
        return None


# ============================================================
# 编码
# ============================================================

def encode(texts: list[str]) -> dict:
    tok = get_tokenizer()
    encoded = tok(
        texts,
        padding=True,
        truncation=True,
        max_length=512,
        return_tensors="pt",
    )
    return {
        "input_ids": encoded["input_ids"].to(_get_device()),
        "attention_mask": encoded["attention_mask"].to(_get_device()),
    }


# ============================================================
# 推理
# ============================================================

@torch.no_grad()
def infer_state(conversation: list[str]) -> tuple[str | None, float]:
    """状态三分类推理。

    Args:
        conversation: 最近对话消息列表（2-4 条）

    Returns:
        (state, confidence): state 为 "chat"/"explore"/"execute"，失败返回 (None, 0.0)
    """
    if not conversation:
        return (None, 0.0)

    ctrl = get_controller()
    if ctrl is None:
        return (None, 0.0)

    encoded_text = " ".join(conversation)

    try:
        batch = encode([encoded_text])
        output = ctrl(batch["input_ids"], batch["attention_mask"])

        probs = output["probs"][0].cpu().numpy()
        confidence = float(np.max(probs))
        state_idx = int(np.argmax(probs))

        # 熵校准：高熵 → fallback
        eps = 1e-10
        entropy = -float(sum(p * math.log(p + eps) for p in probs))
        # 三分类最大熵 ≈ 1.1，> 0.9 视为不确定
        if entropy > 0.9 or confidence < 0.4:
            return (None, 0.0)

        return (STATE_NAMES[state_idx], confidence)

    except Exception as e:
        logger.warning("[EE:ml] 推理失败: %s", e)
        return (None, 0.0)


# ============================================================
# 训练
# ============================================================

def train_controller(train_samples: list[dict] = None,
                     save_dir: str = None,
                     epochs: int = 20,
                     lr: float = 2e-4):
    """训练 BGE 状态三分类头。

    冻结 BGE 主体，只训练 Linear(512, 3) 分类头。

    训练数据格式（V7，推荐）:
      {"msg": "修复这个bug", "context": "", "state": "execute"}

    也兼容旧 V6 格式:
      {"msg": "看看这个项目", "context": "", "mode": "exploratory", ...}
    """
    # 加载训练数据
    if train_samples is None:
        data_path = os.path.join(os.path.dirname(__file__),
                                 "ml_model", "training_data.json")
        try:
            import json
            with open(data_path, "r", encoding="utf-8") as f:
                train_samples = json.load(f)
        except Exception:
            logger.warning("[EE:train] 无法加载训练数据: %s", data_path)
            return None

    if train_samples is None or len(train_samples) < 20:
        logger.warning("[EE:train] 训练数据不足（<20），跳过")
        return None

    logger.info("[EE:train] 训练样本: %s 条", len(train_samples))

    device = _get_device()
    tok = get_tokenizer()

    # 创建新控制器（不污染全局实例）
    controller = BGEController(_MODEL_DIR)
    controller.to(device)
    controller.train()

    # 冻结 BGE 主体
    for param in controller.transformer.parameters():
        param.requires_grad = False

    trainable = sum(p.numel() for p in controller.parameters() if p.requires_grad)
    logger.info("[EE:train] 可训练参数: %s (仅分类头)", trainable)

    optimizer = torch.optim.Adam(
        [p for p in controller.parameters() if p.requires_grad],
        lr=lr,
    )
    loss_fn = nn.CrossEntropyLoss()

    for epoch in range(epochs):
        total_loss = 0.0
        correct = 0
        count = 0

        for sample in train_samples:
            ctx = sample.get("context", "")
            msg = sample["msg"]
            text = f"{ctx} {msg}" if ctx else msg

            batch = tok(text, padding=True, truncation=True,
                       max_length=512, return_tensors="pt")
            input_ids = batch["input_ids"].to(device)
            attention_mask = batch["attention_mask"].to(device)

            output = controller(input_ids, attention_mask)

            # V7 state 优先，兼容旧 V6 mode
            if "state" in sample:
                state_idx = STATE_NAMES.index(sample["state"])
            else:
                v6_mode = sample.get("mode", "exploratory")
                state_idx = _MODE_TO_STATE_IDX.get(v6_mode, 0)
            label = torch.tensor([state_idx], device=device)

            loss = loss_fn(output["logits"], label)

            optimizer.zero_grad()
            loss.backward()
            optimizer.step()

            total_loss += loss.item()
            pred = int(torch.argmax(output["probs"], dim=-1).item())
            if pred == state_idx:
                correct += 1
            count += 1

        acc = correct / max(count, 1)
        avg_loss = total_loss / max(count, 1)
        logger.info("[EE:train] epoch=%s/%s loss=%.4f acc=%.2f%%",
                    epoch + 1, epochs, avg_loss, acc * 100)

    controller.eval()

    # 保存分类头权重
    _save_dir = save_dir or _HEADS_DIR
    os.makedirs(_save_dir, exist_ok=True)

    torch.save({
        "state_head.weight": controller.state_head.state_dict()["weight"],
        "state_head.bias": controller.state_head.state_dict()["bias"],
    }, os.path.join(_save_dir, "heads.pt"))
    logger.info("[EE:train] 分类头已保存 | %s",
                os.path.join(_save_dir, "heads.pt"))

    # 清理全局缓存，下次推理重新加载
    global _controller
    _controller = None

    return controller
