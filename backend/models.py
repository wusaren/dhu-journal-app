from flask_sqlalchemy import SQLAlchemy
from flask_security import UserMixin, RoleMixin, SQLAlchemyUserDatastore
from datetime import datetime

db = SQLAlchemy()

# 角色-用户关联表
roles_users = db.Table('roles_users',
    db.Column('user_id', db.Integer(), db.ForeignKey('users.id')),
    db.Column('role_id', db.Integer(), db.ForeignKey('roles.id'))
)

class Role(db.Model, RoleMixin):
    __tablename__ = 'roles'
    
    id = db.Column(db.Integer(), primary_key=True)
    name = db.Column(db.String(80), unique=True)
    description = db.Column(db.String(255))

class User(db.Model, UserMixin):
    __tablename__ = 'users'
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True)
    # store the hashed password in password_hash for compatibility with other scripts
    password_hash = db.Column(db.String(255), nullable=False)
    @property
    def password(self):
        """兼容旧代码：返回存储的 password_hash"""
        return self.password_hash
    @password.setter
    def password(self, value):
        self.password_hash = value
    active = db.Column(db.Boolean(), default=True)
    fs_uniquifier = db.Column(db.String(255), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Flask-Security 关系
    roles = db.relationship('Role', secondary=roles_users,
                          backref=db.backref('users', lazy='dynamic'))
    
    # 兼容原有字段
    @property
    def role(self):
        """兼容原有的 role 属性"""
        if self.roles:
            return self.roles[0].name if self.roles else 'viewer'
        return 'viewer'
    def __repr__(self):
        return f"User('{self.username}', '{self.email}')"

# 创建用户数据存储（必须在User和Role类定义之后）
user_datastore = SQLAlchemyUserDatastore(db, User, Role)

class Author(db.Model):
    """作者表 - 管理作者信息"""
    __tablename__ = 'authors'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)  # 作者姓名，如: "HUANG Jiacui"
    name_en = db.Column(db.String(200))  # 英文名
    name_cn = db.Column(db.String(200))  # 中文名
    email = db.Column(db.String(100))  # 邮箱
    affiliation = db.Column(db.String(500))  # 所属机构
    is_dhu = db.Column(db.Boolean, default=False)  # 是否东华大学
    is_corresponding = db.Column(db.Boolean, default=False)  # 是否为通讯作者
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # 关系
    paper_authors = db.relationship('PaperAuthor', backref='author', lazy='dynamic', cascade='all, delete-orphan')
    
    # 索引
    __table_args__ = (
        db.Index('idx_name', 'name'),
        db.Index('idx_is_dhu', 'is_dhu'),
    )

class Journal(db.Model):
    """期刊表 - 简化设计，专注于目录和统计表功能"""
    __tablename__ = 'journals'
    
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False, default='东华学报')
    issue = db.Column(db.String(100), nullable=False)  # 如: "2025, 42(3)"
    publish_date = db.Column(db.Date)
    status = db.Column(db.Enum('draft', 'published', 'archived'), default='draft')
    description = db.Column(db.Text)
    paper_count = db.Column(db.Integer, default=0)  # 论文数量
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    
    # 关系
    papers = db.relationship('Paper', backref='journal', lazy='dynamic', cascade='all, delete-orphan')
    file_uploads = db.relationship('FileUpload', backref='journal', lazy='dynamic')
    
    # 唯一约束：同一期刊的同一期应该唯一
    __table_args__ = (
        db.UniqueConstraint('title', 'issue', 'created_by', name='uk_journal_title_issue_creator'),
        db.UniqueConstraint('title', 'issue', name='uk_journal_title_issue'),
        db.Index('idx_journal_title', 'title'),
        db.Index('idx_journal_issue', 'issue'),
    )

class PaperAuthor(db.Model):
    """论文-作者关联表 - 多对多关系"""
    __tablename__ = 'paper_authors'
    
    id = db.Column(db.Integer, primary_key=True)
    paper_id = db.Column(db.Integer, db.ForeignKey('papers.id'), nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey('authors.id'), nullable=False)
    author_order = db.Column(db.Integer, nullable=False)  # 作者顺序，1为第一作者
    is_corresponding = db.Column(db.Boolean, default=False)  # 是否为通讯作者
    
    # 唯一约束：同一论文中作者顺序不能重复
    __table_args__ = (
        db.UniqueConstraint('paper_id', 'author_order', name='unique_paper_author_order'),
        db.Index('idx_paper_id', 'paper_id'),
        db.Index('idx_author_id', 'author_id'),
    )

class Paper(db.Model):
    """论文表 - 专门为目录和统计表设计"""
    __tablename__ = 'papers'
    
    id = db.Column(db.Integer, primary_key=True)
    journal_id = db.Column(db.Integer, db.ForeignKey('journals.id'), nullable=False)
    
    # 基础信息
    title = db.Column(db.String(500), nullable=False)
    authors = db.Column(db.Text, nullable=False)  # 完整作者列表（保留用于兼容）
    
    # 目录生成需要的字段
    page_start = db.Column(db.Integer, nullable=False)  # 起始页码
    page_end = db.Column(db.Integer)  # 结束页码
    
    # 统计表生成需要的字段 - 严格按照你的参考代码
    manuscript_id = db.Column(db.String(100), nullable=False)  # 稿件号，如: E202405007
    pdf_pages = db.Column(db.Integer, nullable=False)  # 页数，如: 15
    first_author = db.Column(db.String(200), nullable=False)  # 一作，如: HUANG Jiacui
    corresponding = db.Column(db.String(200))  # 通讯，如: ZHAO Mingbo
    issue = db.Column(db.String(100), nullable=False)  # 刊期，如: 2025, 42(3) - 从PDF解析
    is_dhu = db.Column(db.Boolean, default=False)  # 是否东华大学
    
    # 其他字段
    doi = db.Column(db.String(200))
    abstract = db.Column(db.Text)
    keywords = db.Column(db.Text)
    citation = db.Column(db.Text)  # 引用信息
    file_path = db.Column(db.String(500))
    
    # 中文标题和作者字段
    chinese_title = db.Column(db.Text)  # 中文标题
    chinese_authors = db.Column(db.Text)  # 中文作者
    
    # image_path = db.Column(db.String(500))  # MinIO图片URL（保留用于兼容）
    first_image_url = db.Column(db.String(500))  # 第一张图片URL（相对路径，如 images/xxx.jpg）
    second_image_url = db.Column(db.String(500))  # 第二张图片URL
    mineru_folder = db.Column(db.String(255))  # MinerU输出文件夹名，用于定位图片
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # 关系
    paper_authors = db.relationship('PaperAuthor', backref='paper', lazy='dynamic', cascade='all, delete-orphan')
    
    # 索引和唯一约束
    __table_args__ = (
        db.Index('idx_journal_id', 'journal_id'),
        db.Index('idx_page_start', 'page_start'),
        db.Index('idx_manuscript_id', 'manuscript_id'),
        # 唯一约束：稿件号应该唯一
        db.UniqueConstraint('manuscript_id', name='uk_paper_manuscript_id'),
        # 唯一约束：同一期刊中论文标题应该唯一
        db.UniqueConstraint('journal_id', 'title', name='uk_paper_journal_title'),
    )

class FileUpload(db.Model):
    """文件上传表"""
    __tablename__ = 'file_uploads'
    
    id = db.Column(db.Integer, primary_key=True)
    journal_id = db.Column(db.Integer, db.ForeignKey('journals.id'))
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False)
    file_type = db.Column(db.Enum('pdf', 'docx', 'xlsx'), nullable=False)
    file_size = db.Column(db.BigInteger)
    upload_path = db.Column(db.String(500), nullable=False)
    upload_status = db.Column(db.Enum('uploading', 'processing', 'completed', 'failed'), default='uploading')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class FormatCheckFile(db.Model):
    """格式审查文件表"""
    __tablename__ = 'format_check_files'
    
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(500), nullable=False)  # 论文标题
    submit_date = db.Column(db.Date, nullable=False)  # 提交日期
    
    # 文件路径
    temp_file_path = db.Column(db.String(500), nullable=False)  # 临时文件路径（原始文档）
    report_path = db.Column(db.String(500))  # 检测报告路径（txt）
    report_word_path = db.Column(db.String(500))  # 检测报告路径（Word）
    annotated_path = db.Column(db.String(500))  # 批注文档路径
    content_details_path = db.Column(db.String(500))  # content_details文件路径
    term_result_path = db.Column(db.String(500))  # 术语检测结果JSON文件路径
    
    # 检测状态
    check_status = db.Column(db.Enum('pending', 'completed', 'failed'), default='pending')  # 检测状态

    # 审核状态（新增）
    review_status = db.Column(db.String(50))  # 'pending' / 'reviewed' / 'needs_revision'
    review_comment = db.Column(db.Text)       # 审核意见
    reviewed_at = db.Column(db.DateTime)       # 审核时间

    # 检测结果摘要（可选，用于快速查询）
    total_checks = db.Column(db.Integer)  # 总检测项数
    passed_checks = db.Column(db.Integer)  # 通过项数
    failed_checks = db.Column(db.Integer)  # 失败项数
    pass_rate = db.Column(db.Float)  # 通过率

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 索引
    __table_args__ = (
        db.Index('idx_title', 'title'),
        db.Index('idx_submit_date', 'submit_date'),
        db.Index('idx_check_status', 'check_status'),
        db.Index('idx_review_status', 'review_status'),
    )

class Term(db.Model):
    """术语表 - 存储学术术语数据集"""
    __tablename__ = 'terms'
    
    id = db.Column(db.Integer, primary_key=True)
    
    # CSV原始字段
    term = db.Column(db.String(500), nullable=False)  # 术语
    category = db.Column(db.String(200))  # 类别
    # 动物 生物学 化学 常见二元词组 常用词汇 计算机 地球 工程学 食品 普通科学与工具 医学与健康 纳米技术 物理学 社会科学 太空与天文学
    sentence = db.Column(db.Text)  # 句子
    label = db.Column(db.Integer)  # 标签
    definition = db.Column(db.Text)  # 定义
    gen_definition = db.Column(db.Text)  # 生成的定义
    ner_tags = db.Column(db.Text)  # 命名实体识别标签
    tokens = db.Column(db.Text)  # 词元
    
    # 额外字段
    is_original_dataset = db.Column(db.Integer, default=0, nullable=False)  # 0=原始数据集, 1=新添加数据
    created_at = db.Column(db.Date, default=datetime.utcnow().date, nullable=False)  # 存入日期
    
    # 索引
    __table_args__ = (
        db.Index('idx_term', 'term'),
        db.Index('idx_category', 'category'),
        db.Index('idx_label', 'label'),
        db.Index('idx_is_original_dataset', 'is_original_dataset'),
    )


class BatchJob(db.Model):
    """批量任务表 - 用于业务员批量检测论文"""
    __tablename__ = 'batch_jobs'
    
    id = db.Column(db.Integer, primary_key=True)
    operator_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    directory_path = db.Column(db.String(500))  # 源论文目录
    output_path = db.Column(db.String(500))  # 输出目录
    total_papers = db.Column(db.Integer, default=0)  # 总论文数
    processed = db.Column(db.Integer, default=0)  # 已处理数
    passed = db.Column(db.Integer, default=0)  # 通过数
    failed = db.Column(db.Integer, default=0)  # 失败数
    status = db.Column(db.String(20), default='pending')  # pending/running/completed/failed/cancelled
    pass_threshold = db.Column(db.Float, default=85.0)  # 自动通过阈值
    started_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # 关系
    operator = db.relationship('User', backref='batch_jobs')
    papers = db.relationship('PaperCheckResult', backref='batch_job', lazy='dynamic', cascade='all, delete-orphan')
    
    # 索引
    __table_args__ = (
        db.Index('idx_operator_id', 'operator_id'),
        db.Index('idx_batch_status', 'status'),
        db.Index('idx_batch_created_at', 'created_at'),
    )


class PaperCheckResult(db.Model):
    """论文检测结果表 - 存储批量检测的论文结果"""
    __tablename__ = 'paper_check_results'
    
    id = db.Column(db.Integer, primary_key=True)
    batch_job_id = db.Column(db.Integer, db.ForeignKey('batch_jobs.id'))
    student_id = db.Column(db.String(50))  # 学号
    student_name = db.Column(db.String(100))  # 姓名
    original_filename = db.Column(db.String(500))  # 原始文件名
    original_path = db.Column(db.String(500))  # 原始文件路径
    annotated_path = db.Column(db.String(500))  # 批注文档路径
    report_path = db.Column(db.String(500))  # 检测报告路径
    details_json = db.Column(db.JSON)  # 详细检测结果
    check_status = db.Column(db.String(20), default='pending')  # pending/completed/failed
    review_status = db.Column(db.String(20), default='pending')  # pending/reviewed/needs_revision
    pass_rate = db.Column(db.Float)  # 通过率
    error_message = db.Column(db.Text)  # 错误信息
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)  # 完成时间
    
    # 索引
    __table_args__ = (
        db.Index('idx_pcr_batch_id', 'batch_job_id'),
        db.Index('idx_pcr_student_id', 'student_id'),
        db.Index('idx_pcr_check_status', 'check_status'),
        db.Index('idx_pcr_review_status', 'review_status'),
    )