# encoding: utf-8

## 可修改参数：
# chunk_size  # 每次过 BERT 的句子数量，经验值（可根据显存调整）
# MAX_SPANS_PER_BATCH  # 在当前 batch 里随机截取的最多实体数


"""
S+NER: Sentence-level Strategy for Out-of-Entity NER
=====================================================
基于 SpanNER 框架的扩展实现，核心改动：
  1. 对所有 Token 做平均池化，得到全局句子表示 c（dim = d = 1024）
  2. 扩展 Span 表示: zi = [zi_b ; zi_l ; c]，分类器输入维度由 2d+d' 变为 3d+d'
  3. 训练阶段引入基于模板的对比学习模块（InfoNCE），推理阶段完全跳过

作者注释约定：
  d      = BERT-large hidden size = 1024
  d'     = Span Length Embedding Size = 50（由 EndpointSpanExtractor 内部的
           span_width_embedding_dim 实现，等同于原 SpanNER 的 tokenLen_emb_dim）
  tau    = InfoNCE 温度参数 = 1.0
  lambda = 对比学习损失权重 = 0.1
"""

from __future__ import annotations

import random
from typing import Dict, List, Optional, Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F
from transformers import BertModel, BertPreTrainedModel, BertTokenizer

from sner_models.classifier import MultiNonLinearClassifier
from sner_models.span_extractor import EndpointSpanExtractor

MAX_SPANS_PER_BATCH = 72

# ===========================================================================
# 一、 预定义模板集合
#     英文模板：CoNLL-03 等英文 NER 任务
#     中文模板：术语检测等中文 NER 任务
# ===========================================================================
TEMPLATES: List[str] = [
    "{span} is a {type} entity.",
    "{span} belongs to {type} category.",
    "{span} is an example of {type}.",
    "The word {span} is classified as {type}.",
    "{span} can be identified as a {type} named entity.",
    "In this context, {span} refers to a {type}.",
    "{span} is a named entity of type {type}.",
    "The entity {span} has the label {type}.",
    "{span} is recognized as {type} in the sentence.",
    "{span} is a {type} in named entity recognition.",
]

# 英文：实体类别 → 自然语言描述
# 含所有支持的标签，包括术语检测
LABEL_TO_NL: Dict[str, str] = {
    "PER":  "person",
    "LOC":  "location",
    "ORG":  "organization",
    "MISC": "miscellaneous",
    "O":    "other",
    "TERM": "term",
    # OntoNotes / ACE04 等
    "GPE":  "geo-political entity",
    "FAC":  "facility",
    "VEH":  "vehicle",
    "WEA":  "weapon",
    "DATE": "date",
    "TIME": "time",
}

# ---------------------------------------------------------------------------
# 中文模板（术语检测等中文 NER 任务）
# ---------------------------------------------------------------------------
CN_TEMPLATES: List[str] = [
    # 1. 基础判定
    "{span}是一个{type}。",
    # 2. 类别归属
    "{span}属于{type}类别。",
    # 3. 专业领域视角
    "在专业领域中，{span}被认定为{type}。",
    # 4. 语义分析视角
    "经过语义分析，{span}被归类为{type}。",
    # 5. 语言特征视角
    "词语{span}具有{type}的语言特征。",
    # 6. 上下文语境视角
    "在该语境下，{span}表现为一个{type}。",
    # 7. 术语学视角
    "从术语学角度判断，{span}属于{type}。",
    # 8. 功能定位视角
    "{span}在文本中承担了{type}的角色。",
    # 9. 识别结果视角
    "在术语识别任务中，{span}被标注为{type}。",
    # 10. 概念属性视角
    "{span}具有明确的{type}属性，反映了其概念特征。",
]

# 中文：实体类别 → 自然语言描述
CN_LABEL_TO_NL: Dict[str, str] = {
    "TERM": "术语",
    "O":    "非术语",
    "PER":  "人名",
    "LOC":  "地名",
    "ORG":  "机构",
    "MISC": "其他实体",
    "GPE":  "地缘政治实体",
    "FAC":  "设施",
    "DATE": "日期",
    "TIME": "时间",
}

NUM_TEMPLATES = len(TEMPLATES)  # = 10


# ===========================================================================
# 二、 模板工具函数
# ===========================================================================

def build_template_texts(
    span_text: str,
    label_nl:  str,
    templates: List[str],
) -> List[str]:
    """
    用 span_text 和 label_nl 填充全部 N 个模板，返回 N 条文本字符串。

    Args:
        span_text : 实体 Span 对应的原始文本
        label_nl  : 实体类别的自然语言描述
        templates : 模板列表（英文或中文）

    Returns:
        N 条填充好的模板文本列表
    """
    return [t.format(span=span_text, type=label_nl) for t in templates]


# ===========================================================================
# 三、 InfoNCE 损失函数
# ===========================================================================

def infonce_loss(
    anchor: torch.Tensor,      # (N, d)   N 个 Anchor（句子级表示 c）
    pos:    torch.Tensor,      # (N, d)   N 个正样本（正模板池化表示）
    neg:    torch.Tensor,      # (N, d)   N 个负样本（负模板池化表示）
    tau:    float = 1.0,
) -> torch.Tensor:
    """
    InfoNCE 对比学习损失（每个 Anchor 仅对应 1 个正/负样本的简洁形式）。

    公式：
        L_InfoNCE = -1/N * Σ log [
            exp(sim(anchor_i, pos_i) / tau)
            ──────────────────────────────────────────────────────────
            exp(sim(anchor_i, pos_i) / tau) + Σ_j exp(sim(anchor_i, neg_j) / tau)
        ]

    其中相似度函数为余弦相似度，
    负样本池为当前 batch 内**所有**负模板表示（in-batch negatives）。

    Args:
        anchor : (N, d) — 当前 batch 中每个实体 Span 所属句子的全局表示 c
        pos    : (N, d) — 对应正模板的池化表示 Pooling(T_pos)
        neg    : (N, d) — 对应负模板的池化表示 Pooling(T_neg)
        tau    : 温度超参数，默认 1.0

    Returns:
        标量 Tensor，平均 InfoNCE 损失
    """
    # L2 归一化，便于余弦相似度计算（等价于点积）
    anchor = F.normalize(anchor, p=2, dim=-1)   # (N, d)
    pos    = F.normalize(pos,    p=2, dim=-1)   # (N, d)
    neg    = F.normalize(neg,    p=2, dim=-1)   # (N, d)

    N = anchor.size(0)

    # 正样本得分：每个 anchor_i 与自己的 pos_i 的点积   shape: (N,)
    pos_scores = (anchor * pos).sum(dim=-1) / tau             # (N,)

    # 负样本得分矩阵：anchor_i × neg_j（in-batch negatives）  shape: (N, N)
    neg_scores = torch.matmul(anchor, neg.t()) / tau          # (N, N)

    # 分母 = exp(pos) + Σ exp(neg_j)
    # 用 log-sum-exp trick 提升数值稳定性
    # logits: [pos_score_i, neg_score_i0, neg_score_i1, ..., neg_score_i(N-1)]
    # 第 0 列为正样本，后续列为 batch 内所有负样本
    logits = torch.cat(
        [pos_scores.unsqueeze(1), neg_scores], dim=1
    )  # (N, 1+N)

    # label 全为 0：正样本始终在第 0 列
    labels = torch.zeros(N, dtype=torch.long, device=anchor.device)

    loss = F.cross_entropy(logits, labels)
    return loss


# ===========================================================================
# 四、 S+NER 模型主类
# ===========================================================================

class SNerModel(BertPreTrainedModel):
    """
    S+NER：在 SpanNER 框架基础上扩展了：
      · 全局句子表示 c（Average Pooling）
      · 扩展 Span 表示 zi = [zi_b ; zi_l ; c]
      · 基于模板的 InfoNCE 对比学习损失（仅训练阶段生效）

    超参数（与 args 对应）：
      bert_config_dir    : BERT-large 预训练路径
      hidden_size        : 1024 (BERT-large)
      tokenLen_emb_dim   : 50  → 对应论文的 d'（span width embedding）
      max_spanLen        : 4   → 最大 Span 长度
      n_class            : 实体类别数（含 'O'）
      model_dropout      : 0.2 → 分类层 Dropout
      lambda_contrast    : 0.1 → InfoNCE 损失权重
      tau                : 1.0 → InfoNCE 温度
    """

    def __init__(self, config, args):
        super(SNerModel, self).__init__(config)
        print("====当前的MAX_SPANS_PER_BATCH：{0}".format(MAX_SPANS_PER_BATCH))

        self.args = args
        self.hidden_size: int = config.hidden_size         # d = 1024
        self.max_span_width: int = args.max_spanLen        # 4
        self.n_class: int = args.n_class
        self.tokenLen_emb_dim: int = args.tokenLen_emb_dim # d' = 50

        # ------------------------------------------------------------------
        # 4.1  共享主干编码器 BERT-large
        #      同时服务于：① 主句 NER 编码  ② 模板文本编码（共享权重）
        # ------------------------------------------------------------------
        self.bert = BertModel(config)

        # ------------------------------------------------------------------
        # 4.2  Span 端点表示提取器
        #      输出维度：2d + d' = 2*1024 + 50 = 2098
        #      combination='x,y' → 拼接起点 hidden 与终点 hidden
        #      span_width_embedding_dim=d' → 对应论文的 Span 长度嵌入 zi_l
        # ------------------------------------------------------------------
        self._endpoint_span_extractor = EndpointSpanExtractor(
            input_dim=config.hidden_size,
            combination=args.span_combination_mode,       # 'x,y'
            num_width_embeddings=self.max_span_width,
            span_width_embedding_dim=self.tokenLen_emb_dim,
            bucket_widths=True,
        )

        # ------------------------------------------------------------------
        # 4.3  分类器
        #      输入维度（S+NER）：
        #        (2d + d') + d = 3d + d' = 3*1024 + 50 = 3122
        #      输出：n_class 个 logit
        # ------------------------------------------------------------------
        classifier_input_dim = (
            config.hidden_size * 2          # 2d  来自 endpoint 拼接
            + self.tokenLen_emb_dim         # d'  来自 span width embedding
            + config.hidden_size            # d   来自全局句子表示 c  ← 新增
        )  # = 3 * 1024 + 50 = 3122
        self.span_embedding = MultiNonLinearClassifier(
            hidden_size=classifier_input_dim,
            num_label=self.n_class,
            dropout_rate=config.model_dropout,
        )

        # ------------------------------------------------------------------
        # 4.4  对比学习超参数
        # ------------------------------------------------------------------
        self.lambda_contrast: float = getattr(args, "lambda_contrast", 0.1)
        self.tau:             float = getattr(args, "tau", 1.0)

        # ------------------------------------------------------------------
        # 4.5  模板语言选择：英文（默认） or 中文（use_cn_templates=True）
        # ------------------------------------------------------------------
        if getattr(args, 'use_cn_templates', False):
            self._active_templates  = CN_TEMPLATES
            self._active_label_nl   = CN_LABEL_TO_NL
        else:
            self._active_templates  = TEMPLATES
            self._active_label_nl   = LABEL_TO_NL

        # ------------------------------------------------------------------
        # 4.5  模板编码器使用的 Tokenizer（训练阶段需要，由外部调用 set_template_tokenizer 注入）
        # ------------------------------------------------------------------
        self._template_tokenizer: Optional[BertTokenizer] = None

        # 缓存 idx2label 映射，避免重复计算
        self._idx2label: Optional[Dict[int, str]] = None

        # 修改，注释了这一行，添加了下面的代码：
        # self.init_weights()

        # 兼容不同版本的 transformers 库
        try:
            # 尝试新版本官方推荐的初始化方法
            self.post_init()
        except AttributeError:
            try:
                # 兼容老版本
                self.init_weights()
            except AttributeError:
                # 如果还报错，说明是在本地较新环境做推理，直接跳过初始化即可
                # 因为稍后 load_state_dict() 会完美覆盖所有权重
                print("加载错误！")

    # -----------------------------------------------------------------------
    # 工具方法
    # -----------------------------------------------------------------------

    def set_template_tokenizer(self, tokenizer: BertTokenizer) -> None:
        """
        注入用于模板文本编码的 BertTokenizer（与主干 BERT 权重对应）。
        应在模型初始化后、训练开始前调用一次。

        示例：
            from transformers import BertTokenizer
            tokenizer = BertTokenizer.from_pretrained(args.bert_config_dir)
            model.set_template_tokenizer(tokenizer)
        """
        self._template_tokenizer = tokenizer

    def _get_idx2label(self) -> Dict[int, str]:
        """懒加载：从 args.label2idx_list 构建 idx → label 映射。"""
        if self._idx2label is None:
            self._idx2label = {
                int(idx): lab
                for lab, idx in self.args.label2idx_list
            }
        return self._idx2label

    # -----------------------------------------------------------------------
    # 模板编码与池化（对比学习核心子模块）
    # -----------------------------------------------------------------------

    def _encode_and_pool_templates(
        self,
        template_texts: List[str],
        device: torch.device,
    ) -> torch.Tensor:
        """
        将一组模板文本编码后做 Masked Average Pooling，返回每条模板的语义向量。
        【新增防 OOM 切块机制】：限制每次过 BERT 的句子数量
        Args:
            template_texts : 长度为 M 的文本列表（M = 10 或 10*N_spans）
            device         : 目标设备

        Returns:
            shape (M, hidden_size) 的 Tensor，每行对应一条模板的句子表示
        """
        assert self._template_tokenizer is not None, (
            "请先调用 model.set_template_tokenizer(tokenizer) 注入模板 Tokenizer。"
        )
        # 1. 一次性 Tokenize 所有文本（在内存中进行，很快且不占显存）
        enc = self._template_tokenizer(
            template_texts,
            padding=True,
            truncation=True,
            max_length=128,          # 与主任务保持一致
            return_tensors="pt",
        )
        input_ids      = enc["input_ids"].to(device)
        attention_mask = enc["attention_mask"].to(device)
        token_type_ids = enc.get(
            "token_type_ids",
            torch.zeros_like(input_ids)
        ).to(device)

        # 2. 🔥 防显存爆炸：切块（Chunking）前向传播
        chunk_size = 64  # 每次过 BERT 的句子数量，经验值（可根据显存调整）
        total_size = input_ids.size(0)
        all_pooled =[]

        for i in range(0, total_size, chunk_size):
            chunk_input_ids      = input_ids[i : i + chunk_size]
            chunk_attention_mask = attention_mask[i : i + chunk_size]
            chunk_token_type_ids = token_type_ids[i : i + chunk_size]

            # 分批过 BERT（保留梯度）
            bert_out = self.bert(
                input_ids=chunk_input_ids,
                attention_mask=chunk_attention_mask,
                token_type_ids=chunk_token_type_ids,
            )
            hidden_states = bert_out[0]                              # (chunk, seq, d)
            mask          = chunk_attention_mask.unsqueeze(-1).float() # (chunk, seq, 1)
            pooled        = (hidden_states * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            
            all_pooled.append(pooled)

        # 3. 将分批算出来的结果拼接起来
        final_pooled = torch.cat(all_pooled, dim=0)  # (M, d)
        return final_pooled

    def _compute_contrastive_loss(
        self,
        sentence_rep:  torch.Tensor,          # (B, d)
        span_labels:   torch.Tensor,          # (B, n_span)
        real_span_mask: torch.Tensor,         # (B, n_span)
        all_span_word: List[List],            # B × n_span，每个元素是词列表
    ) -> torch.Tensor:
        """
        构建正/负模板，编码后做 Pooling，最终计算 InfoNCE 损失。

        流程：
          对于 batch 中每个真实实体 Span（label ≠ 'O'）：
            ① 用真实标签填充 10 个模板 → pos_texts (10 条)
            ② 从其他类别随机选一个填充 10 个模板 → neg_texts (10 条)
          将所有文本拼在一起，一次性过 BERT 编码（节省显存/时间）
          每 10 条为一组做 Mean Pooling → 每个 Span 得到 pos_rep 和 neg_rep
          以该 Span 所属句子的 c 为 Anchor，调用 infonce_loss 计算损失

        Returns:
            标量 InfoNCE 损失；若 batch 中无实体 Span，返回 0.0
        """
        # print("===计算对比损失===")
        device    = sentence_rep.device
        idx2label = self._get_idx2label()

        # 包含 O 类别，以便在仅有一个实体类别的任务（术语识别）中也能构造负样本
        all_labels: List[str] =[
            lab for lab, _idx in self.args.label2idx_list
        ]
        # 除非数据连两类(TERM和O)都没有，否则不会跳过
        if len(all_labels) < 2:
            return sentence_rep.new_zeros(1).squeeze()

        B, n_span = span_labels.shape

        # 收集每个实体 Span 的 (anchor_vec, pos_texts, neg_texts)
        anchors_list:   List[torch.Tensor] = []
        pos_texts_list: List[List[str]]    = []
        neg_texts_list: List[List[str]]    = []

        for b in range(B):
            c_b = sentence_rep[b]   # (d,)
            for s in range(n_span):
                # 过滤 padding Span
                if not real_span_mask[b, s].item():
                    continue
                label_idx  = int(span_labels[b, s].item())
                true_label = idx2label.get(label_idx, "O")
                if true_label == "O":
                    continue   # 只对真实实体 Span 计算对比损失

                # ---- Span 文本 ----
                span_words = all_span_word[b][s]   # 词列表，如 ['New', 'York']

                is_skip = False
                span_text=""
                for w in span_words:
                    w = w.replace("##", "")# 去掉 WordPiece 的 "##" 前缀，恢复原始词形
                    if w == "[MASK]" or w=="[PAD]" or w=="[CLS]" or w=="[SEP]" or w=="[UNK]":
                        is_skip = True
                        break
                    span_text+=w
                if is_skip:
                    continue

                # span_text  = (
                #     " ".join(span_words)
                #     if isinstance(span_words, (list, tuple))
                #     else str(span_words)
                # )
                # print("实体 Span 文本：{0}".format(span_text))

                # ---- 正模板：真实类别 ----
                true_nl = self._active_label_nl.get(true_label, true_label)
                all_pos_texts = build_template_texts(span_text, true_nl, self._active_templates)
                # 🔥 只抽 2 条，防止显存爆炸！
                pos_texts = random.sample(all_pos_texts, 2)
                # print("正模板：{0}".format(pos_texts))

                # ---- 负模板：随机选一个错误类别 ----
                # 从所有标签中(包含O)剔除正确标签
                wrong_candidates =[l for l in all_labels if l != true_label]
                wrong_label = random.choice(wrong_candidates)
                wrong_nl    = self._active_label_nl.get(wrong_label, wrong_label)
                all_neg_texts   = build_template_texts(span_text, wrong_nl, self._active_templates)
                # 🔥 只抽 2 条，防止显存爆炸！
                neg_texts = random.sample(all_neg_texts, 2)
                # print("负模板：{0}".format(neg_texts))

                anchors_list.append(c_b)
                pos_texts_list.append(pos_texts)
                neg_texts_list.append(neg_texts)

        # 若 batch 内无实体 Span，直接返回 0 损失
        if not anchors_list:
            return sentence_rep.new_zeros(1).squeeze()

        # ===================================================================
        # 🔥 终极防爆显存：熔断限流机制！
        # 如果当前 batch 里包含的真实实体太多，随机截取最多 16 个实体进行对比学习。
        # 16 个实体 * 4 (2正2负) = 最多只有 64 条句子过 BERT，绝对不可能爆显存！
        # ===================================================================
        
        if len(anchors_list) > MAX_SPANS_PER_BATCH:
            # 将它们打包在一起随机打乱并截断
            combined = list(zip(anchors_list, pos_texts_list, neg_texts_list))
            random.shuffle(combined)
            combined = combined[:MAX_SPANS_PER_BATCH]
            
            # 解包恢复
            anchors_tuple, pos_texts_tuple, neg_texts_tuple = zip(*combined)
            anchors_list   = list(anchors_tuple)
            pos_texts_list = list(pos_texts_tuple)
            neg_texts_list = list(neg_texts_tuple)

        n_tmpl = 2
        # n_tmpl = len(self._active_templates)  # 模板数量（英文/中文均为 10）
        
        N = len(anchors_list)  # 实体 Span 数量

        # ------------------------------------------------------------------
        # 批量编码所有模板文本（一次 BERT 前向，节省计算）
        # 布局：[pos_span0 ×n_tmpl, pos_span1 ×n_tmpl, ..., neg_span0 ×n_tmpl, ...]
        # ------------------------------------------------------------------
        all_texts: List[str] = []
        for texts in pos_texts_list:
            all_texts.extend(texts)                 # N * n_tmpl 条 pos
        pos_boundary = len(all_texts)               # = N * n_tmpl

        for texts in neg_texts_list:
            all_texts.extend(texts)                 # N * n_tmpl 条 neg

        # shape: (2 * N * n_tmpl, d)
        all_reps = self._encode_and_pool_templates(all_texts, device)

        # ------------------------------------------------------------------
        # 每 n_tmpl 条做 Mean Pooling → 得到 (N, d) 的 pos/neg 表示
        # ------------------------------------------------------------------
        pos_reps = all_reps[:pos_boundary].view(N, n_tmpl, -1).mean(dim=1)  # (N, d)
        neg_reps = all_reps[pos_boundary:].view(N, n_tmpl, -1).mean(dim=1)  # (N, d)

        anchors  = torch.stack(anchors_list, dim=0)  # (N, d)

        # 计算 InfoNCE 损失
        return infonce_loss(anchors, pos_reps, neg_reps, tau=self.tau)

    # -----------------------------------------------------------------------
    # 前向传播
    # -----------------------------------------------------------------------

    def forward(
        self,
        loadall:               list,
        all_span_lens:         torch.Tensor,   # (B, n_span) Span 长度（word 级）
        all_span_idxs_ltoken:  torch.Tensor,   # (B, n_span, 2) token 级 [start, end]
        input_ids:             torch.Tensor,   # (B, seq_len)
        token_type_ids:        Optional[torch.Tensor] = None,
        attention_mask:        Optional[torch.Tensor] = None,
    ):
        """
        前向传播。

        训练阶段（self.training = True）返回：
            (logits, contrastive_loss)
              · logits         : (B, n_span, n_class)
              · contrastive_loss: 标量 Tensor

        推理阶段（self.training = False）返回：
            logits             : (B, n_span, n_class)
        """
        # print("=================================================")
        # print("SNER模型开始前向传播，正在提取全局句子表示并扩展 Span 表示...")

        # ==================================================================
        # Step 1：BERT 主干编码
        # ==================================================================
        bert_outputs    = self.bert(
            input_ids,
            token_type_ids=token_type_ids,
            attention_mask=attention_mask,
        )
        sequence_heatmap = bert_outputs[0]   # (B, seq_len, d)

        # ==================================================================
        # Step 2：全局句子表示 c ← Masked Average Pooling
        #         c 的维度 = d = 1024
        # ==================================================================
        if attention_mask is not None:
            mask = attention_mask.unsqueeze(-1).float()   # (B, seq_len, 1)
            c    = (sequence_heatmap * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        else:
            c = sequence_heatmap.mean(dim=1)              # (B, d)

        # ==================================================================
        # Step 3：提取 Span 端点表示
        #         输出维度：2d + d' = 2*1024 + 50 = 2098
        # ==================================================================
        all_span_rep = self._endpoint_span_extractor(
            sequence_heatmap,
            all_span_idxs_ltoken.long(),
        )  # (B, n_span, 2d + d')

        # ==================================================================
        # Step 4：将全局句子表示 c 拼接到每个 Span 表示中  ← S+NER 核心改动
        #         新 Span 维度：(2d + d') + d = 3d + d' = 3*1024 + 50 = 3122
        # ==================================================================
        n_span     = all_span_rep.size(1)
        c_expanded = c.unsqueeze(1).expand(-1, n_span, -1)  # (B, n_span, d)
        all_span_rep = torch.cat(
            [all_span_rep, c_expanded], dim=-1
        )  # (B, n_span, 3d + d')

        # ==================================================================
        # Step 5：Span 分类
        # ==================================================================
        logits = self.span_embedding(all_span_rep)   # (B, n_span, n_class)

        # ==================================================================
        # Step 6：对比学习（仅训练阶段）
        #         推理阶段直接返回 logits，不做任何模板/对比计算
        # ==================================================================
        # print("判断是否计算对比损失：self.training =", self.training)
        if self.training:
            # print("SNER模型处于训练模式，正在计算对比损失...")

            span_label_ltoken  = loadall[4]   # (B, n_span)  真实标签 idx
            real_span_mask     = loadall[7]   # (B, n_span)  1=真实,0=padding
            all_span_word      = loadall[9]   # B × n_span，每个元素为 word 列表

            contrastive_loss = self._compute_contrastive_loss(
                sentence_rep   = c,
                span_labels    = span_label_ltoken,
                real_span_mask = real_span_mask,
                all_span_word  = all_span_word,
            )
            return logits, contrastive_loss

        # 推理阶段：仅返回 logits
        return logits


# ===========================================================================
# 五、 启发式解码（推理后处理）：过滤重叠 Span，仅保留得分最高者
# ===========================================================================

def heuristic_decode_spans(
    all_span_idxs: List[List[Tuple[int, int]]],
    span_probs:    torch.Tensor,                # (B, n_span, n_class)
    real_span_mask: torch.Tensor,               # (B, n_span)
) -> List[List[Tuple[Tuple[int, int], int, float]]]:
    """
    启发式重叠解码（Heuristic Decoding）。

    对每个句子的预测结果：
      1. 过滤掉被预测为 'O'（类别 0）的 Span
      2. 按预测得分（max prob）从高到低排序
      3. 贪心地加入非重叠 Span，跳过与已选 Span 有重叠的候选

    Args:
        all_span_idxs  : B × n_span，每个元素为 (start, end) token 级索引（inclusive）
        span_probs     : (B, n_span, n_class)，Softmax 后的分类概率
        real_span_mask : (B, n_span)，1 为真实 Span，0 为 padding

    Returns:
        B 个句子的解码结果，每个元素为：
            [(span_idx_tuple, predicted_label_idx, score), ...]
        按原句 Span 先后顺序排列，已按重叠规则过滤。
    """
    B = span_probs.size(0)
    results: List[List[Tuple[Tuple[int, int], int, float]]] = []

    for b in range(B):
        # 收集该句所有非 padding、非 O 的预测
        candidates = []
        for s, span_idx in enumerate(all_span_idxs[b]):
            if not real_span_mask[b, s].item():
                continue
            probs = span_probs[b, s]                    # (n_class,)
            pred_label = int(torch.argmax(probs).item())
            if pred_label == 0:                          # 'O' 标签
                continue
            score = float(probs[pred_label].item())
            sidx, eidx = int(span_idx[0]), int(span_idx[1])
            candidates.append(((sidx, eidx), pred_label, score))

        # 按得分降序排列，贪心去重叠
        candidates.sort(key=lambda x: x[2], reverse=True)
        selected: List[Tuple[Tuple[int, int], int, float]] = []
        occupied: set = set()

        for (sidx, eidx), label, score in candidates:
            span_tokens = set(range(sidx, eidx + 1))
            if span_tokens & occupied:
                continue                                 # 存在重叠，跳过
            selected.append(((sidx, eidx), label, score))
            occupied |= span_tokens

        # 按原始位置排序（可选，方便输出对齐）
        selected.sort(key=lambda x: x[0][0])
        results.append(selected)

    return results
