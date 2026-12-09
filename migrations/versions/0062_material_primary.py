"""v7.66 资料主文件标记：study_material.is_primary

背景：资料库里同一知识点/文件夹常有多份文档（讲义、习题、摘要…），此前一律按
updated_at 倒序平铺，看不出主次。本次把「讲义作为主文件置于首位、习题与其它文档
与其成组随其后」落到数据上：加一个布尔列标记用户手动指定的主文件，排序在应用层
做（默认形态 lecture 也视为潜在主文件），互斥由写端点保证，不建库级部分唯一约束
（跨方言麻烦且没必要）。

只加一列，NOT NULL + server_default=false，存量行全部回填为「未手动指定」，
不改变既有数据语义。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判存在性、逐列判重。

Revision ID: 0062_material_primary
Revises: 0061_plan_subject_major
Create Date: 2026-12-09
"""
import sqlalchemy as sa
from alembic import op

revision = '0062_material_primary'
down_revision = '0061_plan_subject_major'
branch_labels = None
depends_on = None

TABLE = 'study_material'
COL = 'is_primary'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        print('[0062] %s 不存在，跳过' % TABLE)
        return
    cols = {c['name'] for c in insp.get_columns(TABLE)}
    if COL not in cols:
        op.add_column(TABLE, sa.Column(COL, sa.Boolean(), nullable=False,
                                       server_default=sa.false()))


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        return
    cols = {c['name'] for c in insp.get_columns(TABLE)}
    if COL in cols:
        op.drop_column(TABLE, COL)
