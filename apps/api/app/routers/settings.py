from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import AppSetting, ProviderConfig
from app.schemas import (
    ProviderRead,
    ProviderWrite,
    SettingsRead,
    SettingsUpdate,
)
from app.secrets import delete_api_key, get_api_key, keyring_available, store_api_key
from app.services.repository_analysis import (
    launch_repository_analysis,
    resume_waiting_analyses,
)

router = APIRouter(tags=["settings"])


def provider_read(provider: ProviderConfig) -> ProviderRead:
    return ProviderRead(
        id=provider.id,
        name=provider.name,
        base_url=provider.base_url,
        model_name=provider.model_name,
        is_active=provider.is_active,
        context_window_tokens=provider.context_window_tokens,
        output_reserve_tokens=provider.output_reserve_tokens,
        has_api_key=bool(get_api_key(provider.secret_ref)),
        last_error=provider.last_error,
    )


@router.get("/settings", response_model=SettingsRead)
def read_settings(db: Session = Depends(get_db)) -> SettingsRead:
    settings = get_settings()
    row = db.get(AppSetting, "default_projects_root")
    root = str(row.value) if row else str(settings.default_projects_root)
    auto_review_row = db.get(AppSetting, "command_auto_review_default")
    return SettingsRead(
        default_projects_root=root,
        data_dir=str(settings.data_dir),
        keyring_available=keyring_available(),
        command_auto_review_default=bool(auto_review_row.value) if auto_review_row else False,
    )


@router.put("/settings", response_model=SettingsRead)
def update_settings(payload: SettingsUpdate, db: Session = Depends(get_db)) -> SettingsRead:
    root = Path(payload.default_projects_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    row = db.get(AppSetting, "default_projects_root")
    if row:
        row.value = str(root)
    else:
        db.add(AppSetting(key="default_projects_root", value=str(root)))
    if payload.command_auto_review_default is not None:
        auto_review_row = db.get(AppSetting, "command_auto_review_default")
        if auto_review_row:
            auto_review_row.value = payload.command_auto_review_default
        else:
            db.add(
                AppSetting(
                    key="command_auto_review_default",
                    value=payload.command_auto_review_default,
                )
            )
    db.commit()
    return read_settings(db)


@router.get("/providers", response_model=list[ProviderRead])
def list_providers(db: Session = Depends(get_db)) -> list[ProviderRead]:
    providers = db.scalars(select(ProviderConfig).order_by(ProviderConfig.updated_at.desc())).all()
    return [provider_read(provider) for provider in providers]


@router.post("/providers", response_model=ProviderRead)
async def create_provider(payload: ProviderWrite, db: Session = Depends(get_db)) -> ProviderRead:
    db.query(ProviderConfig).update({ProviderConfig.is_active: False})
    provider = ProviderConfig(
        name=payload.name,
        base_url=str(payload.base_url).rstrip("/"),
        model_name=payload.model_name,
        is_active=True,
        context_window_tokens=payload.context_window_tokens,
        output_reserve_tokens=payload.output_reserve_tokens,
    )
    db.add(provider)
    db.flush()
    if payload.api_key:
        provider.secret_ref = store_api_key(provider.id, payload.api_key)
    db.commit()
    db.refresh(provider)
    for run_id in resume_waiting_analyses(db):
        launch_repository_analysis(run_id)
    return provider_read(provider)


@router.put("/providers/{provider_id}", response_model=ProviderRead)
async def update_provider(
    provider_id: str,
    payload: ProviderWrite,
    db: Session = Depends(get_db),
) -> ProviderRead:
    provider = db.get(ProviderConfig, provider_id)
    if not provider:
        raise HTTPException(404, "未找到模型配置")
    provider.name = payload.name
    provider.base_url = str(payload.base_url).rstrip("/")
    provider.model_name = payload.model_name
    provider.context_window_tokens = payload.context_window_tokens
    provider.output_reserve_tokens = payload.output_reserve_tokens
    provider.is_active = True
    db.query(ProviderConfig).filter(ProviderConfig.id != provider.id).update(
        {ProviderConfig.is_active: False}
    )
    if payload.api_key:
        delete_api_key(provider.secret_ref)
        provider.secret_ref = store_api_key(provider.id, payload.api_key)
    db.commit()
    db.refresh(provider)
    for run_id in resume_waiting_analyses(db):
        launch_repository_analysis(run_id)
    return provider_read(provider)


@router.delete("/providers/{provider_id}", status_code=204)
def remove_provider(provider_id: str, db: Session = Depends(get_db)) -> None:
    provider = db.get(ProviderConfig, provider_id)
    if not provider:
        raise HTTPException(404, "未找到模型配置")
    delete_api_key(provider.secret_ref)
    db.delete(provider)
    db.commit()
