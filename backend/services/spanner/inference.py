# encoding: utf-8
import os
import torch
from tokenizers import BertWordPieceTokenizer
from transformers import AutoTokenizer  # 引入与你构建数据时相同的分词器
from .sner_models.config_spanner import BertNerConfig
from .sner_models.sner_model import SNerModel, heuristic_decode_spans
from .sner_models.span_extractor import enumerate_spans

class MockArgs:
    """模拟 argparser，传入模型所需要的超参数"""
    def __init__(self):
        self.max_spanLen = 6
        self.n_class = 2
        self.tokenLen_emb_dim = 50
        self.span_combination_mode = 'x,y'
        self.model_dropout = 0.0  # 推理阶段不需要 dropout
        self.use_cn_templates = True
        self.label2idx_list =[('O', 0), ('TERM', 1)]
        self.lambda_contrast = 0.1 # 推理时用不到
        self.tau = 1.0             # 推理时用不到

class TermExtractor:
    def __init__(self, bert_dir, ckpt_path, max_length=128, device="cuda" if torch.cuda.is_available() else "cpu"):
        self.device = torch.device(device)
        self.max_length = max_length
        self.args = MockArgs()
        
        print(f"正在加载 AutoTokenizer (用于复刻数据构建逻辑): {bert_dir} ...")
        # 🌟 1. 加载你在构建数据集时使用的同款 HF 分词器
        self.hf_tokenizer = AutoTokenizer.from_pretrained(bert_dir, use_fast=True)
        
        print(f"正在加载 BertWordPieceTokenizer (用于复刻 dataload.py 逻辑): {bert_dir} ...")
        # 🌟 2. 依然保留底层的 Rust 分词器，以完美适配 dataload.py 的 context 偏移算法
        vocab_path = os.path.join(bert_dir, "vocab.txt")
        self.tokenizer = BertWordPieceTokenizer(vocab_path)
        
        print("正在初始化 S+NER 模型架构 ...")
        config = BertNerConfig.from_pretrained(bert_dir)
        self.model = SNerModel(config, self.args)
        
        print(f"正在加载训练权重: {ckpt_path} ...")
        checkpoint = torch.load(ckpt_path, map_location="cpu", weights_only=True)
        state_dict = checkpoint["state_dict"]
        
        new_state_dict = {}
        for k, v in state_dict.items():
            if k.startswith("model."):
                new_state_dict[k[len("model."):]] = v
                
        incompatible = self.model.load_state_dict(new_state_dict, strict=False)
        missing = set(incompatible.missing_keys).intersection(dict(self.model.named_parameters()))
        if missing:
            raise ValueError(f"Checkpoint missing {len(missing)} model parameters")
        self.model.to(self.device)
        self.model.eval()
        
        self.idx2label = {int(idx): lab for lab, idx in self.args.label2idx_list}
        print("模型加载完毕，可以开始推理！")

    def predict(self, text: str):
        """
        对单段中文文本进行术语抽取
        """
        if not text.strip():
            return[]

        text = text[:self.max_length * 2]  # 预防过长文本导致的性能问题，先粗暴截断到 max_length 的两倍字符数（因为后续会有 sub-word 切分，实际 token 数可能更多）

        # =====================================================================
        # 🌟 步骤 1：使用 AutoTokenizer 完美复刻数据集构建时的切词逻辑 🌟
        # =====================================================================
        encoding = self.hf_tokenizer(
            text, 
            return_offsets_mapping=True, 
            truncation=True, 
            max_length=self.max_length,
            add_special_tokens=True
        )
        tokens_raw = self.hf_tokenizer.convert_ids_to_tokens(encoding["input_ids"])
        offsets_raw = encoding["offset_mapping"]

        words = []
        word_char_offsets =[]  # 记录每个 word 在原始 text 中的真实字符起止位置

        for tok, off in zip(tokens_raw, offsets_raw):
            # 过滤掉 [CLS] 和 [SEP]
            if tok in ("[CLS]", "[SEP]", "<cls>", "<s>", "</s>", "<sep>"):
                continue
            words.append(tok)
            word_char_offsets.append(off)
            
        if not words:
            return[]

        # 将 tokenizer 切出来的 sub-words 拼成空格分隔的 context（完美还原 JSON 里的 context）
        context = " ".join(words)

        # =====================================================================
        # 🌟 步骤 2：复刻 dataload.py 中的 convert2tokenIdx 逻辑 🌟
        # =====================================================================
        context_tokens = self.tokenizer.encode(context, add_special_tokens=True)
        tokens = context_tokens.ids[:self.max_length]
        type_ids = context_tokens.type_ids[:self.max_length]
        offsets = context_tokens.offsets
        
        sep_token = self.tokenizer.token_to_id("[SEP]")
        if tokens[-1] != sep_token:
            tokens[-1] = sep_token

        origin_offset2token_sidx = {}
        origin_offset2token_eidx = {}
        for token_idx in range(len(tokens)):
            start, end = offsets[token_idx]
            if start == end == 0:  
                continue
            origin_offset2token_sidx[start] = token_idx
            origin_offset2token_eidx[end] = token_idx

        # =====================================================================
        # 🌟 步骤 3：枚举所有 Span 并映射到 Token 级别 🌟
        # =====================================================================
        all_span_idxs = enumerate_spans(words, offset=0, max_span_width=self.args.max_spanLen)
        sidxs = [x1 + sum([len(w) for w in words[:x1]]) for (x1, x2) in all_span_idxs]
        eidxs = [x2 + sum([len(w) for w in words[:x2 + 1]]) for (x1, x2) in all_span_idxs]

        span_idxs_ltoken =[]
        span_lens = []
        valid_word_spans =[]  
        
        for start, end, (word_start, word_end) in zip(sidxs, eidxs, all_span_idxs):
            if end not in origin_offset2token_eidx or start not in origin_offset2token_sidx:
                continue
            t_sidx = origin_offset2token_sidx[start]
            t_eidx = origin_offset2token_eidx[end]
            if t_sidx >= self.max_length or t_eidx >= self.max_length:
                continue
                
            span_idxs_ltoken.append([t_sidx, t_eidx])
            span_lens.append(word_end - word_start + 1)
            valid_word_spans.append((word_start, word_end))

        if not span_idxs_ltoken:
            return[]

        # =====================================================================
        # 🌟 步骤 4：送入 S+NER 模型推理 🌟
        # =====================================================================
        tokens_t = torch.LongTensor([tokens]).to(self.device)
        type_ids_t = torch.LongTensor([type_ids]).to(self.device)
        attention_mask_t = (tokens_t != 0).long()
        span_idxs_ltoken_t = torch.LongTensor([span_idxs_ltoken]).to(self.device)
        span_lens_t = torch.LongTensor([span_lens]).to(self.device)
        real_span_mask_t = torch.ones(1, len(span_idxs_ltoken), dtype=torch.long).to(self.device)

        with torch.no_grad():
            logits = self.model(
                loadall=[], 
                all_span_lens=span_lens_t, 
                all_span_idxs_ltoken=span_idxs_ltoken_t, 
                input_ids=tokens_t, 
                attention_mask=attention_mask_t, 
                token_type_ids=type_ids_t
            )
            span_probs = torch.softmax(logits, dim=-1)

        batch_all_span_idxs = [[[s, e] for s, e in span_idxs_ltoken]]
        decoded_results = heuristic_decode_spans(batch_all_span_idxs, span_probs, real_span_mask_t)

        # =====================================================================
        # 🌟 步骤 5：神级还原！使用 offset 完美从原文字符串中切出术语 🌟
        # =====================================================================
        extracted_terms =[]
        for (pred_sidx, pred_eidx), label_idx, score in decoded_results[0]:
            try:
                list_idx = span_idxs_ltoken.index([pred_sidx, pred_eidx])
                w_start, w_end = valid_word_spans[list_idx]
                
                # 🔥 直接利用 AutoTokenizer 算出的原文字符起止索引，从 raw text 中切片！
                # 这样提取出来的术语 100% 没有任何 "##" 后缀，完美保留原始大小写和标点！
                char_start = word_char_offsets[w_start][0]
                char_end = word_char_offsets[w_end][1]
                term_text = text[char_start:char_end]
                
                label_name = self.idx2label.get(label_idx, "Unknown")
                
                extracted_terms.append({
                    "term": term_text,
                    "label": label_name,
                    "score": round(score, 4),
                    "position": (char_start, char_end) # 返回字符级的坐标，方便做高亮显示
                })
            except ValueError:
                continue

        return extracted_terms

# ==============================================================================
# 使用示例
# ==============================================================================
if __name__ == "__main__":
    
    # 👇 请将这里替换为你实际的路径 👇
    BERT_DIR = "roberta-cnki-mlm" 
    
    # 找到你 train_logs 目录下最好的那个 .ckpt 文件
    CKPT_PATH = "C:\\Users\\31943\\Desktop\\sner_terms.ckpt"
    
    # 1. 初始化抽取器
    extractor = TermExtractor(bert_dir=BERT_DIR, ckpt_path=CKPT_PATH)
    
    # 2. 测试文本
    test_sentences =[
        "本文提出了一种基于深度卷积神经网络的图像分类算法，有效提升了准确率。实验结果表明，该多囊卵巢综合征检测模型在小样本集上具有较好的鲁棒性。通过引入自注意力机制，我们在知识图谱构建任务中取得了最新的SOTA表现。",
        "我们设计了一种新颖的循环神经网络结构，专门用于处理时间序列数据。该模型在金融市场预测中表现出色，显著优于传统方法。通过大规模预训练，我们的语言模型在多个自然语言处理任务上实现了领先性能。",
        "在医学图像分割领域，我们提出了一种基于u-net的改进方法，显著提升了分割精度。该方法在脑肿瘤分割任务中取得了优异的结果，展示了其在医疗影像分析中的潜力。",
        "根据微软公司和emc公司的云存储研究表明，云存储服务中分别有50%和85%的数据是重复的"
    ]
    
    print("\n" + "="*50)
    for text in test_sentences:
        print(f"输入文本: {text}")
        results = extractor.predict(text)
        
        if not results:
            print("抽取结果: 未发现术语。")
        else:
            print("抽取结果: ")
            for res in results:
                print(f"  - [{res['term']}] (位置: {res['position']}, 置信度: {res['score']})")
        print("-" * 50)
