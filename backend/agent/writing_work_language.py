"""Shared vocabulary for declared work; independent of the PDF store and model transport."""
import re


# The label describes an organizational role, not a claim that the papers use the same method.
ROLES = tuple((label, kinds.split(), re.compile(pattern, re.I)) for label, kinds, pattern in (
    ('模型训练', 'method evaluation', r'模型训练|(?<!预)(?<!免)训练(?:了)?(?:新|预测|分类|深度)?模型|训练过程|微调|训练策略'),
    ('方法设计', 'method', r'算法设计|设计算法|提出.{0,8}(?:算法|方法)|模型设计|数学建模|理论推导|收敛性|复杂度分析'),
    ('对比实验', 'evaluation method', r'基线(?:模型|方法|对比)?|对比(?:实验|分析|模型)|对照实验|baseline'),
    ('消融实验', 'evaluation method', r'消融|ablation'),
    ('系统实现', 'implementation', r'(?:系统|平台|工具|模块)(?:的)?(?:架构|设计|实现|开发|搭建)|功能模块|(?:搭建|开发|实现)(?:了)?.{0,8}(?:平台|系统)|告警平台|模块职责'),
    ('接口与消息流', 'implementation', r'接口(?:设计|实现|对接)|数据流|消息(?:推送|队列)|告警推送|通知服务'),
    ('部署与测试', 'implementation evaluation', r'部署|上线验证|联调|功能测试|系统测试|集成测试|端到端测试|压力测试'),
    ('数据准备', 'method implementation evaluation', r'数据(?:采集|清洗|预处理|标注)|样本构建|构建(?:了)?数据集'),
))
INACTIVE = re.compile(r'没有|尚未|暂未|未曾|未做|未进行|未开展|未实现|未完成|未训练|未部署|还没|没做|并未|不(?:做|涉及|包括|打算|需要)|计划|预计|拟(?:做|开展|进行)|准备(?:做|训练|开发)|打算|下一步|未来|将(?:要|会|开展|进行|实现)|待(?:完成|做|开发|验证)')
BOUNDARY = re.compile(r'([。；;！？\n，,]|但(?:是)?|不过|而是|(?=已经|已完成|已实现|已开展|已搭建|已开发))')
AFFIRM = re.compile(r'^(?:(?:我们|我|本项目)\s*)?(?:只|仅)?(?:已|完成了|实现了|开展了|做了|搭建了|开发了)')


def affirmative_parts(text):
    inactive = False
    for raw in BOUNDARY.split(text or ''):
        if raw == '\n':
            inactive = False
        part = raw.strip()
        if not part:
            continue
        if part in ('但', '但是', '不过', '而是') or part in ('。', '；', ';', '！', '？', '\n'):
            inactive = False
            continue
        if AFFIRM.match(part):
            inactive = False
        marker = INACTIVE.search(part)
        if not inactive:
            if not marker:
                yield part
            elif AFFIRM.match(part):
                yield part[:marker.start()]
        if marker:
            inactive = True


def completed_roles(text):
    parts = tuple(affirmative_parts(text))
    return [label for label, _, pattern in ROLES if any(pattern.search(part) for part in parts)]
