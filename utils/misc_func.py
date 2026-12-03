"""
SDTelegramBot
Автор: Константин Одинцов (https://github.com/odintsovkos)
Форк : Jackvote (https://github.com/jackvote/SDTelegramBot)
Файл : misc_func.py
Свободное ПО по условиям GNU GPL v3. Полный текст лицензии - в файле LICENSE в корне репозитория.
"""

import asyncio
import base64
import copy
import datetime
import io
import logging
import os
import re
import threading
import time
import html

import settings.sd_config as sd_config
import psutil as psutil
from aiogram import types

from keyboards.inline import inline_menu
from loader import dp
from settings.bot_config import sd_path, send_photo_without_compression
from settings.sd_config import (save_files, output_folder,
                                img2img_denoising_strength, output_folder_img2img,
                                lora_default_weight, use_batch_size_2)
from utils import img2img_func
from utils.db_services import db_service
from utils.notifier import admin_notify, users_and_admins_notify
from utils.progress_bar import progress_bar
from utils.sd_api import api_service
from utils.sd_api.api_service import get_request_sd_api

sd_lock = asyncio.Lock()

def generation_busy():
    return sd_lock.locked()

async def clear_old_menu(bot, chat_id, user_id):
    """Удаляет предыдущее сообщение главного меню, если его номер известен."""
    old_id = await db_service.db_get_menu_msg_id(user_id)
    if old_id:
        await db_service.db_set_menu_msg_id(user_id, 0)
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_id)
        except Exception:
            pass

async def send_menu(message, user_id, text="📖 Меню генерации"):
    """Отправляет главное меню, предварительно удалив предыдущее."""
    await clear_old_menu(message.bot, message.chat.id, user_id)
    new_msg = await message.answer(text, reply_markup=inline_menu.main_menu)
    await db_service.db_set_menu_msg_id(user_id, new_msg.message_id)
    return new_msg

async def generate_image(tg_id: int, last_prompt, seed, init_b64=None, denoise=None, size=None):
    db_result = await db_service.db_get_sd_settings(tg_id)
    if init_b64:
        i2 = await db_service.db_get_img2img(tg_id)
        sampler, steps, cfg = i2['sampler'], i2['steps'], i2['cfg']
        n_prompt, batch_count = i2['n_prompt'], i2['batch']
        denoise = denoise if denoise is not None else i2['denoise']
    else:
        sampler, steps, cfg = db_result[5], db_result[6], db_result[8]
        n_prompt, batch_count = db_result[4], db_result[9]
    batch_size = 1
    if use_batch_size_2 and batch_count % 2 == 0:
        batch_size = 2
        batch_count //= 2
    m = re.search(r'(\d+)x(\d+)', db_result[7])
    params = {
        "prompt": last_prompt,
        "negative_prompt": n_prompt,
        "styles": db_result[2].split('&'),
        "cfg_scale": cfg,
        "steps": steps,
        "width": int(m.group(1)),
        "height": int(m.group(2)),
        "sampler_name": sampler,
        "n_iter": batch_count,
        "batch_size": batch_size,
        "save_images": 'true' if save_files else 'false',
        "seed": seed,
    }
    endpoint = "txt2img"
    if init_b64:
        endpoint = "img2img"
        params["init_images"] = [init_b64]
        params["denoising_strength"] = denoise
        params["width"], params["height"] = size
        params["resize_mode"] = 0
    else:
        mask = int(db_result[10] or 0)
        params["enable_hr"] = 1 if sd_config.bit_on(mask, sd_config.BIT_HD) else 0
        params["hr_upscaler"] = db_result[11]
        params["hr_second_pass_steps"] = db_result[12]
        params["denoising_strength"] = db_result[13]
        params["hr_scale"] = db_result[14]
    if save_files:
        key = "outdir_img2img_samples" if init_b64 else "outdir_txt2img_samples"
        folder = output_folder_img2img if init_b64 else output_folder
        api_service.post_request_sd_api("options", {key: f"{folder}"})
    mask = int(db_result[10] or 0)
    if sd_config.bit_on(mask, sd_config.BIT_AD) and api_service.adetailer_available():
        idxs = sd_config.ad_model_bits(mask) or [0]
        args = []
        for slot in range(3):
            if slot < len(idxs):
                entry = dict(sd_config.ad_common)
                entry["ad_model"] = sd_config.ad_menu[idxs[slot]][1]
                args.append(entry)
            else:
                args.append({"ad_model": "None"})
        params["alwayson_scripts"] = {"ADetailer": {"args": args}}
    logging.info(f"[SD] Передан в SD ({endpoint}): user={tg_id}, {params['width']}x{params['height']}, "
                 f"steps={params['steps']}, n_iter={params['n_iter']}, batch={params['batch_size']}")
    response = api_service.post_request_sd_api(endpoint, params)
    return response

async def change_sd_model(tg_id: int):
    sd_model = api_service.get_request_sd_api("options").json()['sd_model_checkpoint']
    db_model = await db_service.db_get_sd_setting(tg_id, "sd_model")
    if db_model != sd_model:
        available = [m['model_name'] for m in api_service.get_models_sd_api()]
        if db_model not in available:
            logging.warning(f"[model] В БД недопустимое имя модели {db_model!r}; "
                            f"оставляю текущую {sd_model!r} и чиню БД")
            await db_service.db_set_sd_settings(tg_id, 'sd_model', sd_model)
            return sd_model
        api_service.post_request_sd_api("options", {"sd_model_checkpoint": db_model})
    return db_model

def is_sd_launched():
    response = get_request_sd_api("options", is_logging=False)
    return response is not None

async def change_style_db(tg_id: int, entered_style):
    db_styles_list = await db_service.db_get_sd_setting(tg_id, 'sd_style')
    if db_styles_list == "":
        await db_service.db_set_sd_settings(tg_id, 'sd_style', entered_style)
        return True
    else:
        result = db_styles_list.split('&')
        if entered_style not in result:
            result = db_styles_list + '&' + entered_style
            await db_service.db_set_sd_settings(tg_id, 'sd_style', result)
            return True
        else:
            result.remove(entered_style)
            await db_service.db_set_sd_settings(tg_id, 'sd_style', '&'.join(result))
            return False

async def change_lora_db(tg_id: int, entered_lora):
    db_lora_list = await db_service.db_get_sd_setting(tg_id, 'sd_lora')
    if db_lora_list == "":
        await db_service.db_set_sd_settings(tg_id, 'sd_lora', entered_lora)
        return True
    else:
        result = db_lora_list.split('&')
        if entered_lora not in result:
            result = db_lora_list + '&' + entered_lora
            await db_service.db_set_sd_settings(tg_id, 'sd_lora', result)
            return True
        else:
            result.remove(entered_lora)
            await db_service.db_set_sd_settings(tg_id, 'sd_lora', '&'.join(result))
            return False

def _weight(weights, i):
    if weights and i < len(weights) and weights[i] is not None:
        return weights[i]
    return lora_default_weight

async def reformat_lora(lora, weights=None):
    if lora == "":
        return ""
    names = lora.split('&')
    tags = (f'<lora:{n}:{_weight(weights, i):g}>' for i, n in enumerate(names))
    return ', '.join(tags) + ", "

def build_lora_caption(lora, weights=None):
    if not lora:
        return ""
    parts = []
    for i, n in enumerate(lora.split('&')):
        w = _weight(weights, i)
        parts.append(f"{n}:{w:g}" if w != lora_default_weight else n)
    return ', '.join(parts)

def _strip_tags(s: str) -> str:
    return re.sub(r'<[^>]+>', '', s)

async def _send_prompt_message(message, prompt_clean):
    """Промпт отдельным сообщением; длинные режем на куски."""
    if len(prompt_clean) <= 3500:
        await message.answer(f"<b>Positive prompt:</b>\n<code>{prompt_clean}</code>")
        return
    await message.answer("<b>Positive prompt:</b>")
    for i in range(0, len(prompt_clean), 3500):
        await message.answer(f"<code>{prompt_clean[i:i + 3500]}</code>")

def parse_lora_weights(prompt):
    """Первый тег <lora:0.2::-0,9> задаёт веса по позициям выбранных LoRa.
    Нативные теги <lora:Имя:вес> не трогаются. Мусор внутри тега -> тег как текст."""
    m = re.search(r'<lora:\s*(-?\d+(?:[.,]\d+)?(?::(?:-?\d+(?:[.,]\d+)?)?)*)\s*>', prompt)
    if not m:
        return None, prompt
    weights = []
    for seg in m.group(1).split(':'):
        seg = seg.strip()
        if not seg:
            weights.append(None)
            continue
        try:
            weights.append(float(seg.replace(',', '.')))
        except ValueError:
            return None, prompt
    clean = (prompt[:m.start()] + prompt[m.end():]).strip()
    return weights, clean

async def kill_sd_process():
    for proc in psutil.process_iter():
        if proc.name() == "python.exe" and proc.cmdline()[1] == "launch.py":
            pid = proc.pid
            os.system(f"taskkill /Pid {pid} /f")
            await asyncio.sleep(1)
    for proc in psutil.process_iter():
        if proc.name() == "cmd.exe" and "webui-user.bat" in proc.cmdline():
            pid = proc.pid
            os.system(f"taskkill /Pid {pid} /f")
            await asyncio.sleep(1)

def start_sd_process():
    os.system(f"cd {sd_path} && start webui-user.bat")

def check_sd_path():
    if sd_path != "":
        try:
            list_files = os.listdir(sd_path)
            if "webui-user.bat" in list_files:
                return True
            else:
                logging.warning("Не найден файл webui-user.bat, проверь путь в config.")
                return False
        except FileNotFoundError:
            logging.warning("Путь к папке SD не верный, проверь путь в bot_config.py")
            return False
    else:
        logging.warning("Путь к папке SD не указан в файле bot_config.py")
        return False

async def restart_sd():
    await kill_sd_process()
    start_sd_process()

def generate_image_callback(user_id, prompt, seed, response, init_b64=None, denoise=None, size=None):
    loop = asyncio.run(generate_image(tg_id=user_id, last_prompt=prompt, seed=seed,
                                      init_b64=init_b64, denoise=denoise, size=size))
    response.append(loop)
    return loop

def change_model_callback(user_id, response):
    loop = asyncio.run(change_sd_model(user_id))
    response.append(loop)
    return loop

async def send_photo(message, user_id, last_prompt, response_list=None, with_seed=False, img2img=False):
    if generation_busy():
        await message.answer("⏳ Идёт генерация, дождитесь завершения и повторите запрос.")
        return

    source = img2img_func.get_source(user_id) if img2img else None
    if img2img and source is None:
        saved = await db_service.db_get_img2img_source(user_id)
        if saved:
            source = {'file_id': saved['file_id'], 'width': saved.get('width', 0),
                      'height': saved.get('height', 0), 'b64': None}
            img2img_func.set_source(user_id, source)
    db_result = await db_service.db_get_sd_settings(user_id)
    if img2img and source is None:
        img2img = False
    init_b64 = None
    if img2img:
        init_b64 = source.get('b64') or await img2img_func.download_b64(message.bot, source['file_id'])
        if init_b64 is None:
            await send_menu(message, user_id, text="Ошибка загрузки исходного изображения, повторите запрос.")
            await admin_notify(dp, msg="[ERROR] img2img: не удалось скачать исходник")
            return

    await sd_lock.acquire()
    try:
        sd_model = await change_sd_model(user_id)
        lora = await db_service.db_get_sd_setting(user_id, 'sd_lora')
        if img2img:
            i2 = await db_service.db_get_img2img(user_id)
            sd_sampler = i2['sampler']
            denoise = i2['denoise']
            steps = i2['steps']
            cfg = i2['cfg']
        else:
            sd_sampler = await db_service.db_get_sd_setting(user_id, 'sd_sampler')
            denoise = None
            steps = db_result[6]
            cfg = db_result[8]
        seed, prompt = await message_parse(last_prompt)
        weights, prompt_clean = parse_lora_weights(prompt)

        if has_dynamic_prompt_syntax(prompt_clean) and not api_service.dynamic_prompts_available():
            logging.info("[dynamic_prompts] Запрос к Dynamic prompts, а расширение не установлено.")

        if img2img:
            size = img2img_func.round_size(source['width'], source['height'])
        else:
            size = None
        reform_lora = await reformat_lora(lora, weights)
        logging.info(f"[gen] Запрос принят: user={user_id}, seed={seed}, img2img={img2img}, "
                     f"prompt={prompt_clean[:60]!r}")

        results = []
        thread_generate_image = threading.Thread(
            target=generate_image_callback,
            args=(user_id, reform_lora + prompt_clean, seed, results, init_b64, denoise, size))
        thread_generate_image.start()
        if img2img:
            i2 = await db_service.db_get_img2img(user_id)
            expected = i2['batch']
        else:
            expected = db_result[9]
        mode_name = "img2img" if img2img else "txt2img"
        header = f"🎨 Ваша генерация: {mode_name} ({expected})"
        chat_id, message_id = await progress_bar(message.chat.id, thread_generate_image, header=header)
        thread_generate_image.join()
    finally:
        sd_lock.release()

    style = await db_service.db_get_sd_setting(user_id, 'sd_style')
    if img2img:
        w, h = size
        size_str = f"{w}x{h}"
    else:
        size_str = db_result[7]
    tech = f"<b>Model: </b><i>{sd_model}</i>\n" \
           f"<b>Sampler: </b><i>{sd_sampler} ({steps} steps)</i>"
    if style != '':
        tech += f"\n<b>Styles: </b><i>{style.replace('&', ', ')}</i>"
    if lora != '':
        tech += f"\n<b>LoRa: </b><i>{build_lora_caption(lora, weights)}</i>"
    tech += f"\n<b>Size: </b><i>{size_str}</i>  <b>CFG Scale: </b><i>{cfg}</i>"
    mask = int(db_result[10] or 0)
    if not img2img and sd_config.bit_on(mask, sd_config.BIT_HD):
        tech += f"\n<b>Upscaler: </b><i>{db_result[11]} ({db_result[12]} steps)</i>"
        tech += f"\n<b>Upscale by: </b><i>{db_result[14]}</i>  <b>Denoising strength: </b><i>{db_result[13]}</i>"
    if sd_config.bit_on(mask, sd_config.BIT_AD):
        model_bits = sd_config.ad_model_bits(mask)
        if model_bits:
            model_names = [sd_config.ad_menu[i][0] for i in model_bits]
            tech += f"\n<b>ADetailer:</b> {', '.join(model_names)}"
    if img2img:
        tech += (f"\n<b>Режим: </b><i>img2img</i>"
                 f"\n<b>Denoising strength: </b><i>{denoise:g}</i>")

    if results and isinstance(results[0], dict) and "images" in results[0] and "error" not in results[0]:
        logging.info(f"[gen] Завершено успешно. Отправка {len(results[0]['images'])} изображений: user={user_id}")
        base_seed = api_service.get_image_seed(results[0]['images'][0])
        await db_service.db_set_last_prompt(user_id, f"{base_seed}&{prompt}")
        if img2img:
            await db_service.db_set_img2img(user_id, 'last_prompt', prompt_clean)
            await db_service.db_set_img2img(user_id, 'last_seed', str(base_seed))
            await db_service.db_set_img2img_source(user_id, source)
        else:
            await db_service.db_set_text(user_id, 'sd_txt2img_prompt', prompt_clean)
            await db_service.db_clear_img2img_source(user_id)
            img2img_func.clear_source(user_id)
        try:
            await message.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception:
            pass

        seed_line = f"\n<b>Base seed: </b><code>{base_seed}</code>"
        full_caption = f"<b>Positive prompt:</b>\n<code>{prompt_clean}</code>\n\n" + tech
        if len(_strip_tags(full_caption)) + len(_strip_tags(seed_line)) <= 1024:
            caption = full_caption
            prompt_separate = False
        else:
            caption = "<b>Positive prompt:</b> в следующем сообщении\n\n" + tech
            prompt_separate = True

        delivered = False
        last_err = None
        for attempt in range(3):
            try:
                if len(results[0]['images']) > 1:
                    caption_full = caption + seed_line
                    payloads = [base64.b64decode(i.split(",", 1)[0]) for i in results[0]['images']]
                    media = types.MediaGroup()
                    for idx, payload in enumerate(payloads):
                        logging.info(f"[gen] image {idx + 1}/{len(payloads)}: {len(payload)} bytes")
                        image = types.InputFile(io.BytesIO(payload))
                        if idx == 0:
                            media.attach_photo(image, caption=caption_full)
                        else:
                            media.attach_photo(image)
                    sent = await message.answer_media_group(media=media)
                    logging.info(f"[gen] альбом: отправлено {len(payloads)}, Telegram принял {len(sent)}")
                    if len(sent) < len(payloads):
                        logging.warning(f"[gen] альбом потерял {len(payloads) - len(sent)} фото, досылаю отдельно")
                        for payload in payloads[len(sent):]:
                            await message.answer_photo(types.InputFile(io.BytesIO(payload)))
                else:
                    i = results[0]['images'][0]
                    caption_full = caption + f"\n<b>Seed:</b> <code>{base_seed}</code>"
                    image = types.InputFile(io.BytesIO(base64.b64decode(i.split(",", 1)[0])),
                                            filename=f"{prompt_clean}_{base_seed}_{datetime.date.today()}.jpg")
                    last_image = copy.deepcopy(image)
                    await message.answer_photo(photo=image, caption=caption_full)
                    if send_photo_without_compression:
                        await message.answer_document(last_image)
                delivered = True
                break
            except Exception as err:
                last_err = err
                logging.warning(f"[gen] Отправка фото не прошла (попытка {attempt + 1}/3): {err}")
                await asyncio.sleep(2)
        if delivered:
            if prompt_separate:
                await _send_prompt_message(message, prompt_clean)
            if has_dynamic_prompt_syntax(prompt_clean):
                try:
                    await _send_dynamic_variants(message, prompt_clean, results[0]['images'])
                except Exception as e:
                    logging.warning(f"[dynamic_prompts] не удалось отправить варианты: {e}")
            await send_menu(message, user_id)
        else:
            logging.error(f"[gen] Не удалось отправить фото после 3 попыток: user={user_id}, причина={last_err}")
            await message.answer("Ошибка отправки фото, информация об ошибке уже передана администраторам",
                                 reply_markup=inline_menu.main_menu)
            await admin_notify(dp, msg=f"[ERROR] Ошибка отправки фото\nПричина: {last_err}\n" + str(results)[:200])
    else:
        logging.error(f"[gen] Ошибка генерации: user={user_id}, ответ SD={str(results)[:200]}")
        try:
            await message.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception:
            pass
        err_text = "Ошибка генерации фото, информация об ошибке уже передана администраторам"
        if "outofmemory" in str(results).lower():
            err_text += "\nПохоже, не хватило видеопамяти. Загрузите изображение заново и выберите меньший размер."
        await send_menu(message, user_id, text=err_text)
        await admin_notify(dp, msg="[ERROR] Ошибка генерации фото\n Ошибка в функции send_photo " + str(results))

async def restarting_sd(message):
    await message.message.edit_text("⛔️ SD не отвечает...\n🔃 Перезапускаю SD!",
                                    reply_markup=inline_menu.main_menu)
    await restart_sd()
    start_time = time.time()
    while True:
        if is_sd_launched():
            current_time = time.time()
            logging.info(f"SD запущена - {int(current_time - start_time)}s.")
            await users_and_admins_notify(dp, f"✅ SD запущена - {int(current_time - start_time)}s.")
            break
        await asyncio.sleep(1)

async def message_parse(message):
    """Разбор строки: [seed&] prompt. Возвращает (seed:int, prompt).
    Ведущий legacy-префикс denoise N: отбрасывается (больше не используется)."""
    text = message
    m = re.match(r'^\s*\d+(?:[.,]\d+)?\s*:\s*(.*)$', text, re.S)
    if m:
        text = m.group(1)
    if '&' in text:
        seed_part, _, prompt = text.partition('&')
        seed_part = seed_part.strip()
        if seed_part.lstrip('-').isdigit():
            return int(seed_part), prompt
    return -1, text

# Детект синтаксиса dynamic prompts: хотя бы одна парная группа {…|…} без вложенных скобок.
# Одиночные } и неохватывающие { } игнорируются. Wildcards не детектим.
_RE_DYNAMIC = re.compile(r'(?<!\{)\{[^{}]*\|[^{}]*\}(?!\})')

def has_dynamic_prompt_syntax(prompt: str) -> bool:
    """Есть ли в промпте хотя бы одна парная группа {a|b} без вложенных скобок."""
    return bool(_RE_DYNAMIC.search(prompt))

def _png_parameters(image_b64: str):
    """tEXt/iTXt-чанк 'parameters' из PNG, локально, без сетевых вызовов."""
    try:
        data = base64.b64decode(image_b64.split(",", 1)[0])
        if data[:8] != b'\x89PNG\r\n\x1a\n':
            return None
        i, n = 8, len(data)
        while i + 8 <= n:
            length = int.from_bytes(data[i:i + 4], 'big')
            ctype = data[i + 4:i + 8]
            body = data[i + 8:i + 8 + length]
            if ctype == b'tEXt':
                kw, _, text = body.partition(b'\x00')
                if kw == b'parameters':
                    return text.decode('utf-8', 'replace')
            elif ctype == b'iTXt':
                kw, _, rest = body.partition(b'\x00')
                if kw == b'parameters':
                    rest = rest[2:]
                    _, _, rest = rest.partition(b'\x00')
                    _, _, text = rest.partition(b'\x00')
                    return text.decode('utf-8', 'replace')
            elif ctype == b'IEND':
                break
            i += 12 + length
    except Exception:
        return None
    return None

def image_resolved_prompt(image_b64: str):
    """Реальный промпт конкретной картинки (PNG tEXt или JPEG EXIF)."""
    info = _png_parameters(image_b64)
    if not info:
        # JPEG (и прочие форматы): читаем через SD png-info, он понимает EXIF
        resp = api_service.post_request_sd_api(
            "png-info", {"image": "data:image/png;base64," + image_b64}, is_logging=False)
        if isinstance(resp, dict):
            info = resp.get("info")
    if not info:
        return None
    prompt = info.split("\nNegative prompt:")[0].split("\nSteps:")[0]
    return prompt.strip() or None

def _template_to_regex(template: str) -> str:
    """Шаблон -> регулярка с гибкими пробелами; пунктуация приклеивается к соседям."""
    atoms = []
    wildcard_idx = []
    i = 0
    for m in re.finditer(r'\{([^{}]+)\}|__\w+__', template):
        seg = template[i:m.start()]
        tokens = seg.split()
        if tokens:
            if not seg[0].isspace() and atoms:      # кусок начался вплотную -> слить с предыдущим атомом
                atoms[-1] += re.escape(tokens[0])
                tokens = tokens[1:]
            atoms.extend(re.escape(t) for t in tokens)
        tight_end = bool(seg) and not seg[-1].isspace()

        if m.group(0).startswith('{'):
            opts = [re.escape(o.strip()) for o in m.group(1).split('|')]
            atom = '(?:' + '|'.join(opts) + ')'
        else:
            atom = r'.+?'
            wildcard_idx.append(len(atoms))
        if tight_end and atoms:                     # кусок кончился вплотную -> слить атом в последний
            atoms[-1] += atom
        else:
            atoms.append(atom)
        i = m.end()

    seg = template[i:]
    tokens = seg.split()
    if tokens:
        if not seg[0].isspace() and atoms:
            atoms[-1] += re.escape(tokens[0])
            tokens = tokens[1:]
        atoms.extend(re.escape(t) for t in tokens)

    for idx in wildcard_idx:
        if idx == len(atoms) - 1:
            atoms[idx] = r'.+'
    return r'\s+'.join(atoms)

def extract_dynamic_body(template: str, resolved: str):
    """Вытаскивает только тело шаблона из полного промпта (без LoRA-префикса и стилей)."""
    if not resolved:
        return None
    try:
        m = re.search(_template_to_regex(template), resolved)
        if m:
            return m.group(0)
    except Exception:
        pass
    return None

async def _send_dynamic_variants(message, template, images):
    resolved = [image_resolved_prompt(img) for img in images]
    first = resolved[0] if resolved else None
    if not first or _RE_DYNAMIC.search(first):
        # расширение не резолвило шаблон или метаданные не читались — молча пропускаем
        logging.info("[dynamic_prompts] варианты не отправлены: шаблон не резолвлен или метаданные недоступны")
        return
    items = []
    for idx, raw in enumerate(resolved, start=1):
        body = extract_dynamic_body(template, raw)
        items.append(f"{idx}. <code>{html.escape(body)}</code>" if body
                     else f"{idx}. <i>промпт не прочитан</i>")
    chunk = "<b>Динамичные варианты промптов:</b>\n"
    for it in items:
        if len(chunk) + len(it) + 1 > 3800:
            await message.answer(chunk)
            chunk = ""
        chunk += it + "\n"
    if chunk.strip():
        await message.answer(chunk)
