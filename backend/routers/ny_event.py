"""API новогоднего ивента «Подарок» (пользователь + админ)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import models
import ny_event_service
from database import get_db
from dependencies import get_current_admin_user, get_current_user
from security_hardening import client_ip_from_request

router = APIRouter(prefix="/ny", tags=["ny-event"])
admin_router = APIRouter(prefix="/admin/ny", tags=["ny-event-admin"])


class NySettingsUpdate(BaseModel):
    """Обновление настроек ивента."""

    is_active: Optional[bool] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    taps_required: Optional[int] = Field(default=None, ge=1, le=50)
    photo_moderation_required: Optional[bool] = None
    low_stock_threshold: Optional[int] = Field(default=None, ge=0, le=100000)
    force_ended: Optional[bool] = None


class NyCertificatePatch(BaseModel):
    """Правка сертификата / аннулирование."""

    link_url: Optional[str] = None
    nominal: Optional[str] = None
    title: Optional[str] = None
    status: Optional[str] = None
    action: Optional[str] = None


class NyPhotoVisibilityPatch(BaseModel):
    """Скрыть / показать фото на стене."""

    visible: bool


class NyEligibleUserAdd(BaseModel):
    """Добавление сотрудника в белый список ивента."""

    user_id: int = Field(..., ge=1)


@router.get("/state")
async def get_ny_state(
    track_open: bool = Query(False),
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Состояние ивента и пользователя.

    track_open=true — только со страницы ёлки (воронка open_screen).
    """
    return await ny_event_service.build_state_payload(db, user, track_open=track_open)


@router.post("/photo")
async def upload_ny_photo(
    request: Request,
    file: UploadFile = File(...),
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Загрузка новогоднего фото участника."""
    raw = await file.read()
    ip = client_ip_from_request(request)
    participant = await ny_event_service.upload_participant_photo(
        db,
        user,
        raw,
        rate_key=f"ny-photo:{user.id}:{ip}",
    )
    return {
        "ok": True,
        "user_state": ny_event_service.resolve_user_state(participant),
        "photo_status": participant.photo_status,
    }


@router.post("/gift/reserve")
async def reserve_ny_gift(
    request: Request,
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Deprecated: новых claim нет, только уже выданный сертификат."""
    ip = client_ip_from_request(request)
    return await ny_event_service.reserve_gift(db, user, rate_key=f"ny-reserve:{user.id}:{ip}")


@router.post("/gift/open")
async def open_ny_gift(
    request: Request,
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Единственная выдача сертификата (идемпотентно, всегда выигрыш)."""
    ip = client_ip_from_request(request)
    return await ny_event_service.open_gift(db, user, rate_key=f"ny-open:{user.id}:{ip}")


@router.get("/gift")
async def get_ny_gift(
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Мой выданный подарок."""
    return await ny_event_service.get_my_gift(db, user)


@router.get("/gift/image")
async def get_ny_gift_image(
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Картинка своего сертификата."""
    data, content_type = await ny_event_service.load_object_for_owner(db, user, kind="full")
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/wall")
async def get_ny_wall(
    cursor: int = Query(0, ge=0),
    limit: int = Query(48, ge=1, le=200),
    seed: Optional[str] = Query(None),
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Стена фото участников."""
    return await ny_event_service.list_wall(db, user, cursor=cursor, limit=limit, seed=seed)


@router.get("/wall/{user_id}/photo")
async def get_ny_wall_photo(
    user_id: int,
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Полноразмерное фото со стены."""
    data, content_type = await ny_event_service.load_wall_photo(db, user, user_id, thumb=False)
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=600"})


@router.get("/wall/{user_id}/thumb")
async def get_ny_wall_thumb(
    user_id: int,
    user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Миниатюра фото со стены."""
    data, content_type = await ny_event_service.load_wall_photo(db, user, user_id, thumb=True)
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=600"})


@admin_router.get("/settings")
async def admin_get_ny_settings(
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Настройки ивента."""
    settings = await ny_event_service.get_or_create_settings(db)
    return ny_event_service.serialize_settings(settings)


@admin_router.patch("/settings")
async def admin_patch_ny_settings(
    payload: NySettingsUpdate,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Обновление настроек ивента."""
    settings = await ny_event_service.update_settings(
        db,
        admin,
        payload.model_dump(exclude_unset=True),
    )
    return ny_event_service.serialize_settings(settings)


@admin_router.post("/settings/force-end")
async def admin_force_end_ny_event(
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Жёстко завершает ивент: без 14-дневной плашки и без кнопки в профиле."""
    settings = await ny_event_service.force_end_event(db, admin)
    return ny_event_service.serialize_settings(settings)


@admin_router.post("/certificates/upload")
async def admin_upload_certificates(
    files: list[UploadFile] = File(...),
    links_json: str = Form("{}"),
    links_csv: Optional[UploadFile] = File(None),
    comment: Optional[str] = Form(None),
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Загрузка пакета сертификатов (картинки + ссылки)."""
    links_by_name: dict[str, dict[str, str]] = {}
    try:
        parsed = json.loads(links_json or "{}")
        if isinstance(parsed, dict):
            for key, value in parsed.items():
                if isinstance(value, str):
                    links_by_name[str(key)] = {"link": value}
                elif isinstance(value, dict):
                    links_by_name[str(key)] = {
                        "link": str(value.get("link") or value.get("link_url") or ""),
                        "nominal": str(value.get("nominal") or ""),
                        "title": str(value.get("title") or ""),
                    }
    except json.JSONDecodeError:
        links_by_name = {}

    if links_csv is not None and (links_csv.filename or "").strip():
        csv_raw = await links_csv.read()
        if csv_raw:
            try:
                links_by_name.update(
                    ny_event_service.parse_links_table_file(
                        links_csv.filename or "links.csv",
                        csv_raw,
                    )
                )
            except HTTPException:
                raise
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(
                    status_code=400,
                    detail=f"Не удалось прочитать файл ссылок: {exc}",
                ) from exc

    return await ny_event_service.create_certificates_batch(
        db,
        admin,
        files=files,
        links_by_name=links_by_name,
        comment=comment,
    )


@admin_router.get("/certificates")
async def admin_list_certificates(
    status: Optional[str] = Query(None),
    batch: Optional[int] = Query(None),
    q: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(40, ge=1, le=100),
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Список сертификатов с пагинацией."""
    return await ny_event_service.list_certificates(
        db,
        status_filter=status,
        batch_id=batch,
        q=q,
        page=page,
        page_size=page_size,
    )


@admin_router.patch("/certificates/{cert_id}")
async def admin_patch_certificate(
    cert_id: int,
    payload: NyCertificatePatch,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Изменить / отключить / аннулировать сертификат."""
    return await ny_event_service.patch_certificate(
        db,
        admin,
        cert_id,
        payload.model_dump(exclude_unset=True),
    )


@admin_router.delete("/certificates/{cert_id}")
async def admin_delete_certificate(
    cert_id: int,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Удалить невыданный сертификат."""
    return await ny_event_service.delete_certificate(db, admin, cert_id)


@admin_router.delete("/batches/{batch_id}")
async def admin_delete_batch(
    batch_id: int,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Удалить пакет невыданных сертификатов."""
    return await ny_event_service.delete_batch(db, admin, batch_id)


@admin_router.get("/certificates/{cert_id}/thumb")
async def admin_certificate_thumb(
    cert_id: int,
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Превью сертификата для админки."""
    data, content_type = await ny_event_service.load_admin_certificate_image(db, cert_id, thumb=True)
    return Response(content=data, media_type=content_type)


@admin_router.get("/stats")
async def admin_ny_stats(
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Статистика ивента."""
    return await ny_event_service.get_stats(db)


@admin_router.get("/stats/export.csv")
async def admin_ny_stats_export(
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """CSV-экспорт выдач."""
    content = await ny_event_service.export_stats_csv(db)
    return StreamingResponse(
        iter([content]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ny-event-issued.csv"'},
    )


@admin_router.get("/photos")
async def admin_ny_photos(
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Участники ивента (для сброса участия)."""
    return {"items": await ny_event_service.list_photos_admin(db)}


@admin_router.patch("/photos/{user_id}")
async def admin_ny_photo_visibility(
    user_id: int,
    payload: NyPhotoVisibilityPatch,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Скрыть / вернуть фото на стену."""
    return await ny_event_service.set_photo_visibility(
        db,
        admin,
        user_id,
        visible=payload.visible,
    )


@admin_router.post("/photos/{user_id}/reset")
async def admin_ny_reset_participant(
    user_id: int,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Сброс участия: подарок возвращается в пул, пользователь может пройти заново."""
    return await ny_event_service.reset_participant(db, admin, user_id)


@admin_router.get("/photos/{user_id}/thumb")
async def admin_ny_photo_thumb(
    user_id: int,
    admin: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Миниатюра фото участника для админки."""
    data, content_type = await ny_event_service.load_wall_photo(
        db,
        admin,
        user_id,
        thumb=True,
    )
    return Response(content=data, media_type=content_type)


@admin_router.get("/eligible")
async def admin_list_ny_eligible(
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Белый список сотрудников новогоднего ивента."""
    items = await ny_event_service.list_eligible_users(db)
    return {"items": items, "total": len(items)}


@admin_router.post("/eligible")
async def admin_add_ny_eligible(
    payload: NyEligibleUserAdd,
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Добавляет сотрудника в белый список ивента."""
    return await ny_event_service.add_eligible_user(db, payload.user_id)


@admin_router.delete("/eligible/{user_id}")
async def admin_remove_ny_eligible(
    user_id: int,
    _: models.User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Убирает сотрудника из белого списка ивента."""
    await ny_event_service.remove_eligible_user(db, user_id)
    return {"ok": True}
