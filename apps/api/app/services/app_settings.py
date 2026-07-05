from sqlalchemy.orm import Session

from app.models import AppSetting

COMMAND_AUTO_REVIEW_DEFAULT_KEY = "command_auto_review_default"


def command_auto_review_default(db: Session) -> bool:
    """新任务创建时命令自动审核的应用级默认值；未设置时默认关闭。"""
    row = db.get(AppSetting, COMMAND_AUTO_REVIEW_DEFAULT_KEY)
    return bool(row.value) if row else False
