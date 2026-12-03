"""
SDTelegramBot
Автор: Константин Одинцов (https://github.com/odintsovkos)
Форк : Jackvote (https://github.com/jackvote/SDTelegramBot)
Файл : settings.py
Свободное ПО по условиям GNU GPL v3. Полный текст лицензии - в файле LICENSE в корне репозитория.
"""

import asyncio
import time

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters import Text
from aiogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils import markdown
from aiogram.utils.exceptions import MessageNotModified

import logging
import settings.string_variables as str_var
from keyboards.inline.inline_menu import settings_menu, gen_settings_menu, inline_cancel, \
    main_menu, create_samplers_keyboard, create_wh_keyboard, settings_menu_for, \
    create_hires_menu, hires_header, img2img_settings_menu
from loader import dp
from settings.bot_config import ADMINS
from states.all_states import SDStates
from utils.db_services import db_service
from utils.misc_func import check_sd_path, restart_sd, is_sd_launched

callback_data = None

async def _mode(state):
    sd = await state.get_data()
    return sd.get('settings_mode', 'txt2img')

async def _gen_menu(state):
    return img2img_settings_menu if await _mode(state) == 'img2img' else gen_settings_menu

async def _save(state, uid, key, value):
    if await _mode(state) == 'img2img':
        await db_service.db_set_img2img(uid, key, value)
    else:
        col = {'sampler': 'sd_sampler', 'steps': 'sd_steps', 'cfg': 'sd_cfg_scale',
               'n_prompt': 'sd_n_prompt', 'batch': 'sd_batch_count'}[key]
        await db_service.db_set_sd_settings(uid, col, value)

def _truncate_words(text, limit):
    if limit <= 5:
        return '...'
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = cut.rfind(' ')
    if sp > 0:
        cut = cut[:sp]
    return cut.rstrip() + '...'

def _last_seed(last_prompt):
    if '&' in last_prompt:
        part = last_prompt.split('&')[0].strip()
        if part.lstrip('-').isdigit():
            return part
    return '—'

@dp.message_handler(commands=["settings"], state=SDStates.enter_prompt)
async def settings_command_handler(message: Message):
    await message.bot.delete_message(message.chat.id, message.message_id)
    kb = settings_menu_for(str(message.from_user.id) in ADMINS)
    await message.answer("⚙️ Настройки", reply_markup=kb)
    await SDStates.settings.set()

@dp.callback_query_handler(state=[SDStates.settings, SDStates.gen_settings], text='cancel')
async def generation_settings(callback: types.CallbackQuery, state: FSMContext):
    if await state.get_state() == SDStates.gen_settings.state:
        kb = settings_menu_for(str(callback.from_user.id) in ADMINS)
        await callback.message.edit_text("⚙️ Настройки", reply_markup=kb)
        await SDStates.settings.set()
    elif await state.get_state() == SDStates.settings.state:
        await callback.message.edit_text("📖 Меню генерации", reply_markup=main_menu)
        await SDStates.enter_prompt.set()

@dp.callback_query_handler(state=[SDStates.settings_set_steps,
                                  SDStates.settings_set_n_prompt,
                                  SDStates.settings_set_wh,
                                  SDStates.settings_set_cfg_scale,
                                  SDStates.settings_set_batch_count,
                                  SDStates.settings_set_sampler,
                                  SDStates.settings_set_img2img_denoise], text='cancel')
async def generation_settings_cancel(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text("⚙️ Настройки генерации", reply_markup=await _gen_menu(state))
    await SDStates.gen_settings.set()

@dp.callback_query_handler(state=SDStates.settings, text='gen_settings')
async def generation_settings(callback: types.CallbackQuery):
    await callback.message.edit_text("⚙️ Настройки генерации", reply_markup=gen_settings_menu)
    await SDStates.gen_settings.set()

@dp.callback_query_handler(state=SDStates.settings, text='gen_txt2img')
async def gen_txt2img_handler(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(settings_mode='txt2img')
    await callback.message.edit_text("⚙️ Настройки генерации (Txt2img)", reply_markup=gen_settings_menu)
    await SDStates.gen_settings.set()

@dp.callback_query_handler(state=SDStates.settings, text='gen_img2img')
async def gen_img2img_handler(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(settings_mode='img2img')
    await db_service.db_get_img2img(callback.from_user.id)
    await callback.message.edit_text("⚙️ Настройки генерации (Img2img)", reply_markup=img2img_settings_menu)
    await SDStates.gen_settings.set()

@dp.callback_query_handler(state=SDStates.settings, text='hr_settings')
async def hr_settings_handler(callback: types.CallbackQuery):
    kb = await create_hires_menu(callback.from_user.id)
    await callback.message.edit_text(hires_header(), reply_markup=kb)
    await SDStates.hr_settings.set()

@dp.callback_query_handler(state=SDStates.settings, text='current_settings')
async def current_settings(callback: types.CallbackQuery):
    uid = callback.from_user.id
    db_result = await db_service.db_get_sd_settings(uid)
    last_prompt = await db_service.db_get_sd_setting(uid, 'sd_last_prompt') or ""
    seed = _last_seed(last_prompt)
    last_mode_img2img = bool(await db_service.db_get_img2img_source(uid))
    txt2img_seed = seed if not last_mode_img2img else '—'
    img2img_seed = seed if last_mode_img2img else '—'

    current_model = markdown.hbold("\nModel: ") + markdown.hitalic(db_result[1])
    current_style = markdown.hbold("\nStyle:\n") + markdown.hitalic(db_result[2].replace('&', ', ')) if db_result[2] != '' else ""
    current_lora = markdown.hbold("\nLoRa:\n") + markdown.hitalic(db_result[3].replace('&', ', ')) if db_result[3] != '' else ""
    current_n_prompt = markdown.hbold("\nNegative Prompt:\n") + markdown.hitalic(db_result[4])
    current_sampler = markdown.hbold("\nSampler: ") + markdown.hitalic(db_result[5])
    current_steps = markdown.hbold("\nSteps: ") + markdown.hitalic(db_result[6])
    current_wh = markdown.hbold("\nWidth x Height: ") + markdown.hitalic(db_result[7])
    current_cfg_scale = markdown.hbold("\nCFG Scale: ") + markdown.hitalic(db_result[8])
    current_batch_count = markdown.hbold("\nBatch count: ") + markdown.hitalic(db_result[9])
    txt2img_seed_line = (markdown.hbold("\nSeed: ") + markdown.hitalic(txt2img_seed)) if txt2img_seed != '—' else ""

    txt2img_block = (markdown.hbold(str_var.txt2img_header) + current_model + current_style + current_lora +
                     current_n_prompt + current_sampler + current_steps + current_wh +
                     current_cfg_scale + current_batch_count + txt2img_seed_line)

    hires_settings = ""
    if db_result[10] == 1:
        hires_settings = (markdown.hbold("\nHires: ") + markdown.hitalic("Включен") +
                         markdown.hbold("\nHires Upscaler: ") + markdown.hitalic(db_result[11]) +
                         markdown.hbold("\nHires Steps: ") + markdown.hitalic(db_result[12]) +
                         markdown.hbold("\nHires Denoising Strength: ") + markdown.hitalic(db_result[13]) +
                         markdown.hbold("\nHires Upscale by: ") + markdown.hitalic(db_result[14]))

    i2 = await db_service.db_get_img2img(uid)
    img2img_block = (markdown.hbold("\n\n" + str_var.img2img_header) +
                     markdown.hbold("\nSampler: ") + markdown.hitalic(i2['sampler']) +
                     markdown.hbold("\nSteps: ") + markdown.hitalic(i2['steps']) +
                     markdown.hbold("\nCFG Scale: ") + markdown.hitalic(i2['cfg']) +
                     markdown.hbold("\nBatch count: ") + markdown.hitalic(i2['batch']) +
                     markdown.hbold("\nDenoise strength: ") + markdown.hitalic(i2['denoise']) +
                     ((markdown.hbold("\nSeed: ") + markdown.hitalic(img2img_seed)) if img2img_seed != '—' else ""))

    kb = settings_menu_for(str(uid) in ADMINS)
    full = txt2img_block + hires_settings + img2img_block
    try:
        await callback.message.edit_text(full, reply_markup=kb)
    except MessageNotModified:
        pass  # Содержимое не изменилось, игнорируем

@dp.callback_query_handler(state=SDStates.settings, text='show_prompts')
async def show_prompts_handler(callback: types.CallbackQuery):
    uid = callback.from_user.id
    t = await db_service.db_get_sd_setting(uid, 'sd_txt2img_prompt') or ''
    ip = (await db_service.db_get_img2img(uid)).get('last_prompt') or ''
    t_show = t if t else str_var.no_prompt
    ip_show = ip if ip else str_var.no_prompt
    full = (f"{str_var.txt2img_prompt_label}\n<code>{t_show}</code>\n\n"
            f"{str_var.img2img_prompt_label}\n<code>{ip_show}</code>")
    if len(full) > 4000 and t and ip:
        overhead = len(full) - len(t_show) - len(ip_show)
        avail = 4000 - overhead
        if len(t_show) >= len(ip_show):
            t_show = _truncate_words(t_show, avail - len(ip_show))
        else:
            ip_show = _truncate_words(ip_show, avail - len(t_show))
        full = (f"{str_var.txt2img_prompt_label}\n<code>{t_show}</code>\n\n"
                f"{str_var.img2img_prompt_label}\n<code>{ip_show}</code>")
    kb = settings_menu_for(str(uid) in ADMINS)
    try:
        await callback.message.edit_text(full, reply_markup=kb)
    except MessageNotModified:
        pass

@dp.callback_query_handler(state=SDStates.settings, text='reset_settings')
async def reset_settings_handler(callback: types.CallbackQuery):
    await db_service.db_update_default_settings(callback.from_user.id)
    kb = settings_menu_for(str(callback.from_user.id) in ADMINS)
    await callback.message.edit_text('🛠 Настройки сброшены', reply_markup=kb)

@dp.callback_query_handler(state=SDStates.settings, text='restart_sd')
async def restart_sd_handler(callback: types.CallbackQuery):
    if str(callback.from_user.id) not in ADMINS:
        await callback.answer("Недостаточно прав", show_alert=True)
        return
    if check_sd_path():
        start_time = time.time()
        await callback.message.edit_text("Перезапуск SD начат...")
        await restart_sd()
        while True:
            if is_sd_launched():
                current_time = time.time()
                await callback.message.answer(
                    f"❕ Перезапуск SD завершен\nВремя ожидания: {round(current_time - start_time)}s.",
                    reply_markup=main_menu)
                await SDStates.enter_prompt.set()
                break
            else:
                await asyncio.sleep(1)
    else:
        await callback.message.edit_text("⛔️ Перезапуск SD невозможен, ошибка в пути к папке SD",
                                         reply_markup=main_menu)
        await SDStates.enter_prompt.set()

@dp.callback_query_handler(state=SDStates.gen_settings, text='sampler')
async def sampler_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    mode = await _mode(state)
    cur = (await db_service.db_get_img2img(callback.from_user.id))['sampler'] if mode == 'img2img' \
        else await db_service.db_get_sd_setting(callback.from_user.id, 'sd_sampler')
    await state.update_data(current_page=0)
    sample_keyboard = await create_samplers_keyboard(state)
    await callback.message.edit_text(f"<b>Текущий Sampler:</b>\n <i>{cur}</i>\n✏️ Выбери Sampler", reply_markup=sample_keyboard)
    await SDStates.settings_set_sampler.set()

@dp.callback_query_handler(Text(startswith="sampler_"), state=SDStates.settings_set_sampler)
async def change_sampler_handler(callback: types.CallbackQuery, state: FSMContext):
    sd = await state.get_data()
    page = sd.get('current_page', 0)
    num_pages = sd.get('num_pages', 1)
    action = callback.data.split("_")[1]
    if action in ("prev_page", "next_page"):
        page = page - 1 if action == "prev_page" and page > 0 else (page + 1 if action == "next_page" and page < num_pages - 1 else page)
        await state.update_data(current_page=page)
        kb = await create_samplers_keyboard(state=state)
        await callback.message.edit_text(f"Страница {page + 1} из {num_pages}", reply_markup=kb)
    else:
        await _save(state, callback.from_user.id, 'sampler', action)
        await callback.message.edit_text(f'<b>Sampler "{action}" задан</b>', reply_markup=await _gen_menu(state))
        await SDStates.gen_settings.set()

@dp.callback_query_handler(state=SDStates.gen_settings, text='steps')
async def steps_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    mode = await _mode(state)
    cur = (await db_service.db_get_img2img(callback.from_user.id))['steps'] if mode == 'img2img' \
        else await db_service.db_get_sd_setting(callback.from_user.id, 'sd_steps')
    await callback.message.edit_text(f"<b>Текущий Steps:</b>\n <i>{cur}</i>\n✏️ Введи количество шагов", reply_markup=inline_cancel)
    await SDStates.settings_set_steps.set()

@dp.message_handler(state=SDStates.settings_set_steps, content_types=types.ContentTypes.TEXT)
async def steps_message_handler(message: types.Message, state: FSMContext):
    if message.text.isdigit():
        await _save(state, message.from_user.id, 'steps', int(message.text))
        await callback_data.message.edit_text("Количество шагов задано", reply_markup=await _gen_menu(state))
        await message.bot.delete_message(message_id=message.message_id, chat_id=message.chat.id)
        await SDStates.gen_settings.set()
    else:
        await message.answer("Ошибка ввода", reply_markup=inline_cancel)

@dp.callback_query_handler(state=SDStates.gen_settings, text='cfg_scale')
async def cfg_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    mode = await _mode(state)
    cur = (await db_service.db_get_img2img(callback.from_user.id))['cfg'] if mode == 'img2img' \
        else await db_service.db_get_sd_setting(callback.from_user.id, 'sd_cfg_scale')
    await callback.message.edit_text(f"<b>Текущий CFG Scale:</b>\n <i>{cur}</i>\n✏️ Введи CFG Scale", reply_markup=inline_cancel)
    await SDStates.settings_set_cfg_scale.set()

@dp.message_handler(state=SDStates.settings_set_cfg_scale, content_types=types.ContentTypes.TEXT)
async def cfg_message_handler(message: types.Message, state: FSMContext):
    try:
        await _save(state, message.from_user.id, 'cfg', float(message.text))
        await callback_data.message.edit_text("CFG Scale задан", reply_markup=await _gen_menu(state))
        await message.bot.delete_message(message_id=message.message_id, chat_id=message.chat.id)
        await SDStates.gen_settings.set()
    except ValueError:
        await message.answer("Ошибка ввода", reply_markup=inline_cancel)

@dp.callback_query_handler(state=SDStates.gen_settings, text='batch_count')
async def batch_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    mode = await _mode(state)
    cur = (await db_service.db_get_img2img(callback.from_user.id))['batch'] if mode == 'img2img' \
        else await db_service.db_get_sd_setting(callback.from_user.id, 'sd_batch_count')
    await callback.message.edit_text(f"<b>Текущий Batch count:</b>\n <i>{cur}</i>\n✏️ Введи Batch count (MAX 8)", reply_markup=inline_cancel)
    await SDStates.settings_set_batch_count.set()

@dp.message_handler(state=SDStates.settings_set_batch_count, content_types=types.ContentTypes.TEXT)
async def batch_message_handler(message: types.Message, state: FSMContext):
    if message.text.isdigit() and 1 <= int(message.text) <= 8:
        await _save(state, message.from_user.id, 'batch', int(message.text))
        await callback_data.message.edit_text("Batch count задан", reply_markup=await _gen_menu(state))
        await message.bot.delete_message(message_id=message.message_id, chat_id=message.chat.id)
        await SDStates.gen_settings.set()
    else:
        await message.answer("Batch count должен быть от 1 до 8", reply_markup=inline_cancel)

@dp.callback_query_handler(state=SDStates.gen_settings, text='negative_prompt')
async def nprompt_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    mode = await _mode(state)
    cur = (await db_service.db_get_img2img(callback.from_user.id))['n_prompt'] if mode == 'img2img' \
        else await db_service.db_get_sd_setting(callback.from_user.id, 'sd_n_prompt')
    await callback.message.edit_text(f"<b>Текущий Negative Prompt:</b>\n<code>{cur}</code>\n✏️ Напиши Negative prompt", reply_markup=inline_cancel)
    await SDStates.settings_set_n_prompt.set()

@dp.message_handler(state=SDStates.settings_set_n_prompt, content_types=types.ContentTypes.TEXT)
async def nprompt_message_handler(message: types.Message, state: FSMContext):
    await _save(state, message.from_user.id, 'n_prompt', message.text)
    await callback_data.message.edit_text("Negative Prompt установлен", reply_markup=await _gen_menu(state))
    await message.bot.delete_message(message_id=message.message_id, chat_id=message.chat.id)
    await SDStates.gen_settings.set()

@dp.callback_query_handler(state=SDStates.gen_settings, text='img2img_denoise')
async def denoise_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    cur = (await db_service.db_get_img2img(callback.from_user.id))['denoise']
    await callback.message.edit_text(f"<b>Текущий Denoise:</b>\n <i>{cur}</i>\n✏️ Введи Denoise (0..1)", reply_markup=inline_cancel)
    await SDStates.settings_set_img2img_denoise.set()

@dp.message_handler(state=SDStates.settings_set_img2img_denoise, content_types=types.ContentTypes.TEXT)
async def denoise_message_handler(message: types.Message, state: FSMContext):
    try:
        val = float(message.text.replace(',', '.'))
        if not 0 <= val <= 1:
            raise ValueError
        await db_service.db_set_img2img(message.from_user.id, 'denoise', val)
        await callback_data.message.edit_text("Denoise задан", reply_markup=img2img_settings_menu)
        await message.bot.delete_message(message_id=message.message_id, chat_id=message.chat.id)
        await SDStates.gen_settings.set()
    except ValueError:
        await message.answer("Ошибка ввода (0..1)", reply_markup=inline_cancel)

@dp.callback_query_handler(state=SDStates.gen_settings, text='width_height')
async def wh_button_handler(callback: types.CallbackQuery, state: FSMContext):
    global callback_data
    callback_data = callback
    current_settings = await db_service.db_get_sd_settings(callback.from_user.id)
    await state.update_data(current_page=0)
    width_height_keyboard = await create_wh_keyboard(state)
    await callback.message.edit_text(f"<b>Текущие Width x Height:</b>\n <i>{current_settings['sd_width_height']}</i>\n✏️ Введи ширину и высоту, через 'x'", reply_markup=width_height_keyboard)
    await SDStates.settings_set_wh.set()

@dp.callback_query_handler(Text(startswith="wh_"), state=SDStates.settings_set_wh)
async def change_wh_handler(callback: types.CallbackQuery, state: FSMContext):
    state_data = await state.get_data()
    current_model_page = state_data.get('current_page')
    num_pages = state_data.get('num_pages')
    action = callback.data[3:]
    logging.info(f"[wh] callback={callback.data!r} -> action={action!r}")

    if action == "prev_page":
        if current_model_page > 0:
            current_model_page -= 1
            await state.update_data(current_page=current_model_page)
            styles_keyboard = await create_wh_keyboard(state=state)
            await callback.message.edit_text(f"Страница {current_model_page + 1} из {num_pages}",
                                             reply_markup=styles_keyboard)
        else:
            await callback.answer()

    elif action == "next_page":
        if current_model_page < num_pages - 1:
            current_model_page += 1
            await state.update_data(current_page=current_model_page)
            styles_keyboard = await create_wh_keyboard(state=state)
            await callback.message.edit_text(f"Страница {current_model_page + 1} из {num_pages}",
                                             reply_markup=styles_keyboard)
        else:
            await callback.answer()

    else:
        await db_service.db_set_sd_settings(callback.from_user.id, "sd_width_height", action)
        await callback.message.edit_text(f"<b>Width x Height задан</b>", reply_markup=gen_settings_menu)
        await SDStates.gen_settings.set()
