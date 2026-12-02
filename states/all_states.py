"""
SDTelegramBot
Автор: Константин Одинцов (https://github.com/odintsovkos)
Форк : Jackvote (https://github.com/jackvote/SDTelegramBot)
Файл : all_states.py
Свободное ПО по условиям GNU GPL v3. Полный текст лицензии - в файле LICENSE в корне репозитория.
"""

from aiogram.dispatcher.filters.state import StatesGroup, State

class SDStates(StatesGroup):
    waiting_for_authorization = State()
    enter_prompt = State()

    settings = State()
    gen_settings = State()
    settings_set_model = State()
    settings_set_style = State()
    settings_set_lora = State()
    settings_set_n_prompt = State()
    settings_set_sampler = State()
    settings_set_steps = State()
    settings_set_wh = State()
    settings_set_cfg_scale = State()
    settings_set_restore_face = State()
    settings_set_batch_count = State()
    settings_set_img2img_denoise = State()

    hr_settings = State()
    hr_set_on_off = State()
    hr_change_upscaler = State()
    hr_set_steps = State()
    hr_set_denoising_strength = State()
    hr_set_upscale_by = State()

    restart_sd = State()
