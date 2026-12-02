"""
SDTelegramBot
Автор: Константин Одинцов (https://github.com/odintsovkos)
Форк : Jackvote (https://github.com/jackvote/SDTelegramBot)
Файл : img2img.py
Свободное ПО по условиям GNU GPL v3. Полный текст лицензии - в файле LICENSE в корне репозитория.
"""

import base64
import logging

from aiogram import types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import settings.string_variables as str_var
from loader import dp
from settings.sd_config import img2img_max_mb
from states.all_states import SDStates
from utils import img2img_func
from utils.img2img_func import Img2ImgStates
from utils.db_services import db_service
from utils.misc_func import clear_old_menu, send_menu, send_photo, generation_busy, message_parse

def _is_forwarded(message):
    return bool(message.forward_from or message.forward_from_chat or message.forward_date)

async def _strip_old_choice(bot, chat_id, user_id):
    old_id = img2img_func.get_choice_msg(user_id)
    if old_id:
        try:
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=old_id, reply_markup=None)
        except Exception:
            pass
        img2img_func.clear_choice_msg(user_id)

async def _clear_old_ask(bot, chat_id, user_id):
    old_id = img2img_func.get_ask_msg(user_id)
    if old_id:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_id)
        except Exception:
            pass
        img2img_func.clear_ask_msg(user_id)

async def _show_prompt_dialog(message, user_id, source):
    caption = source.get('caption') or ""
    stored = await db_service.db_get_sd_setting(user_id, 'sd_last_prompt') or ""
    _, stored_clean = await message_parse(stored)
    text = "🖼 Изображение принято."
    if stored_clean:
        text += f"\nИмеется промпт: <code>{stored_clean}</code>\nИспользуйте его, подпись или введите новый."
    elif caption:
        text += "\nИспользуйте подпись или введите новый промпт."
    else:
        text += "\nВведите промпт для обработки."
    btns = []
    if caption:
        btns.append(InlineKeyboardButton(text=str_var.use_caption, callback_data='img2img_use_caption'))
    if stored_clean:
        btns.append(InlineKeyboardButton(text=str_var.use_prompt, callback_data='img2img_use_prompt'))
    rows = [btns] if btns else []
    rows.append([InlineKeyboardButton(text=str_var.cancel, callback_data='img2img_cancel')])
    await Img2ImgStates.wait_prompt.set()
    msg = await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    img2img_func.set_ask_msg(user_id, msg.message_id)

async def _after_choice(message, user_id, source):
    caption = source.get('caption') or ""
    forwarded = source.get('forwarded', False)
    if caption and not forwarded:
        await SDStates.enter_prompt.set()
        await send_photo(message, user_id, caption, img2img=True)
    else:
        await _show_prompt_dialog(message, user_id, source)

async def _ask_size(message, user_id, top, fit, caption, forwarded, msg_id):
    img2img_func.set_pending(user_id, top, fit, caption, forwarded, msg_id)
    await Img2ImgStates.choose_size.set()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Пытаемся сделать {top['width']}×{top['height']}",
                              callback_data='img2img_size_original')],
        [InlineKeyboardButton(text=f"Берём меньший {fit['width']}×{fit['height']}",
                              callback_data='img2img_size_smaller')],
        [InlineKeyboardButton(text="Загружу другое", callback_data='img2img_size_cancel')],
    ])
    msg = await message.answer("Не проходит лимит.", reply_markup=kb)
    img2img_func.set_choice_msg(user_id, msg.message_id)

def _tag_entry(entry, caption, forwarded, msg_id):
    entry = dict(entry)
    entry['caption'] = caption
    entry['forwarded'] = forwarded
    entry['msg_id'] = msg_id
    return entry

@dp.message_handler(state=[SDStates.enter_prompt, Img2ImgStates.wait_prompt, Img2ImgStates.choose_size],
                    content_types=types.ContentTypes.PHOTO)
async def img2img_photo_handler(message: types.Message):
    uid = message.from_user.id
    if generation_busy():
        await message.answer("⏳ Идёт генерация, дождитесь завершения и повторите запрос.")
        return
    if message.media_group_id:
        await message.answer("Не знаю, какое изображение обрабатывать. Пришлите одно с промптом.")
        return
    await _strip_old_choice(message.bot, message.chat.id, uid)
    await _clear_old_ask(message.bot, message.chat.id, uid)

    top, fit = img2img_func.pick_variants(message.photo)
    if fit is None:
        await message.answer("Не проходит лимит. Пришлите изображение меньшего размера.")
        return
    caption = (message.caption or "").strip()
    forwarded = _is_forwarded(message)
    await clear_old_menu(message.bot, message.chat.id, uid)
    logging.info(f"[img2img] получено фото: верхняя ступень {top['width']}x{top['height']}, forwarded={forwarded}")

    if img2img_func.check_limits(top['width'], top['height']):
        img2img_func.clear_pending(uid)
        entry = _tag_entry(top, caption, forwarded, message.message_id)
        img2img_func.set_source(uid, entry)
        await db_service.db_set_img2img_source(uid, entry)
        await _after_choice(message, uid, entry)
    else:
        await _ask_size(message, uid, top, fit, caption, forwarded, message.message_id)

@dp.message_handler(state=[SDStates.enter_prompt, Img2ImgStates.wait_prompt, Img2ImgStates.choose_size],
                    content_types=types.ContentTypes.DOCUMENT)
async def img2img_document_handler(message: types.Message):
    uid = message.from_user.id
    if generation_busy():
        await message.answer("⏳ Идёт генерация, дождитесь завершения и повторите запрос.")
        return
    doc = message.document
    if not doc or not (doc.mime_type or "").startswith("image/"):
        return
    await _strip_old_choice(message.bot, message.chat.id, uid)
    await _clear_old_ask(message.bot, message.chat.id, uid)

    data = await img2img_func.download_bytes(message.bot, doc.file_id)
    if data is None:
        await message.answer("Не удалось скачать файл, повторите запрос.")
        return
    mb = len(data) / 1024 / 1024
    caption = (message.caption or "").strip()
    forwarded = _is_forwarded(message)
    await clear_old_menu(message.bot, message.chat.id, uid)

    dims = img2img_func.parse_image_size(data)
    if dims:
        w, h = dims
        logging.info(f"[img2img] получен файл: {w}x{h}, {mb:.2f} МБ, forwarded={forwarded}")
        b64 = base64.b64encode(data).decode()
        top = {'file_id': doc.file_id, 'width': w, 'height': h, 'b64': b64}
        if img2img_func.check_limits(w, h):
            img2img_func.clear_pending(uid)
            entry = _tag_entry(top, caption, forwarded, message.message_id)
            img2img_func.set_source(uid, entry)
            await db_service.db_set_img2img_source(uid, entry)
            await _after_choice(message, uid, entry)
        else:
            tw, th = img2img_func.fit_size(w, h)
            fit = {'file_id': doc.file_id, 'width': tw, 'height': th, 'b64': b64}
            await _ask_size(message, uid, top, fit, caption, forwarded, message.message_id)
    else:
        logging.info(f"[img2img] получен файл: разрешение не определено, {mb:.2f} МБ")
        if mb > img2img_max_mb:
            await message.answer(f"Файл {mb:.1f} МБ больше предела {img2img_max_mb} МБ, "
                                 f"а разрешение не распознано. Пришлите JPEG/PNG или файл меньшего размера.")
            return
        thumb = doc.thumb
        if thumb and thumb.width and thumb.height:
            tw, th = img2img_func.fit_size(thumb.width, thumb.height)
        else:
            tw, th = img2img_func.round_size(1024, 1024)
        b64 = base64.b64encode(data).decode()
        img2img_func.clear_pending(uid)
        entry = _tag_entry({'file_id': doc.file_id, 'width': tw, 'height': th, 'b64': b64},
                           caption, forwarded, message.message_id)
        img2img_func.set_source(uid, entry)
        await db_service.db_set_img2img_source(uid, entry)
        await _after_choice(message, uid, entry)

@dp.callback_query_handler(state=Img2ImgStates.choose_size, text='img2img_size_original')
async def img2img_size_original(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if generation_busy():
        await callback.answer("⏳ Идёт генерация, дождитесь завершения.", show_alert=True)
        return
    pending = img2img_func.get_pending(uid)
    if not pending:
        await callback.answer()
        return
    entry = _tag_entry(pending['top'], pending['caption'], pending['forwarded'], pending['msg_id'])
    img2img_func.set_source(uid, entry)
    await db_service.db_set_img2img_source(uid, entry)
    img2img_func.clear_pending(uid)
    try:
        await callback.bot.delete_message(callback.message.chat.id, callback.message.message_id)
    except Exception:
        pass
    img2img_func.clear_choice_msg(uid)
    await _after_choice(callback.message, uid, entry)

@dp.callback_query_handler(state=Img2ImgStates.choose_size, text='img2img_size_smaller')
async def img2img_size_smaller(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if generation_busy():
        await callback.answer("⏳ Идёт генерация, дождитесь завершения.", show_alert=True)
        return
    pending = img2img_func.get_pending(uid)
    if not pending:
        await callback.answer()
        return
    entry = _tag_entry(pending['fit'], pending['caption'], pending['forwarded'], pending['msg_id'])
    img2img_func.set_source(uid, entry)
    await db_service.db_set_img2img_source(uid, entry)
    img2img_func.clear_pending(uid)
    try:
        await callback.bot.delete_message(callback.message.chat.id, callback.message.message_id)
    except Exception:
        pass
    img2img_func.clear_choice_msg(uid)
    await _after_choice(callback.message, uid, entry)

@dp.callback_query_handler(state=Img2ImgStates.choose_size, text='img2img_size_cancel')
async def img2img_size_cancel(callback: types.CallbackQuery):
    uid = callback.from_user.id
    img2img_func.clear_pending(uid)
    img2img_func.clear_source(uid)
    await db_service.db_clear_img2img_source(uid)
    try:
        await callback.bot.delete_message(callback.message.chat.id, callback.message.message_id)
    except Exception:
        pass
    img2img_func.clear_choice_msg(uid)
    await SDStates.enter_prompt.set()
    await send_menu(callback.message, uid)

@dp.message_handler(state=Img2ImgStates.wait_prompt, content_types=types.ContentTypes.TEXT)
async def img2img_prompt_handler(message: types.Message):
    uid = message.from_user.id
    if generation_busy():
        await message.answer("⏳ Идёт генерация, дождитесь завершения и повторите запрос.")
        return
    await _clear_old_ask(message.bot, message.chat.id, uid)
    try:
        await message.bot.delete_message(message.chat.id, message.message_id)
    except Exception:
        pass
    await SDStates.enter_prompt.set()
    await send_photo(message, uid, message.text, img2img=True)

async def _run_with(callback, uid, text):
    await _clear_old_ask(callback.bot, callback.message.chat.id, uid)
    try:
        await callback.bot.delete_message(callback.message.chat.id, callback.message.message_id)
    except Exception:
        pass
    img2img_func.clear_ask_msg(uid)
    await SDStates.enter_prompt.set()
    if text:
        await send_photo(callback.message, uid, text, img2img=True)
    else:
        await send_menu(callback.message, uid)

@dp.callback_query_handler(state=Img2ImgStates.wait_prompt, text='img2img_use_caption')
async def img2img_use_caption(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if generation_busy():
        await callback.answer("⏳ Идёт генерация, дождитесь завершения.", show_alert=True)
        return
    source = img2img_func.get_source(uid) or {}
    await _run_with(callback, uid, source.get('caption') or "")

@dp.callback_query_handler(state=Img2ImgStates.wait_prompt, text='img2img_use_prompt')
async def img2img_use_prompt(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if generation_busy():
        await callback.answer("⏳ Идёт генерация, дождитесь завершения.", show_alert=True)
        return
    i2 = await db_service.db_get_img2img(uid)
    clean = i2.get('last_prompt') or ""
    await _run_with(callback, uid, clean)

@dp.callback_query_handler(state=Img2ImgStates.wait_prompt, text='img2img_cancel')
async def img2img_cancel_handler(callback: types.CallbackQuery):
    uid = callback.from_user.id
    source = img2img_func.get_source(uid) or {}
    try:
        await callback.bot.delete_message(callback.message.chat.id, callback.message.message_id)
    except Exception:
        pass
    if source.get('msg_id'):
        try:
            await callback.bot.delete_message(callback.message.chat.id, source['msg_id'])
        except Exception:
            pass
    img2img_func.clear_source(uid)
    await db_service.db_clear_img2img_source(uid)
    img2img_func.clear_ask_msg(uid)
    await SDStates.enter_prompt.set()
    await send_menu(callback.message, uid)
