# encoding: utf-8
"""
中文学术论文术语智能检测模块
具体功能包括：
1. 论文预处理：清洗无关章节（如参考文献、致谢等），保留核心内容。
2. 基础提取：从论文中提取关键词（Keywords）和引号强调的术语及其上下文。
3. IC-Value 统计提取：基于 Jieba 分词和 POS 标签，严格执行 IC-Value 论文中的【逆向淘汰法】语言学规则，结合预计算的领域 IDF 权重，提取高质量的多词术语候选。
4. 深度学习提取：使用自研的 S+NER 模型进行零样本术语抽取，特别适合捕捉长尾和复杂边界的学术实体。
5. 多路召回融合：基于 RRF (Reciprocal Rank Fusion)  算法，将统计方法和深度学习方法的结果进行融合，同时强启发式地提升论文原文关键词和引号术语的优先级，最终输出高质量的术语列表。
"""

import re
import json
import math
import os
import sys
from typing import List, Dict, Tuple, Any, Set
from collections import Counter, defaultdict
from docx import Document
import logging
import jieba
import jieba.posseg as pseg

logger = logging.getLogger(__name__)

min_char_len = 2 # 中文术语最小字符长度
max_char_len = 6 # 中文术语最大字符长度
max_word_len = 6 # N-gram 组合的最大分词块数

# 将本模块所在目录（spanner 包目录）加入系统路径，以便导入 inference 和 models 子模块
_module_dir = os.path.dirname(os.path.abspath(__file__))
if _module_dir not in sys.path:
    sys.path.insert(0, _module_dir)

# 延迟导入深度学习库
_transformers_available = False
_sentence_transformers_available = False
_hf_bert_available = False

try:
    import torch
    from inference import TermExtractor
    _transformers_available = True
except ImportError:
    logger.warning("未找到 inference.py 或 torch，S+NER 深度学习检测将被禁用！")

try:
    from sentence_transformers import SentenceTransformer, util
    _sentence_transformers_available = True
except ImportError:
    logger.warning("sentence_transformers 不可用，语义相似度计算将被禁用。")

try:
    from transformers import AutoTokenizer, AutoModel
    _hf_bert_available = True
except ImportError:
    logger.warning("transformers 不可用，WSD 上下文一致性检测将被禁用。")


class ChineseTermDetector:
    """中文智能术语检测器"""
    def __init__(self, 
                 sner_bert_dir="roberta-cnki-mlm", 
                 sner_ckpt_path=None, 
                #  bert_base_chinese_dir="bert-base-chinese",
                 text2vec_model_dir="text2vec-base-chinese",
                 idf_dict_path="computer_science_idf.json",
                 stopwords_path="stopwords.txt"):
        """初始化检测器"""
        self.sner_extractor = None
        self._model_loaded = False
        
        # 1. 加载 S+NER 模型
        if _transformers_available and sner_ckpt_path and os.path.exists(sner_ckpt_path):
            logger.info("正在加载自研 S+NER 术语抽取模型...")
            try:
                self.sner_extractor = TermExtractor(bert_dir=sner_bert_dir, ckpt_path=sner_ckpt_path)
                self._model_loaded = True
                logger.info("S+NER 模型加载成功！")
            except Exception as e:
                logger.error(f"S+NER 模型加载失败: {e}")

        # [新增] 加载 Sentence-BERT (用于同义词检测)
        self.st_model = None
        if _sentence_transformers_available and text2vec_model_dir and os.path.isdir(text2vec_model_dir):
            logger.info("正在加载 Sentence-BERT 模型 (shibing624/text2vec-base-chinese)...")
            try:
                self.st_model = SentenceTransformer(text2vec_model_dir)
            except Exception as e:
                logger.error(f"Sentence-BERT 加载失败: {e}")
        elif not (text2vec_model_dir and os.path.isdir(text2vec_model_dir)):
            logger.warning("text2vec 模型目录不存在，同义词一致性检测将跳过（不影响其他功能）")

        # [新增] 加载 WSD 上下文消歧模型 (建议使用与 NER 相同的域内 RoBERTa)
        self.wsd_tokenizer = None
        self.wsd_model = None
        if _hf_bert_available:
            logger.info(f"正在加载 {sner_bert_dir} 用于 WSD 上下文消歧...")
            try:
                self.wsd_tokenizer = AutoTokenizer.from_pretrained(sner_bert_dir, use_fast=True)
                self.wsd_model = AutoModel.from_pretrained(sner_bert_dir)
                self.device = 'cuda' if torch.cuda.is_available() else 'cpu'
                self.wsd_model = self.wsd_model.to(self.device)
                self.wsd_model.eval()
            except Exception as e:
                logger.error(f"BERT 模型加载失败: {e}")

        # 2. 加载预计算的 IDF 字典
        self.idf_dict = {}
        self.max_idf = 1.0 # 默认max_idf，在加载json文件时max_idf的值会更新为实际的最大IDF值
        self.load_idf_dict(idf_dict_path)
        
        # 3. 加载外部停用词表
        self.stopwords = self.load_stopwords(stopwords_path)
        
    def load_stopwords(self, filepath: str) -> Set[str]:
        """从外部文件加载停用词表"""
        stopwords = set()

        if os.path.exists(filepath):
            logger.info(f"正在加载外部停用词表: {filepath}")
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    for line in f:
                        word = line.strip()
                        if word:
                            stopwords.add(word)
                logger.info(f"停用词表加载成功！共 {len(stopwords)} 个停用词。")
            except Exception as e:
                logger.error(f"加载停用词表失败: {e}！")
        else:
            logger.warning(f"未找到停用词文件 [{filepath}]！")
            
        return stopwords

    def load_idf_dict(self, idf_path: str):
        """加载离线计算的 IDF JSON 文件"""
        if os.path.exists(idf_path):
            logger.info(f"正在加载背景语料 IDF 字典: {idf_path}")
            try:
                with open(idf_path, 'r', encoding='utf-8') as f:
                    self.idf_dict = json.load(f)
                if self.idf_dict:
                    self.max_idf = max([val.get('idf', 1.0) for val in self.idf_dict.values()])
                logger.info(f"IDF 字典加载成功！共 {len(self.idf_dict)} 个词条，全局 MAX_IDF: {self.max_idf:.4f}")
            except Exception as e:
                logger.error(f"IDF 字典解析失败: {e}")
        else:
            logger.warning(f"未找到 IDF 字典文件: {idf_path}。IC-Value 算法中的 IDF 权重将被全部重置为 1.0。")
            self.max_idf = 1.0

    def extract_keywords_from_doc(self, doc: Document) -> List[str]:
        keywords =[]
        for para in doc.paragraphs:
            text = para.text.strip()
            if re.match(r'^(关键词|Key\s*words?)[\s:：]', text, re.IGNORECASE):
                match = re.search(r'[:：]\s*(.+)', text)
                if match:
                    terms = re.split(r'[;；,，]+', match.group(1))
                    keywords.extend([t.strip() for t in terms if t.strip()])
                    break
        return keywords
    
    def extract_quoted_terms(self, doc: Document) -> List[Tuple[str, str]]:
        """提取中文引号括起来的术语（如 “飞星架构”、“长短时记忆网络”），并返回术语及其所在的完整句子"""
        quoted_terms =[]
        sent_delim = re.compile(r'[。！？]')
        for para in doc.paragraphs:
            text = para.text
            # 匹配中文引号和英文引号
            patterns = [r'“([^”]{2,20})”']
            for pattern in patterns:
                for match in re.finditer(pattern, text):
                    term = match.group(1).strip()
                    # 排除纯数字或单字
                    if len(term) > 1 and not term.isdigit():
                        # 查找术语所在句子的起始和结束位置
                        start = match.start()
                        end = match.end()

                        # 向前找到最近的分隔符（句子开头）
                        prev_delim = None
                        for m in sent_delim.finditer(text[:start]):
                            prev_delim = m
                        if prev_delim:
                            sent_start = prev_delim.end()  # 从分隔符后一个字符开始
                        else:
                            sent_start = 0

                        # 向后找到最近的分隔符（句子结尾）
                        next_delim = sent_delim.search(text[end:])
                        if next_delim:
                            sent_end = end + next_delim.start() + 1  # 包含分隔符
                        else:
                            sent_end = len(text)

                        sentence = text[sent_start:sent_end].strip()
                        quoted_terms.append((term, sentence))
        return quoted_terms
    
    def preprocess_document(self, doc: Document) -> List[str]:
        """论文预处理：清洗无关章节（中英兼容），返回清洗后的段落列表"""
        logger.info("开始预处理中文论文，去除图表编号与参考文献...")
        filtered_paragraphs =[]

        # 匹配中文字符“参”“考”“文”“献”之间允许出现任意空白字符（包括空格、换行等）
        pattern = re.compile(r'^参\s*考\s*文\s*献$')
       
        for para in doc.paragraphs:
            text = para.text.strip()
            if not text: continue

            # 检查当前段落是否为“参考文献”（允许字符间空白）
            if pattern.match(text):
                print("检测到参考文献章节，停止后续段落处理。")
                break   # 丢弃当前段落及之后所有段落
            
            filtered_paragraphs.append(text)
            
        return filtered_paragraphs
    
    def extract_ngrams(self, paragraphs: List[str], min_n: int = 1, max_n: int = 6) -> Dict[str, int]:
        """
        使用 Jieba 提取 N-gram，严格执行 IC-Value 论文的【逆向淘汰法】语言学规则
        这里的min_n 和 max_n 不是按照字符计算的，而是按照分词后的token算的，所以一个token可能由多个汉字组成
        """
        logger.info("开始提取中文 N-gram 短语...")
        ngram_counter = Counter()
        pure_chinese_pattern = re.compile(r'^[\u4e00-\u9fa5]+$')
        
        for text in paragraphs:
            # pseg.cut 同时返回分词和词性 (word, pos)
            words = list(pseg.cut(text))
            tokens_with_pos =[]
            
            for word, pos in words:
                # =======================================================
                # 【强化版断点规则】：只要中文内容 + 剔除停用词
                # =======================================================
                # 正则解析：^[\u4e00-\u9fa5]+$ 表示该词必须由汉字组成
                # 只要里面夹杂了英文字母、数字、标点符号、空格等，is_pure_chinese 就会为 False
                is_pure_chinese = bool(pure_chinese_pattern.match(word))
                
                if not is_pure_chinese or word in self.stopwords:
                    tokens_with_pos.append(None) # 设为高墙（断点）
                else:
                    tokens_with_pos.append((word, pos))
                    
            i = 0
            while i < len(tokens_with_pos):
                if tokens_with_pos[i] is None:
                    i += 1
                    continue
                
                for n in range(min_n, max_n + 1):
                    ngram_tokens =[]
                    j = i
                    while len(ngram_tokens) < n and j < len(tokens_with_pos):
                        if tokens_with_pos[j] is not None:
                            ngram_tokens.append(tokens_with_pos[j])
                        else:
                            break  # 碰到分隔符或停用词断点，立刻停止组合
                        j += 1
                    
                    if len(ngram_tokens) == n:
                        term_clean = "".join([w for w, p in ngram_tokens])
                        
                        # 获取候选短语最后一个词的词性
                        end_pos = ngram_tokens[-1][1] 
                        # 取词性首字母 (例如把 'uj' 归为 'u', 'mq' 归为 'm')
                        end_pos_main = end_pos[0] if end_pos else ''
                        
                        # =======================================================
                        # 【逆向淘汰 规则1】：结尾是数词(m)、方位词(f)、介词(p)和连接词(c)
                        # =======================================================
                        if end_pos_main in {'m', 'f', 'p', 'c'}:
                            continue
                            
                        # =======================================================
                        # 【逆向淘汰 规则2】：单个字，且非名词
                        # =======================================================
                        # Jieba中名词通常以'n'开头(n, nr, ns, nt, nz)，动名词(vn)也算作广义名词
                        if len(term_clean) == 1 and not (end_pos.startswith('n') or end_pos == 'vn'):
                            continue
                            
                        # -------------------------------------------------------
                        # 满足了上述所有的逆向规则后，再进行基础的长度约束
                        if min_char_len <= len(term_clean) <= max_char_len:  
                            term_with_sep = "_".join([w for w, p in ngram_tokens])
                            ngram_counter[term_with_sep] += 1
                i += 1
        
        return dict(ngram_counter)

    def calculate_icvalue(self, ngrams: Dict[str, int]) -> List[Dict]:
        """计算中文短语的 IC-Value"""
        nested_in = defaultdict(list)
        sorted_ngrams = sorted(ngrams.keys(), key=lambda x: x.count('_'), reverse=True)
        
        for i, ngram1 in enumerate(sorted_ngrams):
            n1_search = f"_{ngram1}_"  
            for ngram2 in sorted_ngrams[i+1:]:
                n2_search = f"_{ngram2}_"
                if n2_search in n1_search:
                    nested_in[ngram2].append(ngram1)
                    
        icvalue_scores =[]
        for ngram, freq in ngrams.items():
            clean_term = ngram.replace('_', '')
            length = len(clean_term) 
            
            idf = self.max_idf 
            if ngram in self.idf_dict:
                idf = self.idf_dict[ngram].get('idf', self.max_idf)
            
            if ngram not in nested_in:  # 无嵌套情况
                ic_val = length * freq * idf
            else:  # 存在嵌套
                p_t_nested_sum = sum(ngrams[parent] for parent in nested_in[ngram])
                indep_freq = freq - p_t_nested_sum 
                ic_val = length * indep_freq * idf
                   
            if ic_val > 0: 
                icvalue_scores.append({
                    'term': clean_term, 
                    'icvalue': ic_val, 
                    'freq': freq, 
                    'idf': idf
                })
            
        icvalue_scores.sort(key=lambda x: x['icvalue'], reverse=True)
        return icvalue_scores
    
    def extract_sner_terms(self, paragraphs: List[str]) -> List[Dict]:
        if not self._model_loaded or not self.sner_extractor:
            return []
        
        logger.info("开始使用 S+NER 模型提取零样本术语...")
        if _transformers_available:
            torch.cuda.empty_cache() 
        
        # 中文需要按句子切分，防止显存爆炸或截断。在各段落内切分能避免跨段落缝合的问题。
        all_sentences =[]
        for text in paragraphs:
            sentences = re.split(r'([。！？；])', text)
            sentences.append("") 
            sentences =["".join(i) for i in zip(sentences[0::2], sentences[1::2])]
            if len(sentences) == 0 and text:
                sentences = [text]
            all_sentences.extend(sentences)

        term_counter = Counter()
        for sent in all_sentences:
            if len(sent.strip()) < 5: continue

            # 调用 inference.py 里的 predict
            results = self.sner_extractor.predict(sent)
            for res in results:
                if res['label'] == 'TERM':
                    # 去除所有的空格
                    clean_term = res['term'].replace(" ", "")
                    # 如果结果只有一个字符或为空时，直接跳过
                    if len(clean_term) <= 1 or "⋅" in clean_term:
                        continue
                    term_counter[clean_term] += 1
                        
        detected_terms =[{'term': k, 'frequency': v} for k, v in term_counter.items()]
        detected_terms.sort(key=lambda x: x['frequency'], reverse=True)
        return detected_terms


    # =====================================================================
    # [新增核心模块：图结构长术语合并] 解决超长术语被截断的问题
    # =====================================================================
    def build_term_graph_and_merge(
        self,
        paragraphs: List[str],
        terms: List[Dict], # 改为接收术语列表
        npmi_threshold: float = 0.15, # 使用NPMI最小阈值
        min_freq: int = 5,
        max_path_len: int = 4,
        min_verified_freq: int = 5,
    ) -> Dict[str, Dict]:
        """
        基于图结构进行术语合并。

        Args:
            paragraphs: 段落列表
            terms: 候选术语列表
            npmi_threshold: NPMI 最小阈值
            min_freq: 最小词频
            max_path_len: 最大路径长度
            min_verified_freq: 最小验证词频

        Returns:
            合并后的术语列表
        """

        if not terms:
            return {}

        term_freqs: Counter = Counter() #每个术语在全文出现的总次数
        co_occur: Counter = Counter() #每对术语严格相邻出现的总次数
        all_sentences: List[str] = [] #收集所有句子，用于后续原文验证

        # ------------------------------------------------------------------ #
        # Step 1: 统计词频 & 共现（枚举所有覆盖方案）
        # ------------------------------------------------------------------ #
        for text in paragraphs:
            if not text.strip():
                continue
            sentences = re.split(r'[。！？；]', text)
            for sent in sentences:
                sent = sent.strip()
                if len(sent) < 5:
                    continue
                all_sentences.append(sent)

                # 找出所有术语的所有出现位置
                spans = []
                for term in terms:
                    start = 0
                    while True:
                        pos = sent.find(term, start)
                        if pos == -1:
                            break
                        spans.append((pos, pos + len(term), term))
                        start = pos + len(term)
                if not spans:
                    continue

                # 词频：直接统计每个span，出现几次就加几次
                for (_, _, t) in spans:
                    term_freqs[t] += 1

                # 找严格相邻的术语对
                # 严格相邻：span_A.end == span_B.start，且两者不重叠
                spans.sort(key=lambda x: (x[0], x[1]))  # 按起点排序，起点相同按终点

                co_occur_in_sent = []
                for i in range(len(spans)):
                    for j in range(len(spans)):
                        if i == j:
                            continue
                        s_start, s_end, s_term = spans[i]
                        t_start, t_end, t_term = spans[j]
                        
                        # 严格相邻条件：A的结尾 == B的开头，且不重叠
                        if s_end == t_start:
                            co_occur_in_sent.append((s_term, t_term))
                
                for pair in co_occur_in_sent:
                    co_occur[pair] += 1

        #打印term_freqs和co_occur的内容，逐行打印
        # print("术语频率统计:")
        # for term, freq in term_freqs.items():
        #     print(f"  {term}: {freq}")
        # print("共现频率统计:")
        # for (t1, t2), freq in co_occur.items():
        #     print(f"  ({t1}, {t2}): {freq}")

        # ------------------------------------------------------------------ #
        # Step 2: 构建有向图 (使用 NPMI + IDF 混合权重)
        # ------------------------------------------------------------------ #
        graph: Dict[str, List[tuple]] = defaultdict(list)
        total_spans = max(sum(term_freqs.values()), 1)

        for (t1, t2), freq in co_occur.items():
            if freq <= min_freq:
                continue
            
            # 计算 NPMI
            p_ab = freq / total_spans
            p_a = term_freqs[t1] / total_spans
            p_b = term_freqs[t2] / total_spans
            
            pmi = math.log2(p_ab / (p_a * p_b))
            npmi = pmi / (-math.log2(p_ab)) if p_ab > 0 and p_ab < 1 else 0
            
            # 暂时先不考虑过滤条件
            # if npmi >= npmi_threshold:
            #     graph[t1].append((t2, npmi, freq))
            
            graph[t1].append((t2, npmi, freq))

        for node in graph:
            graph[node].sort(key=lambda x: -x[2]) #每个节点的出边按NPMI降序排列

        # ------------------------------------------------------------------ #
        # Step 3: 原文验证 (性能优化：长文本拼接 + 缓存)
        # ------------------------------------------------------------------ #
        # 优化1：使用分隔符单次拼接，将 Python 级的 for 循环降阶为单次底层的 C 语言级匹配
        # 优化2：增加 LRU 缓存，在 DFS 回溯中常常遇到已经探测过的合并词
        full_text_for_search = " | ".join(all_sentences)
        import functools
        
        @functools.lru_cache(maxsize=20480)
        def count_in_text(term: str) -> int:
            return full_text_for_search.count(term)

        # ------------------------------------------------------------------ #
        # Step 4: DFS枚举路径（验证失败直接剪枝）
        # ------------------------------------------------------------------ #
        def dfs(node, path, npmi_score, results):
            if len(path) >= 2:
                merged = "".join(path)
                vfreq = count_in_text(merged)
                if vfreq <= min_verified_freq:
                    return  # 子串不满足，子路径必然也不满足，直接剪枝
                avg_npmi= sum(npmi_score) / len(npmi_score)
                
                results.append({
                    "merged": merged, # 合并后的长术语
                    "avg_npmi": avg_npmi,
                    "vfreq": vfreq,
                    "components": list(path) # 节点路径
                })

            if len(path) >= max_path_len:
                return

            for (nxt, npmi_val, _) in graph.get(node, []):
                if nxt in path:
                    continue
                path.append(nxt)
                npmi_score.append(npmi_val)

                dfs(nxt, path, npmi_score, results)
                path.pop()
                npmi_score.pop()

        # ------------------------------------------------------------------ #
        # Step 5: 主循环
        # ------------------------------------------------------------------ #
        merge_mapping: Dict[str, Dict] = {}

        for start_node in terms:
            if start_node not in graph:
                continue
            results = []
            dfs(start_node, [start_node], [], results)
            if not results:
                continue

            # 综合利用 频次、边权、IDF 进行多维组合竞争
            best_res = max(results, key=lambda x: x["avg_npmi"])
        
            merge_mapping[best_res["merged"]] = best_res

        return merge_mapping


    # =====================================================================
    # [同义词一致性检测]
    # =====================================================================
    def check_synonym_consistency(self, terms: List[str], threshold: float = 0.80, diff_threshold: float = 0.60) -> List[Dict]:
        """
        两两计算术语的向量相似度，找出可能的同义词。
        结合“差异语义分析”思想，将术语拆分后剥离共有词汇，只对差异部分计算相似度，从而去伪存真。
        """
        if not self.st_model or not terms:
            return[], []
        logger.info(f"正在进行同义词一致性检测，计算 {len(terms)} 个术语的相似度...")

        # 1. 计算全局候选对的整体相似度
        embeddings = self.st_model.encode(terms, convert_to_tensor=True)
        cosine_scores = util.cos_sim(embeddings, embeddings).cpu().numpy()

        # =========================================================
        # 语言学规则组件 1：互斥反义词表 (处理单/多、全局/局部等)
        # =========================================================
        antonym_pairs =[
            ({"多", "复"}, {"单", "跨", "双"}),
            ({"全", "全局"}, {"局", "局部"}),
            ({"高"}, {"低"}),
            ({"长"}, {"短"}),
            ({"大"}, {"小"}),
            ({"强"}, {"弱"}),
            ({"同"}, {"异", "跨"}),
            ({"软"}, {"硬"}),
            ({"动态"}, {"静态"}),
            ({"集中", "集中式"}, {"分布", "分布式"}),
            ({"有"}, {"无"}),
            ({"主"}, {"客", "从"}),
            ({"内"}, {"外"}),
            ({"前"}, {"后"}),
            ({"深"}, {"浅"}),
            ({"正"}, {"反", "逆"}),
            ({"串"}, {"并"})
        ]

        inconsistent_pairs =[]
        filtered_pairs =[] # 新增：用于记录被拦截的术语对及原因
        for i in range(len(terms)):
            for j in range(i + 1, len(terms)):
                score = float(cosine_scores[i][j])
                t1, t2 = terms[i], terms[j]

                # 初筛：整体相似度极高，且不属于完全包含关系
                if score >= threshold and t1 not in t2 and t2 not in t1:
                    w1_list = jieba.lcut(t1)
                    w2_list = jieba.lcut(t2)
                    w1_set = set(w1_list)
                    w2_set = set(w2_list)
                    # 如果两个术语的分词集合完全一致
                    # 例如[向量, 量化] vs [量化, 向量]，说明仅仅是词序颠倒
                    # 这是最典型的需要提醒统一的错误，直接放行！
                    if w1_set == w2_set:
                        inconsistent_pairs.append({'term1': t1, 'term2': t2, 'similarity': score})
                        continue

                    # --- 拦截关卡 1：对立互斥词拦截 ---
                    # 解决：[多模态] vs[单模态]
                    is_mutually_exclusive = False
                    for group1, group2 in antonym_pairs:
                        if (any(w in t1 for w in group1) and any(w in t2 for w in group2)) or \
                           (any(w in t1 for w in group2) and any(w in t2 for w in group1)):
                            is_mutually_exclusive = True
                            break
                    if is_mutually_exclusive:
                        filtered_pairs.append({'term1': t1, 'term2': t2, 'similarity': score, 'reason': '命中互斥/对立词规则'})
                        continue
                        
                    # =======================================================
                    # 拦截关卡 3：差异部分的语义一致性校验
                    # =======================================================
                    # 保留分词的原有前后顺序！
                    diff_w1 =[w for w in w1_list if w not in w2_set]
                    diff_w2 =[w for w in w2_list if w not in w1_set]

                    # 如果双方都有差异部分（排除修饰词堆砌的情况）
                    if diff_w1 and diff_w2:
                        diff_str1 = "".join(diff_w1)
                        diff_str2 = "".join(diff_w2)

                        # 调用模型计算这部分“差异词汇”的相似度
                        diff_emb1 = self.st_model.encode(diff_str1, convert_to_tensor=True)
                        diff_emb2 = self.st_model.encode(diff_str2, convert_to_tensor=True)
                        diff_score = float(util.cos_sim(diff_emb1, diff_emb2).cpu().item())

                        # 如果两者的差异部分在语义上毫不相干（阈值可微调）
                        if diff_score < diff_threshold:
                            filtered_pairs.append({
                                'term1': t1, 'term2': t2, 'similarity': score, 
                                'reason': f'差异词语义不相干 (差异部分: [{diff_str1}] vs [{diff_str2}], 差异Sim: {diff_score:.3f})'
                            })
                            continue 

                    inconsistent_pairs.append({
                        'term1': t1,
                        'term2': t2,
                        'similarity': score
                    })

        # 按相似度从高到低排序
        inconsistent_pairs.sort(key=lambda x: x['similarity'], reverse=True)
        filtered_pairs.sort(key=lambda x: x['similarity'], reverse=True) # 过滤日志也排个序方便查看
        return inconsistent_pairs, filtered_pairs


    # =====================================================================
    # [上下文一致性检测] 句子切分与术语上下文抽取
    def extract_term_sentences(self, paragraphs: List[str], terms: List[str]) -> Dict[str, List[str]]:
        """从原文中提取包含指定候选术语的所有句子，作为 WSD 的输入"""
        logger.info("正在提取术语在原文中的上下文句子...")
        term_sentences = defaultdict(list)
        
        # 拆分整篇文章为单句
        all_sentences =[]
        for text in paragraphs:
            sentences = re.split(r'([。！？；])', text)
            sentences.append("")
            sentences = ["".join(i).strip() for i in zip(sentences[0::2], sentences[1::2])]
            all_sentences.extend([s for s in sentences if s])

        for sent in all_sentences:
            for term in terms:
                if term in sent:
                    term_sentences[term].append(sent)
                    
        # 过滤掉句子个数小于 2 的键值对 (既然要做一致性校验，起码需要 2 句话及以上)
        filtered_term_sentences = {k: v for k, v in term_sentences.items() if len(v) >= 2}
                    
        return filtered_term_sentences

    # [上下文一致性检测] 下文一致性方差计算
    def check_contextual_variance(self, term_sentences: Dict[str, List[str]]) -> List[Dict]:
        """基于 bert-base-chinese 计算同一个词在不同句子中的隐层特征方差"""
        if not self.wsd_model or not self.wsd_tokenizer:
            return[]
            
        logger.info(f"正在计算术语上下文一致性方差 (共计分析 {len(term_sentences)} 个术语)...")
        results =[]

        for term, sentences in term_sentences.items():
            term_embeddings =[]
            for sent_idx, sent in enumerate(sentences):
                # 预先完成整个句子的 Tokenizer 解析和模型前向推理（提升效率，只需执行一次）
                inputs = self.wsd_tokenizer(sent, return_tensors="pt", return_offsets_mapping=True, 
                                            truncation=True, max_length=512)
                input_ids = inputs['input_ids'].to(self.device)
                
                # 获取 offsets
                offsets = inputs['offset_mapping'][0].cpu().tolist()
                
                # # 获取 Token 列表，用于调试打印
                # token_list = self.wsd_tokenizer.convert_ids_to_tokens(inputs['input_ids'][0])
                
                # 提前执行 BERT 提取隐藏层特征
                with torch.no_grad():
                    outputs = self.wsd_model(input_ids)
                    hidden_states = outputs.last_hidden_state[0] # (seq_len, hidden_dim)

                # 寻找句子中该术语的起止字符位置 (支持提取同一句话中出现的多次同名术语)
                for match in re.finditer(re.escape(term), sent):
                    start_char, end_char = match.start(), match.end()

                    # 找到对应的 Token 索引
                    token_indices =[]
                    for idx, (o_start, o_end) in enumerate(offsets):
                        if o_start == o_end == 0: continue # 跳过 [CLS] 和 [SEP]
                        if o_start < end_char and o_end > start_char:
                            token_indices.append(idx)

                    if not token_indices:
                        print(f"  未找到任何命中Token！术语「{term}」可能被切分方式导致offset未对齐")
                        continue
                        
                    # # 打印命中结果进行调试查看对齐情况
                    # hit_tokens = [token_list[i] for i in token_indices]
                    # print(f"\n术语: [{term}] | 原文切片: 「{sent[start_char:end_char]}」")
                    # print(f"  命中Token索引 : {token_indices}")
                    # print(f"  命中Token内容 : {hit_tokens}")
                    # print(f"  拼合还原验证  : {''.join(hit_tokens).replace('##', '')}")
                    # print("-" * 40)
                        
                    # 把组成该术语的 token 向量平均化，代表该词在这句话中的具体含义
                    term_vec = hidden_states[token_indices].mean(dim=0).cpu()
                    term_embeddings.append(term_vec)

            # 计算方差：衡量同一实体向量的离散程度（均方欧氏距离）
            if len(term_embeddings) > 1:
                vecs = torch.stack(term_embeddings)
                mean_vec = vecs.mean(dim=0)
                # 计算总方差
                variance = torch.mean(torch.sum((vecs - mean_vec)**2, dim=1)).item()
            else:
                variance = 0.0

            results.append({'term': term, 'variance': variance, 'count': len(term_embeddings), 'sentences': sentences})

        # 按方差从大到小排序，方差越大说明该词歧义越高，上下文越不一致
        results.sort(key=lambda x: x['variance'], reverse=True)
        return results
    
    def extract_keyword_variances(self, keywords: List[str], context_variances: List[Dict]) -> List[Dict]:
        """直接从已计算的一致性方差结果中提取关键词对应的方差信息"""
        keyword_set = set(keywords)
        keyword_variances = []
        for item in context_variances:
            if item['term'] in keyword_set:
                keyword_variances.append(item)
        return keyword_variances
    # =====================================================================

    def detect_terms(self, docx_path: str) -> Dict[str, Any]:
        """执行完整的中文术语提取全流程"""
        try:
            doc = Document(docx_path)
            preprocessed_text = self.preprocess_document(doc)
            
            # 1. 基础提取
            keywords = self.extract_keywords_from_doc(doc) # 关键词提取
            quoted_terms_sentences = self.extract_quoted_terms(doc) # 引号内容即上下文提取
            quoted_terms = list(set([t for t, _ in quoted_terms_sentences])) #引号内容提取
            
            # 2. IC-Value 统计提取
            raw_ngrams = self.extract_ngrams(preprocessed_text, min_n=1, max_n=max_word_len)
            multi_word_terms = self.calculate_icvalue(raw_ngrams)
            
            # 3. 深度学习提取
            sner_terms = self.extract_sner_terms(preprocessed_text)
            
            # 4. 基于 RRF (Reciprocal Rank Fusion) 算法的多路召回融合
            rrf_scores = defaultdict(float)
            K = 60  # RRF 的经典平滑常数
            
            # (1) IC-Value 排名投票 (权重 1.0)
            # 注意：传入全部 multi_word_terms 以利用深层排名特征
            for rank, item in enumerate(multi_word_terms):
                term = item['term']
                rrf_scores[term] += 1.0 / (K + rank + 1)
                
            # (2) 深度学习 S+NER 排名投票 (权重 1.0)
            for rank, item in enumerate(sner_terms):
                term = item['term']
                rrf_scores[term] += 1.0 / (K + rank + 1)
                
            # (3) 强启发式规则融合 (强制赋予最高置信度)
            # RRF 的单次最高得分通常是 1/61 ≈ 0.016。
            # 这里给原文 Keywords 强制加 1.0，给引号词加 0.5，确保它们被绝对置顶。
            for kw in keywords: 
                rrf_scores[kw] += 1.0
            # for qt in quoted_terms: 
            #     rrf_scores[qt] += 0.5

            # =============================================================
            # [核心执行：图结构术语合并机制]
            # 拿到前面统计出的碎词，送入图模型中合并还原
            # =============================================================
            term_set=list(set([t['term'] for t in multi_word_terms] + [t['term'] for t in sner_terms]))
            merges_mapping = self.build_term_graph_and_merge(preprocessed_text, term_set)
            for merged_term, merge_info in merges_mapping.items():
                # logger.info(f"合并术语: [{start_term}] -> {merge_info['components']} (score={merge_info['score']:.2f}, verified_freq={merge_info['vfreq']})")
                print(f"合并术语: [{merged_term}] -> {merge_info['components']} (avg_npmi={merge_info.get('avg_npmi', 0):.2f}, vfreq={merge_info['vfreq']})")

            # 将合并后的新术语注入 RRF，聚合吸收原碎片的得分，并抛弃短碎词
            for merged_term, merge_info in merges_mapping.items():
                components = merge_info['components']
                
                # 合并后的新分数: 以最高碎片分为基准给予1.25倍奖励
                comp_scores = [rrf_scores.get(c, 0) for c in components]
                if comp_scores:
                    new_score = sum(comp_scores)/len(comp_scores) * 1.25
                    rrf_scores[merged_term] = max(rrf_scores.get(merged_term, 0), new_score)
                

            final_fused_terms=[{"term":term,"score":score} for term,score in rrf_scores.items()]
            final_fused_terms.sort(key=lambda x:x["score"],reverse=True)
            

             # 获取 Top 100 术语，用于一致性检测
            top_100_terms_list = [t['term'] for t in final_fused_terms[:100]]

            # -------------------------------------------------------------
            # 5. 同义词一致性检测 (找出作者可能未统一的术语)
            # -------------------------------------------------------------
            synonym_warnings, filtered_synonyms = self.check_synonym_consistency(top_100_terms_list, threshold=0.8)

            # -------------------------------------------------------------
            # 6. 上下文一致性检测 (抓出含义漂移的伪术语)
            # -------------------------------------------------------------
            # 先提取包含这 Top 100 词的所有句子
            term_sents = self.extract_term_sentences(preprocessed_text, top_100_terms_list)
            context_variances = self.check_contextual_variance(term_sents)
            variance_threshold=45 #定义方差阈值，超过这个值的术语可能存在较大歧义
            # 最终输出的上下文一致性检测方差列表
            variance_terms = [item for item in context_variances if item['variance'] > variance_threshold]

            # -------------------------------------------------------------
            # 7. 提取原论文关键词的上下文一致性方差
            # -------------------------------------------------------------
            # 直接从已算好的 context_variances 中寻找关键词信息，无需重复计算
            keyword_variances = self.extract_keyword_variances(keywords, context_variances)

            return {
                'success': True,
                'data': {
                    'keywords': keywords,
                    'quoted_terms_sentences': quoted_terms_sentences,
                    'quoted_terms': quoted_terms,
                    'icvalue_terms': multi_word_terms[:30],
                    'sner_terms': sner_terms[:40],
                    'final_fused_terms': final_fused_terms[:35],

                    # 新增输出结果
                    'synonym_warnings': synonym_warnings,
                    'filtered_synonyms': filtered_synonyms,
                    'context_variances': variance_terms,
                    'keyword_variances': keyword_variances
                },
                'message': '中文术语检测完成'
            }
            
        except Exception as e:
            logger.error(f"检测失败: {e}", exc_info=True)
            return {'success': False, 'message': str(e)}

def generate_report(docx_file: str, res: dict):
    """将检测结果生成报告并保存到 report 文件夹"""
    # 创建 report 文件夹
    report_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_report")
    if not os.path.exists(report_dir):
        os.makedirs(report_dir)
        
    # 生成报告文件路径
    base_name = os.path.splitext(os.path.basename(docx_file))[0]
    report_file = os.path.join(report_dir, f"{base_name}.txt")
    
    with open(report_file, "w", encoding="utf-8") as f:
        f.write("\n" + "="*50 + "\n")
        
        data = res.get('data', {})
        
        f.write("1. 论文原文关键词 (Keywords):\n")
        f.write(f"  {data.get('keywords',[])}\n")
        
        f.write("\n2. 引号强调内容:\n")
        for term, sentence in data.get('quoted_terms_sentences',[]):
            f.write(f"  - 术语: {term} | 上下文: {sentence}\n")
        
        f.write("\n3. IC-Value 统计术语 (结合了领域 IDF):\n")
        for t in data.get('icvalue_terms',[]):
            f.write(f"  - {t['term']} (IC-value: {t['icvalue']:.2f}, Freq: {t['freq']}, IDF: {t['idf']:.2f})\n")
            
        f.write("\n4. S+NER 提取术语:\n")
        for t in data.get('sner_terms',[]):
            f.write(f"  - {t['term']} (Freq: {t['frequency']})\n")
            
        f.write("\n5. 最终聚合后的 Top 候选:\n")
        for t in data.get('final_fused_terms',[]):
            f.write(f"  - {t['term']} (RRF_Score: {t['score']})\n")

        f.write("\n6. 同义词一致性检测 - 请确认是否应统一！\n")
        synonyms = data.get('synonym_warnings',[])
        if not synonyms:
            f.write("  未检测到高度相似的冲突术语。\n")
        else:
            for item in synonyms:
                f.write(f"  - [{item['term1']}] 与 [{item['term2']}] 可能是同一概念不同表达 (Sim: {item['similarity']:.3f})\n")

        # =================================新增写入块=================================
        f.write("\n[附录] 算法自动过滤的伪同义词日志:\n")
        filtered_synonyms = data.get('filtered_synonyms',[])
        if not filtered_synonyms:
            f.write("  无被过滤的同义词记录。\n")
        else:
            for item in filtered_synonyms:
                f.write(f"  [拦截] {item['term1']} vs {item['term2']} (整体Sim: {item['similarity']:.3f})\n")
                f.write(f"    └─ 原因: {item['reason']}\n")
        # ===========================================================================

        f.write("\n7. 上下文一致性检测\n")
        variances = data.get('context_variances',[])
        if not variances:
            f.write("  所有高频术语上下文语义均保持高度一致。\n")
        else:
            f.write("以下术语在文中上下文语义方差过高，可能存在一词多义或含义漂移：\n")
            # 先输出所有方差较大的术语信息
            for item in variances:
                f.write(f"  - 术语: [{item['term']}] | 出现频次: {item['count']} | 语义方差: {item['variance']:.2f}\n")
            
            f.write("\n--- 上下文句子详情 ---\n")
            # 后输出对应的上下文句子
            for item in variances:
                f.write(f"\n[{item['term']}] 的上下文句子:\n")
                for sent in item.get('sentences', []):
                    f.write(f"  - {sent}\n")
        
        f.write("\n8. 关键词上下文语义方差\n")
        keyword_variances = data.get('keyword_variances', [])
        if not keyword_variances:
            f.write("  未检测到关键词在正文中的有效方差信息（可能未在正文中多次出现）。\n")
        else:
            for item in keyword_variances:
                f.write(f"  - 关键词: [{item['term']}] | 出现频次: {item['count']} | 语义方差: {item['variance']:.2f}\n")

        f.write("\n" + "="*50 + "\n")
    print(f"报告已成功生成并在 report 目录保存为: {report_file}")

def process_single_document(detector: ChineseTermDetector, docx_file: str):
    """执行单篇论文的检测，生成检测报告"""
    if os.path.exists(docx_file):
        logger.info(f"开始处理单篇文档: {docx_file}")
        res = detector.detect_terms(docx_file)
        generate_report(docx_file, res)
    else:
        logger.error(f"未找到目标文档: {docx_file}")

def process_directory(detector: ChineseTermDetector, directory_path: str):
    """自动检测文件夹中所有的论文，并为每篇论文生成检测报告"""
    if not os.path.exists(directory_path):
        logger.error(f"未找到目标文件夹: {directory_path}")
        return
        
    logger.info(f"开始批量处理文件夹: {directory_path}")
    for filename in os.listdir(directory_path):
        if filename.endswith(".docx") and not filename.startswith("~"):
            docx_file = os.path.join(directory_path, filename)
            process_single_document(detector, docx_file)

# ==============================================================================
# 使用示例
# ==============================================================================
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    BERT_DIR = "..\\roberta-cnki-mlm"
    CKPT_PATH = ".\\sner_terms.ckpt"
    # BERT_BASE_CHINESE_DIR = "C:\\Users\\31943\\Desktop\\学习相关\\bert-base-chinese"
    TEXT2VEC_MODEL_DIR = "..\\text2vec-base-chinese"
    IDF_JSON = "computer_science_idf2.json" 
    STOPWORDS_TXT = "stopwords_full.txt"
    
    detector = ChineseTermDetector(
        sner_bert_dir=BERT_DIR, 
        sner_ckpt_path=CKPT_PATH,
        # bert_base_chinese_dir=BERT_BASE_CHINESE_DIR,
        text2vec_model_dir=TEXT2VEC_MODEL_DIR,
        idf_dict_path=IDF_JSON,
        stopwords_path=STOPWORDS_TXT # 传入停用词路径
    )
    
    # 示例 1: 单篇论文检测
    # DOCX_FILE = r"C:\Users\31943\Desktop\学报\学生大论文\院盲审论文\16_景红雨_基于大语言模型的文本到SQL错误识别及纠正方法研究 .docx"
    # DOCX_FILE = r"C:\Users\31943\Desktop\学报\学生大论文\院盲审论文\01_王毅轩_面向移动边缘算力网络资源调度的优化研究.docx"
    # DOCX_FILE = r"C:\Users\31943\Desktop\学报\学生大论文\院盲审论文\02_许捷_基于音视频模态融合的“深度伪造”内容识别.docx"
    
    # DOCX_FILE = r"C:\Users\31943\Desktop\学报\chinese\基于深度强化学习的调度优化：面向应用的移动边缘计算系统中知识年龄最小化研究.docx"
    # DOCX_FILE = r"C:\Users\31943\Desktop\学报\chinese\面向电力指标问答的NLU模型设计与优化.docx"
    DOCX_FILE = r"C:\Users\31943\Desktop\学报\chinese\面向异构自私客户端的群智协同计算技术研究.docx"
    process_single_document(detector, DOCX_FILE)
    
    # 示例 2: 文件夹批量检测 
    # DOCX_DIR = r"C:\Users\31943\Desktop\学报\学生大论文\院盲审论文"
    # process_directory(detector, DOCX_DIR)