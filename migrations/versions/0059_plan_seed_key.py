"""v7.45 内置学习架构锚点：plan_template.seed_key

背景：14 套内置学习架构框架的正文写在 `database/init_data.PLAN_FRAMEWORK_SEEDS`
里，启动补种按「标题是否已存在」判重，而接口又对 `is_builtin` 一律 403 不可编辑。
两条路都堵死，于是这 48 个模块的正文对已部署环境处于冻结态：改代码不会同步进已有
库，界面上也改不动。

本次放开「教师可编辑」（编辑即本地化：`is_builtin=False` + 归属该教师），并给每套
出厂框架一个稳定锚点 `seed_key`，让「没改过的仍能补新版本、改过的不再被覆盖、改坏
的能一键还原」三件事同时成立。

只加一列 + 一个可空唯一索引，NULL 不参与唯一冲突，用户自建模板不受影响。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判存在性。

Revision ID: 0059_plan_seed_key
Revises: 0058_plan_framework
Create Date: 2026-11-27
"""
import sqlalchemy as sa
from alembic import op

revision = '0059_plan_seed_key'
down_revision = '0058_plan_framework'
branch_labels = None
depends_on = None

TPL = 'plan_template'
COL = 'seed_key'
IDX = 'ux_plan_tpl_seed_key'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if TPL not in (insp.get_table_names() or []):
        return                      # 老库尚无此表：create_all/0058 之后才有，跳过
    cols = {c['name'] for c in insp.get_columns(TPL)}
    if COL not in cols:
        op.add_column(TPL, sa.Column(COL, sa.String(64), nullable=True))
    idx_names = {i['name'] for i in (insp.get_indexes(TPL) or [])}
    if IDX not in idx_names:
        op.create_index(IDX, TPL, [COL], unique=True)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if TPL not in (insp.get_table_names() or []):
        return
    cols = {c['name'] for c in insp.get_columns(TPL)}
    if COL in cols:
        # 已认锚的行说明本地化机制在用，直接删列会让「恢复内置」失去依据
        marked = bind.execute(sa.text(
            f'select count(*) from {TPL} where {COL} is not null')).scalar() or 0
        if marked:
            raise RuntimeError(
                f'{TPL} 已有 {marked} 行带 seed_key（内置框架锚点），拒绝回滚；'
                '请先删除这些本地化行或保留升级。')
    idx_names = {i['name'] for i in (insp.get_indexes(TPL) or [])}
    if IDX in idx_names:
        op.drop_index(IDX, table_name=TPL)
    if COL in cols:
        op.drop_column(TPL, COL)
