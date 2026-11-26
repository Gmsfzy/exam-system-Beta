"""v7.32 规划仓升级为「学习架构」：分类 + 学科目录 + 框架模板

背景：规划仓要承担「帮不会规划的人搭框架」的职责——只给阶段/模块骨架，
不塞具体讲义与知识点。因此需要：
1. 新表 plan_subject：按学段分类的学科/专业目录（内置 + 用户自建）；
2. plan_template 补 category / subject_id / is_framework / is_builtin 四列。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判存在性，
逐列判重；PG 的外键约束单独 create_foreign_key 补齐。

Revision ID: 0058_plan_framework
Revises: 0057_note_link
Create Date: 2026-11-26
"""
import sqlalchemy as sa
from alembic import op

revision = '0058_plan_framework'
down_revision = '0057_note_link'
branch_labels = None
depends_on = None

SUBJECT = 'plan_subject'
TPL = 'plan_template'

TPL_COLS = (
    ('subject_id', sa.Column('subject_id', sa.Integer(), nullable=True)),
    ('category', sa.Column('category', sa.String(20), nullable=False,
                           server_default='university')),
    ('is_framework', sa.Column('is_framework', sa.Boolean(), nullable=False,
                               server_default=sa.false())),
    ('is_builtin', sa.Column('is_builtin', sa.Boolean(), nullable=False,
                             server_default=sa.false())),
)

TPL_INDEXES = (
    ('ix_plan_tpl_category', ['category']),
    ('ix_plan_tpl_subject', ['subject_id']),
)


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    # ── 1. plan_subject ───────────────────────────────────────
    if not insp.has_table(SUBJECT):
        op.create_table(
            SUBJECT,
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('name', sa.String(50), nullable=False),
            sa.Column('category', sa.String(20), nullable=False,
                      server_default='university'),
            sa.Column('owner_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=True),
            sa.Column('is_builtin', sa.Boolean(), nullable=False,
                      server_default=sa.false()),
            sa.Column('created_at', sa.DateTime(), nullable=False,
                      server_default=sa.func.now()),
            sa.UniqueConstraint('category', 'name', name='_plan_subject_uc'),
        )
        op.create_index('ix_plan_subject_category', SUBJECT, ['category'])
        op.create_index('ix_plan_subject_owner', SUBJECT, ['owner_id'])
        print('[0058] %s 已建' % SUBJECT)
    else:
        print('[0058] %s 已存在（幂等跳过）' % SUBJECT)

    # ── 2. plan_template 扩列 ─────────────────────────────────
    if insp.has_table(TPL):
        have = {c['name'] for c in insp.get_columns(TPL)}
        added = []
        for name, col in TPL_COLS:
            if name in have:
                continue
            op.add_column(TPL, col)
            added.append(name)
        print('[0058] %s 扩列：%s' % (TPL, ', '.join(added) or '无（幂等跳过）'))

        # PG 需要显式补外键（SQLite 的 ADD COLUMN 已带 REFERENCES）
        if bind.dialect.name == 'postgresql' and 'subject_id' in added:
            op.create_foreign_key(
                'fk_plan_template_subject_id', TPL, SUBJECT, ['subject_id'], ['id'])

        exist_idx = {i['name'] for i in insp.get_indexes(TPL)}
        for idx_name, cols in TPL_INDEXES:
            if idx_name in exist_idx:
                continue
            op.create_index(idx_name, TPL, cols)
            print('[0058] %s 索引 %s 已建' % (TPL, idx_name))
    else:
        print('[0058] %s 不存在，跳过扩列' % TPL)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table(TPL):
        n = bind.execute(sa.text('SELECT COUNT(*) FROM %s WHERE subject_id IS NOT NULL'
                                 % TPL)).scalar()
        if n:
            raise RuntimeError(
                '[0058 downgrade] 还有 %d 个模板挂在学科目录上；先清理再降级' % n)
        exist_idx = {i['name'] for i in insp.get_indexes(TPL)}
        for idx_name, _ in TPL_INDEXES:
            if idx_name in exist_idx:
                op.drop_index(idx_name, table_name=TPL)
        if bind.dialect.name == 'postgresql':
            bind.execute(sa.text(
                'ALTER TABLE %s DROP CONSTRAINT IF EXISTS fk_plan_template_subject_id'
                % TPL))
        have = {c['name'] for c in insp.get_columns(TPL)}
        for name, _ in reversed(TPL_COLS):
            if name in have:
                op.drop_column(TPL, name)
        print('[0058 downgrade] %s 扩列已回退' % TPL)

    if insp.has_table(SUBJECT):
        n = bind.execute(sa.text('SELECT COUNT(*) FROM %s WHERE is_builtin = false'
                                 % SUBJECT)).scalar()
        if n:
            raise RuntimeError(
                '[0058 downgrade] 还有 %d 个用户自建学科；先清理再降级' % n)
        for idx in {i['name'] for i in insp.get_indexes(SUBJECT)}:
            op.drop_index(idx, table_name=SUBJECT)
        op.drop_table(SUBJECT)
        print('[0058 downgrade] %s 已删除' % SUBJECT)
