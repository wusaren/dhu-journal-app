"""
计算背景文档库中所有 N-gram 词组的 IDF 值，并保存为 JSON 文件。
步骤概览：
1. 从 MySQL 数据库中读取论文标题和文本，并将同一标题的文本拼接在一起形成完整文档。
2. 对每篇文档进行分词，使用停用词表过滤掉无意义的词，并在分词结果中设置 None 断点以防止生成含有停用词或标点的 N-gram。
3. 使用滑动窗口提取 N-gram 词组，并统计每个词组在多少篇文档中出现过（文档频率 DF）。
4. 根据 DF 计算 IDF，并过滤掉低频词组（DF < MIN_DF）。
5. 将最终的 N-gram 词组及其 DF 和 IDF 值保存到 JSON 文件中，供主程序使用。
"""
import pymysql
import jieba
import math
import json
import re
from collections import defaultdict
import time

# ================= 配置参数 =================
DB_HOST = 'localhost'
DB_USER = 'root'
DB_PASSWORD = '1234'
DB_NAME = 'term_detection'

N_GRAM_MAX = 6    # 最大支持的 N-gram 长度
MIN_DF = 0        # 最小文档频率（低于此频次会被认为是噪音抛弃，建议设为2或3）
OUTPUT_FILE = 'computer_science_idf2.json'
STOPWORDS_FILE = 'stopwords_full.txt' 
MIN_LEN = 2       # 与主程序的 min_len 保持一致
MAX_LEN = 6       # 与主程序的 max_len 保持一致
# ============================================

def load_stopwords(filepath):
    """加载停用词表"""
    stopwords = set()
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            for line in f:
                word = line.strip()
                if word:
                    stopwords.add(word)
    except FileNotFoundError:
        print(f"警告: 未找到停用词文件 {filepath}，将不使用停用词过滤。")
    return set(stopwords)

def clean_text(text):
    """
    清洗文本，去除基础标点符号和空白符，防止生成含有标点的 N-gram
    """
    if not text:
        return ""
    # 仅保留汉字、英文字母、数字
    text = re.sub(r'[^\u4e00-\u9fa5a-zA-Z0-9]', ' ', text)
    return text

def build_idf_dictionary():
    # 1. 加载停用词
    stopwords = load_stopwords(STOPWORDS_FILE)

    print("1. 正在连接数据库并读取数据...")
    connection = pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        charset='utf8mb4'
    )
    
    # 用字典将相同 title 的段落拼接在一起，以避免 SQL 的 GROUP_CONCAT 截断问题
    documents = defaultdict(list)
    try:
        with connection.cursor() as cursor:
            sql = "SELECT title, text FROM ccf_data"
            cursor.execute(sql)
            rows = cursor.fetchall()
            for title, text in rows:
                if text:
                    documents[title].append(text)
    finally:
        connection.close()

    total_docs = len(documents)
    print(f"-> 成功读取并聚合了 {total_docs} 篇论文作为背景文档库。")

    # 记录每个 N-gram 出现在了多少篇文档中
    # 结构: {'支持_向量': 15, '支持_向量_机': 12, ...}
    df_counter = defaultdict(int)

    print("2. 正在进行分词与 N-gram 提取，这可能需要几分钟...")
    start_time = time.time()
    
    doc_count = 0
    for title, texts in documents.items():
        doc_count += 1
        if doc_count % 200 == 0:
            print(f"   已处理 {doc_count} / {total_docs} 篇...")
            
        full_text = "".join(texts)
        # 1. 直接分词 (不测词性，极大提升速度)
        raw_words = list(jieba.cut(full_text))
        
        # 2. 转换为带 None 断点的 token 列表，与主程序逻辑完美对齐！
        tokens =[]
        for word in raw_words:
            is_pure_chinese = bool(re.match(r'^[\u4e00-\u9fa5]+$', word))
            if not is_pure_chinese or word in stopwords:
                tokens.append(None) # 设置高墙断点
            else:
                tokens.append(word)
        
        # 当前文档中包含的所有 N-gram 集合（用 set 去重，因为算DF时一篇文档出现多次只算1次）
        current_doc_ngrams = set()
        
        # 3. 带断点阻击的滑动窗口提取
        i = 0
        while i < len(tokens):
            if tokens[i] is None:
                i += 1
                continue
            
            for n in range(1, N_GRAM_MAX + 1):
                ngram_tokens =[]
                j = i
                while len(ngram_tokens) < n and j < len(tokens):
                    if tokens[j] is not None:
                        ngram_tokens.append(tokens[j])
                    else:
                        break # 碰到分隔符或停用词断点，立刻停止组合
                    j += 1
                
                if len(ngram_tokens) == n:
                    term_clean = "".join(ngram_tokens)
                    
                    # 同样加入字数长度约束，防止把过长或过短的垃圾组合存入字典
                    if MIN_LEN <= len(term_clean) <= MAX_LEN:
                        term_with_sep = "_".join(ngram_tokens)
                        current_doc_ngrams.add(term_with_sep)
            i += 1
                
        # 更新全局文档频率字典
        for ngram in current_doc_ngrams:
            df_counter[ngram] += 1

    print(f"-> 提取完成！共发现 {len(df_counter)} 种不重复的词组。耗时: {time.time() - start_time:.2f} 秒")

    print(f"3. 正在过滤低频词组并计算 IDF (过滤阈值 DF >= {MIN_DF})...")
    idf_result = {}
    for ngram, df in df_counter.items():
        # 过滤低频孤立词组，极大地减小字典体积
        if df >= MIN_DF:
            # 经典的平滑 IDF 公式
            idf = math.log(total_docs / (df + 1))
            
            # 保留 DF 和 IDF
            idf_result[ngram] = {
                "df": df,
                "idf": round(idf, 4) # 保留4位小数即可
            }
            
    print(f"-> 计算完毕！过滤后剩余高价值词组数量: {len(idf_result)}")

    print(f"4. 正在保存结果至 {OUTPUT_FILE} ...")
    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        # 使用 ensure_ascii=False 保证中文正常显示
        json.dump(idf_result, f, ensure_ascii=False, indent=2)
        
    print("✅ 全部任务执行成功！")

if __name__ == "__main__":
    build_idf_dictionary()