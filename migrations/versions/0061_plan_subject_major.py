"""v7.47 主数据映射：plan_subject.major_id

背景：六大模块共用同一套 major/course/chapter/question，但规划仓另有一套按学段
划分的「学科」目录（plan_subject，v7.32）。两套不强行合并——学科可能是「中学数学」
「等级考试」，行政专业里没有对应项；但同名时应当关联起来，让规划仓看得到、跳得到
教学侧的真实专业（自我学习新增的课程因此能在考试/作业侧被选中）。

本迁移只做一件事：给 plan_subject 加一列可空映射，并把存量「同名且唯一」的行补上。
同名但对应多个专业的（major.name 只在 department_id 内唯一）不猜，留空由人工绑定。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判存在性、逐列判重；
PG 的外键约束单独 create_foreign_key 补齐（SQLite 的 ADD COLUMN 已带 REFERENCES）。

Revision ID: 0061_plan_subject_major
Revises: 0060_sys_config
Create Date: 2026-11-28
"""
import sqlalchemy as sa
from alembic import op

revision = '0061_plan_subject_major'
down_revision = '0060_sys_config'
branch_labels = None
depends_on = None

SUBJECT = 'plan_subject'
MAJOR = 'major'
COL = 'major_id'
IDX = 'ix_plan_subject_major_id'
FK = 'fk_plan_subject_major_id'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table(SUBJECT):
        print('[0061] %s 不存在，跳过' % SUBJECT)
        return

    have = {c['name'] for c in insp.get_columns(SUBJECT)}
    if COL in have:
        print('[0061] %s.%s 已存在（幂等跳过）' % (SUBJECT, COL))
    else:
        op.add_column(SUBJECT, sa.Column(COL, sa.Integer(), nullable=True))
        if bind.dialect.name == 'postgresql':
            op.create_foreign_key(FK, SUBJECT, MAJOR, [COL], ['id'])
        print('[0061] %s.%s 已加' % (SUBJECT, COL))

    exist_idx = {i['name'] for i in insp.get_indexes(SUBJECT)}
    if IDX not in exist_idx:
        op.create_index(IDX, SUBJECT, [COL])
        print('[0061] %s 索引 %s 已建' % (SUBJECT, IDX))

    # 存量回填：名字对得上、且该名字只对应一个专业才写，避免猜错归属
    res = bind.execute(sa.text(
        'UPDATE %s SET %s = ('
        'SELECT m.id FROM %s m WHERE m.name = %s.name '
        'GROUP BY m.id HAVING COUNT(*) = 1) '
        'WHERE %s IS NULL AND EXISTS ('
        'SELECT 1 FROM %s m2 WHERE m2.name = %s.name)'
        % (SUBJECT, COL, MAJOR, SUBJECT, COL, MAJOR, SUBJECT)))
    print('[0061] 同名映射回填 %d 行（多专业同名者保持空，待人工绑定）' % (res.rowcount or 0))


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(SUBJECT):
        print('[0061 downgrade] %s 不存在，跳过' % SUBJECT)
        return

    n = bind.execute(sa.text('SELECT COUNT(*) FROM %s WHERE %s IS NOT NULL'
                             % (SUBJECT, COL))).scalar()
    if n:
        raise RuntimeError(
            '[0061 downgrade] 还有 %d 个学科挂着专业映射；先解绑再降级，'
            '否则回滚后规划仓与教学专业的关联会连同列一起消失' % n)

    exist_idx = {i['name'] for i in insp.get_indexes(SUBJECT)}
    if IDX in exist_idx:
        op.drop_index(IDX, table_name=SUBJECT)
    if bind.dialect.name == 'postgresql':
        bind.execute(sa.text('ALTER TABLE %s DROP CONSTRAINT IF EXISTS %s' % (SUBJECT, FK)))
    have = {c['name'] for c in insp.get_columns(SUBJECT)}
    if COL in have:
        op.drop_column(SUBJECT, COL)
    print('[0061 downgrade] %s.%s 已回退' % (SUBJECT, COL))
