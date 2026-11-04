"""自动数据库迁移：对比 models.py 与实际表结构，补齐缺失列"""
import sys
import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app, db
from sqlalchemy import inspect, text

# 导入所有模型（确保全部注册到 metadata）
import models as M

with app.app_context():
    engine = db.engine
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    print(f"MySQL 现有表: {sorted(existing_tables)}")

    # 先创建缺失的表（create_all 只建不存在的表）
    missing_tables = []
    for table in db.metadata.sorted_tables:
        if table.name not in existing_tables:
            missing_tables.append(table.name)
    if missing_tables:
        print(f"缺失的表（将创建）: {missing_tables}")
        db.create_all()

    # 逐表对比缺失列并补齐
    inspector = inspect(engine)  # 刷新
    existing_tables = set(inspector.get_table_names())
    altered = 0
    for table in db.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        actual_cols = {c['name'] for c in inspector.get_columns(table.name)}
        missing_cols = [c for c in table.columns if c.name not in actual_cols]
        for col in missing_cols:
            col_type = engine.dialect.type_compiler.process(col.type).upper()
            ddl = f'ALTER TABLE `{table.name}` ADD COLUMN `{col.name}` {col_type}'
            if col.nullable is False:
                ddl += ' NOT NULL'
            if col.server_default is not None:
                ddl += f" DEFAULT {col.server_default.arg if hasattr(col.server_default, 'arg') else col.server_default}"
            try:
                with engine.connect() as conn:
                    conn.execute(text(ddl))
                    conn.commit()
                print(f"✓ 已添加 {table.name}.{col.name} ({col_type})")
                altered += 1
            except Exception as e:
                print(f"✗ 添加失败 {table.name}.{col.name}: {e}")

    if altered == 0:
        print("所有表结构与模型一致，无需迁移")
    else:
        print(f"迁移完成，共补齐 {altered} 列")
